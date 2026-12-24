"""Use a configured chat / vision model to audit terrain text vs 3DGS geometry evidence."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

from .llm import LLMError

SYSTEM_PROMPT = (
    "你是严格的 3DGS 场景审查员。用户会给你一份中文地形摘要、注入小说模型的提示词，以及程序化 3D Gaussian Splatting 的实测几何证据"
    "（structures：role/kind/label/claim/count/gaussians/bbox/centroid；feature_evidence；anchors）。\n"
    "你的任务：逐条核对摘要与提示词中的场景声明是否被实际几何支持，找出没有几何承载的声明、数量矛盾、地标/危险/上章锚点缺失、"
    "被文字漏掉的重要结构。不要相信任何自称“已对齐”的元数据（本包未提供）。只输出一个 JSON 对象，不要输出 Markdown 代码块或额外解释：\n"
    "{\n"
    "  \"verdict\": \"aligned\" | \"partial\" | \"mismatch\",\n"
    "  \"score\": 0-100 的整数（几何证据对摘要/提示词的支持度），\n"
    "  \"findings\": [{\"claim\": \"摘要/提示词里的具体声明\", \"status\": \"supported\" | \"unsupported\" | \"unclear\", \"evidence\": \"引用 structures 中的 id/role/gaussians/bbox 或 feature_evidence 数值\"}],\n"
    "  \"missing_in_text\": [\"几何中实际存在但摘要/提示词未提及的重要结构\"],\n"
    "  \"missing_in_geometry\": [\"摘要/提示词提到但在 structures 中找不到承载的声明\"],\n"
    "  \"summary\": \"不超过 120 字的中文审查结论\"\n"
    "}\n"
    "检查要点：结构与标签/role 是否对应、摘要中的数量是否等于 count、地标修饰是否有 evidence、雾/湿度/天时文本是否与数值一致、"
    "anchors 是否 satisfied_by 实际结构或明确 skipped、继承结构是否入文、prompt 与 summary 是否一致。"
)


def _verification_hint(structure: dict[str, Any]) -> str:
    """Deterministic restatement of measured geometry for a claim (no self-check score)."""
    evidence = structure.get("evidence") or {}
    hint = (
        f"claim='{structure.get('claim', '')}' -> structure {structure['id']} "
        f"(role={structure['role']}, kind={structure['kind']}); count={structure.get('count')} {structure.get('unit', '')}; "
        f"gaussians={structure['gaussians']}; bbox={structure.get('bbox')}"
    )
    if evidence.get("modifier"):
        hint += f"; modifier={evidence.get('modifier')}"
    if evidence.get("modifier_effects"):
        hint += "; modifier_effects=" + json.dumps(evidence["modifier_effects"], ensure_ascii=False)
    return hint


def build_inspection_packet(meta: dict[str, Any], previous_text: str = "", context: dict[str, Any] | None = None) -> dict[str, Any]:
    """Compact evidence packet deliberately WITHOUT meta['alignment'] (independent check)."""
    structures = []
    for s in meta.get("structures", []):
        item = {
            "id": s["id"], "role": s["role"], "kind": s["kind"], "label": s["label"], "claim": s.get("claim", ""),
            "count": s.get("count"), "unit": s.get("unit", ""), "gaussians": s["gaussians"], "bbox": s.get("bbox"),
            "centroid": s.get("centroid"),
        }
        if s.get("evidence"):
            item["evidence"] = s["evidence"]
        structures.append(item)
    anchors = [
        {k: a.get(k) for k in ("word", "kind", "satisfied_by_kind", "inherited", "skipped", "satisfied_by") if k in a}
        for a in meta.get("anchors", [])
    ]
    excerpt = re.sub(r"\s+", " ", str(previous_text or "")).strip()
    if len(excerpt) > 260:
        excerpt = "…" + excerpt[-260:]
    features = {k: v for k, v in (meta.get("features") or {}).items() if not str(k).startswith("alignment_")}
    claims_index = [
        {
            "claim": s.get("claim", ""), "structure": s["id"], "role": s["role"], "kind": s["kind"],
            "gaussians": s["gaussians"], "count": s.get("count"), "unit": s.get("unit", ""), "bbox": s.get("bbox"),
            "centroid": s.get("centroid"), "label": s.get("label"),
            "verification_hint": _verification_hint(s),
            **({"evidence": s["evidence"]} if s.get("evidence") else {}),
        }
        for s in meta.get("structures", []) if s.get("role") in ("ambient", "landmark", "hazard", "inherited")
    ]
    packet = {
        "chapter": meta.get("chapter"),
        "terrain_name": meta.get("name"),
        "summary": meta.get("summary"),
        "prompt": meta.get("prompt"),
        "features": features,
        "feature_evidence": meta.get("feature_evidence"),
        "structures": structures,
        "claims_index": claims_index,
        "anchors": anchors,
        "previous_text_excerpt": excerpt,
        "total_gaussians": meta.get("gaussians"),
        "ply": meta.get("ply"),
    }
    if context:
        packet["realignment_context"] = context
    return packet


def _parse_json_reply(reply: str) -> dict[str, Any] | None:
    text = str(reply or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    candidates = [text]
    first, last = text.find("{"), text.rfind("}")
    if first >= 0 and last > first:
        candidates.append(text[first:last + 1])
    for candidate in candidates:
        try:
            data = json.loads(candidate)
        except Exception:
            continue
        if isinstance(data, dict):
            return data
    return None


def _normalize_report(data: dict[str, Any]) -> dict[str, Any]:
    verdict = str(data.get("verdict") or "").strip().lower()
    if verdict not in ("aligned", "partial", "mismatch"):
        verdict = "unclear"
    score = data.get("score")
    if isinstance(score, bool) or not isinstance(score, (int, float)):
        score = None
    else:
        score = max(0, min(100, int(round(score))))
    findings = []
    raw_findings = data.get("findings") if isinstance(data.get("findings"), list) else []
    for item in raw_findings:
        if isinstance(item, dict):
            findings.append({
                "claim": str(item.get("claim") or ""),
                "status": str(item.get("status") or "unclear").lower(),
                "evidence": str(item.get("evidence") or ""),
            })
        elif isinstance(item, str):
            findings.append({"claim": item, "status": "unclear", "evidence": ""})
    def str_list(value: Any) -> list[str]:
        if isinstance(value, list):
            return [str(x) for x in value][:20]
        if value:
            return [str(value)]
        return []
    return {
        "verdict": verdict,
        "score": score,
        "findings": findings[:30],
        "missing_in_text": str_list(data.get("missing_in_text")),
        "missing_in_geometry": str_list(data.get("missing_in_geometry")),
        "summary": str(data.get("summary") or ""),
    }


def _vision_chat(client: Any, system_prompt: str, prompt: str, png_bytes: bytes) -> str:
    """OpenAI-compatible vision chat call: messages content = text + image_url data URI."""
    cfg = getattr(client, "cfg", {}) or {}
    api_key = str(cfg.get("api_key") or "").strip()
    if not api_key:
        env_name = str(cfg.get("api_key_env") or "").strip()
        api_key = os.environ.get(env_name, "").strip() if env_name else ""
    base_url = str(getattr(client, "base_url", "") or cfg.get("base_url") or "").rstrip("/")
    model = str(getattr(client, "model_name", "") or cfg.get("model") or "")
    if not base_url or "/v1" not in base_url and "api." not in base_url and "127.0.0.1" not in base_url and "localhost" not in base_url:
        raise LLMError("当前检查模型不是 OpenAI 兼容视觉接口，无法发送渲染图")
    image_b64 = base64.b64encode(png_bytes).decode("ascii")
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64," + image_b64}},
            ]},
        ],
        "temperature": 0.0,
        "max_tokens": 900,
        "stream": False,
    }
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    request = urllib.request.Request(base_url + "/chat/completions", data=json.dumps(payload, ensure_ascii=False).encode("utf-8"), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=int(cfg.get("timeout_seconds") or 180) + 30) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:400]
        raise LLMError(f"视觉模型接口返回 HTTP {exc.code}：{detail}") from exc
    except Exception as exc:
        raise LLMError(f"视觉模型请求失败：{exc}") from exc
    if isinstance(data, dict) and data.get("error"):
        raise LLMError(str(data["error"]))
    try:
        content = data["choices"][0]["message"]["content"]
    except Exception as exc:
        raise LLMError("视觉模型返回格式无法解析：" + str(data)[:220]) from exc
    if isinstance(content, list):
        content = "".join(str(part.get("text", "")) for part in content if isinstance(part, dict))
    return str(content or "")


def render_terrain_png(meta: dict[str, Any], width: int = 960, height: int = 540, yaw: float = 0.65, pitch: float = 0.32) -> bytes:
    """Deterministic 2D projection render of the 3DGS preview for inspection/download."""
    from PIL import Image, ImageDraw, ImageFilter

    points = meta.get("preview") or []
    w, h = int(width), int(height)
    image = Image.new("RGB", (w, h), (10, 20, 31))
    # background vertical gradient + horizon glow
    bg = Image.new("RGB", (w, h))
    bd = ImageDraw.Draw(bg)
    for y in range(h):
        t = y / max(1, h - 1)
        color = (int(11 + 10 * t), int(22 + 12 * t), int(34 + 13 * t))
        bd.line([(0, y), (w, y)], fill=color)
    image = bg
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([w * 0.36, h * 0.18, w * 0.76, h * 0.62], fill=(110, 170, 210, 34))
    glow = glow.filter(ImageFilter.GaussianBlur(64))
    image = Image.alpha_composite(image.convert("RGBA"), glow).convert("RGB")
    cy, sy, cp, sp = __import__("math").cos(yaw), __import__("math").sin(yaw), __import__("math").cos(pitch), __import__("math").sin(pitch)
    scale = min(w, h) * 0.44
    projected = []
    for p in points:
        x = p.get("x", 0.0) * cy - p.get("z", 0.0) * sy
        z = p.get("x", 0.0) * sy + p.get("z", 0.0) * cy
        y = p.get("y", 0.0) * cp - z * sp
        z = p.get("y", 0.0) * sp + z * cp
        depth = 1.18 - z * 0.26
        sx = w / 2 + x * scale / depth
        sy2 = h * 0.60 - y * scale / depth
        projected.append((z, sx, sy2, p, depth))
    projected.sort(key=lambda item: item[0])
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    for z, sx, sy2, p, depth in projected:
        radius = max(2.0, p.get("s", 0.04) * scale * 2.2 / (1.3 - z * 0.25))
        alpha = int(max(20, min(235, p.get("o", 0.8) * 255 * (1 - max(0.0, z) * 0.32) * 0.9)))
        color = (int(max(0, min(255, p.get("r", 0.5) * 255))), int(max(0, min(255, p.get("g", 0.5) * 255))), int(max(0, min(255, p.get("b", 0.5) * 255))), alpha)
        ld.ellipse([sx - radius, sy2 - radius, sx + radius, sy2 + radius], fill=color)
    layer = layer.filter(ImageFilter.GaussianBlur(1.1))
    image = Image.alpha_composite(image.convert("RGBA"), layer).convert("RGB")
    draw = ImageDraw.Draw(image)
    draw.text((14, h - 20), f"3DGS procedural render · {meta.get('gaussians')} gaussians · {meta.get('archetype', '')} · chapter {meta.get('chapter', '')} · yaw={yaw:.2f} pitch={pitch:.2f}", fill=(190, 210, 225))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def inspect_terrain(
    engine: Any, project_dir: Path, chapter: int, meta: dict[str, Any], *, mode: str = "text", previous_text: str = "",
    realignment_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Ask the configured inspector model to audit text claims against geometry evidence."""
    if mode not in ("text", "vision"):
        raise ValueError("mode 只能是 text 或 vision")
    route = engine.route_for("inspector", None)
    client = engine._provider_client(route)
    model_name = str(getattr(client, "model_name", "") or (getattr(client, "cfg", {}) or {}).get("model") or route)
    packet = build_inspection_packet(meta, previous_text, realignment_context)
    packet_text = json.dumps(packet, ensure_ascii=False, indent=2)
    recheck_note = (
        "\n\n注意：这是按上一轮模型审查结论重新对齐后的复核（realignment_context 列出上一轮 verdict/score、已执行 actions、resolved_checks 与 recheck_instruction；"
        "claims_index 的 verification_hint 给出每条声明的结构/高斯数/bbox/修饰证据）。请逐条核对 resolved_checks：若缺失项已在 summary 中或声明已有直接几何匹配，除非能指出具体数值/区间矛盾，否则应撤回该 finding 并改判 supported；"
        "仍需独立复核，不要因文字被修改或补充就默认通过，以 structures/bbox/evidence 为准。"
        if realignment_context else ""
    )
    user_prompt = (
        "请审查下面这份“地形摘要 + 模型提示词 + 3DGS 实测几何证据”包。摘要/提示词是给小说写作模型看的；"
        "structures 与 feature_evidence 来自实际生成的 3DGS 点云。请按系统要求输出 JSON 审查结果。"
        + recheck_note + "\n\n" + packet_text
    )
    started = time.perf_counter()
    png: bytes | None = None
    if mode == "vision":
        from .terrain_inspect import render_terrain_png as _render
        png = _render(meta)
        reply = _vision_chat(client, SYSTEM_PROMPT, user_prompt, png)
    else:
        reply = client.chat(
            [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user_prompt}],
            purpose="inspector", temperature=0.0, max_tokens=900,
        )
    latency_ms = round((time.perf_counter() - started) * 1000, 1)
    parsed = _parse_json_reply(reply)
    if parsed is not None:
        normalized = _normalize_report(parsed)
        parsed_ok = True
    else:
        normalized = {"verdict": "unparsed", "score": None, "findings": [], "missing_in_text": [], "missing_in_geometry": [], "summary": ""}
        parsed_ok = False
    report: dict[str, Any] = {
        "version": 1,
        "ok": True,
        "parsed": parsed_ok,
        "chapter": int(chapter),
        "terrain_id": meta.get("id"),
        "mode": mode,
        "model": model_name,
        "route": route,
        "inspector_stage": route,
        "latency_ms": latency_ms,
        "inspected_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "packet_sha1": hashlib.sha1(packet_text.encode("utf-8")).hexdigest()[:16],
        "realignment_iteration": int(meta.get("alignment_iteration", 0)),
        "is_recheck": bool(realignment_context),
        "self_alignment_score": (meta.get("alignment") or {}).get("score"),
        "self_alignment_passed": (meta.get("alignment") or {}).get("passed"),
        "self_alignment_total": (meta.get("alignment") or {}).get("total"),
        **normalized,
        "raw_reply": str(reply or "")[:6000],
    }
    report_path = Path(project_dir) / "terrain" / f"chapter-{int(chapter)}.inspect.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if png is not None:
        (Path(project_dir) / "terrain" / f"chapter-{int(chapter)}.png").write_bytes(png)
    return report


def load_inspection(project_dir: Path, chapter: int) -> dict[str, Any] | None:
    path = Path(project_dir) / "terrain" / f"chapter-{int(chapter)}.inspect.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return data if isinstance(data, dict) else None
