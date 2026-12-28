"""Three-way merge helpers for the concurrent workbench (v0.4.6).

Generation runs on an isolated copy of the project so the live project stays
editable.  When the copy commits, these pure helpers fold the generated result
into whatever the author changed in the live project while generation ran:

* generated chapters / forks are appended without overwriting manual chapter edits;
* generated relation deltas are added on top of manual relation edits;
* shorthand edits (notation, pending events, bindings) made during generation win
  for the values the author touched, while generated AR / dice-event effects are
  still applied;
* memory vectors, trace and terrain/aux files merge three-way (base / live / generated).
"""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any


def _clamp(value: float, low: float = 0.0, high: float = 100.0) -> int:
    return int(max(low, min(high, round(float(value or 0)))))


def _chars(text: Any) -> int:
    return len("".join(str(text or "").split()))


def _round_key(record: dict[str, Any]) -> int:
    try:
        return int(record.get("number") or 0)
    except (TypeError, ValueError):
        return 0


def _forks(record: dict[str, Any]) -> list[dict[str, Any]]:
    value = record.get("forks")
    return value if isinstance(value, list) else []


def _dedupe_append(base_list: Any, live_list: Any, sand_list: Any) -> list[Any]:
    """Append items newly produced by generation to the live list (manual additions kept)."""
    live = list(live_list or [])
    base = base_list if isinstance(base_list, list) else []
    sand = sand_list if isinstance(sand_list, list) else []
    # New generated items are those beyond the shared baseline prefix, plus changed tails.
    new_items: list[Any] = []
    for index, item in enumerate(sand):
        if index < len(base) and item == base[index]:
            continue
        new_items.append(item)
    existing = {json.dumps(item, ensure_ascii=False, sort_keys=True) for item in live}
    out = list(live)
    for item in new_items:
        fingerprint = json.dumps(item, ensure_ascii=False, sort_keys=True)
        if fingerprint not in existing:
            out.append(item)
            existing.add(fingerprint)
    return out


def _merge_forks(base_round: dict[str, Any], live_round: dict[str, Any], sand_round: dict[str, Any]) -> list[dict[str, Any]]:
    """Merge fork entries and rebuild prose when the author edited the base chapter too."""
    base_forks = _forks(base_round)
    live_forks = copy.deepcopy(_forks(live_round))
    sand_forks = _forks(sand_round)
    base_prose = str(base_round.get("prose") or "")
    live_prose = str(live_round.get("prose") or "")
    sand_prose = str(sand_round.get("prose") or "")
    base_keys = {(f.get("index"), f.get("seed")) for f in base_forks}
    new_forks = [copy.deepcopy(f) for f in sand_forks if (f.get("index"), f.get("seed")) not in base_keys]
    if not new_forks:
        return live_forks
    # If live text is untouched, use the generated prose/forks verbatim.
    if live_prose == base_prose and live_forks == base_forks:
        return copy.deepcopy(sand_forks)
    next_index = max([int(f.get("index") or 0) for f in live_forks] + [len(live_forks)]) + 1
    prose = live_prose.rstrip()
    total = _chars(prose)
    for fork in new_forks:
        fork = dict(fork)
        fork["index"] = next_index
        next_index += 1
        fork["words_added"] = _chars(fork.get("prose"))
        total += fork["words_added"]
        fork["words_total"] = total
        live_forks.append(fork)
        segment = str(fork.get("prose") or "").strip()
        if segment:
            prose = (prose + "\n\n" + segment).strip("\n") if prose else segment
    return live_forks


