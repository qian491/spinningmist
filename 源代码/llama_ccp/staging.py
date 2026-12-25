"""Chapter staging: the director-authored character appearance order.

The director receives the dice-selected cast for a new chapter and returns a
small ordered table before the numbered plot options.  The actor loop follows
that table.  If a model omits or only partially fills the table, the engine
falls back safely to the dice order instead of aborting the chapter.

Pure parsing/normalisation lives here so the engine, API and tests share one
source of truth.
"""
from __future__ import annotations

import re
from typing import Any, Iterable

ORDER_MARKERS = ("人物出场顺序表", "出场顺序表", "人物出场顺序")
ORDER_HEADER_RE = re.compile(
    r"^\s*(?:#{1,6}\s*)?(?:【|\[)?\s*(?:人物)?出场顺序表?\s*(?:】|\])?\s*(?:[:：]\s*(?P<inline>.*))?$"
)
ORDER_ROW_RE = re.compile(
    r"^\s*(?:(?:\d+|[一二三四五六七八九十]+)\s*[.、)）:：]|[-*•])\s*(?P<body>.+?)\s*$"
)
_OUTER_MARKUP = re.compile(r"^\s*(?:\*\*|__|`)|(?:\*\*|__|`)\s*$")


def _clean_row(value: str) -> str:
    text = str(value or "").strip()
    for token in ("**", "__", "`"):
        text = text.replace(token, "")
    return text.strip()


def _strip_name_prefix(body: str, names: list[str]) -> tuple[str, str] | None:
    """Return (canonical name, entrance note) when a table row starts with a cast name."""
    cleaned = _clean_row(body)
    for name in sorted(names, key=len, reverse=True):
        if cleaned.startswith(name):
            rest = cleaned[len(name):].strip()
            if rest and rest[0] not in "｜|:：—–-=>＞ \t（(【[，,、。.":
                continue
            rest = rest.lstrip("｜|:：—–-=>＞ \t")
            if rest.startswith(("（", "(")) and rest.endswith(("）", ")")):
                rest = rest[1:-1].strip()
            return name, rest[:80].strip()
    return None


def normalize_stored_order(value: Any, cast_names: Iterable[str], roles: dict[str, str] | None = None) -> dict[str, Any]:
    """Normalise an existing appearance_order record (or synthesise a legacy-safe one)."""
    cast = [str(name) for name in cast_names if str(name)]
    roles = roles or {}
    source = "legacy"
    raw_entries: list[Any] = []
    if isinstance(value, dict):
        source = str(value.get("source") or "director")
        raw_entries = value.get("entries") if isinstance(value.get("entries"), list) else []
    elif isinstance(value, list):
        raw_entries = value
        source = "director"
    by_name: dict[str, dict[str, Any]] = {}
    for raw in raw_entries:
        if isinstance(raw, dict):
            name = str(raw.get("name") or "").strip()
            entrance = str(raw.get("entrance") or raw.get("cue") or "").strip()[:80]
        else:
            name = str(raw).strip()
            entrance = ""
        if name in cast and name not in by_name:
            by_name[name] = {"name": name, "entrance": entrance}
    entries = []
    ordered_names = [name for name in by_name if name in cast]
    ordered_names.extend(name for name in cast if name not in by_name)
    for name in ordered_names:
        item = by_name.get(name) or {"name": name, "entrance": ""}
        entries.append({"order": len(entries) + 1, "name": name, "role": roles.get(name, ""), "entrance": item.get("entrance", "")})
    return {"source": source, "entries": entries}


