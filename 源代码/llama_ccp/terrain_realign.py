"""Apply a model inspector's findings back to terrain text/evidence (model-guided realignment)."""

from __future__ import annotations

import copy
import json
import re
from datetime import datetime
from typing import Any

from .terrain import verify_alignment
from .terrain_inspect import _verification_hint


def _norm(text: Any) -> str:
    return re.sub(r"[\s「」“”\"'：:，,。；;、（）()【】\[\]…!?！？\-—]+", "", str(text or "")).lower()


def _match_structure(claim: str, structures: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Find the generated structure a model finding refers to (fuzzy, role-aware)."""
    c = _norm(claim)
    if not c:
        return None
    best: tuple[int, dict[str, Any]] | None = None
    for s in structures:
        if s.get("role") in ("ground",):
            continue
        candidates = [s.get("claim", ""), s.get("label", "")]
        for cand in candidates:
            n = _norm(cand)
            if not n:
                continue
            if n == c:
                return s
            if len(n) >= 2 and (n in c or c in n):
                score = len(n)
                if best is None or score > best[0]:
                    best = (score, s)
    if best:
        return best[1]
    # ingredient matching: if most tokens of a structure claim appear in the sentence.
    for s in structures:
        if s.get("role") in ("ground",):
            continue
        n = _norm(s.get("claim") or s.get("label"))
        if len(n) >= 2 and sum(1 for ch in set(n) if ch in c) / len(set(n)) >= 0.8:
            return s
    return None


def _match_feature_evidence(claim: str, meta: dict[str, Any]) -> dict[str, Any] | None:
    """Protect textual claims backed by feature_evidence (time/fog/moisture) from being deleted as 'unsupported'."""
    ev = meta.get("feature_evidence") or {}
    c = _norm(claim)
    if not c:
        return None
    candidates: list[tuple[str, str, str]] = []
    lighting = ev.get("lighting") or {}
    if lighting:
        hint = f"lighting: time_of_day={lighting.get('time_of_day')}; ground_mean_rgb={lighting.get('ground_mean_rgb')}; tint={lighting.get('tint')}"
        candidates += [(str(lighting.get("summary_phrase") or ""), "lighting", hint), (str(lighting.get("time_of_day") or ""), "lighting", hint)]
    fog = ev.get("fog") or {}
    if fog:
        hint = f"fog: level={fog.get('level')}; gaussians={fog.get('gaussians')}; visibility_phrase='{fog.get('visibility_phrase')}'"
        candidates += [(str(fog.get("visibility_phrase") or ""), "fog", hint), ("低空雾层", "fog", hint)]
    moisture = ev.get("moisture") or {}
    if moisture:
        hint = f"moisture: level={moisture.get('level')}; ground_mean_scale={moisture.get('ground_mean_scale')}; phrase='{moisture.get('phrase')}'"
        candidates += [(str(moisture.get("phrase") or ""), "moisture", hint)]
    for text, kind, hint in candidates:
        n = _norm(text)
        if not n:
            continue
        if n == c or n in c or (len(c) >= 3 and c in n):
            return {"kind": kind, "text": text, "verification_hint": f"feature_evidence {hint}; matched_text='{text}'"}
    return None


def apply_realignment(meta: dict[str, Any], report: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    """Return (updated_meta, actions, history_entry). Geometry/PLY is not changed; text/evidence are re-bound."""
    new = copy.deepcopy(meta)
    structures = new.get("structures", [])
    actions: list[dict[str, Any]] = []
    resolved_checks: list[dict[str, Any]] = []
    before_summary = new.get("summary", "")
    before_prompt = new.get("prompt", "")

    # 1) Structures the model found only in geometry -> add explicit, measured mentions to text.
    additions: list[str] = []
    for item in report.get("missing_in_text") or []:
        target = _match_structure(str(item), structures)
        if target is None:
            actions.append({"type": "missing_text_unmatched", "item": item, "status": "skipped", "reason": "找不到对应结构，未改文字"})
            continue
        label = target.get("label") or target.get("claim") or str(item)
        claim = target.get("claim") or label
        already = _norm(label) in _norm(new.get("summary", "")) or _norm(claim) in _norm(new.get("summary", ""))
        if already:
            actions.append({"type": "missing_text_already_present", "structure": target["id"], "label": label, "item": item, "status": "noop", "reason": "摘要已包含该结构（可能此前已补全）"})
            resolved_checks.append({
                "finding": "missing_in_text", "claim": str(item), "resolution": "already_present_in_summary",
                "structure": target["id"], "label": label, "verification_hint": _verification_hint(target),
                "note": f"上一轮称该结构未在文字中出现，但摘要已包含「{label}」；请复核 summary 字符串，不要继续报 missing_in_text。",
            })
            continue
        addition = f"模型审查补充：{label}（{claim}，{target['gaussians']} 个高斯，bbox {target['bbox']}）"
        additions.append(addition)
        actions.append({"type": "added_missing_structure_to_text", "structure": target["id"], "item": item, "label": label, "gaussians": target["gaussians"], "status": "applied"})
    if additions:
        new["summary"] = new.get("summary", "").rstrip() + " " + "；".join(additions) + "。"
        new["prompt"] = new.get("prompt", "").rstrip() + "\n- 模型审查补充（几何中已有、文字原未提及）：" + "；".join(additions) + "。"

    # 2) Unsupported findings: if the geometry exists, attach explicit verification evidence; otherwise drop the claim.
    reaffirmed: list[dict[str, Any]] = []
    unsupported_unmatched: list[str] = []
    for finding in report.get("findings") or []:
        if str(finding.get("status", "")).lower() != "unsupported":
            continue
        claim = str(finding.get("claim") or "").strip()
        target = _match_structure(claim, structures)
        if target is not None and int(target.get("gaussians", 0)) > 0:
            reaffirmed.append({
                "claim": claim, "structure": target["id"], "label": target["label"], "role": target["role"],
                "kind": target["kind"], "gaussians": target["gaussians"], "count": target.get("count"),
                "unit": target.get("unit", ""), "bbox": target.get("bbox"),
                "verification_hint": _verification_hint(target),
            })
            resolved_checks.append({
                "finding": "unsupported", "claim": claim, "resolution": "geometry_exists",
                "structure": target["id"], "verification_hint": _verification_hint(target),
                "note": "上一轮标 unsupported，但 claims_index 中有直接对应的 structures 条目；如无具体数值/bbox 矛盾，请改判 supported 并引用该条目的结构/高斯数/bbox 证据。",
            })
        elif (feature := _match_feature_evidence(claim, new)) is not None:
            item = {
                "claim": claim, "structure": "feature_evidence", "label": feature["text"], "role": "feature", "kind": feature["kind"],
                "gaussians": None, "count": None, "unit": "", "bbox": None, "verification_hint": feature["verification_hint"],
            }
            reaffirmed.append(item)
            resolved_checks.append({
                "finding": "unsupported", "claim": claim, "resolution": "feature_evidence_exists",
                "structure": "feature_evidence", "verification_hint": feature["verification_hint"],
                "note": "上一轮标 unsupported，但该文字对应 feature_evidence 中的实测特征证据（天时/能见度/湿度）；如无具体数值矛盾，请改判 supported。",
            })
        else:
            unsupported_unmatched.append(claim)
    if reaffirmed:
        evidence_notes: list[str] = []
        for item in reaffirmed:
            target = next((s for s in structures if s["id"] == item["structure"]), None)
            if target is not None:
                note = _verification_hint(target)
            elif item.get("verification_hint"):
                note = f"claim='{item['claim']}' -> {item['verification_hint']}"
            else:
                continue
            evidence_notes.append(note)
        existing_notes = list(new.get("claim_evidence_notes") or [])
        new_notes = [note for note in evidence_notes if note not in existing_notes]
        if new_notes:
            new["prompt"] = new.get("prompt", "").rstrip() + "\n【几何核对依据（按模型上一轮 unsupported 结论补充；写正文时无需照抄，仅供核对）】\n- " + "\n- ".join(new_notes)
            new["claim_evidence_notes"] = existing_notes + new_notes
        # Compact structured record for the UI / next inspection packet.
        prior = list(new.get("claim_evidence") or [])
        for item in reaffirmed:
            prior = [entry for entry in prior if entry.get("claim") != item["claim"]]
            prior.append(item)
        new["claim_evidence"] = prior
        actions.append({"type": "reaffirmed_geometry_evidence", "status": "applied", "items": [
            {"claim": x["claim"], "structure": x["structure"], "gaussians": x["gaussians"], "bbox": x["bbox"], "verification_hint": x["verification_hint"]} for x in reaffirmed
        ], "reason": "模型判 unsupported，但 structures 中存在对应几何；已把实测结构/高斯数/bbox/修饰证据写入提示词核对依据，保留原声明并交由复核"})

    if unsupported_unmatched:
        removed_applied: list[str] = []
        removed_absent: list[str] = []
        for claim in unsupported_unmatched:
            if claim and claim in new.get("summary", ""):
                new["summary"] = new["summary"].replace(claim, "")
                removed_applied.append(claim)
            else:
                removed_absent.append(claim)
        # Also drop these claims from the author prompt (best-effort literal removal).
        for claim in unsupported_unmatched:
            if claim and claim in new.get("prompt", ""):
                new["prompt"] = new["prompt"].replace(claim, "")
        actions.append({"type": "removed_unsupported_claims", "status": "applied" if removed_applied else "noop", "claims": unsupported_unmatched, "removed_from_summary": removed_applied, "not_in_summary": removed_absent, "reason": "模型判 unsupported 且找不到几何；从摘要/提示词移除该声明，使文字不再声称未生成内容"})

    # 3) Findings that the text mentions something not in geometry -> drop those phrases.
    for claim in report.get("missing_in_geometry") or []:
        claim = str(claim).strip()
        target = _match_structure(claim, structures)
        if target is not None:
            actions.append({"type": "missing_geometry_found", "claim": claim, "structure": target["id"], "status": "reaffirmed", "reason": "模型称几何缺失，但 structures 中实际存在；不作删除"})
            resolved_checks.append({
                "finding": "missing_in_geometry", "claim": claim, "resolution": "geometry_exists",
                "structure": target["id"], "verification_hint": _verification_hint(target),
                "note": "上一轮称几何中不存在该声明，但 structures 中存在匹配几何；请复核后撤回 missing_in_geometry。",
            })
            continue
        feature = _match_feature_evidence(claim, new)
        if feature is not None:
            actions.append({"type": "missing_geometry_found", "claim": claim, "structure": "feature_evidence", "status": "reaffirmed", "reason": "模型称几何缺失，但 feature_evidence 中有对应实测特征证据；不作删除"})
            resolved_checks.append({
                "finding": "missing_in_geometry", "claim": claim, "resolution": "feature_evidence_exists",
                "structure": "feature_evidence", "verification_hint": feature["verification_hint"],
                "note": "上一轮称几何中不存在该声明，但 feature_evidence 中有实测特征证据；请复核后撤回 missing_in_geometry。",
            })
            continue
        changed = False
        for field in ("summary", "prompt"):
            if claim and claim in new.get(field, ""):
                new[field] = new[field].replace(claim, "")
                changed = True
        actions.append({"type": "dropped_claim_without_geometry", "claim": claim, "status": "applied" if changed else "noop", "reason": "无几何承载，已从文字删除"})

    # 4) Recompute deterministic self-alignment + record history.
    new_alignment = verify_alignment(new)
    new["alignment"] = new_alignment
    features = new.setdefault("features", {})
    features["alignment_score"] = new_alignment["score"]
    features["alignment_passed"] = new_alignment["passed"]
    features["alignment_total"] = new_alignment["total"]
    iteration = int(new.get("alignment_iteration", 0)) + 1
    new["alignment_iteration"] = iteration
    entry = {
        "iteration": iteration,
        "applied_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source_report": {
            "model": report.get("model"), "mode": report.get("mode"), "verdict": report.get("verdict"),
            "score": report.get("score"), "inspected_at": report.get("inspected_at"), "packet_sha1": report.get("packet_sha1"),
        },
        "actions": actions,
        "self_alignment": {"score": new_alignment["score"], "passed": new_alignment["passed"], "total": new_alignment["total"]},
        "before_summary": before_summary,
        "after_summary": new.get("summary"),
        "before_prompt_excerpt": before_prompt[:600],
        "after_prompt_excerpt": new.get("prompt", "")[:900],
        "resolved_checks": resolved_checks,
    }
    history = list(new.get("realignment_history") or [])
    history.append(entry)
    new["realignment_history"] = history
    new["realignment"] = entry
    return new, actions, entry


def realignment_context(report: dict[str, Any], actions: list[dict[str, Any]], entry: dict[str, Any]) -> dict[str, Any]:
    """Context handed to the inspector model for the recheck (previous verdict + what changed)."""
    return {
        "note": "上一轮模型审查后已按结论重新对齐；请独立复核，仍以 structures/claims_index/feature_evidence 为准，不要默认通过。",
        "previous_model": report.get("model"),
        "previous_verdict": report.get("verdict"),
        "previous_score": report.get("score"),
        "previous_missing_in_text": report.get("missing_in_text") or [],
        "previous_missing_in_geometry": report.get("missing_in_geometry") or [],
        "previous_unsupported_claims": [f.get("claim") for f in (report.get("findings") or []) if str(f.get("status", "")).lower() == "unsupported"],
        "realignment_iteration": entry.get("iteration"),
        "actions_applied": actions,
        "resolved_checks": entry.get("resolved_checks") or [],
        "recheck_instruction": (
            "复核时请逐条查看 resolved_checks：若某条 missing_in_text 的标签已在 summary 中出现，应撤回；若 unsupported 的声明在 claims_index 中有直接对应且给出 verification_hint（count/gaussians/bbox/modifier_effects），除非你能指出其中具体的数值或区间矛盾，否则应改判 supported；"
            "对 missing_in_geometry 若匹配几何存在也应撤回。只有仍有真实矛盾时才保留 partial/mismatch，并在 findings.evidence 中写出矛盾的具体结构 id 与数值。"
        ),
        "self_alignment_after_realign": entry.get("self_alignment"),
    }
