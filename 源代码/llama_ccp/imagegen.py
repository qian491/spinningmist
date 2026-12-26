"""Image-generation tool discovery, cost-aware routing and HTTP auto-submission.

Honest scope: only tools with a real HTTP API (Automatic1111/Forge compatible
/sdapi/v1/txt2img, OpenAI /images/generations compatible endpoints) can be
submitted unattended. Desktop-only tools such as Yuanbao/Jimeng are detected
and priced in the plan, but are reported as not API-automatable instead of
being silently clicked through GUI automation.
"""
from __future__ import annotations

import base64
import json
import math
import os
import re
import shutil
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _get_json(url: str, timeout: float = 1.0) -> Any | None:
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "SpinningMist-ImageScan/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8", "replace"))
    except Exception:
        return None


def _running_names() -> set[str]:
    names: set[str] = set()
    if os.name != "nt":
        return names
    try:
        import subprocess
        out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True, timeout=5, errors="replace").stdout
        for line in out.splitlines():
            cols = [part.strip('"') for part in line.split('","')]
            if cols:
                names.add(cols[0].lower())
    except Exception:
        pass
    return names


def _which(names: list[str]) -> str | None:
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    return None


def _installed_app_dirs() -> list[Path]:
    roots = []
    for env_name in ("LOCALAPPDATA", "APPDATA", "ProgramFiles", "ProgramFiles(x86)"):
        value = os.environ.get(env_name)
        if value:
            roots.append(Path(value))
    if os.name == "nt":
        roots += [Path(r"D:\Program Files"), Path(r"D:\Program Files (x86)"), Path(r"D:\Apps"), Path(r"D:\Tools")]
    return [p for p in roots if p.is_dir()]


def _find_desktop_app(pattern: str, exe_names: tuple[str, ...] = ()) -> dict[str, Any] | None:
    regex = re.compile(pattern, re.I)
    candidates: list[Path] = []
    for root in _installed_app_dirs():
        for base in (root / "Programs", root / "Programs" / "Tencent", root, root / "Tencent"):
            try:
                if not base.is_dir():
                    continue
                for child in base.iterdir():
                    if regex.search(child.name):
                        candidates.append(child)
                        if len(candidates) >= 20:
                            break
                for exe in exe_names:
                    for hit in base.glob(f"*/{exe}"):
                        candidates.append(hit)
            except OSError:
                continue
    for item in candidates:
        if item.is_file() and item.suffix.lower() == ".exe":
            return {"path": str(item), "running": item.name.lower() in _running_names()}
        if item.is_dir():
            exe = next((p for p in item.glob("*.exe") if p.name.lower() in {n.lower() for n in exe_names}), None)
            if exe is None:
                exe = next(iter(item.glob("*.exe")), None)
            if exe and exe.exists():
                return {"path": str(exe), "running": exe.name.lower() in _running_names()}
    return None


