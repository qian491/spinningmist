"""Project files, defaults and validation. Standard library only."""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import tempfile
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


class ConfigError(ValueError):
    """A user-facing configuration problem."""


DEFAULT_OUTCOMES: list[dict[str, Any]] = [
    {
        "min": 1,
        "max": 2,
        "name": "得手留痕",
        "description": "角色达成眼前的小目标，但付出代价、留下把柄或引来更麻烦的注视。",
    },
    {
        "min": 3,
        "max": 4,
        "name": "意外岔路",
        "description": "计划被打断或出现新变数，把众人推向没预料到的方向。",
    },
    {
        "min": 5,
        "max": 6,
        "name": "局势升温",
        "description": "有人取得明显进展或占得先机，但冲突公开化或逼近临界点。",
    },
]

DEFAULT_STYLE: dict[str, Any] = {
    "pov": "第三人称限知",
    "prose": "克制、具体、有画面感，重视动作、神态与潜台词。",
    "avoid": ["空洞的形容词堆砌", "大段总结性说明", "现代网络流行语"],
}

SHORTHAND_NAME_ABBREVIATION_RULE = "姓名拼音首字母；首字母冲突顺延到下一个未用字母；26 个单字母用完后用 AA、AB、AC…；已有角色代号保持稳定"
SHORTHAND_NAME_ABBREVIATION_SOURCE = "shorthand.json"
CHARACTERS_DIR_NAME = "characters"
CHARACTER_CARD_FILENAME = "character.json"
CHARACTER_CARD_INDEX_FILENAME = "index.json"

DEFAULT_SETTINGS: dict[str, Any] = {
    "llm": {
        # Portable engine default: bundled llama.cpp owns the engine path.
        # Model/context defaults below stay compatible with older projects that
        # rely on DEFAULT_SETTINGS for fields missing from their settings.json.
        # Any OpenAI-compatible server also works: point base_url there and set auto_start=false.
        "base_url": "http://127.0.0.1:18090/v1",
        "model": "llama31-8b",
        "mode": "chat",
        "auto_start": True,
        "engine_path": r"../../engine/cpu/llama-server.exe",
        "model_path": r"D:\DeepSeek\models\Llama-3.1-8B-Instruct-Q4_K_M.gguf",
        "server": {
            "threads": 8,
            "ctx_size": 8192,
            "parallel": 1,
            "startup_timeout_seconds": 150,
            "extra_args": ["--no-webui", "--no-warmup", "--log-colors", "off"],
        },
        "api_key": "",
        "api_key_env": "LLAMA_API_KEY",
        "temperature": 0.7,
        "top_p": 0.9,
        "top_k": 40,
        "min_p": 0.05,
        "repeat_penalty": 1.12,
        "timeout_seconds": 420,
        "max_retries": 1,
        "extra_body": {},
        "prompt_format": "chatml",
        "max_tokens": {
            "director": 420,
            "actor": 400,
            "narrator": 950,
            "summary": 320,
            "description": 300,
            "relations": 360,
            "reviewer": 1600,
            "comic": 4096,
        },
    },
    "generation": {
        "options_count": 3,
        "actors_per_round": 2,
        "recent_rounds": 2,
        "words_per_round": 360,
        "chapter_target_chars": 2000,
        "dialogue_per_actor": 130,
        "description_chars": 90,
        "summary_max_chars": 220,
        "history_chars": 2200,
        "review_retries": 1,
    },
    "embedding": {
        "enabled": True,
        "base_url": "http://127.0.0.1:18092/v1",
        "model": "bge-m3",
        "engine_path": r"../../engine/cpu/llama-server.exe",
        "model_path": r"D:\DeepSeek\models\bge-m3-Q8_0.gguf",
        "auto_start": True,
        "api_key": "",
        "api_key_env": "LLAMA_EMBEDDING_API_KEY",
        "timeout_seconds": 120,
        "batch_size": 16,
        "startup_timeout_seconds": 90,
        "threads": 8,
        "ctx_size": 8192,
        "pooling": "cls",
    },
    "features": {
        "relations": True,
        "relations_llm": True,
        "memory": True,
        "memory_top_k": 3,
        "relationship_max_delta": 12,
        "independent_review": True,
    },
    "routing": {
        "director": "primary",
        "actor": "primary",
        "narrator": "primary",
        "description": "primary",
        "summary": "primary",
        "relations": "primary",
        "inspector": "primary",
        "reviewer": "auto",
        "comic": "primary",
        "actors": {},
    },
    "providers": {},
    "shorthand": {
        "name_abbreviation_rule": SHORTHAND_NAME_ABBREVIATION_RULE,
        "name_abbreviation_source": SHORTHAND_NAME_ABBREVIATION_SOURCE,
        "use_name_abbreviations_in_console": True,
    },
}


