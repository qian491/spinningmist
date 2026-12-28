"""Character shorthand roster, relation notation, P/H/C word-time AR(1), T semantic beats and terrain-anchor bindings.

Notation:
  roster      L = 林雾                       (pinyin initial; conflicts take next free letter; after Z -> AA, AB ...)
  symmetric   A ↔P B(70)  A ↔H B(30)  A ↔C B(50)   P=同行 H=敌对 C=冷淡/疏远 (0-100)
  directed    A -T(60)-> B (信任/好感)  A -D(15)-> B (伤害，累计)  A -K-> B (击杀，一次性)
              B -R-> A (救助，累计；可写 -R(40)->)  — all values 0-100
  anchor      A @ structures/landmark/modifier   (character is bound to a terrain structure anchor)

The current table is stored in shorthand.json; a human-editable notation table is mirrored to
relations_short.md. Pending events are applied only when the next chapter/fork commits.
"""

from __future__ import annotations

import json
import math
import random
import re
from datetime import datetime
from pathlib import Path
from typing import Any

SYMMETRIC_CODES = {"P": "同行", "H": "敌对", "C": "冷淡/疏远"}
DIRECTED_CODES = {"T": "信任/好感", "D": "伤害", "K": "击杀", "R": "救助"}
CODE_LEGEND = {
    "symmetric": {"P": "同行", "H": "敌对", "C": "冷淡/疏远"},
    "directed": {"T": "信任/好感", "D": "伤害（累计）", "K": "击杀（一次性）", "R": "救助（累计）"},
    "range": "0–100",
    "notes": "↔ 表示对称关系；-CODE-> 表示有向关系/事件；K 只生效一次；D/R 可累计；P/H/C 随字数 AR(1) 渐变；T 信任/好感和 D/R 一样由语义节拍驱动，不再按字数衰减",
    "ar_formula": "P/H/C: x_t = ρ·x_{t-1} + (1-ρ)·obs_t，ρ = exp(-Δ字数 / tau_words)",
    "semantic_beat_formula": "T: T_t = clamp(T_{t-1} + round((Δtrust + Δaffinity)/2))，只在该章关系评估出现信任/好感语义节拍时执行；无节拍保持原值，字数不驱动 T",
}
AR_TAU_WORDS = 800
PARTY_FILE = "shorthand.json"
NOTATION_FILE = "relations_short.md"


class ShorthandError(ValueError):
    """User-facing shorthand notation error."""


# Classic GB2312 level-1 pinyin-initial ranges (no external pinyin dependency).
_GB_INITIAL_RANGES = [
    (0xB0A1, 0xB0C4, "A"), (0xB0C5, 0xB2C0, "B"), (0xB2C1, 0xB4ED, "C"), (0xB4EE, 0xB6E9, "D"),
    (0xB6EA, 0xB7A1, "E"), (0xB7A2, 0xB8C0, "F"), (0xB8C1, 0xB9FD, "G"), (0xB9FE, 0xBBF6, "H"),
    (0xBBF7, 0xBFA5, "J"), (0xBFA6, 0xC0AB, "K"), (0xC0AC, 0xC2E7, "L"), (0xC2E8, 0xC4C2, "M"),
    (0xC4C3, 0xC5B5, "N"), (0xC5B6, 0xC5BD, "O"), (0xC5BE, 0xC6D9, "P"), (0xC6DA, 0xC8BA, "Q"),
    (0xC8BB, 0xC8F5, "R"), (0xC8F6, 0xCBF9, "S"), (0xCBFA, 0xCDD9, "T"), (0xCDDA, 0xCEF3, "W"),
    (0xCEF4, 0xD1B8, "X"), (0xD1B9, 0xD4D0, "Y"), (0xD4D1, 0xD7F9, "Z"),
]


def pinyin_initial(ch: str) -> str | None:
    """Return the pinyin initial letter for a common Chinese character (GB2312 L1), or None."""
    if not ch:
        return None
    if ch.isascii() and ch.isalpha():
        return ch.upper()
    try:
        raw = ch.encode("gb2312")
    except Exception:
        return None
    if len(raw) != 2:
        return None
    code = raw[0] * 256 + raw[1]
    for lo, hi, letter in _GB_INITIAL_RANGES:
        if lo <= code <= hi:
            return letter
    return None


def name_initial(name: str) -> str:
    for ch in str(name or ""):
        letter = pinyin_initial(ch)
        if letter:
            return letter
    # Deterministic fallback for names without a pinyin/ASCII initial.
    clean = str(name or "").strip()
    if clean:
        return chr(65 + (sum(ord(c) for c in clean) % 26))
    return "X"


def _bijective_base26(n: int) -> str:
    result = ""
    while n > 0:
        n, rem = divmod(n - 1, 26)
        result = chr(65 + rem) + result
    return result


def assign_codes(names: list[str], known_codes: dict[str, str] | None = None) -> dict[str, str]:
    """Assign stable single/multi-letter codes.

    Existing known names keep their code. A new name starts from its pinyin initial; if taken,
    the next free alphabet letter is used. When all 26 single letters are taken, multi-letter
    codes AA, AB, AC ... are used.
    """
    known = {str(k): str(v) for k, v in (known_codes or {}).items()}
    current = [str(n) for n in names]
    out: dict[str, str] = {}
    # 1) Existing current characters keep their stable code (first owner wins on malformed input).
    for name in current:
        if name in known and known[name] not in out.values() and sum(1 for other in current if known.get(other) == known[name]) == 1:
            out[name] = known[name]
    used = set(out.values())
    # 2) New characters (or names whose old code is now owned by another current character).
    for name in current:
        if name in out:
            continue
        base = name_initial(name)
        start = ord(base) - 65
        code = None
        for offset in range(26):
            cand = chr(65 + (start + offset) % 26)
            if cand not in used:
                code = cand
                break
        if code is None:
            seq = 1
            while True:
                cand = _bijective_base26(seq)
                if len(cand) >= 2 and cand not in used:
                    code = cand
                    break
                seq += 1
        out[name] = code
        used.add(code)
    return out


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _clamp(value: Any, low: int = 0, high: int = 100) -> int:
    try:
        number = int(round(float(value)))
    except (TypeError, ValueError):
        number = low
    return max(low, min(high, number))


def _count_chars(text: Any) -> int:
    return len(re.sub(r"\s+", "", str(text or "")))


def _observations(trust: float, affinity: float, tension: float) -> dict[str, int]:
    """Story-text observation used by the word-time AR model (derived from legacy relation dims)."""
    t, a, h = _clamp(trust), _clamp(affinity), _clamp(tension)
    return {
        "P": _clamp((t + a) / 2), "H": _clamp(h), "C": _clamp(100 - a),
        "T": _clamp((t + a) / 2),
    }


def _relation_rows_from_state(state: dict[str, Any] | None, project_dir: Path) -> list[dict[str, Any]]:
    rows: Any = None
    if state is not None:
        rows = state.get("relations")
    if rows is None:
        state_path = Path(project_dir) / "state.json"
        if state_path.is_file():
            try:
                state_data = json.loads(state_path.read_text(encoding="utf-8"))
                rows = state_data.get("relations")
            except Exception:
                rows = None
    if rows is None:
        try:
            from .config import load_project, load_relations
            _world, _characters = load_project(Path(project_dir))
            rows = load_relations(Path(project_dir), _characters)
        except Exception:
            rows = []
    return [row for row in (rows or []) if isinstance(row, dict) and row.get("a") and row.get("b")]


def _load_inputs(project_dir: Path, characters: Any = None, state: dict[str, Any] | None = None, title: str | None = None) -> tuple[list[dict[str, str]], list[dict[str, Any]], list[dict[str, Any]], str, dict[str, Any] | None]:
    from .config import load_project
    if characters is None or title is None:
        world, chars = load_project(Path(project_dir))
        characters = chars if characters is None else characters
        title = world.title if title is None else title
    roster_source = [{"name": getattr(c, "name", None) or (c.get("name") if isinstance(c, dict) else str(c)), "role": getattr(c, "role", "") or (c.get("role", "") if isinstance(c, dict) else "")} for c in characters]
    rows = _relation_rows_from_state(state, project_dir)
    rounds = list((state or {}).get("rounds") or [])
    if state is None:
        state_path = Path(project_dir) / "state.json"
        if state_path.is_file():
            try:
                loaded = json.loads(state_path.read_text(encoding="utf-8"))
                rounds = list(loaded.get("rounds") or [])
            except Exception:
                pass
    return roster_source, rows, rounds, str(title or ""), state


def _pair_key(label: str, other: str, order: list[str]) -> str:
    try:
        return f"{label}|{other}" if order.index(label) < order.index(other) else f"{other}|{label}"
    except ValueError:
        return f"{min(label, other)}|{max(label, other)}"