def scan_image_tools(configured_providers: dict[str, Any] | None = None, *, timeout: float = 0.8) -> dict[str, Any]:
    """Scan local image-generation services/apps and configured cloud image APIs."""
    tools: list[dict[str, Any]] = []
    # Local HTTP: Automatic1111 / Forge / SD.Next start page usually exposes /sdapi/v1/sd-models.
    a1111 = None
    for port in (7860, 7861, 7862):
        base = f"http://127.0.0.1:{port}"
        models = _get_json(base + "/sdapi/v1/sd-models", timeout)
        if isinstance(models, list):
            a1111 = (base, len(models)); break
    if a1111:
        tools.append({"id": "a1111_local", "name": "本地 Stable Diffusion WebUI / Forge", "kind": "local_http", "engine": "a1111",
                      "detected": True, "available": True, "auto_submit": True, "endpoint": a1111[0],
                      "unit_cost_cny": 0.0, "seconds_per_call": 25.0, "outputs_per_call": 1, "concurrency": 1,
                      "models": a1111[1], "detail": f"发现 {a1111[1]} 个本地模型（/sdapi/v1/sd-models）",
                      "time_basis": "保守估算：CPU/中端GPU均可，实际以运行观测为准"})
    else:
        tools.append({"id": "a1111_local", "name": "本地 Stable Diffusion WebUI / Forge", "kind": "local_http", "engine": "a1111",
                      "detected": False, "available": False, "auto_submit": False, "endpoint": None,
                      "unit_cost_cny": 0.0, "seconds_per_call": 25.0, "outputs_per_call": 1, "concurrency": 1,
                      "detail": "未发现 127.0.0.1:7860/7861/7862 的 SD WebUI API；需安装并启动 --api"})
    comfy = _get_json("http://127.0.0.1:8188/system_stats", timeout) or _get_json("http://127.0.0.1:8188/api/system_stats", timeout)
    if isinstance(comfy, dict):
        devices = (comfy.get("devices") or comfy.get("system", {}).get("devices") or [])
        detail = "发现 ComfyUI；需要指定工作流 JSON 才能自动提交"
        tools.append({"id": "comfyui_local", "name": "本地 ComfyUI", "kind": "local_http", "engine": "comfyui", "detected": True,
                      "available": False, "auto_submit": False, "endpoint": "http://127.0.0.1:8188",
                      "unit_cost_cny": 0.0, "seconds_per_call": 20.0, "outputs_per_call": 1, "concurrency": 1,
                      "devices": devices[:2], "detail": detail})
    else:
        tools.append({"id": "comfyui_local", "name": "本地 ComfyUI", "kind": "local_http", "engine": "comfyui", "detected": False,
                      "available": False, "auto_submit": False, "endpoint": None, "unit_cost_cny": 0.0,
                      "seconds_per_call": 20.0, "outputs_per_call": 1, "concurrency": 1,
                      "detail": "未发现 127.0.0.1:8188 的 ComfyUI 服务"})
    # Desktop tools (detected/priced but not API-auto-submitted).
    yb = _find_desktop_app(r"yuanbao|腾讯元宝", ("yuanbao.exe",))
    if yb:
        tools.append({"id": "yuanbao_desktop", "name": "腾讯元宝桌面端 · AI生图", "kind": "cloud_desktop", "engine": "yuanbao_ui",
                      "detected": True, "available": True, "auto_submit": False,
                      "running": bool(yb.get("running")), "path": yb["path"], "unit_cost_cny": 0.0,
                      "seconds_per_call": 20.0, "outputs_per_call": 4, "concurrency": 1,
                      "detail": "已发现元宝桌面端。当前免费且无可见额度限制；但本版本没有可靠的官方生图 API/自动点击桥，只能人工确认，不进入无人值守提交。"})
    else:
        tools.append({"id": "yuanbao_desktop", "name": "腾讯元宝桌面端 · AI生图", "kind": "cloud_desktop", "engine": "yuanbao_ui",
                      "detected": False, "available": False, "auto_submit": False, "unit_cost_cny": 0.0,
                      "seconds_per_call": 20.0, "outputs_per_call": 4, "concurrency": 1, "detail": "未发现已安装的腾讯元宝桌面端"})
    for key, pattern, name in [("doubao", r"doubao|豆包", "豆包"), ("jimeng", r"jimeng|即梦", "即梦")]:
        hit = _find_desktop_app(pattern, (f"{key}.exe",))
        tools.append({"id": f"{key}_desktop", "name": f"{name}桌面端", "kind": "cloud_desktop", "engine": f"{key}_ui",
                      "detected": bool(hit), "available": bool(hit), "auto_submit": False,
                      "running": bool((hit or {}).get("running")), "path": (hit or {}).get("path"),
                      "unit_cost_cny": 0.0, "seconds_per_call": 20.0, "outputs_per_call": 4, "concurrency": 1,
                      "detail": "发现桌面端；未配置可调用的生图 API，需人工确认" if hit else f"未发现{name}桌面端"})
    try:
        from . import yuanbao_web
        web_state = yuanbao_web.status()
    except Exception as exc:
        web_state = {"detected": False, "logged_in": False, "detail": str(exc)[:160]}
    if web_state.get("detected"):
        logged = bool(web_state.get("logged_in"))
        tools.append({"id": "yuanbao_web_cdp", "name": "腾讯元宝网页版 · 浏览器自动化", "kind": "cloud_web", "engine": "yuanbao_web_cdp",
                      "detected": True, "available": logged, "auto_submit": logged, "logged_in": logged,
                      "port": web_state.get("port"), "unit_cost_cny": 0.0, "seconds_per_call": 36.0,
                      "outputs_per_call": 4, "concurrency": 1,
                      "detail": "已发现已登录的元宝网页版调试窗口，将自动新建对话、选择 AI 生图、提交并下载4张原图" if logged else "已发现元宝网页调试窗口，但当前显示未登录"})
    # Configured OpenAI-compatible image APIs.
    for name, cfg in (configured_providers or {}).items():
        if not isinstance(cfg, dict) or cfg.get("enabled", True) is False:
            continue
        if cfg.get("type") not in ("openai_images", "images_api"):
            continue
        try:
            cost = float(cfg.get("cost_per_image") or 0.0)
            secs = float(cfg.get("seconds_per_call") or 20.0)
        except (TypeError, ValueError):
            cost, secs = 0.0, 20.0
        tools.append({"id": f"api:{name}", "name": str(cfg.get("label") or name), "kind": "cloud_api", "engine": "openai_images",
                      "detected": True, "available": True, "auto_submit": bool(cfg.get("base_url") and cfg.get("model")),
                      "endpoint": str(cfg.get("base_url") or ""), "api_name": name, "model": str(cfg.get("model") or ""),
                      "unit_cost_cny": cost, "seconds_per_call": secs,
                      "outputs_per_call": max(1, int(cfg.get("outputs_per_call") or cfg.get("images_per_call") or 1)),
                      "concurrency": max(1, int(cfg.get("concurrency") or 1)),
                      "detail": "已配置 OpenAI 兼容 /images/generations API；成本与耗时为你的配置估算"})
    return {"scanned_at": _now(), "tools": tools, "counts": {"total": len(tools), "available": sum(bool(t.get("available")) for t in tools), "auto_submit": sum(bool(t.get("auto_submit")) for t in tools)}}