def _merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def read_json(path: Path) -> Any:
    if not path.exists():
        raise ConfigError(f"找不到文件：{path}")
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise ConfigError(
            f"{path.name} 不是合法 JSON（第 {exc.lineno} 行第 {exc.colno} 列）：{exc.msg}"
        ) from exc
    except OSError as exc:
        raise ConfigError(f"读取 {path} 失败：{exc}") from exc


def _text(value: Any, default: str = "") -> str:
    if value is None:
        return default
    if isinstance(value, (list, tuple)):
        return "；".join(str(item).strip() for item in value if str(item).strip())
    return str(value).strip()


def _text_list(value: Any, field_name: str) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if isinstance(value, list):
        result = [_text(item) for item in value]
        if any(not item for item in result):
            raise ConfigError(f"{field_name} 里不能有空条目")
        return result
    raise ConfigError(f"{field_name} 应该是字符串列表")


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


@dataclass
class Project:
    title: str
    premise: str
    setting: str
    era: str
    tone: str
    opening: str
    locations: list[str] = field(default_factory=list)
    factions: list[str] = field(default_factory=list)
    rules: list[str] = field(default_factory=list)
    themes: list[str] = field(default_factory=list)
    style: dict[str, Any] = field(default_factory=lambda: copy.deepcopy(DEFAULT_STYLE))
    seed: int = 20261224
    deck: list[dict[str, Any]] = field(default_factory=list)
    outcomes: list[dict[str, Any]] = field(default_factory=lambda: copy.deepcopy(DEFAULT_OUTCOMES))


@dataclass
class Character:
    name: str
    role: str
    gender: str = ""
    age: str = ""
    appearance: str = ""
    personality: str = ""
    voice: str = ""
    goal: str = ""
    fear: str = ""
    secret: str = ""
    relationships: str = ""
    spotlight: float = 1.0


