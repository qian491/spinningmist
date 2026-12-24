"""Transparent, reproducible randomness. Every roll is recorded for the author."""

from __future__ import annotations

import random
from typing import Any

from .config import Character


def round_rng(seed: int, round_number: int) -> random.Random:
    """Each chapter gets its own deterministic stream derived from (seed, chapter)."""
    return random.Random(f"{seed}:{round_number}")


def fork_rng(seed: int, round_number: int, fork_index: int) -> random.Random:
    """Deterministic stream for an in-chapter plot fork: (seed, chapter, fork index)."""
    return random.Random(f"{seed}:{round_number}:fork:{fork_index}")


def draw_event(
    rng: random.Random,
    deck: list[dict[str, Any]],
    category_override: int | None = None,
    card_override: int | None = None,
) -> tuple[str, str, list[dict[str, Any]]]:
    manual_category = category_override is not None
    if manual_category:
        if isinstance(category_override, bool) or not isinstance(category_override, int) or not (1 <= category_override <= len(deck)):
            raise ValueError(f"事件类别骰面必须是 1 到 {len(deck)} 之间的整数")
        category_index = category_override - 1
    else:
        category_index = rng.randint(1, len(deck)) - 1
    category = deck[category_index]
    manual_card = card_override is not None
    if manual_card:
        if isinstance(card_override, bool) or not isinstance(card_override, int) or not (1 <= card_override <= len(category["events"])):
            raise ValueError(f"事件卡骰面必须是 1 到 {len(category['events'])} 之间的整数（当前类别：{category['name']}）")
        event_index = card_override - 1
    else:
        event_index = rng.randint(1, len(category["events"])) - 1
    event_text = category["events"][event_index]
    rolls = [
        {
            "kind": "event_category",
            "label": "事件类别",
            "notation": f"1d{len(deck)}",
            "roll": category_index + 1,
            "result": category["name"],
            "manual": manual_category,
        },
        {
            "kind": "event_card",
            "label": "事件卡",
            "notation": f"1d{len(category['events'])}",
            "roll": event_index + 1,
            "result": event_text,
            "manual": manual_card,
        },
    ]
    return category["name"], event_text, rolls


def roll_outcome(
    rng: random.Random, outcomes: list[dict[str, Any]], override: int | None = None
) -> tuple[dict[str, Any], dict[str, Any]]:
    manual = override is not None
    if manual:
        if isinstance(override, bool) or not isinstance(override, int) or not (1 <= override <= 6):
            raise ValueError("结局骰点数必须是 1 到 6 之间的整数")
        roll = override
    else:
        roll = rng.randint(1, 6)
    chosen = next(item for item in outcomes if item["min"] <= roll <= item["max"])
    result = {"roll": roll, "name": chosen["name"], "description": chosen["description"]}
    log = {
        "kind": "outcome",
        "label": "结局骰",
        "notation": "1d6",
        "roll": roll,
        "result": chosen["name"],
        "description": chosen["description"],
        "manual": manual,
    }
    return result, log


def pick_cast(
    rng: random.Random,
    characters: list[Character],
    count: int,
    required: list[str] | None = None,
) -> tuple[list[Character], list[dict[str, Any]]]:
    """Pick on-stage characters: event-mentioned names first, then weighted random seats.

    Required characters are the ones explicitly named by the drawn event card. Putting
    them on stage before the random seats keeps event cards and the cast consistent.
    Every random seat draws one recorded ticket; required seats are recorded as well.
    """
    limit = min(count, len(characters))
    required_set = set(required or [])
    forced = [character for character in characters if character.name in required_set][:limit]
    forced_names = {character.name for character in forced}
    pool = [character for character in characters if character.name not in forced_names]
    picked: list[Character] = list(forced)
    logs: list[dict[str, Any]] = [
        {
            "kind": "cast",
            "label": "出场角色（事件卡点名）",
            "notation": "事件点名",
            "roll": None,
            "forced": True,
            "result": character.name,
        }
        for character in forced
    ]
    for seat in range(len(forced), limit):
        total = sum(character.spotlight for character in pool)
        ticket = rng.random() * total
        cursor = 0.0
        chosen_index = len(pool) - 1
        for index, character in enumerate(pool):
            cursor += character.spotlight
            if ticket < cursor:
                chosen_index = index
                break
        candidate_names = [character.name for character in pool]
        character = pool.pop(chosen_index)
        picked.append(character)
        logs.append(
            {
                "kind": "cast",
                "label": f"出场角色（随机第 {seat + 1} 席）",
                "notation": "加权抽取",
                "roll": round(ticket, 4),
                "total_weight": round(total, 4),
                "candidates": candidate_names,
                "weights": {item.name: item.spotlight for item in characters if item.name in candidate_names},
                "forced": False,
                "result": character.name,
            }
        )
    return picked, logs


def choose_branch(
    rng: random.Random, options: list[str], override: int | None = None
) -> tuple[int, str, dict[str, Any]]:
    manual = override is not None
    if manual:
        if isinstance(override, bool) or not isinstance(override, int) or not (1 <= override <= len(options)):
            raise ValueError(f"剧情分支点数必须是 1 到 {len(options)} 之间的整数")
        index = override
    else:
        index = rng.randint(1, len(options))
    direction = options[index - 1]
    log = {
        "kind": "branch",
        "label": "剧情分支",
        "notation": f"1d{len(options)}",
        "roll": index,
        "result": direction,
        "manual": manual,
    }
    return index, direction, log