def estimate_plan(tool: dict[str, Any], shot_count: int, *, time_value_cny_per_hour: float = 20.0, budget_cny: float = 0.0, max_wait_seconds: int = 0) -> dict[str, Any]:
    """One provider's wall time and cost for producing one candidate per shot (or N candidates)."""
    ids = tool.get("id"); assumptions = []
    if not tool.get("detected"):
        return {"id": ids, "feasible": False, "reason": "未检测到工具"}
    if not tool.get("available"):
        return {"id": ids, "feasible": False, "reason": tool.get("detail") or "工具不可用"}
    if not tool.get("auto_submit"):
        return {"id": ids, "feasible": False, "reason": "不支持无人值守提交（GUI/缺少API）", "detected": True}
    # Each storyboard shot needs its own prompt. outputs_per_call is the
    # number of *candidate images* returned for that one shot, not a batch of
    # different shots. Therefore calls_needed == shot_count.
    candidates_per_shot = int(tool.get("outputs_per_call") or 1)
    shots = max(0, int(shot_count))
    calls_needed = shots
    concurrency = max(1, int(tool.get("concurrency") or 1))
    waves = math.ceil(calls_needed / concurrency) if calls_needed else 0
    wall_seconds = round(waves * float(tool.get("seconds_per_call") or 15), 1)
    # Cost is per generated image; each call returns outputs_per_call images.
    money_cny = round(calls_needed * candidates_per_shot * float(tool.get("unit_cost_cny") or 0.0), 4)
    time_value = round(wall_seconds / 3600.0 * max(0.0, float(time_value_cny_per_hour)), 4)
    total_value = round(money_cny + time_value, 4)
    reasons = []
    if budget_cny and budget_cny > 0 and money_cny > budget_cny + 1e-9:
        reasons.append(f"超出预算 ¥{budget_cny:g}")
    if max_wait_seconds and max_wait_seconds > 0 and wall_seconds > max_wait_seconds:
        reasons.append(f"超出等待上限 {max_wait_seconds}s")
    return {"id": ids, "name": tool.get("name"), "kind": tool.get("kind"), "detected": True, "feasible": not reasons,
            "reason": "；".join(reasons) or "可行", "shot_count": shots, "calls": calls_needed, "generated_images": calls_needed * candidates_per_shot,
            "wall_seconds": wall_seconds, "money_cny": money_cny, "time_value_cny": time_value,
            "total_value_cny": total_value, "formula": "总价值=金钱成本 + 墙钟秒数/3600×时间价值(元/小时)",
            "time_basis": tool.get("time_basis") or tool.get("detail") or ""}


def plan_route(scan: dict[str, Any], shot_count: int, *, time_value_cny_per_hour: float = 20.0, budget_cny: float = 0.0, max_wait_seconds: int = 0) -> dict[str, Any]:
    estimates = [estimate_plan(t, shot_count, time_value_cny_per_hour=time_value_cny_per_hour, budget_cny=budget_cny, max_wait_seconds=max_wait_seconds) for t in scan.get("tools", [])]
    feasible = sorted([e for e in estimates if e.get("feasible")], key=lambda e: (e["total_value_cny"], e["wall_seconds"], e["id"]))
    by_id = {t["id"]: t for t in scan.get("tools", [])}
    return {"shot_count": int(shot_count), "time_value_cny_per_hour": time_value_cny_per_hour, "budget_cny": budget_cny,
            "max_wait_seconds": max_wait_seconds, "estimates": estimates, "selected": feasible[0]["id"] if feasible else None,
            "selected_name": feasible[0].get("name") if feasible else None,
            "selected_tool": by_id.get(feasible[0]["id"]) if feasible else None,
            "feasible": bool(feasible), "note": "未检测到可用自动提交工具时不会假装已提交" if not feasible else "按总价值最低选择；同分选择墙钟更短；均为估算，实际以出图结果为准"}


class ImageGenerationError(RuntimeError):
    pass