def extract_order_rows(raw: str, candidates: Iterable[str], max_count: int | None = None) -> tuple[list[dict[str, str]], str, bool]:
    """Read the numbered appearance rows that follow an 出场顺序表 header.

    Returns ``(found, remaining_text, found_header)``. Rows with unknown or
    duplicate names are ignored; the remaining text is safe for parse_options.
    """
    names = [str(name) for name in candidates if str(name)]
    lines = str(raw or "").splitlines()
    remaining: list[str] = []
    found: list[dict[str, str]] = []
    seen: set[str] = set()
    i = 0
    found_header = False
    # Parse the whole table first; the caller decides whether its length is within
    # the configured cap (stopping early would silently turn an over-cap casting
    # decision into a valid shorter one).
    wanted = len(names)
    while i < len(lines):
        line = lines[i]
        header = ORDER_HEADER_RE.match(line.strip())
        if not header:
            remaining.append(line)
            i += 1
            continue
        found_header = True
        inline = (header.group("inline") or "").strip()
        i += 1
        candidates = [inline] if inline else []
        while i < len(lines) and len(found) < wanted:
            stripped = lines[i].strip()
            if not stripped:
                i += 1
                continue
            if stripped.startswith(("【", "#", "##", "---")):
                break
            row = ORDER_ROW_RE.match(stripped)
            if not row:
                break
            # A plot option often also contains a cast name, but does not start with the name.
            parsed = _strip_name_prefix(row.group("body"), names)
            if parsed is None:
                break
            candidate = row.group("body")
            candidates.append(candidate)
            i += 1
        for candidate in candidates:
            if len(found) >= wanted:
                break
            cleaned = _clean_row(candidate)
            # Strip a leading number if the inline form included one.
            numbered = ORDER_ROW_RE.match(cleaned)
            if numbered:
                cleaned = numbered.group("body")
            parsed = _strip_name_prefix(cleaned, names)
            if parsed is None:
                continue
            name, entrance = parsed
            if name in seen:
                continue
            seen.add(name)
            found.append({"name": name, "entrance": entrance})
    return found, "\n".join(remaining), found_header


def parse_cast_selection(raw: str, candidates: Iterable[str], max_count: int, required: Iterable[str] = ()) -> tuple[list[dict[str, str]], str]:
    """Parse the director's casting decision for a new chapter.

    A valid selection needs at least one known candidate, no more than
    max_count distinct roles, and every explicitly named/required role.
    Returns ``(found, remaining_text)`` where an empty found list means the
    caller should use its dice-weighted fallback cast.
    """
    candidate_names = [str(name) for name in candidates if str(name)]
    found, remaining, header = extract_order_rows(raw, candidate_names, max_count)
    required_names = {str(name) for name in required if str(name)}
    selected = {row["name"] for row in found}
    if not header or not found or len(found) > max_count or not required_names.issubset(selected):
        return [], remaining
    return found, remaining


def parse_appearance_order(raw: str, cast_names: Iterable[str]) -> tuple[dict[str, Any], str]:
    """Extract a full permutation of an already fixed cast (fork/legacy parser)."""
    cast = [str(name) for name in cast_names if str(name)]
    found, remaining, found_header = extract_order_rows(raw, cast, len(cast))
    order = normalize_stored_order({"source": "director" if found_header else "fallback", "entries": found}, cast)
    if found_header and len(found) < len(cast):
        order["source"] = "director_partial" if found else "fallback"
    return order, remaining


def appearance_markdown(orders: list[dict[str, Any]]) -> str:
    """Human-readable project-level table (used by tests/exports/UI copy)."""
    lines = ["# 人物出场顺序表", ""]
    if not orders:
        lines.append("（尚无章节）")
        return "\n".join(lines) + "\n"
    for order in orders:
        number = order.get("chapter") or order.get("number")
        source = order.get("source") or "director"
        label = {"director": "导演生成", "director_partial": "导演补充", "fallback": "骰选顺序回退", "legacy": "旧章回填"}.get(source, source)
        lines.extend([f"## 第 {number} 章 · {label}", "", "| 顺序 | 人物 | 身份 | 出场提示 |", "|---:|---|---|---|"])
        for row in order.get("entries") or []:
            entrance = str(row.get("entrance") or "—").replace("|", "／").replace("\n", " ")
            role = str(row.get("role") or "").replace("|", "／").replace("\n", " ")
            lines.append(f"| {row.get('order')} | {row.get('name')} | {role} | {entrance} |")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def project_appearance_orders(rounds: list[dict[str, Any]], roles: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """Build the project-level chapter/appearance view, tolerating old state records."""
    result = []
    for record in rounds or []:
        if not isinstance(record, dict):
            continue
        number = int(record.get("number") or 0)
        cast = record.get("cast") or []
        raw = record.get("appearance_order")
        if raw is None:
            order = normalize_stored_order(None, cast, roles)
            order["source"] = "legacy"
        else:
            order = normalize_stored_order(raw, cast, roles)
        result.append({"chapter": number, "title": str(record.get("chapter_title") or ""), **order, "forks": len(record.get("forks") or [])})
    return result
