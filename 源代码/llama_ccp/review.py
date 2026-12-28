"""Independent performance review: strict parsing and feedback for the reviewer model.

The reviewer is a separate routing purpose ("reviewer") with its own prompt and
JSON contract. Actor / narrator text is never committed until the reviewer
approves it; rejecting feedback is appended to the draft model's next attempt.
"""
from __future__ import annotations

import json
import re
from typing import Any

REVIEW_CODES = {
    "direction_ignored": "没有执行或正面回应导演走向",
    "direction_contradicted": "反向执行或否定导演走向",
    "event_outcome_violated": "违背事件卡或结局骰的后果",
    "other_character_controlled": "替其他角色说话、行动或做决定",
    "outsider_entered": "让名单外角色直接出场或行动",
    "role_break": "出戏、写旁白、章节标题或使用幕后词",
    "setting_violated": "明显违背人物设定或世界规则",
    "continuity_violated": "与前文或同场他人表演矛盾",
    "other": "其他不符合要求的行为",
}
_MAJOR_WORDS = {"major", "critical", "high", "severe", "严重", "重大"}
_MINOR_WORDS = {"minor", "warning", "low", "轻微", "次要"}


class ReviewParseError(ValueError):
    """The independent reviewer did not return a usable JSON verdict."""


def _clip(value: Any, limit: int) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def parse_review(raw: str) -> dict[str, Any]:
    """Parse the reviewer JSON contract and normalise the enforcement verdict.

    Required: ``pass`` (bool).  ``score``, ``verdict`` and ``violations`` are
    normalised.  A ``pass=true`` reply that still lists a major violation is
    treated as a rejection so the model cannot contradict its own findings.
    """
    text = str(raw or "").lstrip("\ufeff\u200b").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
    text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    if start < 0:
        raise ReviewParseError("独立审查模型没有返回 JSON 对象")
    try:
        # Decode exactly one JSON value and ignore harmless trailing prose.  The old
        # ``find("{") .. rfind("}")`` slice broke as soon as the model added a
        # closing note containing braces, even though the verdict itself was valid.
        data, _end = json.JSONDecoder().raw_decode(text, start)
    except json.JSONDecodeError as exc:
        raise ReviewParseError(f"独立审查模型返回的 JSON 无法解析（第 {exc.lineno} 行第 {exc.colno} 列）：{exc.msg}") from exc
    if not isinstance(data, dict):
        raise ReviewParseError("独立审查模型的输出必须是 JSON 对象")
    passed = data.get("pass")
    if not isinstance(passed, bool):
        raise ReviewParseError("独立审查 JSON 缺少布尔值 pass")
    try:
        score = int(round(float(data.get("score", 100 if passed else 0))))
    except (TypeError, ValueError):
        score = 100 if passed else 0
    score = max(0, min(100, score))
    raw_violations = data.get("violations") if isinstance(data.get("violations"), list) else []
    violations: list[dict[str, Any]] = []
    for item in raw_violations[:8]:
        if isinstance(item, str):
            item = {"code": "other", "severity": "major", "reason": item}
        if not isinstance(item, dict):
            continue
        code = _clip(item.get("code") or "other", 48)
        severity_raw = _clip(item.get("severity") or ("major" if not passed else "minor"), 24).lower()
        severity = "minor" if severity_raw in _MINOR_WORDS else "major" if severity_raw in _MAJOR_WORDS or not passed else "minor"
        violations.append({
            "code": code if code in REVIEW_CODES else "other",
            "code_label": REVIEW_CODES.get(code, REVIEW_CODES["other"]),
            "severity": severity,
            "quote": _clip(item.get("quote"), 160),
            "reason": _clip(item.get("reason"), 240),
            "fix": _clip(item.get("fix"), 240),
        })
    major = [item for item in violations if item["severity"] == "major"]
    approved = bool(passed and not major)
    return {
        "approved": approved,
        "pass": approved,
        "score": score,
        "verdict": "pass" if approved else "revise",
        "summary": _clip(data.get("summary") or data.get("reason"), 300),
        "violations": violations,
    }


def review_feedback(review: dict[str, Any], *, stage: str = "actor") -> str:
    """Turn a rejected review into an actionable addendum for the next draft."""
    lines = ["【独立审查未通过——这一次必须按要求修改】"]
    if review.get("summary"):
        lines.append("审查结论：" + str(review["summary"]))
    violations = [item for item in review.get("violations", []) if item.get("severity") == "major"] or review.get("violations", [])
    for number, item in enumerate(violations[:6], 1):
        reason = item.get("reason") or item.get("code_label") or "未满足本轮要求"
        fix = item.get("fix") or "按导演走向重写，只保留你自己角色的言行并避免名单外角色行动"
        quote = f"原句：「{item['quote']}」；" if item.get("quote") else ""
        lines.append(f"{number}. [{item.get('code_label') or item.get('code')}] {quote}{reason}。修改：{fix}")
    if stage == "narrator":
        lines.append("请重写这一轮正文：优先服从事件卡、结局骰和导演走向，删除或改写违规的表演内容，只让名单内角色行动。")
    else:
        lines.append("请重写你本人的本轮表演：以第一人称只写你自己的台词、动作和神态，切实执行导演走向，不要替其他角色说话、行动或做决定。")
    return "\n".join(lines)


def summarize_run(items: list[dict[str, Any]]) -> dict[str, Any]:
    """Compact chapter-level audit summary derived from bounded item records."""
    statuses = [str(item.get("status") or "skipped") for item in items]
    if not items or all(status == "skipped" for status in statuses):
        status = "skipped"
    elif any(status == "skipped" for status in statuses):
        status = "partial"
    elif all(status == "passed" for status in statuses):
        status = "passed"
    else:
        status = "failed"
    return {
        "status": status,
        "enabled": any(status != "skipped" for status in statuses),
        "reviewed": sum(status == "passed" for status in statuses),
        "skipped": sum(status == "skipped" for status in statuses),
        "items": items,
    }