def _merge_round(base_round: dict[str, Any] | None, live_round: dict[str, Any] | None, sand_round: dict[str, Any] | None) -> dict[str, Any]:
    if live_round is None:
        return copy.deepcopy(sand_round or {})
    if base_round is None:
        return copy.deepcopy(live_round)
    if sand_round is None:
        return copy.deepcopy(live_round)
    if live_round == base_round:
        return copy.deepcopy(sand_round)
    if sand_round == base_round:
        return copy.deepcopy(live_round)
    merged = copy.deepcopy(live_round)
    merged_forks = _merge_forks(base_round, live_round, sand_round)
    merged["forks"] = merged_forks
    new_forks = [f for f in merged_forks if (f.get("index"), f.get("seed")) not in {(x.get("index"), x.get("seed")) for x in _forks(base_round)}]
    # Fields generated on an existing round: take generated values unless author changed that field.
    for key, sand_value in sand_round.items():
        if key in ("prose", "word_count", "forks"):
            continue
        if sand_value == base_round.get(key):
            continue
        if live_round.get(key) == base_round.get(key):
            merged[key] = copy.deepcopy(sand_value)
    # Rebuild the manuscript text if the author edited prose / forks while a fork was generated.
    live_prose = str(live_round.get("prose") or "")
    base_prose = str(base_round.get("prose") or "")
    live_forks = _forks(live_round)
    base_forks = _forks(base_round)
    if new_forks and (live_prose != base_prose or live_forks != base_forks):
        prose = live_prose.rstrip()
        total = _chars(prose)
        for fork in new_forks:
            segment = str(fork.get("prose") or "").strip()
            if segment:
                prose = (prose + "\n\n" + segment).strip("\n") if prose else segment
            total += _chars(fork.get("prose"))
            fork["words_added"] = _chars(fork.get("prose"))
            fork["words_total"] = total
        merged["prose"] = prose
        merged["word_count"] = _chars(prose)
        merged["forks"] = merged_forks
        merged.pop("manual_edit", None) if not live_round.get("manual_edit") else None
        if live_round.get("manual_edit"):
            merged["manual_edit"] = True
            merged["edited_at"] = live_round.get("edited_at")
    elif live_prose == base_prose and live_forks == base_forks:
        merged["prose"] = sand_round.get("prose", live_prose)
        merged["word_count"] = sand_round.get("word_count", _chars(merged["prose"]))
    return merged