def _safe_character_dirname(name: str, used: set[str]) -> str:
    """Return a Windows-safe directory name that still looks like the role name."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(name)).strip().rstrip(". ")
    if not cleaned:
        cleaned = "character"
    if cleaned.upper() in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}:
        cleaned = "_" + cleaned
    candidate = cleaned
    suffix = 2
    while candidate.lower() in used:
        candidate = f"{cleaned}-{suffix}"
        suffix += 1
    used.add(candidate.lower())
    return candidate


def list_character_card_paths(project_dir: Path) -> list[Path]:
    """Return one ``characters/<角色名>/character.json`` path per active role.

    The optional characters/index.json only fixes ordering. Unlisted folders that
    contain a character.json are appended so manually added cards are not lost.
    """
    project_dir = Path(project_dir)
    folder = project_dir / CHARACTERS_DIR_NAME
    if not folder.is_dir():
        return []
    available: dict[str, Path] = {}
    for child in folder.iterdir():
        if child.is_dir():
            card_path = child / CHARACTER_CARD_FILENAME
            if card_path.is_file():
                available[child.name] = card_path
    if not available:
        return []
    ordered: list[Path] = []
    seen: set[str] = set()
    index_path = folder / CHARACTER_CARD_INDEX_FILENAME
    if index_path.is_file():
        index = read_json(index_path)
        if not isinstance(index, dict):
            raise ConfigError("characters/index.json 顶层应该是一个 JSON 对象")
        entries = index.get("cards")
        if isinstance(entries, list):
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                dirname = str(entry.get("dir") or entry.get("name") or "").strip()
                card_path = available.get(dirname)
                if card_path is None and index.get("version") == 2:
                    raise ConfigError(f"角色单卡缺失：characters/{dirname}/{CHARACTER_CARD_FILENAME}")
                if card_path is not None and dirname not in seen:
                    ordered.append(card_path)
                    seen.add(dirname)
    for dirname in sorted(available, key=str.lower):
        if dirname not in seen:
            ordered.append(available[dirname])
            seen.add(dirname)
    return ordered


def has_character_cards(project_dir: Path) -> bool:
    return bool(list_character_card_paths(Path(project_dir)))


def character_cards_signature(project_dir: Path) -> tuple[tuple[str, int, int], ...]:
    """Cheap change fingerprint for direct edits to the per-role character.json files."""
    project_dir = Path(project_dir)
    result = []
    for path in list_character_card_paths(project_dir):
        try:
            stat = path.stat()
            result.append((path.relative_to(project_dir).as_posix(), stat.st_mtime_ns, stat.st_size))
        except OSError:
            continue
    return tuple(result)


def load_character_card_payloads(project_dir: Path) -> list[Any]:
    """Read the per-role single cards, falling back to legacy characters.json."""
    project_dir = Path(project_dir)
    paths = list_character_card_paths(project_dir)
    if paths:
        return [read_json(path) for path in paths]
    return read_json(project_dir / "characters.json")


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def write_character_cards(project_dir: Path, raw_cast: list[Any]) -> None:
    """Write one native Spinning Mist card per role and keep characters.json as a mirror.

    Layout: characters/<safe role name>/character.json plus characters/index.json.
    The aggregate characters.json is regenerated for compatibility with older
    tools/editors, but generation reads the individual files.
    """
    project_dir = Path(project_dir)
    if not isinstance(raw_cast, list) or not raw_cast:
        raise ConfigError("角色卡列表应该是非空列表，每个元素是一张角色卡")
    seen_names: set[str] = set()
    used_dirs: set[str] = set()
    index_cards: list[dict[str, Any]] = []
    stage = Path(tempfile.mkdtemp(prefix=".characters-new-", dir=str(project_dir)))
    folder = project_dir / CHARACTERS_DIR_NAME
    backup: Path | None = None
    installed = False
    aggregate_path = project_dir / "characters.json"
    old_aggregate = aggregate_path.read_text(encoding="utf-8") if aggregate_path.is_file() else None
    try:
        for order, item in enumerate(raw_cast, 1):
            if not isinstance(item, dict):
                raise ConfigError(f"角色卡列表第 {order} 项应该是 JSON 对象")
            name = _text(item.get("name"))
            if not name:
                raise ConfigError(f"角色卡列表第 {order} 项需要 name 和 role")
            if name in seen_names:
                raise ConfigError(f"角色名重复：{name}")
            seen_names.add(name)
            dirname = _safe_character_dirname(name, used_dirs)
            card_dir = stage / dirname
            card_dir.mkdir(parents=True, exist_ok=False)
            (card_dir / CHARACTER_CARD_FILENAME).write_text(
                json.dumps(item, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
            )
            index_cards.append(
                {"order": order, "name": name, "dir": dirname, "file": f"{dirname}/{CHARACTER_CARD_FILENAME}"}
            )
        (stage / CHARACTER_CARD_INDEX_FILENAME).write_text(
            json.dumps(
                {
                    "version": 2,
                    "layout": "characters/<角色名>/character.json",
                    "count": len(index_cards),
                    "cards": index_cards,
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
            newline="\n",
        )
        # Stage is complete; swap it into place and refresh the aggregate mirror.
        if folder.exists():
            backup = project_dir / f".characters-old-{uuid.uuid4().hex}"
            folder.rename(backup)
        stage.rename(folder)
        installed = True
        _atomic_write_text(aggregate_path, json.dumps(raw_cast, ensure_ascii=False, indent=2) + "\n")
    except Exception:
        if installed:
            shutil.rmtree(folder, ignore_errors=True)
        if backup is not None and backup.exists() and not folder.exists():
            backup.rename(folder)
        if old_aggregate is not None:
            _atomic_write_text(aggregate_path, old_aggregate)
        else:
            try:
                aggregate_path.unlink()
            except OSError:
                pass
        shutil.rmtree(stage, ignore_errors=True)
        raise
    else:
        if backup is not None and backup.exists():
            shutil.rmtree(backup, ignore_errors=True)


def ensure_character_cards(project_dir: Path) -> list[Any]:
    """Migrate a project to per-role cards, or repair its aggregate mirror."""
    project_dir = Path(project_dir)
    paths = list_character_card_paths(project_dir)
    if paths:
        raw_cast = [read_json(path) for path in paths]
        aggregate_path = project_dir / "characters.json"
        try:
            aggregate = read_json(aggregate_path) if aggregate_path.is_file() else None
        except Exception:
            aggregate = None
        if aggregate != raw_cast:
            write_character_cards(project_dir, raw_cast)
        return raw_cast
    raw_cast = read_json(project_dir / "characters.json")
    write_character_cards(project_dir, raw_cast)
    return raw_cast


def load_project(project_dir: Path) -> tuple[Project, list[Character]]:
    """Load and validate world.json and the per-role character cards."""
    world_path = project_dir / "world.json"
    raw_world = read_json(world_path)
    if not isinstance(raw_world, dict):
        raise ConfigError("world.json 顶层应该是一个 JSON 对象")

    title = _text(raw_world.get("title"))
    if not title:
        raise ConfigError("world.json 缺少 title（小说标题）")
    setting = _text(raw_world.get("setting"))
    if not setting:
        raise ConfigError("world.json 缺少 setting（世界观/舞台设定）")

    style = _merge(DEFAULT_STYLE, raw_world.get("style") or {})
    if not isinstance(style.get("avoid", []), list):
        style["avoid"] = _text_list(style.get("avoid"), "style.avoid")

    seed = raw_world.get("seed", (raw_world.get("rng") or {}).get("seed", 20261224))
    if not isinstance(seed, int) or isinstance(seed, bool):
        raise ConfigError("world.json 的 rng.seed 必须是整数")

    raw_rng = raw_world.get("rng") or {}
    if not isinstance(raw_rng, dict):
        raise ConfigError("world.json 的 rng 应该是 JSON 对象")
    raw_deck = raw_rng.get("deck")
    if not isinstance(raw_deck, list) or not raw_deck:
        raise ConfigError("world.json 的 rng.deck 至少要有一个事件类别")
    deck: list[dict[str, Any]] = []
    for index, item in enumerate(raw_deck, 1):
        if not isinstance(item, dict):
            raise ConfigError(f"rng.deck 第 {index} 项应该是 JSON 对象")
        name = _text(item.get("name"))
        events = item.get("events")
        if not name:
            raise ConfigError(f"rng.deck 第 {index} 项缺少 name")
        if not isinstance(events, list) or not events:
            raise ConfigError(f"rng.deck 的「{name}」至少需要一张事件卡")
        event_list = [_text(event) for event in events]
        if any(not event for event in event_list):
            raise ConfigError(f"rng.deck 的「{name}」里有空事件卡")
        deck.append({"name": name, "events": event_list})

    raw_outcomes = raw_rng.get("outcomes")
    outcomes: list[dict[str, Any]] = copy.deepcopy(DEFAULT_OUTCOMES)
    if raw_outcomes is not None:
        if not isinstance(raw_outcomes, list) or not raw_outcomes:
            raise ConfigError("rng.outcomes 应该是非空列表")
        outcomes = []
        covered: dict[int, str] = {}
        for index, item in enumerate(raw_outcomes, 1):
            if not isinstance(item, dict):
                raise ConfigError(f"rng.outcomes 第 {index} 项应该是 JSON 对象")
            low, high = item.get("min"), item.get("max")
            if not isinstance(low, int) or not isinstance(high, int) or not (1 <= low <= high <= 6):
                raise ConfigError(f"rng.outcomes 第 {index} 项的 min/max 必须是 1 到 6 之间的整数，且 min ≤ max")
            name = _text(item.get("name"))
            description = _text(item.get("description"))
            if not name or not description:
                raise ConfigError(f"rng.outcomes 第 {index} 项需要 name 和 description")
            for face in range(low, high + 1):
                if face in covered:
                    raise ConfigError(f"rng.outcomes 中骰面 {face} 同时出现在「{covered[face]}」和「{name}」")
                covered[face] = name
            outcomes.append({"min": low, "max": high, "name": name, "description": description})
        missing = [str(face) for face in range(1, 7) if face not in covered]
        if missing:
            raise ConfigError("rng.outcomes 必须覆盖 d6 的全部点数，缺少：" + "、".join(missing))

    project = Project(
        title=title,
        premise=_text(raw_world.get("premise")),
        setting=setting,
        era=_text(raw_world.get("era")),
        tone=_text(raw_world.get("tone")),
        opening=_text(raw_world.get("opening")),
        locations=_text_list(raw_world.get("locations"), "locations"),
        factions=_text_list(raw_world.get("factions"), "factions"),
        rules=_text_list(raw_world.get("rules"), "rules"),
        themes=_text_list(raw_world.get("themes"), "themes"),
        style=style,
        seed=seed,
        deck=deck,
        outcomes=outcomes,
    )

    raw_cast = load_character_card_payloads(Path(project_dir))
    if not isinstance(raw_cast, list) or not raw_cast:
        raise ConfigError("characters.json 应该是非空列表，每个元素是一张角色卡")
    characters: list[Character] = []
    seen: set[str] = set()
    for index, item in enumerate(raw_cast, 1):
        if not isinstance(item, dict):
            raise ConfigError(f"characters.json 第 {index} 项应该是 JSON 对象")
        name = _text(item.get("name"))
        role = _text(item.get("role"))
        if not name or not role:
            raise ConfigError(f"characters.json 第 {index} 项需要 name 和 role")
        if name in seen:
            raise ConfigError(f"角色名重复：{name}")
        seen.add(name)

        raw_relations = item.get("relationships")
        if isinstance(raw_relations, dict):
            relationships = "；".join(
                f"{_text(other)}：{_text(attitude)}" for other, attitude in raw_relations.items() if _text(attitude)
            )
        else:
            relationships = _text(raw_relations)

        raw_spotlight = item.get("spotlight", 1.0)
        if not _is_number(raw_spotlight) or raw_spotlight <= 0:
            raise ConfigError(f"角色「{name}」的 spotlight 必须是正数")

        characters.append(
            Character(
                name=name,
                role=role,
                gender=_text(item.get("gender")),
                age=_text(item.get("age")),
                appearance=_text(item.get("appearance")),
                personality=_text(item.get("personality")),
                voice=_text(item.get("voice")),
                goal=_text(item.get("goal")),
                fear=_text(item.get("fear")),
                secret=_text(item.get("secret")),
                relationships=relationships,
                spotlight=float(raw_spotlight),
            )
        )
    return project, characters


def load_settings(project_dir: Path) -> dict[str, Any]:
    """Load settings.json (optional), merge with defaults and validate."""
    path = project_dir / "settings.json"
    raw: dict[str, Any] = {}
    if path.exists():
        loaded = read_json(path)
        if not isinstance(loaded, dict):
            raise ConfigError("settings.json 顶层应该是一个 JSON 对象")
        raw = loaded
    settings = _merge(DEFAULT_SETTINGS, raw)
    llm = settings["llm"]
    gen = settings["generation"]

    if llm.get("mode") not in ("chat", "completion"):
        raise ConfigError("settings.json 的 llm.mode 只能是 chat 或 completion")
    if not isinstance(llm.get("base_url"), str) or not llm["base_url"].strip():
        raise ConfigError("settings.json 的 llm.base_url 不能为空")
    if llm.get("prompt_format") != "chatml":
        raise ConfigError("目前 completion 模式只内置 chatml 提示格式（llm.prompt_format = chatml）")
    if not isinstance(llm.get("auto_start"), bool):
        raise ConfigError("settings.json 的 llm.auto_start 必须是 true 或 false")
    if not isinstance(llm.get("engine_path"), str) or not isinstance(llm.get("model_path"), str):
        raise ConfigError("settings.json 的 llm.engine_path 和 llm.model_path 必须是字符串")
    server = llm.get("server")
    if not isinstance(server, dict):
        raise ConfigError("settings.json 的 llm.server 应该是 JSON 对象")
    for key, low in (("threads", 1), ("ctx_size", 512), ("parallel", 1), ("startup_timeout_seconds", 5)):
        value = server.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value < low:
            raise ConfigError(f"settings.json 的 llm.server.{key} 必须是不小于 {low} 的整数")
    extra_args = server.get("extra_args", [])
    if not isinstance(extra_args, list) or not all(isinstance(item, str) for item in extra_args):
        raise ConfigError("settings.json 的 llm.server.extra_args 应该是字符串列表")
    for key in ("temperature", "top_p", "top_k", "min_p", "repeat_penalty"):
        if not _is_number(llm.get(key)):
            raise ConfigError(f"settings.json 的 llm.{key} 必须是数字")
    if not _is_number(llm.get("timeout_seconds")) or llm["timeout_seconds"] <= 0:
        raise ConfigError("settings.json 的 llm.timeout_seconds 必须是正数")
    if not isinstance(llm.get("max_retries"), int) or llm["max_retries"] < 0:
        raise ConfigError("settings.json 的 llm.max_retries 必须是非负整数")
    if not isinstance(llm.get("extra_body"), dict):
        raise ConfigError("settings.json 的 llm.extra_body 应该是 JSON 对象")
    for purpose in ("director", "actor", "narrator", "summary", "description", "relations", "reviewer", "comic"):
        value = llm["max_tokens"].get(purpose)
        if not isinstance(value, int) or value <= 0:
            raise ConfigError(f"settings.json 的 llm.max_tokens.{purpose} 必须是正整数")

    limits = {
        "options_count": (1, 8),
        "actors_per_round": (1, 12),
        "recent_rounds": (0, 100),
        "words_per_round": (100, 5000),
        "chapter_target_chars": (50, 50000),
        "dialogue_per_actor": (30, 3000),
        "description_chars": (30, 3000),
        "summary_max_chars": (50, 5000),
        "history_chars": (300, 100000),
        "review_retries": (0, 3),
    }
    for key, (low, high) in limits.items():
        value = gen.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or not (low <= value <= high):
            raise ConfigError(f"settings.json 的 generation.{key} 必须是 {low} 到 {high} 之间的整数")

    embedding = settings["embedding"]
    if not isinstance(embedding.get("enabled"), bool):
        raise ConfigError("settings.json 的 embedding.enabled 必须是 true 或 false")
    for key in ("base_url", "model", "engine_path", "model_path"):
        if not isinstance(embedding.get(key), str) or not embedding[key].strip():
            raise ConfigError(f"settings.json 的 embedding.{key} 必须是非空字符串")
    if not isinstance(embedding.get("auto_start"), bool):
        raise ConfigError("settings.json 的 embedding.auto_start 必须是 true 或 false")
    if not _is_number(embedding.get("timeout_seconds")) or embedding["timeout_seconds"] <= 0:
        raise ConfigError("settings.json 的 embedding.timeout_seconds 必须是正数")
    for key, low in (("batch_size", 1), ("startup_timeout_seconds", 5), ("threads", 1)):
        value = embedding.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value < low:
            raise ConfigError(f"settings.json 的 embedding.{key} 必须是不小于 {low} 的整数")
    emb_ctx = embedding.get("ctx_size")
    if not isinstance(emb_ctx, int) or isinstance(emb_ctx, bool) or not (128 <= emb_ctx <= 131072):
        raise ConfigError("settings.json 的 embedding.ctx_size 必须是 128 到 131072 之间的整数")
    emb_pooling = embedding.get("pooling")
    if emb_pooling not in ("mean", "cls", "last", "rank", "none"):
        raise ConfigError("settings.json 的 embedding.pooling 只能是 mean / cls / last / rank / none")

    features = settings["features"]
    for key in ("relations", "relations_llm", "memory", "independent_review"):
        if not isinstance(features.get(key), bool):
            raise ConfigError(f"settings.json 的 features.{key} 必须是 true 或 false")
    if not isinstance(features.get("memory_top_k"), int) or not (1 <= features["memory_top_k"] <= 20):
        raise ConfigError("settings.json 的 features.memory_top_k 必须是 1 到 20 的整数")
    if not isinstance(features.get("relationship_max_delta"), int) or not (1 <= features["relationship_max_delta"] <= 50):
        raise ConfigError("settings.json 的 features.relationship_max_delta 必须是 1 到 50 的整数")
    routing = settings.get("routing")
    if not isinstance(routing, dict):
        raise ConfigError("settings.json 的 routing 应该是 JSON 对象")
    providers = settings.get("providers")
    if providers is None:
        providers = {}
        settings["providers"] = providers
    if not isinstance(providers, dict):
        raise ConfigError("settings.json 的 providers 应该是 JSON 对象")
    for name, profile in providers.items():
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", name) or name in ("primary", "utility"):
            raise ConfigError("settings.json 的 providers 名称只能使用 1–32 位字母、数字、下划线或短横线，且不能是 primary/utility")
        if not isinstance(profile, dict):
            raise ConfigError(f"settings.json 的 providers.{name} 应该是 JSON 对象")
        for key in ("base_url", "model"):
            if not isinstance(profile.get(key), str) or not profile[key].strip():
                raise ConfigError(f"settings.json 的 providers.{name}.{key} 必须是非空字符串")
        if not re.match(r"^https?://", profile["base_url"].strip()):
            raise ConfigError(f"settings.json 的 providers.{name}.base_url 必须以 http:// 或 https:// 开头")
        if profile.get("mode", "chat") not in ("chat", "completion"):
            raise ConfigError(f"settings.json 的 providers.{name}.mode 只能是 chat 或 completion")
        for key in ("api_key", "api_key_env", "label", "note"):
            if key in profile and not isinstance(profile[key], str):
                raise ConfigError(f"settings.json 的 providers.{name}.{key} 必须是字符串")
        if "timeout_seconds" in profile and (not _is_number(profile["timeout_seconds"]) or profile["timeout_seconds"] <= 0):
            raise ConfigError(f"settings.json 的 providers.{name}.timeout_seconds 必须是正数")
        if isinstance(profile.get("max_tokens"), dict):
            for purpose, value in profile["max_tokens"].items():
                if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
                    raise ConfigError(f"settings.json 的 providers.{name}.max_tokens.{purpose} 必须是正整数")
    allowed_routes = {"primary", "utility"} | set(providers.keys())
    for purpose in ("director", "actor", "narrator", "description", "summary", "relations", "inspector", "reviewer", "comic"):
        allowed_for_purpose = allowed_routes | ({"auto"} if purpose == "reviewer" else set())
        if routing.get(purpose) not in allowed_for_purpose:
            choices = sorted(allowed_for_purpose)
            raise ConfigError(
                f"settings.json 的 routing.{purpose} 必须是 {'、'.join(choices)} 之一"
            )
    actors = routing.get("actors", {})
    if not isinstance(actors, dict):
        raise ConfigError("settings.json 的 routing.actors 应该是 {角色名: 模型} 对象")
    for character_name, route in actors.items():
        if not isinstance(character_name, str) or not character_name.strip():
            raise ConfigError("settings.json 的 routing.actors 的键必须是角色名")
        if route not in allowed_routes:
            raise ConfigError(f"settings.json 的 routing.actors.{character_name} 必须是已配置的模型路由")
    shorthand_cfg = settings.get("shorthand")
    if not isinstance(shorthand_cfg, dict):
        raise ConfigError("settings.json 的 shorthand 应该是 JSON 对象")
    if not isinstance(shorthand_cfg.get("name_abbreviation_rule"), str) or not shorthand_cfg["name_abbreviation_rule"].strip():
        raise ConfigError("settings.json 的 shorthand.name_abbreviation_rule 必须是非空字符串")
    if shorthand_cfg.get("name_abbreviation_source") != SHORTHAND_NAME_ABBREVIATION_SOURCE:
        raise ConfigError(f"settings.json 的 shorthand.name_abbreviation_source 只能是 {SHORTHAND_NAME_ABBREVIATION_SOURCE}")
    if not isinstance(shorthand_cfg.get("use_name_abbreviations_in_console"), bool):
        raise ConfigError("settings.json 的 shorthand.use_name_abbreviations_in_console 必须是 true 或 false")
    return settings


RELATION_DIMENSIONS = ("trust", "affinity", "tension")


def load_relations(project_dir: Path, characters: list[Character]) -> list[dict[str, Any]]:
    """Load optional relations.json; always return one row for every character pair.

    Dimensions are integers in [-100, 100]: trust (信任), affinity (好感/亲近), tension (张力/对抗).
    """
    names = [character.name for character in characters]
    order = {name: index for index, name in enumerate(names)}
    provided: dict[tuple[str, str], dict[str, Any]] = {}
    path = project_dir / "relations.json"
    if path.exists():
        raw = read_json(path)
        if not isinstance(raw, dict) or not isinstance(raw.get("pairs", []), list):
            raise ConfigError("relations.json 应该是形如 {\"pairs\": [...]} 的 JSON 对象")
        for index, item in enumerate(raw.get("pairs", []), 1):
            if not isinstance(item, dict):
                raise ConfigError(f"relations.json 第 {index} 项应该是 JSON 对象")
            a, b = _text(item.get("a")), _text(item.get("b"))
            if a not in order or b not in order:
                raise ConfigError(f"relations.json 第 {index} 项提到了不存在的角色：{a!r} / {b!r}")
            if a == b:
                raise ConfigError(f"relations.json 第 {index} 项的两个角色不能相同：{a}")
            if order[a] > order[b]:
                a, b = b, a
            key = (a, b)
            if key in provided:
                raise ConfigError(f"relations.json 中角色对「{a} / {b}」重复出现")
            row: dict[str, Any] = {"a": a, "b": b}
            for dim in RELATION_DIMENSIONS:
                value = item.get(dim, 0)
                if not _is_number(value) or not (-100 <= value <= 100):
                    raise ConfigError(f"relations.json 中「{a} / {b}」的 {dim} 必须是 -100 到 100 之间的数字")
                row[dim] = int(round(value))
            row["note"] = _text(item.get("note"))
            provided[key] = row
    rows: list[dict[str, Any]] = []
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            rows.append(
                provided.get((a, b), {"a": a, "b": b, "trust": 0, "affinity": 0, "tension": 0, "note": ""})
            )
    return rows