def _save_image_bytes(outdir: Path, name: str, raw: bytes) -> Path:
    outdir.mkdir(parents=True, exist_ok=True)
    # Detect common magic numbers; default png.
    ext = ".png" if raw.startswith(b"\x89PNG") else ".jpg" if raw[:2] == b"\xff\xd8" else ".webp" if raw[:4] == b"RIFF" else ".bin"
    path = outdir / (name + ext)
    path.write_bytes(raw)
    return path


def submit_to_tool(tool: dict[str, Any], prompt: str, shot_id: str, outdir: Path, negative_prompt: str = "", aspect_ratio: str = "9:16", timeout: float = 300.0) -> dict[str, Any]:
    """Submit one prompt to an API-capable tool and save returned image files."""
    if not tool.get("auto_submit"):
        raise ImageGenerationError("该工具不支持 API 自动提交：" + str(tool.get("detail") or tool.get("name") or tool.get("id")))
    engine = tool.get("engine")
    dims = {"9:16": (768, 1344), "16:9": (1344, 768), "1:1": (1024, 1024)}.get(aspect_ratio, (768, 1344))
    started = time.monotonic()
    if engine == "a1111":
        url = str(tool["endpoint"]).rstrip("/") + "/sdapi/v1/txt2img"
        payload = {"prompt": prompt, "negative_prompt": negative_prompt, "width": dims[0], "height": dims[1], "steps": 20, "cfg_scale": 6, "batch_size": 1, "n_iter": 1}
        headers = {"Content-Type": "application/json"}
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST"), timeout=timeout) as resp:
                body = json.loads(resp.read().decode("utf-8", "replace"))
            images = []
            for idx, b64 in enumerate(body.get("images") or []):
                path = _save_image_bytes(Path(outdir), f"{shot_id}-{idx + 1}", base64.b64decode(b64.split(",", 1)[-1]))
                images.append(str(path))
            if not images: raise ImageGenerationError("WebUI API 没有返回图片")
            return {"ok": True, "tool": tool.get("id"), "images": images, "seconds": round(time.monotonic() - started, 2), "prompt": prompt}
        except urllib.error.HTTPError as exc:
            raise ImageGenerationError(f"WebUI API HTTP {exc.code}") from exc
        except Exception as exc:
            if isinstance(exc, ImageGenerationError): raise
            raise ImageGenerationError(f"提交本地 WebUI 失败：{exc}") from exc
    if engine == "openai_images":
        cfg = tool.get("_config") or {}
        url = str(tool.get("endpoint") or "").rstrip("/") + "/images/generations"
        key = str(cfg.get("api_key") or os.environ.get(str(cfg.get("api_key_env") or ""), "") or "")
        n = max(1, int(tool.get("outputs_per_call") or 1))
        want_b64 = str(cfg.get("response_format") or "b64_json") == "b64_json"
        payload = {"model": tool.get("model"), "prompt": prompt, "n": n, "size": cfg.get("size") or ("1024x1536" if aspect_ratio == "9:16" else "1536x1024" if aspect_ratio == "16:9" else "1024x1024"), "response_format": "b64_json" if want_b64 else "url"}
        headers = {"Content-Type": "application/json", "Authorization": "Bearer " + key}
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST"), timeout=timeout) as resp:
                body = json.loads(resp.read().decode("utf-8", "replace"))
            images = []
            for idx, item in enumerate(body.get("data") or []):
                if item.get("b64_json"):
                    raw = base64.b64decode(item["b64_json"])
                elif item.get("url"):
                    with urllib.request.urlopen(item["url"], timeout=60) as ir: raw = ir.read()
                else:
                    continue
                images.append(str(_save_image_bytes(Path(outdir), f"{shot_id}-{idx + 1}", raw)))
            if not images: raise ImageGenerationError("图像 API 没有返回图片")
            return {"ok": True, "tool": tool.get("id"), "images": images, "seconds": round(time.monotonic() - started, 2), "prompt": prompt}
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            raise ImageGenerationError(f"图像 API HTTP {exc.code}：{detail}") from exc
        except Exception as exc:
            if isinstance(exc, ImageGenerationError): raise
            raise ImageGenerationError(f"提交云端图像 API 失败：{exc}") from exc
    if engine == "yuanbao_web_cdp":
        try:
            from . import yuanbao_web
            result = yuanbao_web.generate(prompt, shot_id, Path(outdir), port=int(tool.get("port") or yuanbao_web.DEFAULT_PORT), timeout=timeout)
            return result
        except Exception as exc:
            raise ImageGenerationError(f"元宝网页自动提交失败：{exc}") from exc
    raise ImageGenerationError(f"没有安装此引擎的自动提交适配器：{engine}")