def merge_state(base: dict[str, Any], live: dict[str, Any], sandbox: dict[str, Any], live_character_names: list[str] | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    """Three-way merge of state.json (base snapshot → live edits + generated result)."""
    base = base if isinstance(base, dict) else {}
    live = live if isinstance(live, dict) else {}
    sandbox = sandbox if isinstance(sandbox, dict) else {}
    report: dict[str, Any] = {"rounds_live_edits": 0, "rounds_generated": 0, "relations_delta": 0, "conflicts": []}
    merged = copy.deepcopy(live)

    # rounds: merge each chapter; append new generated chapters.
    base_by = {_round_key(r): r for r in base.get("rounds", []) if isinstance(r, dict)}
    live_by = {_round_key(r): r for r in live.get("rounds", []) if isinstance(r, dict)}
    sand_by = {_round_key(r): r for r in sandbox.get("rounds", []) if isinstance(r, dict)}
    order: list[int] = [_round_key(r) for r in live.get("rounds", []) if isinstance(r, dict)]
    for round_no in [_round_key(r) for r in sandbox.get("rounds", []) if isinstance(r, dict)]:
        if round_no not in order:
            order.append(round_no)
    merged_rounds: list[dict[str, Any]] = []
    for round_no in order:
        b = base_by.get(round_no)
        l = live_by.get(round_no)
        s = sand_by.get(round_no)
        if l is None and s is None:
            continue
        if s is not None and (b is None or (l is not None and s != b and l == b)):
            pass
        if s is not None and round_no not in base_by:
            report["rounds_generated"] += 1
        resulted = _merge_round(b, l, s)
        if l is not None and s is not None and l != b and resulted != s:
            report["rounds_live_edits"] += 1
        merged_rounds.append(resulted)
    merged["rounds"] = merged_rounds

    # relations: generated updates are deltas on top of the live (possibly manually edited) values.
    live_rows = live.get("relations") if isinstance(live.get("relations"), list) else []
    base_rows = {(r.get("a"), r.get("b")): r for r in (base.get("relations") or []) if isinstance(r, dict)}
    sand_rows = {(r.get("a"), r.get("b")): r for r in (sandbox.get("relations") or []) if isinstance(r, dict)}
    names = set(live_character_names) if live_character_names is not None else None
    if live.get("relations") == base.get("relations"):
        merged["relations"] = copy.deepcopy(sandbox.get("relations") or live_rows)
    else:
        out_rows: list[dict[str, Any]] = []
        for row in copy.deepcopy(live_rows):
            key = (row.get("a"), row.get("b"))
            if names is not None and (row.get("a") not in names or row.get("b") not in names):
                continue
            sand_row = sand_rows.get(key)
            base_row = base_rows.get(key) or {}
            if sand_row:
                for dim in ("trust", "affinity", "tension"):
                    delta = int(sand_row.get(dim, 0) or 0) - int(base_row.get(dim, 0) or 0)
                    if delta:
                        row[dim] = max(-100, min(100, int(row.get(dim, 0) or 0) + delta))
                        report["relations_delta"] += 1
            out_rows.append(row)
        merged["relations"] = out_rows
    # relationship history: append newly generated entries to the live list.
    if "relation_history" in sandbox or "relation_history" in live:
        merged["relation_history"] = _dedupe_append(base.get("relation_history"), live.get("relation_history"), sandbox.get("relation_history"))
    # edit history: keep both manual and generated records (manual edits happen only in live).
    if "edit_history" in live or "edit_history" in base or "edit_history" in sandbox:
        merged["edit_history"] = _dedupe_append(base.get("edit_history"), live.get("edit_history"), sandbox.get("edit_history"))
        # base entries are not new; only append live + sandbox
        if not live.get("edit_history") and sandbox.get("edit_history"):
            merged["edit_history"] = _dedupe_append([], [], sandbox.get("edit_history"))
        elif base.get("edit_history") and live.get("edit_history"):
            merged["edit_history"] = _dedupe_append(base.get("edit_history"), live.get("edit_history"), sandbox.get("edit_history"))

    # all other top-level keys
    for key in set(base) | set(live) | set(sandbox):
        if key in ("rounds", "relations", "relation_history", "edit_history"):
            continue
        b = base.get(key)
        l = live.get(key)
        s = sandbox.get(key)
        if l == b:
            merged[key] = copy.deepcopy(s)
        elif s == b:
            merged[key] = copy.deepcopy(l)
        elif isinstance(merged.get(key), dict) and isinstance(l, dict) and isinstance(s, dict) and isinstance(b, dict):
            # dictionary owned partly by generation (timings, round_wall, descriptions): merge keys three-way.
            combined = copy.deepcopy(l)
            for sub_key in set(b) | set(l) | set(s):
                sb, sl, ss = b.get(sub_key), l.get(sub_key), s.get(sub_key)
                if sl == sb:
                    if ss is None:
                        combined.pop(sub_key, None)
                    else:
                        combined[sub_key] = copy.deepcopy(ss)
                else:
                    combined[sub_key] = copy.deepcopy(sl)
            merged[key] = combined
        else:
            # generation-owned scalar/list; generated change wins over stale live copy.
            merged[key] = copy.deepcopy(s)
    return merged, report


def merge_memory(base_chunks: list[dict[str, Any]], live_chunks: list[dict[str, Any]], sandbox_chunks: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Three-way per-chunk merge of memory_vectors.json chunks (by id)."""
    def index(chunks: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        return {str(c.get("id") or ""): c for c in (chunks or []) if isinstance(c, dict)}
    base, live, sand = index(base_chunks), index(live_chunks), index(sandbox_chunks)
    order: list[str] = list(live.keys())
    for cid in sand.keys():
        if cid not in order:
            order.append(cid)
    out: list[dict[str, Any]] = []
    report = {"added": 0, "updated": 0, "kept_live": 0, "removed": 0}
    for cid in order:
        b, l, s = base.get(cid), live.get(cid), sand.get(cid)
        if l == b:
            # live untouched: take generated result (which may be absent → removed)
            if s is not None:
                out.append(copy.deepcopy(s))
                if cid not in base:
                    report["added"] += 1
                elif s != b:
                    report["updated"] += 1
            elif b is not None:
                report["removed"] += 1
        elif s == b:
            if l is not None:
                out.append(copy.deepcopy(l))
        else:
            # both changed: manual/live chunk wins
            if l is not None:
                out.append(copy.deepcopy(l))
                report["kept_live"] += 1
    return out, report


def merge_shorthand(base: dict[str, Any], live: dict[str, Any], sandbox: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Merge shorthand ledger: manual edits win on touched fields, generated AR/events still accumulate."""
    base = base if isinstance(base.get("roster"), list) and base else {}
    live = live if isinstance(live.get("roster"), list) and live else {}
    sandbox = sandbox if isinstance(sandbox.get("roster"), list) and sandbox else {}
    report: dict[str, Any] = {"mode": "copy", "live_values_kept": 0, "events_applied": 0, "pending_added": 0}
    if not live or live == base:
        return copy.deepcopy(sandbox), report
    if not sandbox:
        return copy.deepcopy(live), report
    report["mode"] = "merge"
    merged = copy.deepcopy(live)

    # roster / code map: keep live if the author changed characters while generating.
    if live.get("roster") != base.get("roster"):
        merged["roster"] = copy.deepcopy(live.get("roster"))
        merged["code_by_name"] = copy.deepcopy(live.get("code_by_name"))
    elif sandbox.get("roster") is not None:
        merged["roster"] = copy.deepcopy(sandbox.get("roster"))
        merged["code_by_name"] = copy.deepcopy(sandbox.get("code_by_name"))

    # symmetric P/H/C
    for key in set(base.get("symmetric") or {}) | set(live.get("symmetric") or {}) | set(sandbox.get("symmetric") or {}):
        b = (base.get("symmetric") or {}).get(key) or {}
        l = (live.get("symmetric") or {}).get(key) or {}
        s = (sandbox.get("symmetric") or {}).get(key) or {}
        entry = merged.setdefault("symmetric", {}).setdefault(key, {"P": 0, "H": 0, "C": 0})
        for code in ("P", "H", "C"):
            if int(l.get(code, 0) or 0) == int(b.get(code, 0) or 0):
                entry[code] = int(s.get(code, l.get(code, 0)) or 0)
            else:
                entry[code] = int(l.get(code, 0) or 0)
                if int(s.get(code, 0) or 0) != int(b.get(code, 0) or 0):
                    report["live_values_kept"] += 1

    # directed T / D / K / R
    for key in set(base.get("directed") or {}) | set(live.get("directed") or {}) | set(sandbox.get("directed") or {}):
        b = (base.get("directed") or {}).get(key) or {}
        l = (live.get("directed") or {}).get(key) or {}
        s = (sandbox.get("directed") or {}).get(key) or {}
        entry = merged.setdefault("directed", {}).setdefault(key, {"from": l.get("from") or s.get("from"), "to": l.get("to") or s.get("to"), "T": 0, "D": 0, "K": 0, "R": 0, "killed": False, "kill_round": None, "R_count": 0})
        for field in ("from", "to"):
            if l.get(field) or s.get(field):
                entry[field] = l.get(field) or s.get(field)
        # T: unchanged live takes AR/event result; manually edited live keeps its value.
        if int(l.get("T", 0) or 0) == int(b.get("T", 0) or 0):
            entry["T"] = int(s.get("T", l.get("T", 0)) or 0)
        else:
            entry["T"] = int(l.get("T", 0) or 0)
            if int(s.get("T", 0) or 0) != int(b.get("T", 0) or 0):
                report["live_values_kept"] += 1
        # D / R accumulate: add the generated delta on top of live value (manual & generated both survive).
        for code in ("D", "R"):
            delta = int(s.get(code, 0) or 0) - int(b.get(code, 0) or 0)
            entry[code] = _clamp(int(l.get(code, 0) or 0) + delta)
        for list_key in ("D_events", "R_events"):
            b_list = b.get(list_key) or []
            l_list = l.get(list_key) or []
            s_list = s.get(list_key) or []
            entry[list_key] = copy.deepcopy(l_list) + [copy.deepcopy(x) for x in s_list[len(b_list):] if x not in l_list]
        entry["R_count"] = int(l.get("R_count", 0) or 0) + (int(s.get("R_count", 0) or 0) - int(b.get("R_count", 0) or 0))
        # K one-shot
        if s.get("killed") and not b.get("killed"):
            entry["killed"] = True
            entry["K"] = 100
            entry["kill_round"] = s.get("kill_round")
            if "kill_fork" in s:
                entry["kill_fork"] = s.get("kill_fork")
        elif l.get("killed"):
            entry["killed"] = True
            entry["K"] = int(l.get("K", 100) or 100)
            entry["kill_round"] = l.get("kill_round")
            if "kill_fork" in l:
                entry["kill_fork"] = l.get("kill_fork")
        elif not b.get("killed"):
            entry["killed"] = bool(l.get("killed", False))
            entry["kill_round"] = l.get("kill_round")

    # events_log: append generated new entries not yet logged live
    base_log = base.get("events_log") or []
    live_log = list(live.get("events_log") or [])
    sand_log = sandbox.get("events_log") or []
    fingerprints = {json.dumps(x, ensure_ascii=False, sort_keys=True) for x in live_log}
    for item in sand_log[len(base_log):] if len(sand_log) >= len(base_log) else sand_log:
        fp = json.dumps(item, ensure_ascii=False, sort_keys=True)
        if fp not in fingerprints:
            live_log.append(copy.deepcopy(item))
            fingerprints.add(fp)
            report["events_applied"] += 1
    merged["events_log"] = live_log

    # pending events: remove baseline events consumed by generation; keep newly queued live events.
    base_pending = base.get("pending_events") or []
    sand_pending = sandbox.get("pending_events") or []
    consumed: list[dict[str, Any]] = []
    for event in base_pending:
        if not any(event == item for item in sand_pending):
            consumed.append(event)
    remaining = [copy.deepcopy(e) for e in (live.get("pending_events") or [])]
    for event in consumed:
        if event in remaining:
            remaining.remove(event)
        else:
            # Author replaced/edited pending events during generation: generated result already applied the old ones.
            pass
    # keep any pending generated in sandbox that live doesn't know about
    for event in sand_pending:
        if event not in (base.get("pending_events") or []) and event not in remaining:
            remaining.append(copy.deepcopy(event))
            report["pending_added"] += 1
    merged["pending_events"] = remaining

    # bindings: generated chapter entry is recorded; manual overrides made during generation stay in force.
    base_bind = base.get("bindings") or {}
    live_bind = live.get("bindings") or {}
    sand_bind = sandbox.get("bindings") or {}
    merged_bind = copy.deepcopy(live_bind)
    live_manual = (live_bind.get("current") or {}, bool(live_bind.get("manual_override")))
    base_manual = (base_bind.get("current") or {}, bool(base_bind.get("manual_override")))
    sand_manual = (sand_bind.get("current") or {}, bool(sand_bind.get("manual_override")))
    if live_manual == base_manual:
        merged_bind["current"] = copy.deepcopy(sand_manual[0])
        merged_bind["manual_override"] = sand_manual[1]
    else:
        merged_bind["current"] = copy.deepcopy(live_manual[0])
        merged_bind["manual_override"] = live_manual[1]
    merged_bc = copy.deepcopy(live_bind.get("by_chapter") or {})
    base_bc = base_bind.get("by_chapter") or {}
    live_bc = live_bind.get("by_chapter") or {}
    for chapter_key, entry in (sand_bind.get("by_chapter") or {}).items():
        if chapter_key not in base_bc or live_bc.get(chapter_key) == base_bc.get(chapter_key):
            merged_bc[chapter_key] = copy.deepcopy(entry)
    merged_bind["by_chapter"] = merged_bc
    merged["bindings"] = merged_bind

    # history / AR history append generated entries; word clock advances by generated delta.
    merged["history"] = _dedupe_append(base.get("history"), live.get("history"), sandbox.get("history"))
    base_ar = base.get("ar") or {}
    live_ar = live.get("ar") or {}
    sand_ar = sandbox.get("ar") or {}
    merged_ar = copy.deepcopy(live_ar)
    merged_ar["history"] = _dedupe_append(base_ar.get("history"), live_ar.get("history"), sand_ar.get("history"))
    if live_ar.get("last_total_words") == base_ar.get("last_total_words"):
        merged_ar["last_total_words"] = sand_ar.get("last_total_words", live_ar.get("last_total_words", 0))
        merged_ar["last_round"] = sand_ar.get("last_round", live_ar.get("last_round", 0))
        merged_ar["last_updated_at"] = sand_ar.get("last_updated_at", live_ar.get("last_updated_at"))
    else:
        delta_words = int(sand_ar.get("last_total_words", 0) or 0) - int(base_ar.get("last_total_words", 0) or 0)
        merged_ar["last_total_words"] = int(live_ar.get("last_total_words", 0) or 0) + max(0, delta_words)
        merged_ar["last_round"] = max(int(live_ar.get("last_round", 0) or 0), int(sand_ar.get("last_round", 0) or 0))
    merged["ar"] = merged_ar
    # T's semantic-beat history is generated-only evidence; merge it alongside
    # the word-clock AR history without replaying live/manual edits.
    base_sb, live_sb, sand_sb = base.get("semantic_beats") or {}, live.get("semantic_beats") or {}, sandbox.get("semantic_beats") or {}
    merged_sb = copy.deepcopy(live_sb)
    merged_sb["history"] = _dedupe_append(base_sb.get("history"), live_sb.get("history"), sand_sb.get("history"))
    merged_sb["consumed_history"] = sorted(set(str(x) for x in (base_sb.get("consumed_history") or []) + (live_sb.get("consumed_history") or []) + (sand_sb.get("consumed_history") or [])))[-2000:]
    merged_sb["last_round"] = max(int(live_sb.get("last_round") or 0), int(sand_sb.get("last_round") or 0))
    merged_sb["last_updated_at"] = sand_sb.get("last_updated_at") or live_sb.get("last_updated_at")
    merged["semantic_beats"] = merged_sb
    merged["updated_at"] = sandbox.get("updated_at") or live.get("updated_at")
    return merged, report


def merge_trace(base_text: str, live_text: str, sandbox_text: str) -> str:
    """Append trace lines produced by generation; keep manually appended/changed lines."""
    if live_text == base_text:
        return sandbox_text
    base_lines = base_text.splitlines()
    sand_lines = sandbox_text.splitlines()
    new_lines = sand_lines[len(base_lines):] if len(sand_lines) >= len(base_lines) and sand_lines[:len(base_lines)] == base_lines else [line for line in sand_lines if line and line not in set(base_lines)]
    out = live_text
    if out and not out.endswith("\n"):
        out += "\n"
    for line in new_lines:
        if line and line not in set(live_text.splitlines()):
            out += line + "\n"
    return out


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 256), b""):
            digest.update(block)
    return digest.hexdigest()


def hash_tree(root: Path, exclude: set[str] | None = None) -> dict[str, str]:
    """Hash regular files under root as posix relative paths; skip transient logs/caches."""
    root = Path(root)
    excluded = exclude or set()
    out: dict[str, str] = {}
    if not root.is_dir():
        return out
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        if rel in excluded or rel.endswith((".log", ".pyc")) or "__pycache__" in rel.split("/"):
            continue
        try:
            out[rel] = sha256_file(path)
        except OSError:
            continue
    return out