def _pair_for_names(a: str, b: str, rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    for row in rows:
        if (row.get("a") == a and row.get("b") == b) or (row.get("a") == b and row.get("b") == a):
            return row
    return None


def name_abbreviation_block(roster: list[dict[str, Any]] | None) -> dict[str, Any]:
    """Per-project 人名缩写表: rule + table + code↔name maps (same roster as the shorthand table)."""
    from .config import SHORTHAND_NAME_ABBREVIATION_RULE, SHORTHAND_NAME_ABBREVIATION_SOURCE

    items = [
        {
            "code": str(item.get("code") or ""),
            "name": str(item.get("name") or ""),
            "role": str(item.get("role") or ""),
            "initial": str(item.get("initial") or name_initial(str(item.get("name") or ""))),
        }
        for item in (roster or [])
        if isinstance(item, dict) and item.get("code") and item.get("name")
    ]
    return {
        "rule": SHORTHAND_NAME_ABBREVIATION_RULE,
        "source": SHORTHAND_NAME_ABBREVIATION_SOURCE,
        "table": items,
        "by_code": {item["code"]: item["name"] for item in items},
        "by_name": {item["name"]: item["code"] for item in items},
    }


def _fresh_ledger(roster_source: list[dict[str, str]], rows: list[dict[str, Any]], rounds: list[dict[str, Any]], title: str, known_codes: dict[str, str] | None = None, existing: dict[str, Any] | None = None) -> dict[str, Any]:
    names = [item["name"] for item in roster_source]
    codes = assign_codes(names, known_codes or {})
    order = [codes[name] for name in names]
    now = _now()
    symmetric: dict[str, dict[str, int]] = {}
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            row = _pair_for_names(a, b, rows)
            obs = _observations(row.get("trust", 0) if row else 0, row.get("affinity", 0) if row else 0, row.get("tension", 0) if row else 0)
            key = _pair_key(codes[a], codes[b], order)
            old = ((existing or {}).get("symmetric") or {}).get(key) or {}
            symmetric[key] = {code: _clamp(old.get(code, obs[code])) for code in ("P", "H", "C")}
    directed: dict[str, dict[str, Any]] = {}
    for i, a in enumerate(names):
        for j, b in enumerate(names):
            if i == j:
                continue
            row = _pair_for_names(a, b, rows)
            obs = _observations(row.get("trust", 0) if row else 0, row.get("affinity", 0) if row else 0, row.get("tension", 0) if row else 0)
            key = f"{codes[a]}>{codes[b]}"
            old = ((existing or {}).get("directed") or {}).get(key) or {}
            directed[key] = {
                "from": codes[a], "to": codes[b],
                "T": _clamp(old.get("T", obs["T"])), "D": _clamp(old.get("D", 0)),
                "K": _clamp(old.get("K", 0)), "R": _clamp(old.get("R", 0)),
                "killed": bool(old.get("killed", False)),
                "kill_round": old.get("kill_round"), "R_count": int(old.get("R_count", 0) or 0),
            }
    total_words = sum(_count_chars(r.get("prose")) for r in rounds)
    latest_round = int(rounds[-1].get("number") or len(rounds)) if rounds else 0
    ledger = {
        "version": 1,
        "title": title,
        "created_at": (existing or {}).get("created_at") or now,
        "updated_at": now,
        "algorithm": "pinyin-initial; taken letter -> next free alphabet letter; all 26 taken -> AA, AB, AC ...",
        "roster": [{"code": codes[item["name"]], "name": item["name"], "role": item.get("role", ""), "initial": name_initial(item["name"])} for item in roster_source],
        "code_by_name": {**{str(k): str(v) for k, v in (known_codes or {}).items() if str(k) not in codes and str(v) not in codes.values()}, **codes},
        "symmetric": symmetric,
        "directed": directed,
        "bindings": (existing or {}).get("bindings") or {"current": {}, "by_chapter": {}, "manual_override": False},
        "pending_events": list((existing or {}).get("pending_events") or []),
        "events_log": list((existing or {}).get("events_log") or []),
        "ar": {
            "tau_words": int(((existing or {}).get("ar") or {}).get("tau_words", AR_TAU_WORDS)),
            "last_total_words": total_words, "last_round": latest_round,
            "last_updated_at": ((existing or {}).get("ar") or {}).get("last_updated_at"),
            "history": list(((existing or {}).get("ar") or {}).get("history") or []),
        },
        "semantic_beats": {
            "model": "event-driven semantic beats for T (trust/affinity); no word-time decay",
            "last_round": int(((existing or {}).get("semantic_beats") or {}).get("last_round", 0) or 0),
            "last_updated_at": ((existing or {}).get("semantic_beats") or {}).get("last_updated_at"),
            "consumed_history": list(((existing or {}).get("semantic_beats") or {}).get("consumed_history") or []),
            "history": list(((existing or {}).get("semantic_beats") or {}).get("history") or []),
        },
        "history": list((existing or {}).get("history") or []),
    }
    ledger["name_abbreviations"] = name_abbreviation_block(ledger["roster"])
    ledger["history"].append({
        "at": now, "source": "init" if existing is None else "sync",
        "roster": {item["name"]: item["code"] for item in ledger["roster"]},
        "note": "created initial shorthand table from characters.json / relations.json" if existing is None else "synced roster / relation pairs",
    })
    return ledger


def load_ledger(project_dir: Path) -> dict[str, Any] | None:
    path = Path(project_dir) / PARTY_FILE
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def ensure_shorthand(project_dir: Path, characters: Any = None, state: dict[str, Any] | None = None, title: str | None = None) -> dict[str, Any]:
    """Load the project's shorthand table, creating or syncing it with characters/state."""
    project_dir = Path(project_dir)
    roster_source, rows, rounds, title_text, _ = _load_inputs(project_dir, characters, state, title)
    existing = load_ledger(project_dir)
    if existing is None:
        ledger = _fresh_ledger(roster_source, rows, rounds, title_text)
    else:
        old_names = [item.get("name") for item in existing.get("roster", [])]
        names = [item["name"] for item in roster_source]
        need_sync = old_names != names or "code_by_name" not in existing
        if not need_sync:
            for i, item in enumerate(existing.get("roster", [])):
                if item.get("role") != roster_source[i].get("role"):
                    need_sync = True
                    break
                # fall back to syncing pairs if relation entries were added/removed
            codes_now = {item.get("name"): item.get("code") for item in existing.get("roster", []) if item.get("name") and item.get("code")}
            expected_pairs = {frozenset((codes_now[a], codes_now[b])) for i, a in enumerate(names) for b in names[i + 1:] if a in codes_now and b in codes_now}
            have_pairs = set()
            for key in (existing.get("symmetric") or {}):
                parts = key.split("|")
                if len(parts) == 2:
                    have_pairs.add(frozenset(parts))
            if len(codes_now) != len(names) or have_pairs != expected_pairs:
                need_sync = True
        if need_sync or existing.get("version", 1) != 1:
            ledger = _fresh_ledger(roster_source, rows, rounds, title_text, known_codes=existing.get("code_by_name") or {i["name"]: i["code"] for i in existing.get("roster", []) if i.get("name") and i.get("code")}, existing=existing)
        else:
            ledger = existing
            ledger["title"] = title_text
            ledger["updated_at"] = _now()
    # Every project's shorthand table carries an explicit 人名缩写表 rule (v0.6.4); older ledgers get it on open.
    ledger["name_abbreviations"] = name_abbreviation_block(ledger.get("roster") or [])
    # Older ledgers had T under word-time AR. Preserve current T as the baseline
    # and add the event-driven semantic-beat ledger without replaying old rounds.
    if not isinstance(ledger.get("semantic_beats"), dict):
        ledger["semantic_beats"] = {"model": "event-driven semantic beats for T (trust/affinity); no word-time decay", "last_round": 0, "last_updated_at": None, "history": [], "consumed_history": []}
    # AR history used to copy the entire 190-pair / 380-edge relation table on
    # every fork (7 snapshots = 433 KB). The live table is already authoritative;
    # keep only compact round metrics so reads/writes stay constant-size.
    for item in ((ledger.get("ar") or {}).get("history") or []):
        if isinstance(item, dict):
            for heavy in ("pairs", "symmetric_after", "directed_T_after", "directed_T"):
                item.pop(heavy, None)
    # Existing projects (created before shorthand existed) get bindings for their latest chapter.
    try:
        rounds = rounds or []
        if rounds:
            latest_rec = rounds[-1]
            latest_num = int(latest_rec.get("number") or len(rounds))
            by_chapter = (ledger.get("bindings") or {}).get("by_chapter") or {}
            if str(latest_num) not in by_chapter:
                terrain_meta = None
                try:
                    from .terrain import load_terrain
                    terrain_meta = load_terrain(project_dir, latest_num)
                except Exception:
                    terrain_meta = None
                if terrain_meta is None:
                    terrain_meta = latest_rec.get("terrain")
                if terrain_meta:
                    seed_value = 0
                    if state is not None and state.get("seed") is not None:
                        seed_value = int(state["seed"])
                    else:
                        try:
                            seed_value = int(json.loads((project_dir / "state.json").read_text(encoding="utf-8")).get("seed", 0))
                        except Exception:
                            seed_value = 0
                    assign_bindings(ledger, terrain_meta, latest_rec.get("cast") or [], seed_value, latest_num, None)
    except Exception:
        pass
    save_shorthand(project_dir, ledger, title_text)
    return ledger


def render_notation(ledger: dict[str, Any]) -> str:
    roster = ledger.get("roster") or []
    by_code = {item["code"]: item["name"] for item in roster}
    order = [item["code"] for item in roster]
    lines = [
        "# 人物速记表（编辑后保存生效；数值范围 0–100）",
        "# 对称：A ↔P B(同行) / A ↔H B(敌对) / A ↔C B(冷淡·疏远)",
        "# 有向：A -T(60)-> B 信任·好感｜A -D(15)-> B 伤害(累计)｜A -K-> B 击杀(一次性)｜B -R-> A 救助(累计)",
        "[人物]",
    ]
    for item in roster:
        role = f"（{item.get('role')}）" if item.get("role") else ""
        lines.append(f"{item['code']} = {item['name']}{role}")
    lines.append("")
    lines.append("[对称关系]")
    for key, values in (ledger.get("symmetric") or {}).items():
        parts = key.split("|")
        if len(parts) != 2:
            continue
        a, b = parts
        # One statement per line so the canonical table is editable and parses back verbatim.
        lines.append(f"{a} ↔P {b}({_clamp(values.get('P', 0))})")
        lines.append(f"{a} ↔H {b}({_clamp(values.get('H', 0))})")
        lines.append(f"{a} ↔C {b}({_clamp(values.get('C', 0))})")
    lines.append("")
    lines.append("[有向关系/事件]")
    for key, values in (ledger.get("directed") or {}).items():
        a, b = values.get("from"), values.get("to")
        if not a or not b:
            continue
        lines.append(f"{a} -T({_clamp(values.get('T', 0))})-> {b}")
        if int(values.get("D", 0)) > 0:
            lines.append(f"{a} -D({_clamp(values.get('D', 0))})-> {b}")
        if values.get("killed") or int(values.get("K", 0)) > 0:
            lines.append(f"{a} -K-> {b}")
        if int(values.get("R", 0)) > 0:
            lines.append(f"{a} -R({_clamp(values.get('R', 0))})-> {b}")
    bindings = ((ledger.get("bindings") or {}).get("current") or {})
    if bindings:
        lines.append("")
        lines.append("[地形锚点]")
        for code in order:
            if bindings.get(code):
                lines.append(f"{code} @ {bindings[code]}")
    return "\n".join(lines).rstrip() + "\n"


def render_markdown(ledger: dict[str, Any]) -> str:
    roster = ledger.get("roster") or []
    by_code = {item["code"]: item["name"] for item in roster}
    lines = [f"# 人物速记表 · {ledger.get('title') or ''}".rstrip(" ·"), ""]
    lines.append("> 代号由姓名拼音首字母生成；同首字母顺延到下一个未占用字母；26 个单字母用完后使用 AA、AB、AC…")
    lines.append("> 对称关系：`↔P` 同行、`↔H` 敌对、`↔C` 冷淡/疏远；有向关系/事件：`-T` 信任/好感、`-D` 伤害（累计）、`-K` 击杀（一次性）、`-R` 救助（累计）；数值 0–100。")
    lines.append("")
    lines.append("## 人物代号")
    lines.append("")
    lines.append("| 代号 | 人物 | 首字母 | 身份 |")
    lines.append("|---|---|---|---|")
    for item in roster:
        lines.append(f"| **{item['code']}** | {item['name']} | {item.get('initial', '')} | {item.get('role', '')} |")
    lines.append("")
    lines.append("## 对称关系（↔）")
    lines.append("")
    lines.append("| 关系对 | 同行 P | 敌对 H | 冷淡/疏远 C |")
    lines.append("|---|---|---|---|")
    for key, values in (ledger.get("symmetric") or {}).items():
        parts = key.split("|")
        if len(parts) == 2:
            lines.append(f"| {parts[0]} ↔ {parts[1]} | {values.get('P', 0)} | {values.get('H', 0)} | {values.get('C', 0)} |")
    lines.append("")
    lines.append("## 有向关系/事件（→）")
    lines.append("")
    lines.append("| 方向 | 信任/好感 T | 伤害 D(累计) | 击杀 K | 救助 R(累计/次数) |")
    lines.append("|---|---|---|---|---|")
    for values in (ledger.get("directed") or {}).values():
        a, b = values.get("from"), values.get("to")
        if not a or not b:
            continue
        lines.append(f"| {a} → {b} | {values.get('T', 0)} | {values.get('D', 0)} | {'已击杀' if values.get('killed') else '—'} | {values.get('R', 0)} / {values.get('R_count', 0)} |")
    lines.append("")
    lines.append("## 地形锚点绑定")
    lines.append("")
    bindings = ((ledger.get("bindings") or {}).get("current") or {})
    if bindings:
        for code, anchor in bindings.items():
            lines.append(f"- `{code}`（{by_code.get(code, '?')}） @ `{anchor}`")
    else:
        lines.append("（尚无绑定；生成章节时会按地形 structures 自动分配，或用 `A @ structures/landmark/modifier` 手工指定）")
    events = ledger.get("pending_events") or []
    lines.append("")
    lines.append("## 本轮待发生事件")
    lines.append("")
    if events:
        for event in events:
            lines.append(f"- `{event.get('line')}` {event.get('explanation', '')}".rstrip())
    else:
        lines.append("（无）")
    lines.append("")
    ar = ledger.get("ar") or {}
    lines.append("## P/H/C 字数 AR(1) 状态更新")
    lines.append("")
    lines.append(f"公式：`{CODE_LEGEND['ar_formula']}`；tau_words = {ar.get('tau_words', AR_TAU_WORDS)}。")
    lines.append(f"当前累计正文字数 {ar.get('last_total_words', 0)}；已更新轮次 {ar.get('last_round', 0)}。")
    last = (ar.get("history") or [None])[-1]
    if last:
        lines.append(f"最近一次：第 {last.get('round')} 章{'·分叉 ' + str(last.get('fork_index')) if last.get('fork_index') else ''}，Δ字数 {last.get('delta_words')}，ρ={last.get('rho')}；旧状态按字数指数衰减并混合剧情观测。")
    lines.append("")
    lines.append("## T 信任/好感 · 语义节拍")
    lines.append("")
    lines.append(f"公式：`{CODE_LEGEND['semantic_beat_formula']}`。T 不再使用字数 AR(1)；没有关系语义节拍的章节保持原值，字数多少不会稀释 T。")
    beats_history = ((ledger.get("semantic_beats") or {}).get("history") or [])
    if beats_history:
        for item in beats_history[-6:]:
            for beat in item.get("beats") or []:
                lines.append(f"- 第 {item.get('round')} 章 · {beat.get('pair')} T {beat.get('before')}→{beat.get('after')}（{beat.get('delta'):+d}）· {' / '.join(beat.get('tags') or [])} · {beat.get('reason', '')}")
            for held in item.get("held") or []:
                lines.append(f"- 第 {item.get('round')} 章 · {held.get('pair')} T 保持 · {held.get('why')}")
    else:
        lines.append("（尚无新语义节拍；已有 T 值保留为初始基线，等待下一次关系评估节拍。）")
    return "\n".join(lines).rstrip() + "\n"


def save_shorthand(project_dir: Path, ledger: dict[str, Any], title: str | None = None) -> None:
    project_dir = Path(project_dir)
    if title:
        ledger["title"] = title
    ledger["updated_at"] = _now()
    (project_dir / PARTY_FILE).write_text(json.dumps(ledger, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (project_dir / NOTATION_FILE).write_text(render_markdown(ledger), encoding="utf-8")


_SYM_RE = re.compile(r"^\s*([A-Z]{1,3})\s*(?:↔|<->|<=>|==|~)\s*([PHC])\s*([A-Z]{1,3})\s*\(\s*(\d{1,3})\s*\)\s*$", re.IGNORECASE)
_DIR_RE = re.compile(r"^\s*([A-Z]{1,3})\s*-\s*([DKRT])\s*(?:\(\s*([+-]?\d{1,3})\s*\))?\s*(?:->|→|=>)\s*([A-Z]{1,3})\s*$", re.IGNORECASE)
_BIND_RE = re.compile(r"^\s*([A-Z]{1,3})\s*@\s*(structures/[A-Za-z0-9_\-/]+)\s*$", re.IGNORECASE)


def _code_maps(ledger: dict[str, Any]) -> tuple[dict[str, str], list[str]]:
    roster = ledger.get("roster") or []
    by_code = {item["code"]: item["name"] for item in roster}
    order = [item["code"] for item in roster]
    return by_code, order


def _sym_key_for(a: str, b: str, order: list[str]) -> str:
    return f"{a}|{b}" if order.index(a) < order.index(b) else f"{b}|{a}"


def _check_codes(a: str, b: str, by_code: dict[str, str], where: str) -> None:
    a, b = a.upper(), b.upper()
    if a not in by_code:
        raise ShorthandError(f"{where}：未知人物代号 {a}（可用：{'、'.join(by_code)}）")
    if b not in by_code:
        raise ShorthandError(f"{where}：未知人物代号 {b}（可用：{'、'.join(by_code)}）")
    if a == b:
        raise ShorthandError(f"{where}：关系双方不能是同一人物 {a}")


def _notation_statements(text: str):
    """Yield (line_number, statement) pairs; supports '、' / ';' / ',' for several statements per line."""
    for lineno, raw in enumerate(str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"), start=1):
        content = raw.split("#", 1)[0].strip()
        if not content or content.startswith("[") or re.match(r"^[A-Za-z0-9_\-]{1,3}\s*=\s*", content):
            continue
        for part in re.split(r"[;；、,，]+", content):
            part = part.strip()
            if part:
                yield lineno, part


def parse_state_notation(text: str, ledger: dict[str, Any], available_anchors: list[str] | None = None) -> list[dict[str, Any]]:
    """Apply a human-edited state notation table (current values + bindings) in place."""
    by_code, order = _code_maps(ledger)
    changes: list[dict[str, Any]] = []
    for lineno, line in _notation_statements(text):
        where = f"第 {lineno} 行"
        m = _SYM_RE.match(line)
        if m:
            a, code, b = m.group(1).upper(), m.group(2).upper(), m.group(3).upper()
            value = int(m.group(4))
            if value < 0 or value > 100:
                raise ShorthandError(f"{where}：数值必须在 0–100 之间（当前 {value}）")
            _check_codes(a, b, by_code, where)
            key = _sym_key_for(a, b, order)
            entry = ledger.setdefault("symmetric", {}).setdefault(key, {"P": 0, "H": 0, "C": 0})
            before = entry.get(code, 0)
            entry[code] = value
            if before != value:
                changes.append({"type": "symmetric", "line": lineno, "code": code, "pair": key, "before": before, "after": value})
            continue
        m = _DIR_RE.match(line)
        if m:
            a, code, raw_value, b = m.group(1).upper(), m.group(2).upper(), m.group(3), m.group(4).upper()
            _check_codes(a, b, by_code, where)
            if raw_value is None:
                if code == "T":
                    raise ShorthandError(f"{where}：有向信任/好感 T 需要数值，例如 A -T(60)-> B")
                if code == "D":
                    raise ShorthandError(f"{where}：伤害 D 需要数值，例如 A -D(15)-> B")
                value = 100 if code == "K" else 50
            else:
                value = int(raw_value)
                if value < 0 or value > 100:
                    raise ShorthandError(f"{where}：数值必须在 0–100 之间（当前 {value}）")
            key = f"{a}>{b}"
            entry = ledger.setdefault("directed", {}).setdefault(key, {"from": a, "to": b, "T": 0, "D": 0, "K": 0, "R": 0, "killed": False, "kill_round": None, "R_count": 0})
            if code == "K":
                if value > 0 and not entry.get("killed"):
                    entry["killed"] = True; entry["K"] = 100
                    changes.append({"type": "directed", "line": lineno, "code": "K", "from": a, "to": b, "before": 0, "after": 100})
                elif value > 0:
                    changes.append({"type": "noop", "line": lineno, "code": "K", "from": a, "to": b, "note": "已击杀，一次性事件不重复"})
                continue
            before = int(entry.get(code, 0) or 0)
            entry[code] = value
            if before != value:
                changes.append({"type": "directed", "line": lineno, "code": code, "from": a, "to": b, "before": before, "after": value})
            continue
        m = _BIND_RE.match(line)
        if m:
            code, anchor = m.group(1).upper(), m.group(2)
            if code not in by_code:
                raise ShorthandError(f"{where}：未知人物代号 {code}（可用：{'、'.join(by_code)}）")
            if available_anchors is not None and anchor not in available_anchors:
                raise ShorthandError(f"{where}：未知地形锚点 {anchor}；当前可用：{'、'.join(available_anchors) or '（尚无地形，请先生成/查看地形）'}")
            bindings = ledger.setdefault("bindings", {"current": {}, "by_chapter": {}, "manual_override": False})
            before = (bindings.get("current") or {}).get(code)
            bindings.setdefault("current", {})[code] = anchor
            was_override = bool(bindings.get("manual_override"))
            bindings["manual_override"] = True
            if before != anchor or not was_override:
                changes.append({"type": "binding", "line": lineno, "code": code, "before": before, "after": anchor})
            continue
        raise ShorthandError(f"{where}：无法识别的速记行：{line!r}。请使用 A ↔P B(70)、A -D(15)-> B、A -K-> B 或 A @ structures/landmark/modifier")
    if changes:
        ledger.setdefault("history", []).append({"at": _now(), "source": "notation", "changes": changes})
    return changes


def parse_event_lines(text: str, ledger: dict[str, Any]) -> list[dict[str, Any]]:
    """Parse pending-event lines (D/R add, K one-shot, T/symmetric set)."""
    by_code, order = _code_maps(ledger)
    events: list[dict[str, Any]] = []
    for lineno, raw in enumerate(re.split(r"[\n;；、,，]+", str(text or "")), start=1):
        line = raw.split("#", 1)[0].strip()
        if not line or line.startswith("["):
            continue
        where = f"事件第 {lineno} 项"
        m = _DIR_RE.match(line)
        if m:
            a, code, raw_value, b = m.group(1).upper(), m.group(2).upper(), m.group(3), m.group(4).upper()
            _check_codes(a, b, by_code, where)
            if raw_value is None:
                value = 100 if code == "K" else 50 if code == "R" else None
                if value is None:
                    raise ShorthandError(f"{where}：事件 {code} 需要数值，例如 {a} -{code}(15)-> {b}")
            else:
                value = int(raw_value)
                if value < 0 or value > 100:
                    raise ShorthandError(f"{where}：事件数值必须在 0–100 之间（当前 {value}）")
            canonical = f"{a} -{code}" + (f"({value})" if code not in ("K",) or value != 100 else "") + f"-> {b}"
            if code == "K" and value > 0:
                canonical = f"{a} -K-> {b}"
            events.append({"kind": "directed", "line": canonical, "code": code, "from": a, "to": b, "value": value, "raw": line})
            continue
        m = _SYM_RE.match(line)
        if m:
            a, code, b = m.group(1).upper(), m.group(2).upper(), m.group(3).upper()
            value = int(m.group(4))
            if value < 0 or value > 100:
                raise ShorthandError(f"{where}：事件数值必须在 0–100 之间（当前 {value}）")
            _check_codes(a, b, by_code, where)
            key = _sym_key_for(a, b, order)
            events.append({"kind": "symmetric", "line": f"{a} ↔{code} {b}({value})", "code": code, "from": a, "to": b, "value": value, "raw": line})
            continue
        raise ShorthandError(f"{where}：无法识别的事件：{line!r}。事件只接受有向/对称关系行，例如 L -D(15)-> S、S -R-> L、A ↔H B(60)")
    return events


def describe_event(event: dict[str, Any], ledger: dict[str, Any]) -> str:
    by_code, _ = _code_maps(ledger)
    a, b = event.get("from"), event.get("to")
    code = event.get("code")
    value = event.get("value")
    names = f"{a}({by_code.get(a, '?')}) → {b}({by_code.get(b, '?')})"
    if event.get("kind") == "symmetric":
        return f"{names} 对称关系 {code}={SYMMETRIC_CODES.get(code, code)} 设为 {value}"
    if code == "D":
        return f"{names} 伤害 D +{value}（累计，上限100）"
    if code == "K":
        return f"{names} 击杀 K（一次性）"
    if code == "R":
        return f"{names} 救助 R +{value}（累计）"
    return f"{names} 信任/好感 T 设为 {value}"


def set_pending_events(ledger: dict[str, Any], events: list[dict[str, Any]], source: str = "manual") -> list[dict[str, Any]]:
    result = []
    for event in events:
        item = dict(event)
        item["source"] = source
        item["created_at"] = _now()
        item["explanation"] = describe_event(item, ledger)
        result.append(item)
    ledger["pending_events"] = result
    return result


def _d6(rng: random.Random) -> int:
    return rng.randint(1, 6)


def roll_event(ledger: dict[str, Any], seed: int, next_round: int, cast_names: list[str] | None = None) -> dict[str, Any]:
    """Roll one relation event with dice and append it to pending_events (not applied yet)."""
    roster = ledger.get("roster") or []
    name_to_code = {item["name"]: item["code"] for item in roster}
    pool_names = [name for name in (cast_names or []) if name in name_to_code]
    if len(pool_names) < 2:
        pool_names = [item["name"] for item in roster]
    if len(pool_names) < 2:
        raise ShorthandError("至少需要两个人物才能掷关系事件")
    # Keep deterministic dice sequence per project/round/roll count, but add a salt so repeated
    # rolls without a committed generation still differ.
    roll_index = len(ledger.get("events_log") or []) + len(ledger.get("pending_events") or [])
    rng = random.Random(f"{seed}:{next_round}:shorthand-event:{roll_index}")
    from_code = name_to_code[rng.choice(pool_names)]
    targets = [item["code"] for item in roster if item["code"] != from_code and item["name"] in pool_names]
    target_code = rng.choice(targets)
    kind_roll = _d6(rng)
    dice: list[str] = []
    order = [item["code"] for item in roster]
    if kind_roll <= 2:
        code = "D"
        value = _d6(rng) * 3
        dice = [f"1d6={kind_roll} → 伤害 D", f"数值 1d6×3={value}"]
        line = f"{from_code} -D({value})-> {target_code}"
        event = {"kind": "directed", "line": line, "code": code, "from": from_code, "to": target_code, "value": value}
    elif kind_roll == 3:
        # Kill is one-shot; prefer a target still alive, fall back to damage if everyone is dead.
        alive = [item["code"] for item in roster if item["code"] != from_code and not ((ledger.get("directed") or {}).get(f"{item['code']}>{from_code}") or {}).get("killed") and item["code"] in targets]
        # A kill event is directed from_code -> target_code; make sure target isn't already killed by from_code.
        kill_targets = [code for code in targets if not (ledger.get("directed", {}).get(f"{from_code}>{code}") or {}).get("killed")]
        if kill_targets:
            target_code = rng.choice(kill_targets)
            dice = [f"1d6={kind_roll} → 击杀 K（一次性）"]
            line = f"{from_code} -K-> {target_code}"
            event = {"kind": "directed", "line": line, "code": "K", "from": from_code, "to": target_code, "value": 100}
        else:
            value = _d6(rng) * 3
            dice = [f"1d6={kind_roll} → 击杀（目标均已死亡，改判伤害）", f"数值 1d6×3={value}"]
            event = {"kind": "directed", "line": f"{from_code} -D({value})-> {target_code}", "code": "D", "from": from_code, "to": target_code, "value": value}
    elif kind_roll == 4:
        value = 10 + _d6(rng) * 5
        dice = [f"1d6={kind_roll} → 救助 R", f"数值 10+1d6×5={value}"]
        event = {"kind": "directed", "line": f"{from_code} -R({value})-> {target_code}", "code": "R", "from": from_code, "to": target_code, "value": value}
    elif kind_roll == 5:
        value = 30 + _d6(rng) * 10
        dice = [f"1d6={kind_roll} → 信任/好感 T", f"数值 30+1d6×10={value}"]
        event = {"kind": "directed", "line": f"{from_code} -T({value})-> {target_code}", "code": "T", "from": from_code, "to": target_code, "value": value}
    else:
        code = "P" if _d6(rng) <= 3 else "H"
        # Use from_code -> target_code orientation but symmetric values are unordered.
        key = _sym_key_for(from_code, target_code, order)
        current = int(((ledger.get("symmetric") or {}).get(key) or {}).get(code, 0) or 0)
        step = 10 + _d6(rng) * 5
        value = _clamp(current + step)
        # Canonical orientation for readability: put the lower roster index first.
        a, b = (from_code, target_code) if order.index(from_code) < order.index(target_code) else (target_code, from_code)
        dice = [f"1d6={kind_roll} → 对称关系 {'同行 P' if code == 'P' else '敌对 H'}", f"原值 {current} + (10+1d6×5)={step} → {value}"]
        event = {"kind": "symmetric", "line": f"{a} ↔{code} {b}({value})", "code": code, "from": a, "to": b, "value": value}
    event["dice"] = dice
    event["explanation"] = describe_event(event, ledger)
    event["source"] = "dice"
    event["created_at"] = _now()
    event["dice_seed"] = f"{seed}:{next_round}:shorthand-event:{roll_index}"
    event["face"] = kind_roll
    ledger.setdefault("pending_events", []).append(event)
    ledger.setdefault("history", []).append({"at": _now(), "source": "dice-roll", "event": event["line"], "dice": dice})
    return event


def apply_pending_events(ledger: dict[str, Any], round_number: int, fork_index: int | None = None) -> list[dict[str, Any]]:
    """Commit pending events to the ledger (D/R add, T/symmetric set, K one-shot); clear pending."""
    pending = list(ledger.get("pending_events") or [])
    by_code, order = _code_maps(ledger)
    applied: list[dict[str, Any]] = []
    log = ledger.setdefault("events_log", [])
    for event in pending:
        code = event.get("code")
        a, b = event.get("from"), event.get("to")
        value = _clamp(event.get("value", 0))
        base = {"round": int(round_number), "fork_index": fork_index, "line": event.get("line"), "source": event.get("source", "manual"), "dice": event.get("dice"), "at": _now()}
        if event.get("kind") == "symmetric":
            key = _sym_key_for(a, b, order)
            entry = ledger.setdefault("symmetric", {}).setdefault(key, {"P": 0, "H": 0, "C": 0})
            before = int(entry.get(code, 0) or 0)
            entry[code] = value
            item = {**base, "status": "applied", "kind": "symmetric", "code": code, "from": a, "to": b, "before": before, "after": value, "delta": value - before}
        else:
            entry = ledger.setdefault("directed", {}).setdefault(f"{a}>{b}", {"from": a, "to": b, "T": 0, "D": 0, "K": 0, "R": 0, "killed": False, "kill_round": None, "R_count": 0})
            if code == "K":
                if entry.get("killed"):
                    item = {**base, "status": "noop", "kind": "directed", "code": "K", "from": a, "to": b, "note": "one-shot kill ignored: already killed"}
                else:
                    entry["killed"] = True; entry["K"] = 100; entry["kill_round"] = int(round_number); entry["kill_fork"] = fork_index
                    item = {**base, "status": "applied", "kind": "directed", "code": "K", "from": a, "to": b, "before": 0, "after": 100, "delta": 100}
            elif code in ("D", "R"):
                before = int(entry.get(code, 0) or 0)
                after = _clamp(before + value)
                entry[code] = after
                if code == "R":
                    entry["R_count"] = int(entry.get("R_count", 0) or 0) + 1
                    entry["R_events"] = list(entry.get("R_events") or []) + [{"round": int(round_number), "fork_index": fork_index, "value": value}]
                else:
                    entry["D_events"] = list(entry.get("D_events") or []) + [{"round": int(round_number), "fork_index": fork_index, "value": value}]
                item = {**base, "status": "applied" if after != before else "capped", "kind": "directed", "code": code, "from": a, "to": b, "before": before, "after": after, "delta": after - before, "requested": value}
            else:  # T set
                before = int(entry.get("T", 0) or 0)
                entry["T"] = value
                item = {**base, "status": "applied", "kind": "directed", "code": "T", "from": a, "to": b, "before": before, "after": value, "delta": value - before}
        log.append(item)
        applied.append(item)
    ledger["pending_events"] = []
    if applied:
        ledger.setdefault("history", []).append({"at": _now(), "source": "generation-events", "round": int(round_number), "fork_index": fork_index, "applied": [{"line": x.get("line"), "status": x.get("status")} for x in applied]})
    return applied


def ar_update(ledger: dict[str, Any], relations: list[dict[str, Any]], delta_words: int, round_number: int, fork_index: int | None = None) -> dict[str, Any]:
    """Word-time AR(1) for symmetric P/H/C only.

    Directed T (trust/affinity) is deliberately not decayed by word count; its
    event-driven semantic-beat update lives in semantic_beat_update(). D/R/K
    stay cumulative/one-shot and are untouched here as well.
    """
    names = {item["code"]: item["name"] for item in ledger.get("roster") or []}
    order = [item["code"] for item in ledger.get("roster") or []]
    delta = max(0, int(delta_words or 0))
    ar = ledger.setdefault("ar", {"tau_words": AR_TAU_WORDS, "last_total_words": 0, "last_round": 0, "history": []})
    tau = max(1, int(ar.get("tau_words", AR_TAU_WORDS)))
    rho = 1.0 if delta <= 0 else math.exp(-delta / tau)
    words_before = int(ar.get("last_total_words", 0) or 0)
    words_after = words_before + delta
    changed_pairs = 0
    for key, entry in (ledger.get("symmetric") or {}).items():
        parts = key.split("|")
        if len(parts) != 2:
            continue
        na, nb = names.get(parts[0]), names.get(parts[1])
        row = _pair_for_names(na, nb, relations) if na and nb else None
        if row is None:
            continue
        obs = _observations(row.get("trust", 0), row.get("affinity", 0), row.get("tension", 0))
        for code in ("P", "H", "C"):
            old = int(entry.get(code, 0) or 0)
            new = _clamp(rho * old + (1.0 - rho) * obs[code]) if delta > 0 else old
            entry[code] = new
            changed_pairs += int(new != old)
    history = {
        "round": int(round_number), "fork_index": fork_index, "delta_words": delta,
        "words_before": words_before, "words_after": words_after, "tau_words": tau,
        "rho": round(rho, 6), "updated_at": _now(),
        "scope": ["P", "H", "C"],
        "formula": "P/H/C x_t = rho*x_{t-1} + (1-rho)*obs_t; rho = exp(-delta_words/tau_words)",
        "pairs_updated": changed_pairs, "directed_T_unchanged": True,
    }
    ar.setdefault("history", []).append(history)
    if len(ar["history"]) > 120:
        ar["history"] = ar["history"][-120:]
    ar["last_total_words"] = words_after
    ar["last_round"] = int(round_number)
    ar["last_updated_at"] = history["updated_at"]
    ledger.setdefault("history", []).append({"at": history["updated_at"], "source": "word-ar", "round": int(round_number), "fork_index": fork_index, "delta_words": delta, "rho": round(rho, 6), "words_after": words_after})
    return history


def _round_half_away(value: float) -> int:
    return int(math.floor(value + 0.5)) if value >= 0 else int(math.ceil(value - 0.5))


def _semantic_tags(reason: str, valence: float, tension_delta: float) -> list[str]:
    positive = ("信任", "默契", "配合", "关心", "照顾", "坦诚", "道歉", "歉意", "帮助", "支持", "理解", "认可", "亲近", "温暖", "和解", "保护", "并肩", "可靠", "顺畅", "照应", "掩护")
    negative = ("怀疑", "警惕", "戒备", "背叛", "欺骗", "隐瞒", "伤害", "冒犯", "不满", "疏远", "冷淡", "敌意", "对抗", "冲突", "争执", "威胁", "厌恶")
    tags = []
    tags += [w for w in positive if w in reason][:4]
    tags += [w for w in negative if w in reason][:4]
    if valence > 0: tags.append("信任/好感升温")
    elif valence < 0: tags.append("信任/好感降温")
    if tension_delta < 0: tags.append("张力缓和")
    elif tension_delta > 0: tags.append("张力升高")
    return list(dict.fromkeys(tags)) or ["中性语义节拍"]


def semantic_beat_update(
    ledger: dict[str, Any], relations: list[dict[str, Any]], relation_history: list[dict[str, Any]] | None,
    round_number: int, fork_index: int | None = None,
) -> dict[str, Any]:
    """Replace T's old word-time AR with discrete semantic beats.

    Each new relation-evaluator record for this chapter/fork is one semantic
    beat. Only changes to trust/affinity move T, by the rounded mean of those
    two deltas. P/H/C, D/R/K are untouched. T changes only when a beat exists:
    a chapter's word count can never dilute or pull T on its own.
    History indices already consumed are remembered so re-finalizing the same
    chapter cannot apply a beat twice.
    """
    sb = ledger.setdefault("semantic_beats", {"model": "event-driven semantic beats for T (trust/affinity); no word-time decay", "last_round": 0, "history": [], "consumed_history": []})
    history = list(relation_history or [])
    def _evidence_id(index: int, item: dict[str, Any]) -> str:
        ds = item.get("deltas") or {}
        return json.dumps([index, int(item.get("round") or 0), int(item.get("fork_index") or 0), str(item.get("key") or ""), ds.get("trust"), ds.get("affinity"), ds.get("tension"), str(item.get("reason") or "")[:80]], ensure_ascii=False, sort_keys=True)
    consumed = {str(x) for x in (sb.get("consumed_history") or [])}
    wanted_fork = int(fork_index or 0)
    new_entries = []
    for idx, item in enumerate(history):
        if not isinstance(item, dict) or _evidence_id(idx, item) in consumed: continue
        if int(item.get("round") or 0) != int(round_number): continue
        if int(item.get("fork_index") or 0) != wanted_fork: continue
        new_entries.append((idx, item))
    record: dict[str, Any] = {
        "round": int(round_number), "fork_index": (int(fork_index) if fork_index else None), "updated_at": _now(),
        "model": "semantic_beats", "word_clock_dependent": False,
        "formula": CODE_LEGEND["semantic_beat_formula"], "beats": [], "held": [],
    }
    if not new_entries:
        return record
    # Aggregate duplicate evaluator records for the same pair in this round/fork into one beat.
    grouped: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    for idx, item in new_entries:
        key = str(item.get("key") or "").strip()
        if key: grouped.setdefault(key, []).append((idx, item))
    names = {item.get("code"): item.get("name") for item in ledger.get("roster") or []}
    for key, items in grouped.items():
        deltas = {"trust": 0.0, "affinity": 0.0, "tension": 0.0}
        reasons = []
        for _, item in items:
            for dim in deltas:
                val = (item.get("deltas") or {}).get(dim)
                if isinstance(val, (int, float)) and not isinstance(val, bool): deltas[dim] += float(val)
            if item.get("reason"): reasons.append(str(item["reason"]))
        trust_d, affinity_d, tension_d = deltas["trust"], deltas["affinity"], deltas["tension"]
        valence = (trust_d + affinity_d) / 2.0
        delta_t = _round_half_away(valence)
        if delta_t == 0:
            record["held"].append({"pair": key, "delta_t": 0, "evidence_deltas": {"trust": trust_d, "affinity": affinity_d, "tension": tension_d}, "reason": "；".join(reasons), "why": "本轮没有足以推动好感/信任的语义节拍（仅张力变化或净变化为0），T保持原值"})
            continue
        names_pair = set(key.split("|"))
        affected = False
        for code_key, entry in (ledger.get("directed") or {}).items():
            if {names.get(entry.get("from")), names.get(entry.get("to"))} != names_pair: continue
            before, after = int(entry.get("T", 0) or 0), _clamp(int(entry.get("T", 0) or 0) + delta_t)
            entry["T"] = after; affected = True
            record["beats"].append({"pair": key, "edge": code_key, "from": entry.get("from"), "to": entry.get("to"), "before": before, "after": after, "delta": after - before, "requested": delta_t,
                                    "evidence_deltas": {"trust": trust_d, "affinity": affinity_d, "tension": tension_d}, "tags": _semantic_tags("；".join(reasons), valence, tension_d), "reason": "；".join(reasons)[:800], "source": str(items[0][1].get("source") or "model")})
        if not affected:
            record["held"].append({"pair": key, "delta_t": delta_t, "why": "该关系对没有对应的有向 T 条目"})
    sb["consumed_history"] = sorted(consumed | {_evidence_id(idx, item) for idx, item in new_entries})[-2000:]
    if record["beats"] or record["held"]:
        sb.setdefault("history", []).append(record)
        sb["history"] = sb["history"][-120:]
        sb["last_round"] = max(int(sb.get("last_round") or 0), int(round_number))
        sb["last_updated_at"] = record["updated_at"]
        ledger.setdefault("history", []).append({"at": record["updated_at"], "source": "semantic-beat", "round": int(round_number), "fork_index": fork_index, "beats": [{"pair": b["pair"], "delta": b["delta"]} for b in record["beats"]], "held": len(record["held"])})
    return record


def valid_anchors(terrain_meta: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Available terrain structure anchors from a terrain meta (full or compact terrain summary)."""
    if not terrain_meta:
        return []
    structures = terrain_meta.get("structures") or []
    by_role: dict[str, list[dict[str, Any]]] = {}
    for s in structures:
        by_role.setdefault(s.get("role"), []).append(s)
    anchors: list[dict[str, Any]] = []
    landmark = next((s for s in by_role.get("landmark", []) if s.get("gaussians", 0) > 0), None)
    if landmark:
        features = terrain_meta.get("features") or {}
        modifier = features.get("landmark_modifier") or ""
        anchors.append({
            "anchor": "structures/landmark/modifier", "structure_id": "landmark", "role": "landmark",
            "label": (terrain_meta.get("features") or {}).get("landmark") or landmark.get("label", "地标"),
            "detail": ("地标修饰/状态：" + (modifier or "modifier")) if modifier else "地标修饰/状态",
            "gaussians": landmark.get("gaussians", 0), "kind": landmark.get("kind", ""),
        })
        anchors.append({"anchor": "structures/landmark", "structure_id": "landmark", "role": "landmark", "label": landmark.get("label", "地标"), "detail": "地标本体", "gaussians": landmark.get("gaussians", 0), "kind": landmark.get("kind", "")})
    hazard = next((s for s in by_role.get("hazard", []) if s.get("gaussians", 0) > 0), None)
    if hazard:
        anchors.append({"anchor": "structures/hazard", "structure_id": hazard.get("id", "hazard"), "role": "hazard", "label": hazard.get("label", "地形危险"), "detail": "地形危险", "gaussians": hazard.get("gaussians", 0), "kind": hazard.get("kind", "")})
    for role in ("ambient", "inherited"):
        for s in by_role.get(role, []):
            if s.get("gaussians", 0) <= 0:
                continue
            anchors.append({"anchor": f"structures/{s.get('id')}", "structure_id": s.get("id"), "role": role, "label": s.get("label", s.get("id", "")), "detail": s.get("claim") or s.get("label", ""), "gaussians": s.get("gaussians", 0), "kind": s.get("kind", "")})
    return anchors


def anchor_description(anchor: str, terrain_meta: dict[str, Any] | None) -> str:
    for item in valid_anchors(terrain_meta):
        if item["anchor"] == anchor:
            return f"{item['label']}（{item['detail']}，{item['gaussians']} 高斯）"
    return anchor


def assign_bindings(ledger: dict[str, Any], terrain_meta: dict[str, Any] | None, cast_names: list[str], seed: int, chapter: int, fork_index: int | None = None) -> dict[str, Any] | None:
    """Bind cast characters to terrain anchors: A @ structures/landmark/modifier etc.

    Uses an explicit manual override from the notation table when present and valid; otherwise
    assigns deterministically from the chapter's terrain structures (cast order: landmark/modifier,
    hazard, landmark, then ambient/inherited rotated by a dice offset).
    """
    anchors = valid_anchors(terrain_meta)
    if not anchors:
        return None
    by_code = {item["code"]: item["name"] for item in ledger.get("roster") or []}
    name_to_code = {name: code for code, name in by_code.items()}
    cast_codes = [name_to_code[name] for name in cast_names if name in name_to_code]
    if not cast_codes:
        cast_codes = [item["code"] for item in ledger.get("roster") or []][:min(4, len(ledger.get("roster") or []))]
    valid_set = {a["anchor"] for a in anchors}
    bindings_meta = ledger.setdefault("bindings", {"current": {}, "by_chapter": {}, "manual_override": False})
    existing_chapter = (bindings_meta.get("by_chapter") or {}).get(str(chapter))
    if existing_chapter and existing_chapter.get("terrain_id") == (terrain_meta or {}).get("id"):
        # Same chapter/fork reuses its bindings.
        return existing_chapter
    manual = {code: anchor for code, anchor in (bindings_meta.get("current") or {}).items() if code in by_code and anchor in valid_set}
    source = "auto"
    order_anchors = [a["anchor"] for a in anchors]
    preferred = ["structures/landmark/modifier", "structures/hazard", "structures/landmark"]
    env = [a for a in order_anchors if a not in preferred]
    rng = random.Random(f"{seed}:{chapter}:{fork_index or 0}:binding")
    dice_offset = rng.randint(0, max(0, len(env) - 1)) if env else 0
    if bindings_meta.get("manual_override") and manual:
        chosen = dict(manual)
        source = "manual"
        used_anchors = set(chosen.values())
        # Manually bound codes keep their anchor; remaining cast members are filled from the terrain.
        for index, code in enumerate(cast_codes):
            if code in chosen:
                continue
            candidates = [preferred[index] for index in range(len(preferred)) if index < len(preferred) and preferred[index] in valid_set and preferred[index] not in used_anchors]
            available = [a for a in env if a not in used_anchors] or [a for a in order_anchors if a not in used_anchors]
            if candidates:
                chosen[code] = candidates[0]
            elif available:
                chosen[code] = available[(index + dice_offset) % len(available)]
            else:
                chosen[code] = order_anchors[index % len(order_anchors)]
            used_anchors.add(chosen[code])
    else:
        chosen = {}
        for index, code in enumerate(cast_codes):
            if index < len(preferred) and preferred[index] in valid_set:
                chosen[code] = preferred[index]
            elif env:
                chosen[code] = env[(index + dice_offset) % len(env)]
            else:
                chosen[code] = order_anchors[index % len(order_anchors)]
    entry = {
        "chapter": int(chapter), "fork_index": fork_index,
        "terrain_id": (terrain_meta or {}).get("id"), "terrain_name": (terrain_meta or {}).get("name"),
        "bindings": chosen, "source": source,
        "anchors": {code: {"anchor": anchor, "description": anchor_description(anchor, terrain_meta)} for code, anchor in chosen.items()},
    }
    bindings_meta.setdefault("by_chapter", {})[str(chapter)] = entry
    bindings_meta["current"] = dict(chosen)
    bindings_meta["manual_override"] = False
    ledger.setdefault("history", []).append({"at": _now(), "source": "bindings", "round": int(chapter), "fork_index": fork_index, "bindings": chosen, "terrain_id": entry["terrain_id"]})
    return entry


def prompt_context(ledger: dict[str, Any], bindings_entry: dict[str, Any] | None = None, events: list[dict[str, Any]] | None = None, terrain_meta: dict[str, Any] | None = None) -> str:
    """Compact shorthand block injected into director / actor / narrator prompts."""
    roster = ledger.get("roster") or []
    by_code = {item["code"]: item["name"] for item in roster}
    lines = ["【人物速记表（字母代号 + 关系数值；正文里请写人物名，不要直接写字母代号）】", "人物代号：" + "  ".join(f"{item['code']}={item['name']}" for item in roster)]
    sym_bits = []
    for key, values in (ledger.get("symmetric") or {}).items():
        parts = key.split("|")
        if len(parts) != 2:
            continue
        a, b = parts
        sym_bits.append(f"{a}↔{b}: P(同行)={values.get('P', 0)}, H(敌对)={values.get('H', 0)}, C(冷淡/疏远)={values.get('C', 0)}")
    if sym_bits:
        lines.append("对称关系｜" + "；".join(sym_bits) + "。")
    dir_bits = []
    for values in (ledger.get("directed") or {}).values():
        a, b = values.get("from"), values.get("to")
        if not a or not b:
            continue
        extra = [f"T(信任/好感)={values.get('T', 0)}"]
        if int(values.get("D", 0)) > 0:
            extra.append(f"D(伤害累计)={values.get('D')}")
        if values.get("killed"):
            extra.append("K=已被击杀(一次性，后续按已死亡处理)")
        if int(values.get("R", 0)) > 0:
            extra.append(f"R(救助累计)={values.get('R')}")
        dir_bits.append(f"{a}→{b}: " + ", ".join(extra))
    if dir_bits:
        lines.append("有向关系/事件｜" + "；".join(dir_bits) + "。")
    pending = events if events is not None else (ledger.get("pending_events") or [])
    if pending:
        lines.append("【本轮必须写进剧情的关系事件（按顺序发生，事出有因）】")
        for event in pending:
            lines.append(f"- {event.get('line')}  （{event.get('explanation') or describe_event(event, ledger)}）")
        lines.append("请让这些事件在正文中通过具体动作/对话自然发生；击杀 K 一旦发生即为一次性事件，不得复活或再次击杀同一人。")
    else:
        lines.append("本轮没有强制关系事件；请按上面的关系数值与地形锚点自然推进。")
    if bindings_entry:
        anchor_lines = []
        for code, anchor in (bindings_entry.get("bindings") or {}).items():
            desc = (bindings_entry.get("anchors") or {}).get(code, {}).get("description") or anchor
            anchor_lines.append(f"{code}({by_code.get(code, '?')}) @ {anchor} ［{desc}］")
        if anchor_lines:
            lines.append("【人物 ↔ 地形锚点绑定（A @ structures/...）】")
            lines.extend(f"- {item}" for item in anchor_lines)
            lines.append("请让人物的行动、受阻、观察或记忆与各自绑定的地形锚点发生具体关联（例如被地标修饰影响、受危险地形限制、借助环境物件行动）。")
    lines.append("关系数值 0–100；P/H/C 由字数 AR(1) 更新；T(信任/好感)由语义节拍按关系评估中的信任/好感变化更新，不随字数衰减；D/R 可累计、K 一次性。")
    return "\n".join(lines)




def compact_prompt_context(
    ledger: dict[str, Any],
    bindings_entry: dict[str, Any] | None = None,
    events: list[dict[str, Any]] | None = None,
    terrain_meta: dict[str, Any] | None = None,
    focus_names: list[str] | tuple[str, ...] | None = None,
    *,
    ego_name: str | None = None,
) -> str:
    """Compact prompt dialect: codes + positional values instead of repeated labels.

    This keeps the same information as prompt_context while cutting the relation
    block substantially for local-context prompts. Roster/pending events/anchor
    lines stay human-readable and keep the existing event notation verbatim.
    """
    all_roster = ledger.get("roster") or []
    ego_code = next(
        (str(item.get("code") or "") for item in all_roster if item.get("name") == ego_name),
        "",
    ) if ego_name else ""
    focus = {str(name) for name in focus_names} if focus_names is not None else None
    if focus is not None:
        # Only onstage actors get the cast-scoped compact block. If forced event
        # lines mention extra codes, include those roster entries too so every
        # code in the event remains understandable.
        pending_now = events if events is not None else (ledger.get("pending_events") or [])
        # Read the parsed endpoints.  A regex over the notation would also match
        # the operator letters D/R/K/T/P/H/C when they happen to be real roster
        # codes (e.g. "L -D(15)-> S" used to pull in the character whose code
        # is D), silently expanding the cast subgraph to unrelated people.
        extra_codes: set[str] = set()
        for event in pending_now:
            if not isinstance(event, dict):
                continue
            for key in ("from", "to"):
                code = str(event.get(key) or "").strip().upper()
                if code:
                    extra_codes.add(code)
        roster = [item for item in all_roster if item.get("name") in focus or item.get("code") in extra_codes]
        scene_codes = {item["code"] for item in roster}
        # An actor also receives their own ego star (every edge incident to their
        # character, including offstage people).  Keep the roster complete only
        # for that case; the scene-induced edges still use scene_codes, not the
        # enlarged roster, otherwise the scope would silently become all-pairs.
        if ego_code:
            roster = list(all_roster)
        focus_codes: set[str] | None = scene_codes
    else:
        roster = all_roster
        focus_codes = None
    by_code = {item["code"]: item["name"] for item in roster}
    lines = [
        (
            "【人物速记表（代号用于你内部理解；正文里必须写人物全名，不要输出字母代号；演员专属=你的全部关系 ∪ 本轮同场关系）】"
            if ego_code else
            "【人物速记表（代号用于你内部理解；正文里必须写人物全名，不要输出字母代号）】"
        ),
        "人物代号：" + "  ".join(f"{item['code']}={item['name']}" for item in roster),
        "关系码：P=同行 H=敌对 C=冷淡/疏远；↔=对称；→=有向；T=信任/好感 D=伤害累计 K=击杀 R=救助累计。数值0–100。",
    ]
    if ego_code:
        lines.append(f"你的角色：{ego_name}（代号{ego_code}）。以下关系=你的全部对外关系 ∪ 本轮同场角色间的关系。")
    def in_scope(a: str, b: str) -> bool:
        if focus_codes is None:
            return True
        return (a in focus_codes and b in focus_codes) or bool(ego_code and (a == ego_code or b == ego_code))
    sym_bits = []
    for key, values in (ledger.get("symmetric") or {}).items():
        parts = key.split("|")
        if len(parts) == 2 and in_scope(parts[0], parts[1]):
            sym_bits.append(f"{parts[0]}↔{parts[1]} P{values.get('P', 0)} H{values.get('H', 0)} C{values.get('C', 0)}")
    if sym_bits:
        lines.append("对称｜" + "；".join(sym_bits) + "。")
    dir_bits = []
    for values in (ledger.get("directed") or {}).values():
        a, b = values.get("from"), values.get("to")
        if not a or not b or not in_scope(str(a), str(b)):
            continue
        bits = [f"T{values.get('T', 0)}"]
        if int(values.get("D", 0)) > 0:
            bits.append(f"D{values.get('D')}")
        if values.get("killed"):
            bits.append("K=已击杀(后续按已死亡)")
        if int(values.get("R", 0)) > 0:
            bits.append(f"R{values.get('R')}")
        dir_bits.append(f"{a}→{b} " + " ".join(bits))
    if dir_bits:
        lines.append("有向｜" + "；".join(dir_bits) + "。")
    pending = events if events is not None else (ledger.get("pending_events") or [])
    if pending:
        lines.append("【本轮必须写进剧情的关系事件（按顺序发生，事出有因）】")
        for event in pending:
            lines.append(f"- {event.get('line')}  （{event.get('explanation') or describe_event(event, ledger)}）")
        lines.append("请让这些事件在正文中通过具体动作/对话自然发生；击杀 K 一旦发生即为一次性事件，不得复活或再次击杀同一人。")
    else:
        lines.append("本轮没有强制关系事件；请按上面的关系数值与地形锚点自然推进。")
    if bindings_entry:
        anchor_lines = []
        for code, anchor in (bindings_entry.get("bindings") or {}).items():
            if focus_codes is not None and code not in focus_codes:
                continue
            desc = (bindings_entry.get("anchors") or {}).get(code, {}).get("description") or anchor
            anchor_lines.append(f"{code}({by_code.get(code, '?')}) @ {anchor} ［{desc}］")
        if anchor_lines:
            lines.append("【人物 ↔ 地形锚点绑定（A @ structures/...）】")
            lines.extend(f"- {item}" for item in anchor_lines)
            lines.append("请让人物的行动、受阻、观察或记忆与各自绑定的地形锚点发生具体关联。")
    lines.append("P/H/C 由字数 AR(1) 更新；T 信任/好感由语义节拍更新、不随字数衰减；D/R 可累计、K 一次性。")
    return "\n".join(lines)


def casting_prompt_context(
    ledger: dict[str, Any], events: list[dict[str, Any]] | None = None,
    terrain_meta: dict[str, Any] | None = None, *, per_character: int = 2,
    bindings_entry: dict[str, Any] | None = None, anchor_names: list[str] | tuple[str, ...] | None = None,
) -> str:
    """Token-light shorthand view for the casting director.

    Casting only needs to know who exists and each candidate's strongest bond
    (P) / conflict (H); it does not need 190 symmetric triples plus 380 T rows.
    The previous view still emitted ~30 symmetric + ~60 directed rows (~1.1k
    tokens).  This view keeps every roster code, one top-P and one top-H mate
    per character, every non-zero D/R/K history edge, pending events and the
    current-scope anchors.  Nothing is invented: it is a strict digest of the
    same ledger.  Actors, narrators and the reviewer still receive their own
    full onstage compact view (``compact_prompt_context``).
    """
    roster = ledger.get("roster") or []
    by_code = {item.get("code"): item.get("name") for item in roster}
    symmetric = ledger.get("symmetric") or {}
    directed = ledger.get("directed") or {}
    top_k = max(1, int(per_character) // 2)
    lines = [
        "【人物速记表·导演速记｜关系码：P=同行 H=敌对；数值0–100，只用于选角，正文一律写全名】",
        "人物代号：" + "；".join(f"{item.get('code')}={item.get('name')}" for item in roster),
    ]
    # Pick the top-k P neighbours and top-k H neighbours of every character, then
    # de-duplicate by unordered pair.  This is the minimum union that still
    # preserves every character's top-k bond/conflict list (P and H are symmetric,
    # so printing both B→W and W→B would spend twice the tokens for one fact).
    p_edges: dict[tuple[str, str], int] = {}
    h_edges: dict[tuple[str, str], int] = {}
    for item in roster:
        code = str(item.get("code") or "")
        mates: list[tuple[str, dict[str, Any]]] = []
        for key, vals in symmetric.items():
            parts = str(key).split("|")
            if len(parts) != 2 or code not in parts:
                continue
            mates.append((parts[1] if parts[0] == code else parts[0], vals or {}))
        if not mates:
            continue
        for dim, target in (("P", p_edges), ("H", h_edges)):
            ranked = sorted(mates, key=lambda pair: (int(pair[1].get(dim, 0) or 0), pair[0]), reverse=True)
            for other, vals in ranked[:top_k]:
                score = int(vals.get(dim, 0) or 0)
                if score <= 0:
                    continue
                pair = (code, other) if code <= other else (other, code)
                target[pair] = max(target.get(pair, 0), score)
    if p_edges:
        lines.append("亲P｜" + " ".join(f"{a}{b}{score}" for (a, b), score in sorted(p_edges.items(), key=lambda item: (-item[1], item[0]))))
    if h_edges:
        lines.append("敌H｜" + " ".join(f"{a}{b}{score}" for (a, b), score in sorted(h_edges.items(), key=lambda item: (-item[1], item[0]))))
    edges: list[str] = []
    for values in directed.values():
        damage = int(values.get("D", 0) or 0)
        rescue = int(values.get("R", 0) or 0)
        kills = int(values.get("K", 0) or 0)
        if not damage and not rescue and not kills and not values.get("killed"):
            continue
        bits: list[str] = []
        if damage:
            bits.append(f"伤{damage}")
        if rescue:
            bits.append(f"救{rescue}")
        if kills or values.get("killed"):
            bits.append("杀" if values.get("killed") else f"杀{kills}")
        edges.append(f"{values.get('from')}→{values.get('to')} {' '.join(bits)}")
    if edges:
        lines.append("历史｜" + "；".join(edges))
    pending = events if events is not None else (ledger.get("pending_events") or [])
    if pending:
        lines.append("【本轮必须写进剧情的关系事件（按顺序发生，事出有因）】")
        lines.extend(f"- {event.get('line')}  （{event.get('explanation') or describe_event(event, ledger)}）" for event in pending)
    else:
        lines.append("本轮没有强制关系事件。")
    if bindings_entry and anchor_names is not None:
        keep = {item.get("code") for item in roster if item.get("name") in set(anchor_names)}
        anchor_lines = []
        for code, anchor in (bindings_entry.get("bindings") or {}).items():
            if code not in keep:
                continue
            desc = (bindings_entry.get("anchors") or {}).get(code, {}).get("description") or anchor
            anchor_lines.append(f"{code}({by_code.get(code, '?')}) @ {anchor} ［{desc}］")
        if anchor_lines:
            lines.append("【人物 ↔ 地形锚点绑定】")
            lines.extend(f"- {item}" for item in anchor_lines)
    lines.append("亲P/敌H为每人按数值取最强的前若干条无向边（每条只记一次），只作选角参考；关系评估只针对正文实际在场配对。")
    return "\n".join(lines)


def expand_mentions(text: str, ledger: dict[str, Any]) -> str:
    """Expand author-friendly shorthand-code mentions in a direction note to full character names.

    Only known roster codes are replaced; an unknown @token is left untouched.
    This is for author input only — model prose must always use real names.
    """
    mapping = {str(item.get("code") or "").upper(): str(item.get("name") or "") for item in ledger.get("roster") or [] if item.get("code") and item.get("name")}
    if not text or not mapping:
        return text or ""
    import re
    return re.sub(r"@([A-Za-z]{1,3})(?![A-Za-z0-9_])", lambda m: mapping.get(m.group(1).upper(), m.group(0)), str(text))

def notation_hash(ledger: dict[str, Any]) -> str:
    import hashlib
    payload = json.dumps({"symmetric": ledger.get("symmetric"), "directed": ledger.get("directed"), "roster": ledger.get("roster")}, ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]


def ledger_for_api(ledger: dict[str, Any], terrain_meta: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return a JSON-friendly payload for the shorthand tab/API."""
    by_code = {item["code"]: item["name"] for item in ledger.get("roster") or []}
    anchors = valid_anchors(terrain_meta)
    bindings = ledger.get("bindings") or {}
    current = bindings.get("current") or {}
    return {
        "ok": True,
        "title": ledger.get("title"),
        "version": ledger.get("version", 1),
        "algorithm": ledger.get("algorithm"),
        "legend": CODE_LEGEND,
        "roster": ledger.get("roster") or [],
        "name_abbreviations": ledger.get("name_abbreviations") or name_abbreviation_block(ledger.get("roster") or []),
        "by_code": by_code,
        "symmetric": ledger.get("symmetric") or {},
        "directed": ledger.get("directed") or {},
        "bindings": bindings,
        "binding_descriptions": {code: anchor_description(anchor, terrain_meta) for code, anchor in current.items()},
        "pending_events": ledger.get("pending_events") or [],
        "events_log": (ledger.get("events_log") or [])[-80:],
        "ar": ledger.get("ar") or {},
        "semantic_beats": ledger.get("semantic_beats") or {"model": "event-driven semantic beats for T (trust/affinity); no word-time decay", "last_round": 0, "history": [], "consumed_history": []},
        "history": (ledger.get("history") or [])[-30:],
        "notation": render_notation(ledger),
        "available_anchors": anchors,
        "anchor_terrain": {"id": (terrain_meta or {}).get("id"), "name": (terrain_meta or {}).get("name"), "chapter": (terrain_meta or {}).get("chapter")} if terrain_meta else None,
        "next_round": 1,
        "updated_at": ledger.get("updated_at"),
    }
