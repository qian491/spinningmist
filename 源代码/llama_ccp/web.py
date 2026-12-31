"""Local web workbench (stdlib HTTP server + SSE) for llama-ccp."""

from __future__ import annotations

import copy
import functools
import hashlib
import json
import mimetypes
import os
import queue
import re
import shutil
import sys
import tempfile
import threading
import time
import uuid
import webbrowser
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, quote, unquote, urlparse

from .config import (
    CHARACTERS_DIR_NAME,
    ConfigError,
    RELATION_DIMENSIONS,
    character_cards_signature,
    ensure_character_cards,
    has_character_cards,
    list_character_card_paths,
    load_character_card_payloads,
    load_project,
    load_relations,
    load_settings,
    read_json,
    write_character_cards,
)
from .engine import EngineError, NovelEngine, RUNTIME_FILES, count_chars, reset_project
from .llm import LLMError, probe_server
from .model_hub import (
    PROVIDER_PRESETS,
    SMALL_MODEL_PRESETS,
    ModelDownloadManager,
    preset_catalog,
    provider_llm_config,
    sanitize_provider,
)
from .relation_matrix import matrix_template, parse_relation_matrix
from .server import ManagedServer, ensure_embedding_server, ensure_server, resolve_engine_path
from .terrain import ensure_terrain, load_terrain, save_terrain, terrain_paths, terrain_summary
from .terrain_inspect import inspect_terrain, load_inspection, render_terrain_png
from .terrain_realign import apply_realignment, realignment_context
from . import shorthand as shorthand_mod
from . import concurrent as concurrent_mod
from . import model_scan
from . import text_import
from . import console as console_mod
from . import comic as comic_mod
from . import imagegen as imagegen_mod
from . import watermark as watermark_mod
from . import dubbing as dubbing_mod
from . import dynamic_comic as dynamic_comic_mod
from . import jianying_export as jianying_export_mod
from . import layer_split as layer_split_mod
from . import music_library as music_library_mod
from . import soundtrack as soundtrack_mod
from . import live2d as live2d_mod
from .auto_run import AutoRunManager
from .resource_arbiter import FairLock, ResourceArbiter
from .staging import appearance_markdown, project_appearance_orders

STATIC_DIR = Path(__file__).resolve().parent / "web"
EDITABLE_FILES = ("world.json", "characters.json", "relations.json", "settings.json")
READABLE_FILES = EDITABLE_FILES + ("characters.md", "novel.md")
IDE_STATIC_FILES = {
    "ide/index.html": "text/html",
    "ide/app.js": "application/javascript",
    "ide/comic-ui.js": "application/javascript",
    "ide/gallery-ui.js": "application/javascript",
    "ide/dynamic-comic-ui.js": "application/javascript",
    "ide/music-library-ui.js": "application/javascript",
    "ide/live2d-ui.js": "application/javascript",
    "ide/automation-ui.js": "application/javascript",
    "ide/terrain-visual.js": "application/javascript",
    "ide/style.css": "text/css",
    "ide/theme.css": "text/css",
    "ide/icon.svg": "image/svg+xml",
    "ide/icon-128.png": "image/png",
    "hd/player.html": "text/html",
    "hd/player.js": "application/javascript",
    "hd/vendor/live2dcubismcore.min.js": "application/javascript",
    "hd/vendor/pixi.min.js": "application/javascript",
    "hd/vendor/cubism4.min.js": "application/javascript",
}
LIBRARY_TEMPLATES = [
    {
        "id": "mist_harbor",
        "name": "Spinning Mist 01 · 雾港钟声（悬疑示例）",
        "badge": "Spinning Mist 01",
        "description": "Spinning Mist 系列 · 架空近代雾港 · 4 个角色 · 4 类 24 张事件卡 · 6 对初始关系",
        "template_dir": "examples/mist_harbor",
    },
    {
        "id": "blank",
        "name": "Spinning Mist · 空白新作",
        "badge": "从零开始",
        "description": "Spinning Mist 系列 · 占位世界观、2 个角色与基础事件牌堆，全部由你填写",
        "template_dir": "templates/blank",
    },
]
COVER_ACCENTS = ["#22d3ee", "#818cf8", "#2dd4bf", "#60a5fa", "#a78bfa", "#f472b6", "#38bdf8"]
_RESERVED_WINDOWS_NAMES = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def _accent_for(text: str) -> str:
    digest = hashlib.md5(text.encode("utf-8")).hexdigest()
    return COVER_ACCENTS[int(digest[:8], 16) % len(COVER_ACCENTS)]


def _iso_time(timestamp: float | None = None) -> str:
    return datetime.fromtimestamp(timestamp if timestamp is not None else time.time()).astimezone().isoformat(timespec="seconds")


def _state_locked(method):
    """Serialize short live-project mutations without blocking a running LLM generation."""
    @functools.wraps(method)
    def wrapper(self, pid, *args, **kwargs):
        with self.state_lock(pid):
            return method(self, pid, *args, **kwargs)
    return wrapper


def _validate_project_folder_name(name: Any) -> str:
    value = str(name or "").strip()
    if not value or len(value) > 48:
        raise ConfigError("项目目录名需要 1 到 48 个字符")
    if value.startswith((".", "_")) or value.endswith((".", " ")):
        raise ConfigError("项目目录名不能以点或下划线开头，也不能以点或空格结尾")
    if any(token in value for token in ('/', '\\', ':', '*', '?', '"', '<', '>', '|')) or any(ord(ch) < 32 for ch in value):
        raise ConfigError("项目目录名不能包含路径分隔符或特殊字符")
    if value.upper() in _RESERVED_WINDOWS_NAMES:
        raise ConfigError("项目目录名不能使用 Windows 保留名称：" + value)
    return value


def _validate_project_title(title: Any) -> str:
    value = str(title or "").strip()
    if not value:
        raise ConfigError("作品标题不能为空")
    if len(value) > 80:
        raise ConfigError("作品标题不能超过 80 个字符")
    return value


def _normalize_tags(tags: Any) -> list[str]:
    if tags is None:
        return []
    if isinstance(tags, str):
        raw = re.split(r"[,，、\s]+", tags)
    elif isinstance(tags, list):
        raw = [str(item) for item in tags]
    else:
        raise ConfigError("标签应该是字符串数组")
    result: list[str] = []
    for item in raw:
        tag = item.strip().lstrip("#")
        if not tag:
            continue
        if len(tag) > 16:
            raise ConfigError("单个标签不能超过 16 个字符")
        if tag not in result:
            result.append(tag)
    if len(result) > 8:
        raise ConfigError("一个项目最多 8 个标签")
    return result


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


class GenerationJob:
    def __init__(
        self,
        project_id: str,
        number: int,
        note: str,
        overrides: dict[str, Any],
        *,
        fork: bool = False,
        chars_before: int = 0,
        target_chars: int = 0,
        relation_overrides: dict[str, Any] | None = None,
        queued: bool = False,
    ):
        self.id = uuid.uuid4().hex[:12]
        self.project_id = project_id
        self.number = number
        self.note = note
        self.overrides = overrides
        self.fork = fork
        self.chars_before = chars_before
        self.target_chars = target_chars
        self.relation_overrides = relation_overrides or {}
        self.queued = queued
        self.created_at = time.time()
        self.started_at: float | None = None
        self.sandbox_dir: Path | None = None
        self.engine: NovelEngine | None = None
        self.base_state: dict[str, Any] = {}
        self.base_shorthand: dict[str, Any] = {}
        self.base_memory: list[dict[str, Any]] = []
        self.base_files: dict[str, str] = {}
        self.base_trace: str = ""
        self.events: list[dict[str, Any]] = []
        self.done = False
        self.cond = threading.Condition()

    def push(self, event: dict[str, Any]) -> None:
        with self.cond:
            self.events.append(event)
            self.cond.notify_all()

    def finish(self, event: dict[str, Any]) -> None:
        with self.cond:
            self.events.append(event)
            self.done = True
            self.cond.notify_all()

    def stream(self):
        index = 0
        while True:
            with self.cond:
                while index >= len(self.events) and not self.done:
                    self.cond.wait(timeout=12.0)
                pending = self.events[index:]
                index = len(self.events)
                finished = self.done
            if not pending and not finished:
                yield ": keep-alive\n\n"
            for event in pending:
                yield "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"
            if finished and index >= len(self.events):
                break


class WorkbenchServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address) -> None:
        """Browsers routinely abort keep-alive/EventSource sockets; don't spam the launcher console."""
        exc_type, exc, _traceback = sys.exc_info()
        if exc_type is not None and issubclass(exc_type, (ConnectionError, TimeoutError, ConnectionAbortedError, ConnectionResetError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)

    def __init__(
        self,
        host: str,
        port: int,
        *,
        root: Path,
        default_project: str | None = None,
        base_url: str | None = None,
        llm_factory: Callable[[Path, dict[str, Any]], Any] | None = None,
        embedding_factory: Callable[[Path, dict[str, Any]], Any] | None = None,
    ):
        self.root = Path(root).resolve()
        self.base_url_override = base_url
        self.llm_factory = llm_factory
        self.embedding_factory = embedding_factory
        self.registry: dict[str, Path] = {}
        self.engines: dict[str, NovelEngine] = {}
        self._character_card_signatures: dict[str, tuple[tuple[str, int, int], ...]] = {}
        self.engine_lock = threading.Lock()
        self.project_locks: dict[str, FairLock] = {}
        self.active_jobs: dict[str, GenerationJob] = {}
        self.jobs: dict[str, GenerationJob] = {}
        self.job_queues: dict[str, list[GenerationJob]] = {}
        # Local high-fidelity Live2D batch generator (POST /live2d-hd/batch).
        self.live2d_hd_batch_lock = threading.Lock()
        self.live2d_hd_batch_last: dict[str, dict[str, Any]] = {}
        self.deferred_actions: dict[str, list[dict[str, Any]]] = {}
        self.state_locks: dict[str, threading.RLock] = {}
        self.scheduler_lock = threading.Lock()
        self.resources = ResourceArbiter()
        self.auto_run = AutoRunManager(self)
        self._json_cache: dict[str, tuple[float, tuple[Any, ...], bytes]] = {}
        self._json_cache_lock = threading.Lock()
        self.sandbox_root = self.root / ".generation-sandboxes"
        # On-demand local llama.cpp lifecycle (the desktop app no longer loads models at launch).
        self.managed_servers: list[ManagedServer] = []
        self._runtime_servers: dict[str, ManagedServer] = {}
        self.runtime_model_starting: dict[str, bool] = {"llm": False, "embedding": False}
        self.runtime_model_errors: dict[str, str] = {}
        self.runtime_model_started_at: dict[str, float | None] = {"llm": None, "embedding": None}
        self.runtime_model_log: list[dict[str, Any]] = []
        self.runtime_model_status_lock = threading.Lock()
        self.runtime_model_lock = threading.RLock()
        self.runtime_model_thread: threading.Thread | None = None
        self._runtime_progress: Callable[[str], None] | None = None
        self._default_project_path: Path | None = None
        if default_project:
            candidate = Path(default_project).expanduser()
            if not candidate.is_absolute():
                candidate = Path.cwd() / candidate
            if candidate.is_dir():
                self._default_project_path = candidate.resolve()
        self.meta_path = self.root / "projects" / ".library_meta.json"
        self.archive_root = self.root / "projects" / "_archive"
        self.models_dir = self.root / "models"
        self.download_manager = ModelDownloadManager(self.models_dir)
        self._meta = self._load_meta()
        self._known_model_dirs: list[str] = [str(item) for item in (self._meta.get("model_dirs") or []) if isinstance(item, str)]
        self.refresh_registry()
        super().__init__((host, port), WorkbenchHandler)

    def project_cache_signature(self, pid: str) -> tuple[Any, ...]:
        """Cheap file fingerprint so direct disk edits bypass warm GET cache."""
        base = self.registry.get(pid)
        if base is None:
            return ()
        paths = [base / name for name in ("state.json", "settings.json", "relations.json", "world.json", "characters.json", "shorthand.json", "novel.md", "memory_vectors.json")]
        paths.extend(sorted((base / "characters").glob("*/character.json")))
        paths.extend(sorted((base / "comic" / "episodes").glob("*.json")))
        if (base / "live2d" / "index.json").is_file():
            paths.append(base / "live2d" / "index.json")
        out = []
        for path in paths:
            try:
                st = path.stat()
                out.append((str(path.relative_to(base)), st.st_mtime_ns, st.st_size))
            except OSError:
                pass
        return tuple(out)

    def cached_json_body(self, key: str, builder: Callable[[], Any], ttl: float = 0.35, signature: tuple[Any, ...] = ()) -> bytes:
        """Coalesce repeated dashboard polls; POST/PUT invalidates immediately."""
        now = time.monotonic()
        with self._json_cache_lock:
            hit = self._json_cache.get(key)
            # With a file fingerprint a warm response stays valid until a
            # tracked file changes, even when dashboard polls are seconds apart.
            if hit and hit[1] == signature and (signature or now - hit[0] < ttl):
                return hit[2]
        body = json.dumps(builder(), ensure_ascii=False).encode("utf-8")
        with self._json_cache_lock:
            if len(self._json_cache) > 128:
                self._json_cache.clear()
            self._json_cache[key] = (now, signature, body)
        return body

    def invalidate_json_cache(self) -> None:
        with self._json_cache_lock:
            self._json_cache.clear()

    def refresh_registry(self) -> None:
        """Rescan active projects under projects/ (keeps existing engines when paths are unchanged)."""
        paths: list[Path] = []
        if self._default_project_path is not None and self._default_project_path.is_dir():
            paths.append(self._default_project_path)
        projects_root = self.root / "projects"
        if projects_root.is_dir():
            for child in sorted(projects_root.iterdir(), key=lambda item: item.name.lower()):
                if child.name.startswith((".", "_")) or not child.is_dir():
                    continue
                if (child / "world.json").is_file() and (
                    (child / "characters.json").is_file() or has_character_cards(child)
                ):
                    resolved = child.resolve()
                    if resolved not in paths:
                        paths.append(resolved)
        registry: dict[str, Path] = {}
        for path in paths:
            base = path.name
            pid = base
            suffix = 2
            while pid in registry:
                pid = f"{base}-{suffix}"
                suffix += 1
            registry[pid] = path
        old_ids = set(self.registry)
        self.registry = registry
        # v0.6.6: every active project gets one native character.json per role.
        # Existing aggregate-only projects are migrated here; projects already
        # using single cards keep their canonical files and repair the mirror.
        for pid in registry:
            try:
                ensure_character_cards(registry[pid])
            except Exception:
                # Broken projects stay registered so the API can report details.
                pass
        for pid in registry:
            self.project_locks.setdefault(pid, FairLock())
            self.state_locks.setdefault(pid, threading.RLock())
        for pid in set(registry) - old_ids:
            self._migrate_project_abbreviations(registry[pid])
        for pid in old_ids - set(registry):
            lock = self.project_locks.get(pid)
            if lock is not None and not lock.locked():
                self.project_locks.pop(pid, None)
            with self.engine_lock:
                self.engines.pop(pid, None)
                self._character_card_signatures.pop(pid, None)

    # ---- per-project 人名缩写表 (v0.6.4) ------------------------------------
    def _abbreviation_rule_defaults(self) -> dict[str, Any]:
        from .config import SHORTHAND_NAME_ABBREVIATION_RULE, SHORTHAND_NAME_ABBREVIATION_SOURCE

        return {
            "name_abbreviation_rule": SHORTHAND_NAME_ABBREVIATION_RULE,
            "name_abbreviation_source": SHORTHAND_NAME_ABBREVIATION_SOURCE,
            "use_name_abbreviations_in_console": True,
        }

    def _write_name_abbreviation_rule(self, project_dir: Path) -> dict[str, Any]:
        """Persist the 人名缩写表规则 into this project's settings.json (idempotent)."""
        path = Path(project_dir) / "settings.json"
        raw: dict[str, Any] = {}
        if path.is_file():
            try:
                loaded = read_json(path)
            except Exception:
                return {}
            if not isinstance(loaded, dict):
                return {}
            raw = loaded
        defaults = self._abbreviation_rule_defaults()
        current = raw.get("shorthand") if isinstance(raw.get("shorthand"), dict) else {}
        merged = {**defaults, **current}
        if not isinstance(merged.get("name_abbreviation_rule"), str) or not merged["name_abbreviation_rule"].strip():
            merged["name_abbreviation_rule"] = defaults["name_abbreviation_rule"]
        if merged.get("name_abbreviation_source") != defaults["name_abbreviation_source"]:
            merged["name_abbreviation_source"] = defaults["name_abbreviation_source"]
        if not isinstance(merged.get("use_name_abbreviations_in_console"), bool):
            merged["use_name_abbreviations_in_console"] = defaults["use_name_abbreviations_in_console"]
        if raw.get("shorthand") != merged:
            raw["shorthand"] = merged
            try:
                _atomic_write_text(path, json.dumps(raw, ensure_ascii=False, indent=2) + "\n")
            except Exception:
                pass
        return raw

    def _migrate_project_abbreviations(self, project_dir: Path) -> None:
        """Startup/new-project migration: always create the shorthand table + settings rule."""
        try:
            world, characters = load_project(project_dir)
            ledger = shorthand_mod.load_ledger(project_dir)
            names = [character.name for character in characters]
            roster = [str(item.get("name") or "") for item in (ledger or {}).get("roster") or []]
            if ledger is None or roster != names or not isinstance(ledger.get("name_abbreviations"), dict):
                shorthand_mod.ensure_shorthand(project_dir, characters, None, world.title)
            self._write_name_abbreviation_rule(project_dir)
        except Exception:
            # A broken project must not block startup; it will be migrated once it can be loaded.
            pass

    def _ensure_name_abbreviation_table(self, pid: str, *, engine: NovelEngine | None = None, ledger: dict[str, Any] | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
        """Return (shorthand ledger, settings.shorthand rule) for pid, creating/syncing if needed."""
        engine = engine or self.engine(pid)
        ledger = ledger or shorthand_mod.load_ledger(engine.project_dir)
        names = [character.name for character in engine.characters]
        roles = [character.role for character in engine.characters]
        roster = [item for item in (ledger or {}).get("roster") or [] if isinstance(item, dict)]
        if (
            ledger is None
            or [str(item.get("name") or "") for item in roster] != names
            or [str(item.get("role") or "") for item in roster] != roles
            or not isinstance(ledger.get("name_abbreviations"), dict)
        ):
            ledger = shorthand_mod.ensure_shorthand(engine.project_dir, engine.characters, engine.state, engine.project.title)
        engine.shorthand = ledger
        raw = self._write_name_abbreviation_rule(engine.project_dir)
        rule = raw.get("shorthand") if isinstance(raw.get("shorthand"), dict) else {}
        engine.settings["shorthand"] = {**self._abbreviation_rule_defaults(), **rule}
        return ledger, engine.settings["shorthand"]

    def state_lock(self, pid: str) -> threading.RLock:
        """Short-lived mutation lock for live project files (never held during a long LLM generation)."""
        with self.engine_lock:
            return self.state_locks.setdefault(pid, threading.RLock())

    # ---- library metadata / templates ------------------------------------
    def _load_meta(self) -> dict[str, Any]:
        if self.meta_path.exists():
            try:
                data = json.loads(self.meta_path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("projects"), dict):
                    return {"version": 1, "projects": data["projects"]}
            except Exception:
                pass
        return {"version": 1, "projects": {}}

    def _save_meta(self) -> None:
        _atomic_write_text(self.meta_path, json.dumps(self._meta, ensure_ascii=False, indent=2) + "\n")

    def _get_meta(self, pid: str) -> dict[str, Any]:
        item = self._meta.get("projects", {}).get(pid)
        item = item if isinstance(item, dict) else {}
        return {"favorite": bool(item.get("favorite", False)), "tags": _normalize_tags(item.get("tags", []))}

    def templates(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for item in LIBRARY_TEMPLATES:
            directory = self.root / item["template_dir"]
            if (directory / "world.json").is_file() and (directory / "characters.json").is_file():
                entry = {key: value for key, value in item.items() if key != "template_dir"}
                entry["path"] = item["template_dir"]
                items.append(entry)
        return items

    def _template_path(self, template_id: str) -> Path:
        for item in LIBRARY_TEMPLATES:
            if item["id"] == template_id:
                directory = self.root / item["template_dir"]
                if (directory / "world.json").is_file():
                    return directory
                raise ConfigError("模板文件缺失：" + item["template_dir"])
        raise ConfigError("未知模板：" + str(template_id))

    def _copy_creative_files(self, source: Path, dest: Path) -> None:
        ignore_names = set(RUNTIME_FILES) | {"archive", "__pycache__", ".archive_source.json"}
        dest.mkdir(parents=True, exist_ok=False)
        for item in source.iterdir():
            if item.is_file() and item.name not in ignore_names and item.suffix != ".pyc":
                shutil.copy2(item, dest / item.name)

    def _new_project_summary_from_path(self, path: Path) -> dict[str, Any]:
        world = read_json(path / "world.json")
        state = read_json(path / "state.json") if (path / "state.json").exists() else {}
        characters = load_character_card_payloads(path)
        rounds = state.get("rounds", []) if isinstance(state, dict) else []
        rounds = rounds if isinstance(rounds, list) else []
        memory_path = path / "memory_vectors.json"
        chunks = 0
        if memory_path.exists():
            try:
                chunks = len(json.loads(memory_path.read_text(encoding="utf-8")).get("chunks", []))
            except Exception:
                chunks = 0
        return {
            "title": str(world.get("title") or path.name),
            "premise": str(world.get("premise") or ""),
            "rounds": len(rounds),
            "words": sum(len((record.get("prose") or "").replace("\n", "").replace(" ", "")) for record in rounds),
            "characters": len(characters) if isinstance(characters, list) else 0,
            "memory_chunks": chunks,
        }

    def archived_projects(self) -> list[dict[str, Any]]:
        if not self.archive_root.is_dir():
            return []
        items: list[dict[str, Any]] = []
        for child in sorted(self.archive_root.iterdir(), key=lambda item: item.stat().st_mtime, reverse=True):
            if not child.is_dir() or not (child / "world.json").is_file():
                continue
            try:
                info = self._new_project_summary_from_path(child)
                world = read_json(child / "world.json")
                source_path = child / ".archive_source.json"
                source = read_json(source_path) if source_path.exists() else {}
                archived_at = source.get("archived_at") or _iso_time(child.stat().st_mtime)
                meta = self._get_meta(child.name)
                items.append(
                    {
                        "id": child.name,
                        "archive_id": child.name,
                        "original_id": source.get("original_id") or child.name,
                        "title": info["title"],
                        "premise": info["premise"],
                        "rounds": info["rounds"],
                        "words": info["words"],
                        "characters": info["characters"],
                        "memory_chunks": info["memory_chunks"],
                        "favorite": meta["favorite"],
                        "tags": meta["tags"],
                        "status": "archived",
                        "seed": (world.get("rng") or {}).get("seed"),
                        "archived_at": archived_at,
                        "created_at": archived_at,
                        "updated_at": archived_at,
                        "accent": _accent_for(child.name),
                        "world_premise": world.get("premise", ""),
                    }
                )
            except Exception:
                continue
        return items

    def library_payload(self) -> dict[str, Any]:
        projects: list[dict[str, Any]] = []
        for pid in self.registry:
            try:
                projects.append(self.project_summary(pid))
            except Exception:
                # One broken project folder must not take down the whole library dashboard.
                continue
        archived = self.archived_projects()
        active = len(projects)
        stats = {
            "projects": active,
            "archived": len(archived),
            "favorites": sum(1 for item in projects if item["favorite"]),
            "chapters": sum(item["rounds"] for item in projects),
            "words": sum(item["words"] for item in projects),
            "characters": sum(item["characters"] for item in projects),
            "memory_chunks": sum(item["memory_chunks"] for item in projects),
            "completed_projects": sum(1 for item in projects if item["rounds"] > 0),
            "draft_projects": sum(1 for item in projects if item["rounds"] == 0),
        }
        system: dict[str, Any] = {"version": "0.2.0", "backend": "LOCAL · CPU"}
        if self.registry:
            first_pid = next(iter(self.registry))
            try:
                cfg = load_settings(self.registry[first_pid])
                system.update(
                    {
                        "primary_model": cfg["llm"]["model"],
                        "primary_base_url": self.base_url_override or cfg["llm"]["base_url"],
                        "embedding_model": cfg["embedding"]["model"] if cfg["embedding"].get("enabled") else "disabled",
                        "embedding_base_url": cfg["embedding"]["base_url"],
                        "embedding_enabled": bool(cfg["embedding"].get("enabled")),
                    }
                )
            except Exception:
                pass
        return {
            "projects": projects,
            "archived": archived,
            "stats": stats,
            "templates": self.templates(),
            "system": system,
            "updated_at": _iso_time(),
        }

    # ---- engine plumbing ----------------------------------------------
    def _build_engine(self, pid: str) -> NovelEngine:
        project = self.registry[pid]
        settings = load_settings(project)
        kwargs: dict[str, Any] = {}
        if self.llm_factory is not None:
            kwargs["llm"] = self.llm_factory(project, settings)
        if self.embedding_factory is not None:
            kwargs["embedding_client"] = self.embedding_factory(project, settings)
        return NovelEngine(
            project,
            base_url=self.base_url_override,
            resource_arbiter=self.resources,
            resource_owner=f"小说 {pid}",
            **kwargs,
        )

    def _build_sandbox_engine(self, job: GenerationJob, source_engine: NovelEngine | None = None) -> NovelEngine:
        """Build an engine rooted at the job's isolated snapshot; its progress belongs to this job."""
        assert job.sandbox_dir is not None
        project = job.sandbox_dir
        settings = load_settings(project)
        kwargs: dict[str, Any] = {}
        if source_engine is not None:
            # Reuse the live LLM/embedding clients so routing, prompt caches and test doubles keep
            # their continuity; only the on-disk project root is isolated.
            kwargs["llm"] = source_engine.llm
            if getattr(source_engine, "utility_llm", None) is not None:
                kwargs["utility_llm"] = source_engine.utility_llm
            if getattr(source_engine, "embedding_client", None) is not None:
                kwargs["embedding_client"] = source_engine.embedding_client
        else:
            if self.llm_factory is not None:
                kwargs["llm"] = self.llm_factory(project, settings)
            if self.embedding_factory is not None:
                kwargs["embedding_client"] = self.embedding_factory(project, settings)

        def progress(message: str) -> None:
            job.push({"type": "progress", "message": message})

        def stream(event: dict[str, Any]) -> None:
            job.push(event)

        return NovelEngine(
            project,
            progress=progress,
            stream_handler=stream,
            base_url=self.base_url_override,
            resource_arbiter=self.resources,
            resource_owner=f"章节 {job.project_id}",
            **kwargs,
        )

    def engine(self, pid: str) -> NovelEngine:
        with self.engine_lock:
            signature = character_cards_signature(self.registry[pid])
            if pid not in self.engines or self._character_card_signatures.get(pid) != signature:
                # A per-role card was edited on disk: repair the aggregate mirror
                # before building the new engine so every reader sees the same set.
                try:
                    ensure_character_cards(self.registry[pid])
                except Exception:
                    pass
                self.engines[pid] = self._build_engine(pid)
                self._character_card_signatures[pid] = signature
            return self.engines[pid]

    def invalidate_engine(self, pid: str) -> None:
        with self.engine_lock:
            self.engines.pop(pid, None)
            self._character_card_signatures.pop(pid, None)

    def _reload_live_engine(self, pid: str) -> NovelEngine:
        """Reload state/config in-place after a merge so existing clients and call history stay warm."""
        with self.engine_lock:
            existing = self.engines.get(pid)
        if existing is None:
            return self.engine(pid)
        try:
            from .memory import MemoryStore
            existing.project, existing.characters = load_project(existing.project_dir)
            existing.settings = load_settings(existing.project_dir)
            existing.generation = existing.settings["generation"]
            existing.initial_relations = load_relations(existing.project_dir, existing.characters)
            existing._load_state(None)
            existing.shorthand = shorthand_mod.ensure_shorthand(existing.project_dir, existing.characters, existing.state, existing.project.title)
            existing.memory = MemoryStore(existing.project_dir) if existing.settings["features"].get("memory") else None
            existing._provider_clients = {}
            existing.last_step_action = None
            self._character_card_signatures[pid] = character_cards_signature(existing.project_dir)
            return existing
        except Exception:
            self.invalidate_engine(pid)
            return self.engine(pid)

    # ---- view builders --------------------------------------------------
    def project_summary(self, pid: str) -> dict[str, Any]:
        engine = self.engine(pid)
        rounds = engine.state["rounds"]
        words = sum(len((record.get("prose") or "").replace("\n", "").replace(" ", "")) for record in rounds)
        meta = self._get_meta(pid)
        path = self.registry[pid]
        times: list[float] = []
        for name in ("world.json", "characters.json", "relations.json", "settings.json", "state.json", "novel.md"):
            candidate = path / name
            if candidate.exists():
                times.append(candidate.stat().st_mtime)
        created = min(times) if times else time.time()
        updated = max(times) if times else time.time()
        memory_chunks = 0
        if engine.memory is not None:
            try:
                memory_chunks = int(engine.memory.stats().get("chunks", 0))
            except Exception:
                memory_chunks = 0
        total_time_s = 0.0
        try:
            total_time_s = round(float(engine.timing_report().get("total_round_wall_ms", 0)) / 1000.0, 1)
        except Exception:
            total_time_s = 0.0
        return {
            "id": pid,
            "title": engine.project.title,
            "premise": engine.project.premise,
            "rounds": len(rounds),
            "imported_chapters": sum(1 for record in rounds if record.get("imported")),
            "words": words,
            "running": self.project_locks[pid].locked(),
            "status": "writing" if rounds else "empty",
            "characters": len(engine.characters),
            "character_names": [character.name for character in engine.characters],
            "relations_count": len(engine.state.get("relations") or []),
            "memory_chunks": memory_chunks,
            "descriptions": len(engine.state.get("descriptions") or {}),
            "events_cards": sum(len(category["events"]) for category in engine.project.deck),
            "total_time_s": total_time_s,
            "seed": engine.state["seed"],
            "favorite": meta["favorite"],
            "tags": meta["tags"],
            "accent": _accent_for(pid),
            "created_at": _iso_time(created),
            "updated_at": _iso_time(updated),
        }

    # ---- library mutations ------------------------------------------------
    def create_project(self, payload: dict[str, Any]) -> dict[str, Any]:
        name = _validate_project_folder_name(payload.get("name"))
        title = _validate_project_title(payload.get("title"))
        template = self._template_path(str(payload.get("template") or "blank"))
        projects_root = self.root / "projects"
        projects_root.mkdir(parents=True, exist_ok=True)
        dest = projects_root / name
        if dest.exists():
            raise ConfigError(f"项目目录已存在：{name}。请换一个目录名。")
        if any(item.name.lower() == name.lower() for item in projects_root.iterdir() if item.is_dir()):
            raise ConfigError(f"已存在同名项目目录（Windows 不区分大小写）：{name}")
        tags = _normalize_tags(payload.get("tags"))
        preview = self.archived_projects()
        if any(item["original_id"].lower() == name.lower() for item in preview):
            raise ConfigError(f"归档区里已有同名项目 {name}，请换一个目录名或先恢复旧项目。")
        try:
            self._copy_creative_files(template, dest)
            world_path = dest / "world.json"
            world = read_json(world_path)
            world["title"] = title
            premise = str(payload.get("premise") or "").strip()
            if premise:
                world["premise"] = premise
            seed_value = payload.get("seed")
            if seed_value not in (None, ""):
                try:
                    seed = int(seed_value)
                except (TypeError, ValueError) as exc:
                    raise ConfigError("随机种子必须是整数") from exc
                world.setdefault("rng", {})["seed"] = seed
            _atomic_write_text(world_path, json.dumps(world, ensure_ascii=False, indent=2) + "\n")
            ensure_character_cards(dest)
            load_project(dest)
            load_settings(dest)
            shorthand_mod.ensure_shorthand(dest)
            live2d_mod.ensure_live2d_project(dest)
            self._meta["projects"][name] = {"favorite": False, "tags": tags}
            self._save_meta()
            self.refresh_registry()
            return {"ok": True, "id": name, "summary": self.project_summary(name), "library": self.library_payload()}
        except Exception:
            if dest.exists():
                shutil.rmtree(dest, ignore_errors=True)
            self._meta.get("projects", {}).pop(name, None)
            try:
                self._save_meta()
            except Exception:
                pass
            raise

    def clone_project(self, payload: dict[str, Any]) -> dict[str, Any]:
        source_id = str(payload.get("source_id") or payload.get("id") or "")
        if source_id not in self.registry:
            raise ConfigError("要克隆的源项目不存在")
        name = _validate_project_folder_name(payload.get("name"))
        title = _validate_project_title(payload.get("title"))
        projects_root = self.root / "projects"
        dest = projects_root / name
        if dest.exists() or any(item.name.lower() == name.lower() for item in projects_root.iterdir() if item.is_dir()):
            raise ConfigError(f"项目目录已存在：{name}。请换一个目录名。")
        source = self.registry[source_id]
        try:
            dest.mkdir(parents=True, exist_ok=False)
            for filename in ("world.json", "relations.json", "settings.json"):
                if (source / filename).is_file():
                    shutil.copy2(source / filename, dest / filename)
            # Clone the canonical per-role cards, not a possibly stale aggregate mirror.
            write_character_cards(dest, load_character_card_payloads(source))
            world_path = dest / "world.json"
            world = read_json(world_path)
            world["title"] = title
            premise = str(payload.get("premise") or "").strip()
            if premise:
                world["premise"] = premise
            _atomic_write_text(world_path, json.dumps(world, ensure_ascii=False, indent=2) + "\n")
            ensure_character_cards(dest)
            load_project(dest)
            load_settings(dest)
            shorthand_mod.ensure_shorthand(dest)
            live2d_mod.ensure_live2d_project(dest)
            source_meta = self._get_meta(source_id)
            tags = _normalize_tags(payload.get("tags")) if "tags" in payload else list(source_meta["tags"])
            self._meta["projects"][name] = {"favorite": False, "tags": tags}
            self._save_meta()
            self.refresh_registry()
            return {"ok": True, "id": name, "summary": self.project_summary(name), "library": self.library_payload()}
        except Exception:
            if dest.exists():
                shutil.rmtree(dest, ignore_errors=True)
            self._meta.get("projects", {}).pop(name, None)
            try:
                self._save_meta()
            except Exception:
                pass
            raise

    def archive_project(self, pid: str, *, force: bool = False) -> dict[str, Any]:
        if pid not in self.registry:
            raise ConfigError("项目不存在")
        lock = self.project_locks.get(pid)
        jobs_busy = bool(self.active_jobs.get(pid)) or bool(self.job_queues.get(pid))
        if jobs_busy and not force:
            # Generation runs on an isolated copy; queue the archive instead of rejecting it.
            self.deferred_actions.setdefault(pid, []).append({"type": "archive", "requested_at": time.time()})
            return {
                "ok": True,
                "queued": True,
                "archive_id": None,
                "message": "已加入归档队列：本轮（及排队）生成结束后自动归档，期间可继续编辑与查看",
                "library": self.library_payload(),
            }
        if lock is not None and lock.locked() and not force:
            raise EngineError("该项目正在生成章节，等本轮完成后再归档")
        source = self.registry[pid]
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        self.archive_root.mkdir(parents=True, exist_ok=True)
        archive_id = f"{pid}-{stamp}"
        suffix = 2
        while (self.archive_root / archive_id).exists():
            archive_id = f"{pid}-{stamp}-{suffix}"
            suffix += 1
        target = self.archive_root / archive_id
        _atomic_write_text(
            source / ".archive_source.json",
            json.dumps({"original_id": pid, "archived_at": _iso_time()}, ensure_ascii=False) + "\n",
        )
        shutil.move(str(source), str(target))
        projects_meta = self._meta.setdefault("projects", {})
        if pid in projects_meta:
            projects_meta[archive_id] = projects_meta.pop(pid)
            self._save_meta()
        self.refresh_registry()
        return {"ok": True, "archive_id": archive_id, "library": self.library_payload()}

    def restore_archive(self, archive_id: str) -> dict[str, Any]:
        safe_id = str(archive_id or "")
        if not safe_id or any(token in safe_id for token in ("/", "\\", "..")) or safe_id.startswith("."):
            raise ConfigError("归档项目标识不合法")
        source = self.archive_root / safe_id
        if not source.is_dir() or not (source / "world.json").is_file():
            raise ConfigError("归档项目不存在或已损坏")
        meta_source = source / ".archive_source.json"
        source_info = read_json(meta_source) if meta_source.exists() else {}
        original_id = str(source_info.get("original_id") or safe_id)
        projects_root = self.root / "projects"
        try:
            base_name = _validate_project_folder_name(re.split(r"-\d{8}-\d{6}", original_id)[0])
        except ConfigError:
            base_name = _validate_project_folder_name("restored_project")
        restored_id = base_name
        suffix = 2
        while (projects_root / restored_id).exists() or any(item.name.lower() == restored_id.lower() for item in projects_root.iterdir() if item.is_dir() and not item.name.startswith("_")):
            restored_id = f"{base_name}-restored{suffix}"
            suffix += 1
        shutil.move(str(source), str(projects_root / restored_id))
        try:
            (projects_root / restored_id / ".archive_source.json").unlink()
        except OSError:
            pass
        projects_meta = self._meta.setdefault("projects", {})
        if safe_id in projects_meta:
            projects_meta[restored_id] = projects_meta.pop(safe_id)
            self._save_meta()
        self.refresh_registry()
        return {"ok": True, "id": restored_id, "summary": self.project_summary(restored_id), "library": self.library_payload()}

    def delete_project(self, pid: str, confirm: Any) -> dict[str, Any]:
        """Permanently remove one active project from projects/ (not recoverable)."""
        if pid not in self.registry:
            raise ConfigError("项目不存在")
        path = self.registry[pid].resolve()
        projects_root = (self.root / "projects").resolve()
        try:
            path.relative_to(projects_root)
        except ValueError as exc:
            raise ConfigError("项目路径不合法，拒绝删除") from exc
        if path.parent != projects_root or path.name != pid or pid.startswith(("_", ".")):
            raise ConfigError("项目路径不合法，拒绝删除")
        engine = self.engine(pid)
        title = engine.project.title
        if str(confirm or "").strip() != title:
            raise ConfigError(f"确认文本不匹配。请完整输入项目标题「{title}」后再删除。")
        lock = self.project_locks.get(pid)
        with self.scheduler_lock:
            if (
                self.active_jobs.get(pid)
                or bool(self.job_queues.get(pid))
                or bool(self.deferred_actions.get(pid))
                or lock is None
                or lock.locked()
            ):
                raise EngineError("该项目正在生成或还有待处理的归档任务，等空闲后才能永久删除。")
            if not lock.acquire(blocking=False):
                raise EngineError("该项目正在生成，等空闲后才能永久删除。")
        try:
            # Re-check under the project lock in case a queued job was already handed the lock.
            if self.active_jobs.get(pid) or self.job_queues.get(pid) or self.deferred_actions.get(pid):
                raise EngineError("该项目刚开始了新的生成或归档任务，等空闲后再删除。")
            shutil.rmtree(path)
        except OSError as exc:
            raise EngineError(f"删除项目文件夹失败：{exc}") from exc
        finally:
            try:
                lock.release()
            except RuntimeError:
                pass
        meta = self._meta.setdefault("projects", {})
        meta.pop(pid, None)
        self._save_meta()
        engine_lock = self.engine_lock
        with engine_lock:
            self.engines.pop(pid, None)
            self._character_card_signatures.pop(pid, None)
        for job in list(self.jobs.values()):
            if getattr(job, "project_id", None) == pid and getattr(job, "done", False):
                self.jobs.pop(getattr(job, "id", ""), None)
        shutil.rmtree(self.sandbox_root / pid, ignore_errors=True)
        self.refresh_registry()
        return {"ok": True, "deleted": pid, "title": title, "permanent": True, "library": self.library_payload()}

    def delete_archive(self, archive_id: str, confirm: Any) -> dict[str, Any]:
        """Permanently remove one archived project folder from projects/_archive/."""
        safe_id = str(archive_id or "")
        if not safe_id or any(token in safe_id for token in ("/", "\\", "..")) or safe_id.startswith("."):
            raise ConfigError("归档项目标识不合法")
        source = (self.archive_root / safe_id).resolve()
        if source.parent != self.archive_root.resolve() or not source.is_dir() or not (source / "world.json").is_file():
            raise ConfigError("归档项目不存在或已损坏")
        try:
            world = read_json(source / "world.json")
            title = str(world.get("title") or safe_id) if isinstance(world, dict) else safe_id
        except Exception as exc:
            raise ConfigError(f"无法读取归档项目标题：{exc}") from exc
        if str(confirm or "").strip() != title:
            raise ConfigError(f"确认文本不匹配。请完整输入项目标题「{title}」后再删除。")
        try:
            shutil.rmtree(source)
        except OSError as exc:
            raise EngineError(f"删除归档文件夹失败：{exc}") from exc
        meta = self._meta.setdefault("projects", {})
        meta.pop(safe_id, None)
        self._save_meta()
        self.refresh_registry()
        return {"ok": True, "deleted": safe_id, "title": title, "permanent": True, "library": self.library_payload()}

    def update_project_meta(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        if pid not in self.registry:
            raise ConfigError("项目不存在")
        current = self._get_meta(pid)
        if "favorite" in payload:
            if not isinstance(payload["favorite"], bool):
                raise ConfigError("favorite 必须是 true 或 false")
            current["favorite"] = payload["favorite"]
        if "tags" in payload:
            current["tags"] = _normalize_tags(payload["tags"])
        self._meta.setdefault("projects", {})[pid] = current
        self._save_meta()
        return {"ok": True, "id": pid, "meta": current, "summary": self.project_summary(pid), "library": self.library_payload()}

    # ---- in-app console: edit settings + run generation (v0.6.0) ------------
    def _console_status_lines(self, pid: str) -> list[str]:
        engine = self.engine(pid)
        rounds = engine.state.get("rounds") or []
        words = sum(len((record.get("prose") or "").replace("\n", "").replace(" ", "")) for record in rounds)
        lines = [f"项目：{pid}《{engine.project.title}》"]
        lines.append(f"章节：{len(rounds)} 章 · {words} 字 · 下一章：第 {len(rounds) + 1} 章")
        if rounds:
            progress = engine.chapter_progress()
            latest = rounds[-1]
            state_text = "导入原稿（已完成）" if latest.get("imported") else (
                f"未满 {progress['chars']}/{progress['target_chars']} 字，下次为剧情分叉（还差 {progress['remaining_chars']} 字）"
                if progress["needs_fork"] else f"已写满 {progress['chars']}/{progress['target_chars']} 字"
            )
            title = f" · {latest.get('chapter_title')}" if latest.get("chapter_title") else ""
            lines.append(f"最新：第 {latest['number']} 章{title} · {state_text} · 分叉 {progress.get('forks', 0)} 次")
        active = self.active_jobs.get(pid)
        queued = self.job_queues.get(pid) or []
        if active is not None:
            lines.append(f"生成：进行中 · 第 {active.number} 章" + ("（剧情分叉）" if active.fork else "（新章）") + f" · 已排队 {len(queued)}")
        elif queued:
            lines.append(f"生成：排队中 {len(queued)} 项（等待当前任务开始/结束）")
        else:
            lines.append("生成：空闲")
        runtime = self.runtime_models_payload(pid)
        llm = runtime.get("llm") or {}
        emb = runtime.get("embedding") or {}
        llm_state = "就绪" if llm.get("ready") else ("启动中" if llm.get("starting") else "未启动（按需加载）")
        emb_state = "未启用" if not emb.get("enabled", True) else ("就绪" if emb.get("ready") else ("启动中" if emb.get("starting") else "未启动（按需加载）"))
        lines.append(f"生成模型：{llm.get('model', '—')} · {llm_state}")
        lines.append(f"向量模型：{emb.get('model', '—')} · {emb_state} · ctx {emb.get('ctx_size', '—')} · pooling {emb.get('pooling', '—')}")
        lines.append(f"设定：种子 {engine.state.get('seed')} · 角色 {len(engine.characters)} · 关系 {len(engine.state.get('relations') or [])} 对 · 目标字数 {engine.generation.get('chapter_target_chars')} · 候选 {engine.generation.get('options_count')} · 出镜 {engine.generation.get('actors_per_round')}")
        try:
            memory_stats = engine.memory.stats() if engine.memory is not None else {}
            if memory_stats:
                lines.append(f"长期记忆：{memory_stats.get('chunks', 0)} 片段 · 章节 {memory_stats.get('chapters', [])} · 模型 {memory_stats.get('models', [])} · 维数 {memory_stats.get('dim', 0)}")
        except Exception:
            pass
        return lines

    def _console_preview(self, value: Any, limit: int = 84) -> str:
        if isinstance(value, str):
            text = value.replace("\n", " ⏎ ")
        elif isinstance(value, bool):
            text = "true" if value else "false"
        elif value is None:
            text = "null"
        elif isinstance(value, (int, float)):
            text = str(value)
        elif isinstance(value, dict):
            text = f"{{…}}（{len(value)} 项）"
        elif isinstance(value, list):
            text = f"[…]（{len(value)} 项）"
        else:
            text = str(value)
        return text if len(text) <= limit else text[: max(1, limit - 1)] + "…"

    def _console_name_context(self, pid: str, engine: NovelEngine | None = None) -> dict[str, Any]:
        """Name-abbreviation context for the console (source: shorthand table + settings.shorthand)."""
        engine = engine or self.engine(pid)
        ledger, rule = self._ensure_name_abbreviation_table(pid, engine=engine)
        roster = [
            {"code": str(item.get("code") or ""), "name": str(item.get("name") or ""), "role": str(item.get("role") or "")}
            for item in (ledger.get("roster") or [])
            if isinstance(item, dict) and item.get("code") and item.get("name")
        ]
        by_name = {item["name"]: item["code"] for item in roster}
        by_code = {item["code"].upper(): item["name"] for item in roster}
        order = {item["name"]: index for index, item in enumerate(roster)}
        enabled = bool(rule.get("use_name_abbreviations_in_console", True)) and bool(roster)
        return {"enabled": enabled, "roster": roster, "by_name": by_name, "by_code": by_code, "order": order, "rule": rule, "ledger": ledger, "engine": engine}

    def _console_character_labels(self, ctx: dict[str, Any]) -> str:
        return "、".join(f"{item['code']} {item['name']}" for item in ctx["roster"]) or "（无角色）"

    def _console_character_name(self, token: Any, ctx: dict[str, Any]) -> str:
        text = str(token or "").strip()
        if text in ctx["by_name"]:
            return text
        if text.upper() in ctx["by_code"]:
            return ctx["by_code"][text.upper()]
        raise console_mod.ConsoleError(f"找不到「{text}」；可用：{self._console_character_labels(ctx)}（见速记表人名缩写表）")

    def _console_pair_token(self, raw: Any, ctx: dict[str, Any]) -> tuple[str, str]:
        text = str(raw or "").strip()
        parts = text.split("|", 1)
        if len(parts) != 2:
            raise console_mod.ConsoleError(f"关系对格式应为 A|B（如 L|S）；可用：{self._console_character_labels(ctx)}")
        try:
            a = self._console_character_name(parts[0], ctx)
            b = self._console_character_name(parts[1], ctx)
        except console_mod.ConsoleError as exc:
            raise console_mod.ConsoleError(f"找不到「{text}」；可用：{self._console_character_labels(ctx)}（见速记表人名缩写表）") from exc
        if a == b:
            raise console_mod.ConsoleError("关系对的两个角色不能相同")
        if ctx["order"].get(a, 0) > ctx["order"].get(b, 0):
            a, b = b, a
        return a, b

    def _console_relation_names(self, token_a: Any, token_b: Any, ctx: dict[str, Any]) -> tuple[str, str]:
        raw_a, raw_b = str(token_a or "").strip(), str(token_b or "").strip()
        try:
            a = self._console_character_name(raw_a, ctx)
            b = self._console_character_name(raw_b, ctx)
        except console_mod.ConsoleError as exc:
            raise console_mod.ConsoleError(f"找不到「{raw_a}|{raw_b}」；可用：{self._console_character_labels(ctx)}（见速记表人名缩写表）") from exc
        if a == b:
            raise console_mod.ConsoleError("关系对的两个角色不能相同")
        if ctx["order"].get(a, 0) > ctx["order"].get(b, 0):
            a, b = b, a
        return a, b

    def _console_list_label(self, item: Any, ctx: dict[str, Any]) -> str | None:
        if not ctx["enabled"] or not isinstance(item, dict):
            return None
        name = str(item.get("name") or "")
        if name:
            code = ctx["by_name"].get(name)
            return f"[{code} {name}]" if code else f"[{name}]"
        a, b = str(item.get("a") or ""), str(item.get("b") or "")
        if a and b:
            ca, cb = ctx["by_name"].get(a), ctx["by_name"].get(b)
            if ca and cb:
                return f"[{ca}|{cb} {a}↔{b}]"
            return f"[{a}|{b}]"
        return None

    def _console_normalize_tokens(self, filename: str, tokens: list[Any], ctx: dict[str, Any]) -> tuple[list[Any], list[Any]]:
        """Map shorthand codes ↔ internal full names; return (internal_tokens, display_tokens)."""
        internal = list(tokens)
        display = list(tokens)
        enabled = bool(ctx["enabled"])
        if filename == "characters.json":
            if internal and isinstance(internal[0], str):
                token = internal[0]
                name = token if token in ctx["by_name"] else (ctx["by_code"].get(token.upper()) if token.upper() in ctx["by_code"] else None)
                if name:
                    internal[0] = name
                    display[0] = ctx["by_name"][name] if enabled else name
        elif filename == "relations.json" and internal:
            if internal[0] != "pairs":
                internal = ["pairs", *internal]
                display = ["pairs", *display]
            if len(internal) > 1 and isinstance(internal[1], str) and "|" in internal[1]:
                a, b = self._console_pair_token(internal[1], ctx)
                internal[1] = f"{a}|{b}"
                display[1] = f"{ctx['by_name'][a]}|{ctx['by_name'][b]}" if enabled else f"{a}|{b}"
        return internal, display

    def _console_display_target(self, filename: str, display_tokens: list[Any]) -> str:
        key = console_mod.FILE_TO_KEY.get(filename, filename)
        parts = [key]
        tokens = list(display_tokens)
        if filename == "relations.json" and tokens and tokens[0] != "pairs":
            tokens = ["pairs", *tokens]
        for index, token in enumerate(tokens):
            if filename == "characters.json" and index == 0 and isinstance(token, str):
                parts.append(f"[{token}]")
            elif filename == "relations.json" and index == 1 and isinstance(token, str):
                parts.append(f"[{token}]")
            elif isinstance(token, int):
                parts.append(f"[{token}]")
            else:
                parts.append("." + str(token))
        return "".join(parts)

    def _console_target_annotation(self, filename: str, internal_tokens: list[Any], ctx: dict[str, Any]) -> str:
        if not ctx["enabled"]:
            return ""
        if filename == "characters.json" and internal_tokens and isinstance(internal_tokens[0], str) and internal_tokens[0] in ctx["by_name"]:
            return f"（{internal_tokens[0]}）"
        if filename == "relations.json" and len(internal_tokens) >= 2 and internal_tokens[0] == "pairs" and isinstance(internal_tokens[1], str) and "|" in internal_tokens[1]:
            a, b = internal_tokens[1].split("|", 1)
            if a in ctx["by_name"] and b in ctx["by_name"]:
                return f"（{a}↔{b}）"
        return ""

    def _console_quick_lines(self, pid: str) -> list[str]:
        ctx = self._console_name_context(pid)
        engine = ctx["engine"]
        settings = engine.settings
        gen = settings.get("generation") or {}
        features = settings.get("features") or {}
        llm = settings.get("llm") or {}
        world = engine.project
        characters = engine.characters
        relations = engine.state.get("relations") or []
        if ctx["enabled"]:
            codes = ctx["by_name"]
            char_text = "、".join(f"{codes.get(c.name, '?')} {c.name}[{i}]" for i, c in enumerate(characters))
            char_example_name = codes.get(characters[0].name, characters[0].name) if characters else "L"
            rel_text = "、".join(f"{codes.get(r.get('a'), r.get('a'))}↔{codes.get(r.get('b'), r.get('b'))}[{i}]" for i, r in enumerate(relations))
            relation_example = (
                f"set relation {codes.get(relations[0].get('a'), relations[0].get('a'))} {codes.get(relations[0].get('b'), relations[0].get('b'))} tension 72"
                if relations else "set relation L S tension 72"
            )
            char_line = "角色：" + char_text + f"  ·  set character {char_example_name} role 领航员"
            rel_line = "关系：" + rel_text + "  ·  " + relation_example
            more_line = "更多：ls world · ls characters · ls characters[" + char_example_name + "] · ls relations · ls settings · help"
        else:
            char_example_name = characters[0].name if characters else "林雾"
            relation_example = (
                f"set relation {relations[0].get('a')} {relations[0].get('b')} tension 72"
                if relations else "set relation A B tension 72"
            )
            char_line = "角色：" + "、".join(f"{c.name}[{i}]" for i, c in enumerate(characters)) + "  ·  set character 林雾 role 领航员".replace("林雾", char_example_name)
            rel_line = "关系：" + "、".join(f"{r.get('a')}↔{r.get('b')}[{i}]" for i, r in enumerate(relations)) + "  ·  " + relation_example
            more_line = "更多：ls world · ls characters · ls characters[林雾] · ls relations · ls settings · help".replace("林雾", char_example_name)
        lines = [
            "常用设定（set 别名 值；例：set target 2500）",
            f"  target 目标字数 {gen.get('chapter_target_chars')} · words 每轮 {gen.get('words_per_round')} · options 候选 {gen.get('options_count')} · actors 出镜 {gen.get('actors_per_round')} · history 历史 {gen.get('history_chars')}",
            f"  temperature 温度 {llm.get('temperature')} · memory 记忆 {str(bool(features.get('memory'))).lower()}",
            f"  title 书名 = {self._console_preview(getattr(world, 'title', ''), 36)}",
            f"  premise 简介 = {self._console_preview(getattr(world, 'premise', ''), 40)}",
            f"  tone 基调 = {self._console_preview(getattr(world, 'tone', ''), 40)}",
            char_line,
            rel_line,
            more_line,
        ]
        return lines

    def _console_ls_lines(self, pid: str, rest: str) -> list[str]:
        ctx = self._console_name_context(pid)
        text = (rest or "").strip()
        if not text or text.lower() in ("quick", "config", "常用"):
            return self._console_quick_lines(pid)
        character_match = re.match(r"^(?:character|char|角色)\s+(\S+)$", text, re.S)
        relation_match = re.match(r"^(?:relation|rel|关系)\s+(\S+)\s+(\S+)$", text, re.S)
        first_code = ctx["roster"][0]["code"] if ctx["enabled"] and ctx["roster"] else "林雾"
        pair_code = f"{ctx['roster'][0]['code']}|{ctx['roster'][1]['code']}" if ctx["enabled"] and len(ctx["roster"]) >= 2 else "林雾|沈砚"
        if character_match:
            text = f"characters[{self._console_character_name(character_match.group(1), ctx)}]"
        elif relation_match:
            a, b = self._console_relation_names(relation_match.group(1), relation_match.group(2), ctx)
            text = f"relations.pairs[{a}|{b}]"
        elif not re.match(r"^(?:world|characters|relations|settings)(?:\.json)?(?:[.\[]|$)", text, re.I):
            expanded = console_mod.expand_alias(text)
            if expanded == text:
                # 允许 ls character 林雾 / ls relation A B 之外的自然写法：ls 林雾
                raise console_mod.ConsoleError(f"ls 用法：ls [world | characters | characters[{first_code}] | relations | relations[{pair_code}] | settings | settings.generation]；或 ls 查看常用设定")
            text = expanded
        filename, tokens = console_mod.parse_target(text)
        if filename == "settings.json":
            data = load_settings(self.registry[pid])
        elif filename == "characters.json":
            data = load_character_card_payloads(self.registry[pid])
        else:
            data = read_json(self.registry[pid] / filename)
        internal_tokens, display_tokens = self._console_normalize_tokens(filename, tokens, ctx)
        if filename == "relations.json":
            if not internal_tokens:
                internal_tokens, display_tokens = ["pairs"], ["pairs"]
            elif internal_tokens[0] != "pairs":
                internal_tokens = ["pairs", *internal_tokens]
                display_tokens = ["pairs", *display_tokens]
        display = (lambda item: self._console_list_label(item, ctx)) if ctx["enabled"] else None
        value = console_mod.resolve_path(data, internal_tokens, display=display)
        base = self._console_display_target(filename, display_tokens)
        annotation = self._console_target_annotation(filename, internal_tokens, ctx)
        lines: list[str] = []
        if isinstance(value, dict):
            if ctx["enabled"] and filename == "characters.json" and len(internal_tokens) == 1 and internal_tokens[0] in ctx["by_name"]:
                code = ctx["by_name"][internal_tokens[0]]
                lines.append(f"人名缩写：{code} = {internal_tokens[0]}（人名缩写表规则见速记表 / settings.shorthand）")
            elif ctx["enabled"] and filename == "relations.json" and len(internal_tokens) >= 2 and internal_tokens[0] == "pairs" and isinstance(internal_tokens[1], str) and "|" in internal_tokens[1]:
                a, b = internal_tokens[1].split("|", 1)
                ca, cb = ctx["by_name"].get(a), ctx["by_name"].get(b)
                if ca and cb:
                    lines.append(f"人名缩写：{ca} ↔ {cb} = {a} ↔ {b}")
            body_count = 0
            for key, item in value.items():
                full = ""
                if filename == "settings.json":
                    full = "settings." + ".".join([*(str(t) for t in internal_tokens), str(key)])
                elif filename == "world.json" and not internal_tokens:
                    full = f"world.{key}"
                hint = console_mod.FIELD_HINTS.get(full, "")
                if filename == "characters.json":
                    hint = console_mod.CHARACTER_FIELD_HINTS.get(str(key), "")
                elif filename == "relations.json":
                    hint = console_mod.RELATION_FIELD_HINTS.get(str(key), "")
                if isinstance(item, dict):
                    preview = f"{{…}}（{len(item)} 项）→ ls {base}.{key}"
                elif isinstance(item, list):
                    preview = f"[…]（{len(item)} 项）"
                else:
                    preview = self._console_preview(item)
                lines.append(f"{key} = {preview}" + (f"   · {hint}" if hint else ""))
                body_count += 1
            if not body_count:
                lines.append("（空对象）")
            if filename == "settings.json" and not internal_tokens:
                lines.append("更多：ls settings.llm · ls settings.generation · ls settings.embedding · ls settings.features · ls settings.routing · ls settings.shorthand")
            elif filename == "world.json" and not internal_tokens:
                lines.append("用法：set world.<字段> <值>；字段说明见上；Tab 可动态补全")
            elif ctx["enabled"] and filename == "characters.json" and len(internal_tokens) == 1 and isinstance(internal_tokens[0], str) and internal_tokens[0] in ctx["by_name"]:
                name = internal_tokens[0]
                code = ctx["by_name"][name]
                lines.append(f"用法：set character {code} <字段> <值>；也可 set characters[{code}].<字段> <值>；Tab 可动态补全")
            elif ctx["enabled"] and filename == "relations.json" and len(internal_tokens) == 2 and internal_tokens[0] == "pairs" and isinstance(internal_tokens[1], str) and "|" in internal_tokens[1]:
                a, b = internal_tokens[1].split("|", 1)
                ca, cb = ctx["by_name"].get(a), ctx["by_name"].get(b)
                lines.append(f"用法：set relation {ca} {cb} <字段> <值>；也可 set relations.pairs[{ca}|{cb}].<字段> <值>；Tab 可动态补全")
            else:
                lines.append(f"用法：set {base}.<字段> <值>；Tab 可动态补全")
        elif isinstance(value, list):
            if not value:
                lines.append("（空列表）")
            if filename == "characters.json" and value and ctx["enabled"]:
                lines.append("人名缩写表：" + " · ".join(f"{ctx['by_name'].get(item.get('name'), '?')} = {item.get('name')}" for item in value if isinstance(item, dict)))
            for index, item in enumerate(value):
                if isinstance(item, dict) and item.get("name"):
                    role = item.get("role") or ""
                    name = item["name"]
                    code = ctx["by_name"].get(name) if ctx["enabled"] else None
                    label_prefix = f"{code} {name}" if code else f"[{index}] {name}"
                    lines.append(label_prefix + (f" · {role}" if role else "") + f"   → set character {code or name} <字段> <值>")
                elif isinstance(item, dict) and item.get("a") and item.get("b"):
                    a, b = item["a"], item["b"]
                    if ctx["enabled"]:
                        ca, cb = ctx["by_name"].get(a, a), ctx["by_name"].get(b, b)
                        lines.append(f"{ca}↔{cb} {a}↔{b} · 信任 {item.get('trust')} / 好感 {item.get('affinity')} / 张力 {item.get('tension')}   → set relation {ca} {cb} tension 72")
                    else:
                        lines.append(f"[{index}] {a} ↔ {b} · 信任 {item.get('trust')} / 好感 {item.get('affinity')} / 张力 {item.get('tension')}   → set relation {a} {b} tension 72")
                else:
                    lines.append(f"[{index}] {self._console_preview(item)}")
            if filename == "characters.json":
                if ctx["enabled"]:
                    lines.append(f"用法：set character {first_code} <字段> <值>（如 set character {first_code} role 领航员）；也可 set characters[{first_code}].role 角色；人名缩写规则见速记表")
                else:
                    lines.append("用法：set character <名字> <字段> <值>（如 set character 林雾 role 领航员）；也可 set characters[0].role 角色")
            elif filename == "relations.json":
                if ctx["enabled"]:
                    first_pair = next((item for item in value if isinstance(item, dict) and item.get("a") and item.get("b")), None)
                    example_pair = f"{ctx['by_name'].get(first_pair['a'], first_pair['a'])} {ctx['by_name'].get(first_pair['b'], first_pair['b'])}" if first_pair else "L S"
                    lines.append(f"用法：set relation {example_pair} <字段> <值>（trust / affinity / tension / note）；也可 set relations.pairs[{example_pair.replace(' ', '|')}].tension 72")
                else:
                    lines.append("用法：set relation <A> <B> <字段> <值>（trust / affinity / tension / note）；也可 set relations.pairs[0].tension 72")
        else:
            lines.append(f"{base}{annotation} = {self._console_preview(value, 200)}")
        return lines

    def console_schema(self, pid: str) -> dict[str, Any]:
        """Dynamic field list for console discovery / Tab completion."""
        if pid not in self.registry:
            raise ConfigError("项目不存在")
        ctx = self._console_name_context(pid)
        world = read_json(self.registry[pid] / "world.json")
        characters = load_character_card_payloads(self.registry[pid])
        relations = read_json(self.registry[pid] / "relations.json") if (self.registry[pid] / "relations.json").is_file() else {}
        settings = load_settings(self.registry[pid])
        paths: list[str] = []
        containers: list[str] = []
        seen_paths: set[str] = set()
        seen_containers: set[str] = set()

        def add_path(item: str) -> None:
            if item and item not in seen_paths:
                seen_paths.add(item)
                paths.append(item)

        def add_container(item: str) -> None:
            if item and item not in seen_containers:
                seen_containers.add(item)
                containers.append(item)

        def walk(value: Any, prefix: str, depth: int = 0) -> None:
            if isinstance(value, dict) and value and depth < 5:
                for key, child in value.items():
                    child_path = f"{prefix}.{key}" if prefix else str(key)
                    if isinstance(child, (dict, list)):
                        add_container(child_path)
                        walk(child, child_path, depth + 1)
                    else:
                        add_path(child_path)
            elif isinstance(value, list) and depth < 2:
                for index, child in enumerate(value[:12]):
                    child_path = f"{prefix}[{index}]"
                    if isinstance(child, dict) and child and child.get("name"):
                        named = f"{prefix}[{child['name']}]"
                        add_container(named)
                        for key, item in child.items():
                            add_path(f"{named}.{key}")
                    if isinstance(child, dict):
                        add_container(child_path)
                        for key in child:
                            add_path(f"{child_path}.{key}")
                    else:
                        add_path(child_path)
            else:
                add_path(prefix)

        add_container("world")
        walk(world, "world")
        add_container("characters")
        for index, character in enumerate(characters or []):
            if not isinstance(character, dict):
                continue
            name = str(character.get("name") or "").strip()
            code = ctx["by_name"].get(name) if ctx["enabled"] else None
            if code:
                named, dotted = f"characters[{code}]", f"characters.{code}"
                add_container(named)
                add_container(dotted)
                for key in character:
                    add_path(f"{named}.{key}")
                    add_path(f"{dotted}.{key}")
            else:
                numeric = f"characters[{index}]"
                add_container(numeric)
                named = f"characters[{name}]" if name else ""
                dotted = f"characters.{name}" if name else ""
                if named:
                    add_container(named)
                    add_container(dotted)
                for key in character:
                    add_path(f"{numeric}.{key}")
                    if named:
                        add_path(f"{named}.{key}")
                        add_path(f"{dotted}.{key}")
        add_container("relations")
        add_container("relations.pairs")
        pairs = relations.get("pairs") if isinstance(relations, dict) else relations
        for index, pair in enumerate(pairs or []):
            if not isinstance(pair, dict):
                continue
            a, b = str(pair.get("a") or ""), str(pair.get("b") or "")
            ca, cb = ctx["by_name"].get(a), ctx["by_name"].get(b)
            if ctx["enabled"] and ca and cb:
                named, dotted = f"relations.pairs[{ca}|{cb}]", f"relations.pairs.{ca}|{cb}"
                add_container(named)
                add_container(dotted)
                for key in pair:
                    add_path(f"{named}.{key}")
                    add_path(f"{dotted}.{key}")
            else:
                numeric = f"relations.pairs[{index}]"
                add_container(numeric)
                named = f"relations.pairs[{a}|{b}]" if a and b else ""
                dotted = f"relations.pairs.{a}|{b}" if a and b else ""
                if named:
                    add_container(named)
                    add_container(dotted)
                for key in pair:
                    add_path(f"{numeric}.{key}")
                    if named:
                        add_path(f"{named}.{key}")
                        add_path(f"{dotted}.{key}")
        add_container("settings")
        # settings 合并默认值，使 chapter_target_chars / embedding.ctx_size 等默认可被补全
        walk(settings, "settings")
        for group in ("llm", "generation", "embedding", "features", "routing", "shorthand"):
            add_container(f"settings.{group}")
        abbreviations = ctx["ledger"].get("name_abbreviations") or {}
        return {
            "ok": True,
            "paths": paths[:600],
            "containers": containers[:200],
            "aliases": sorted(set(console_mod.QUICK_ALIASES.keys())),
            "hints": {path: hint for path, hint in console_mod.FIELD_HINTS.items() if path in seen_paths or path.startswith("settings.")},
            "name_abbreviations": {
                "enabled": ctx["enabled"],
                "rule": abbreviations.get("rule") or ctx["rule"].get("name_abbreviation_rule") or "",
                "by_code": ctx["ledger"].get("by_code") or {item["code"]: item["name"] for item in ctx["roster"]},
                "table": abbreviations.get("table") or [{"code": item["code"], "name": item["name"]} for item in ctx["roster"]],
            },
        }

    def console_exec(self, pid: str, command: str) -> dict[str, Any]:
        """Execute one in-app console command (whitelisted: get/set/generate/status/...)."""
        if pid not in self.registry:
            raise ConfigError("项目不存在")
        line = str(command or "").strip()
        if not line:
            return {"ok": False, "kind": "error", "output": ["请输入命令；输入 help 查看可用命令。"], "refresh": False}
        try:
            name, rest = console_mod.split_command(line)
            cmd = name.lower()
            ctx = self._console_name_context(pid)
            if cmd in ("help", "?", "h"):
                help_lines = list(console_mod.HELP_LINES)
                help_lines.append("")
                if ctx["enabled"]:
                    help_lines.append("当前项目人名缩写表：" + "、".join(f"{item['code']}={item['name']}" for item in ctx["roster"]) + "（来源：速记表 shorthand.json；规则同步在 settings.shorthand）")
                else:
                    help_lines.append("当前项目控制台人名使用全名（settings.shorthand.use_name_abbreviations_in_console=false）；速记表人名缩写表仍已创建。")
                return {"ok": True, "kind": "system", "output": help_lines, "refresh": False}
            if cmd == "status":
                return {"ok": True, "kind": "output", "output": self._console_status_lines(pid), "refresh": False}
            if cmd == "projects":
                library = self.library_payload()
                lines = []
                for item in library.get("projects") or []:
                    mark = "*" if item["id"] == pid else " "
                    lines.append(f"{mark} {item['id']}  《{item['title']}》  {item.get('rounds', 0)} 章 · {item.get('words', 0)} 字")
                lines.append("用法：open <项目目录> 切换当前项目；例如 open spinning_mist_01")
                return {"ok": True, "kind": "output", "output": lines, "refresh": False}
            if cmd == "open":
                target = console_mod.strip_quotes(rest)
                if target not in self.registry:
                    raise console_mod.ConsoleError(f"项目不存在：{target or '（空）'}；用 projects 查看目录名")
                title = self.engine(target).project.title
                return {
                    "ok": True, "kind": "success",
                    "output": [f"将打开《{title}》（{target}）…"],
                    "refresh": False,
                    "action": {"type": "open_project", "id": target},
                }
            if cmd in ("ls", "list", "fields"):
                return {"ok": True, "kind": "output", "output": self._console_ls_lines(pid, rest), "refresh": False}
            if cmd in ("quick", "config", "常用", "settings"):
                return {"ok": True, "kind": "output", "output": self._console_quick_lines(pid), "refresh": False}
            if cmd == "get":
                raw_rest = rest.strip()
                if raw_rest.lower() in ("quick", "config", "常用"):
                    return {"ok": True, "kind": "output", "output": self._console_quick_lines(pid), "refresh": False}
                character_match = re.match(r"^(?:character|char|角色)\s+(\S+)$", raw_rest, re.S)
                relation_match = re.match(r"^(?:relation|rel|关系)\s+(\S+)\s+(\S+)$", raw_rest, re.S)
                alias_label = ""
                if character_match:
                    char_name = self._console_character_name(character_match.group(1), ctx)
                    target_text = f"characters[{char_name}]"
                elif relation_match:
                    a, b = self._console_relation_names(relation_match.group(1), relation_match.group(2), ctx)
                    target_text = f"relations.pairs[{a}|{b}]"
                else:
                    target_text = console_mod.expand_alias(raw_rest)
                    if target_text != raw_rest:
                        alias_label = f"{raw_rest} ({target_text})"
                filename, tokens = console_mod.parse_target(target_text)
                path = self.registry[pid] / filename
                if not path.is_file():
                    raise console_mod.ConsoleError(f"设定文件不存在：{filename}")
                if filename == "settings.json":
                    data = load_settings(self.registry[pid])
                elif filename == "characters.json":
                    data = load_character_card_payloads(self.registry[pid])
                else:
                    data = read_json(path)
                internal_tokens, display_tokens = self._console_normalize_tokens(filename, tokens, ctx)
                if not internal_tokens:
                    rendered = json.dumps(data, ensure_ascii=False, indent=2)
                    return {"ok": True, "kind": "output", "output": rendered.splitlines()[:400], "refresh": False}
                display = (lambda item: self._console_list_label(item, ctx)) if ctx["enabled"] else None
                value = console_mod.resolve_path(data, internal_tokens, display=display)
                label = alias_label or (self._console_display_target(filename, display_tokens) + self._console_target_annotation(filename, internal_tokens, ctx))
                val_text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
                output = f"{label} = {val_text}".splitlines()
                return {"ok": True, "kind": "output", "output": output[:400], "refresh": False}
            if cmd == "set":
                raw_rest = rest.strip()
                raw_value = ""
                alias_label = ""
                target_text = ""
                code_hint = ctx["roster"][0]["code"] if ctx["enabled"] and ctx["roster"] else "林雾"
                pair_hint = f"{ctx['roster'][0]['code']} {ctx['roster'][1]['code']}" if ctx["enabled"] and len(ctx["roster"]) >= 2 else "林雾 沈砚"
                character_shorthand = re.match(r"^(?:character|char|角色)(?:\s+(.*))?$", raw_rest, re.S)
                relation_shorthand = re.match(r"^(?:relation|rel|关系)(?:\s+(.*))?$", raw_rest, re.S)
                if character_shorthand:
                    parts = (character_shorthand.group(1) or "").strip()
                    pieces = parts.split(None, 2) if parts else []
                    if len(pieces) < 3:
                        raise console_mod.ConsoleError(f"用法：set character <角色名> <字段> <值>（可写速记表缩写，如 set character {code_hint} role 领航员；全名也可）；先 ls characters 查看角色与缩写")
                    char_name = self._console_character_name(pieces[0], ctx)
                    target_text = f"characters[{char_name}].{pieces[1]}"
                    raw_value = pieces[2]
                elif relation_shorthand:
                    parts = (relation_shorthand.group(1) or "").strip()
                    pieces = parts.split(None, 3) if parts else []
                    if len(pieces) < 4:
                        raise console_mod.ConsoleError(f"用法：set relation <A> <B> <字段> <值>（A/B 可写速记表缩写，如 set relation {pair_hint} tension 72；全名也可）；先 ls relations 查看关系")
                    a, b = self._console_relation_names(pieces[0], pieces[1], ctx)
                    target_text = f"relations.pairs[{a}|{b}].{pieces[2]}"
                    raw_value = pieces[3]
                else:
                    raw_target, _, raw_value = raw_rest.partition(" ")
                    if not raw_target or not raw_value.strip():
                        raise console_mod.ConsoleError("用法：set <路径> <值>；例如 set world.title \"Spinning Mist 08 · 新章\" 或 set settings.generation.chapter_target_chars 2500（快捷别名见 quick）")
                    expanded = console_mod.expand_alias(raw_target)
                    if expanded != raw_target:
                        alias_label = f"{raw_target} ({expanded})"
                    target_text = expanded
                if not raw_value.strip():
                    raise console_mod.ConsoleError("缺少要设置的值；例如 set world.premise \"新的简介\"")
                filename, tokens = console_mod.parse_target(target_text)
                if not tokens:
                    raise console_mod.ConsoleError("set 需要具体字段路径，例如 set world.title \"新书名\"")
                internal_tokens, display_tokens = self._console_normalize_tokens(filename, tokens, ctx)
                display = (lambda item: self._console_list_label(item, ctx)) if ctx["enabled"] else None
                if filename == "settings.json" and internal_tokens in (["features", "memory"], ["features", "relations"]) and raw_value.strip().lower() in ("on", "off", "开", "关"):
                    raw_value = "true" if raw_value.strip().lower() in ("on", "开") else "false"
                if filename == "world.json" and internal_tokens == ["title"]:
                    value = console_mod.parse_value(raw_value)
                    if not isinstance(value, str):
                        raise console_mod.ConsoleError("world.title 必须是字符串")
                    old_title = self.engine(pid).project.title
                    result = self.rename_project(pid, {"title": value})
                    old_text = json.dumps(old_title, ensure_ascii=False)
                    label = alias_label or "world.title"
                    lines = [
                        result["message"],
                        f"{label} = {json.dumps(result['title'], ensure_ascii=False)}" + (f"（原 {old_text}）" if old_title != result["title"] else "（值未变化）"),
                    ]
                    return {"ok": True, "kind": "success", "output": lines, "refresh": True}
                value = console_mod.parse_value(raw_value)
                path = self.registry[pid] / filename
                if not path.is_file():
                    raise console_mod.ConsoleError(f"设定文件不存在：{filename}")
                raw = load_character_card_payloads(self.registry[pid]) if filename == "characters.json" else read_json(path)
                old_value: Any = None
                if filename == "settings.json":
                    merged = load_settings(self.registry[pid])
                    console_mod.resolve_path(merged, internal_tokens, display=display)
                    try:
                        old_value = console_mod.resolve_path(raw, internal_tokens, display=display)
                    except console_mod.ConsoleError:
                        old_value = console_mod.resolve_path(merged, internal_tokens, display=display)
                    try:
                        console_mod.set_path(raw, internal_tokens, value, display=display)
                    except console_mod.ConsoleError:
                        console_mod.set_path(raw, internal_tokens, value, allow_create=True, display=display)
                else:
                    old_value = console_mod.resolve_path(raw, internal_tokens, display=display)
                    console_mod.set_path(raw, internal_tokens, value, display=display)
                result = self.save_project_file(pid, filename, json.dumps(raw, ensure_ascii=False, indent=2) + "\n")
                assert result.get("ok")
                label = alias_label or (self._console_display_target(filename, display_tokens) + self._console_target_annotation(filename, internal_tokens, ctx))
                new_text = console_mod.format_set_value(value)
                old_text = console_mod.format_set_value(old_value) if old_value is not None else "—"
                lines = [
                    f"已保存 {label} = {new_text} → {filename}" + (f"（原 {old_text}）" if old_text != new_text else "（值未变化）"),
                    "已通过与设定编辑器相同的校验并写入。",
                ]
                if filename == "settings.json":
                    lines.append("下一次生成/页面刷新时使用新设定；正在运行的生成任务继续使用开始时的旧设置。")
                elif filename == "relations.json":
                    lines.append("关系图与 state.json 中的关系数值已同步更新。")
                else:
                    lines.append("页面将刷新当前项目；后续生成使用新设定。")
                if filename == "characters.json":
                    self._ensure_name_abbreviation_table(pid)
                    lines.append("人名缩写表已随角色同步（速记表 / settings.shorthand）。")
                return {"ok": True, "kind": "success", "output": lines, "refresh": True}
            if cmd in ("generate", "run", "next"):
                queued_count = len(self.job_queues.get(pid) or [])
                if queued_count >= 1:
                    raise EngineError("已有一个排队任务；等它开始或完成后再运行（避免一次排太多）")
                note = console_mod.strip_quotes(rest)
                job = self.start_generation(pid, note, {}, None, None)
                if job.queued:
                    head = f"已排队：当前生成结束后自动开始（预测第 {job.number} 章，{'剧情分叉' if job.fork else '新章'}，目标 {job.target_chars} 字）"
                else:
                    head = f"已开始生成：第 {job.number} 章 · {'剧情分叉续写' if job.fork else '新章'}（目标 {job.target_chars} 字）"
                lines = [head]
                if note:
                    lines.append("导演指示：" + note)
                lines.append("进度会实时显示在本控制台；完成后自动打开最新章节。")
                return {
                    "ok": True, "kind": "success", "output": lines, "refresh": False,
                    "action": {
                        "type": "generation", "job_id": job.id, "pid": pid,
                        "url": f"/api/jobs/{job.id}/events", "queued": bool(job.queued),
                        "number": job.number, "fork": bool(job.fork),
                    },
                }
            if cmd == "export":
                fmt = console_mod.strip_quotes(rest).lower() or "md"
                if fmt not in ("md", "txt"):
                    raise console_mod.ConsoleError("用法：export [md|txt]")
                if not (self.engine(pid).state.get("rounds") or []):
                    raise console_mod.ConsoleError("还没有完成的章节，先生成（generate）再导出")
                return {"ok": True, "kind": "success", "output": [f"正在导出 {fmt.upper()}…"], "refresh": False, "action": {"type": "export", "format": fmt}}
            if cmd in ("clear", "cls"):
                return {"ok": True, "kind": "success", "output": [], "refresh": False, "action": {"type": "clear"}}
            raise console_mod.ConsoleError(f"未知命令：{name}。输入 help 查看可用命令。")
        except console_mod.ConsoleError as exc:
            return {"ok": False, "kind": "error", "output": ["错误：" + str(exc)], "refresh": False}
        except (ConfigError, EngineError, LLMError, comic_mod.ComicError, imagegen_mod.ImageGenerationError, dubbing_mod.DubbingError, jianying_export_mod.JianyingExportError, layer_split_mod.LayerSplitError, dynamic_comic_mod.DynamicComicError) as exc:
            return {"ok": False, "kind": "error", "output": ["错误：" + str(exc)], "refresh": False}

    # ---- external manuscript import (v0.5.0) -------------------------------
    def preview_import(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Decode/extract/split an external manuscript without modifying any project."""
        analysis = text_import.analyze_import(payload)
        return text_import.preview_payload(analysis)

    def _next_spinning_mist_name(self) -> str:
        highest = 0
        for name in self.registry:
            match = re.match(r"^spinning_mist_(\d+)$", str(name))
            if match:
                highest = max(highest, int(match.group(1)))
        candidate_no = highest + 1
        while (self.registry.get(f"spinning_mist_{candidate_no:02d}") is not None):
            candidate_no += 1
        return f"spinning_mist_{candidate_no:02d}"

    def _append_imported_chapters(self, pid: str, chapters: list[dict[str, Any]], *, file_name: str) -> dict[str, Any]:
        path = self.registry[pid]
        with self.state_lock(pid):
            if any(self.active_jobs.values()) or any(bool(queue) for queue in self.job_queues.values()):
                raise EngineError("正在生成章节，等本轮完成后再导入外部文本")
            lock = self.project_locks.get(pid)
            if lock is not None and lock.locked():
                raise EngineError("正在生成章节，等本轮完成后再导入外部文本")
            engine = self.engine(pid)
            state = engine.state
            rounds = state["rounds"]
            first_round = len(rounds) + 1
            now = _iso_time()
            cast = [character.name for character in engine.characters]
            for offset, chapter in enumerate(chapters):
                rounds.append(text_import.imported_round_record(
                    first_round + offset, int(state["seed"]), chapter,
                    file_name=file_name, now_iso=now, cast=cast,
                ))
            engine._save_state()
            engine._write_novel("md", path / "novel.md")
            self.invalidate_engine(pid)
            return {"first_round": first_round, "last_round": len(rounds), "chapters": len(chapters)}

    def import_external_text(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Import an already-written manuscript as a new project or as appended chapters."""
        mode = str(payload.get("mode") or "new").strip().lower()
        if mode not in ("new", "append"):
            raise ConfigError("mode 只能是 new 或 append")
        analysis = text_import.analyze_import(payload)
        chapters = analysis["chapters"]
        file_name = analysis["file_name"]
        created = False
        pid = ""
        if mode == "new":
            title = str(payload.get("title") or "").strip() or analysis["suggested_title"]
            if not title:
                raise ConfigError("请填写新项目的书名，或使用带标题的文件名/Markdown 标题")
            name = str(payload.get("name") or "").strip() or self._next_spinning_mist_name()
            created_payload = {"name": name, "title": title, "template": str(payload.get("template") or "blank")}
            if payload.get("tags"):
                created_payload["tags"] = payload.get("tags")
            result = self.create_project(created_payload)
            pid = result["id"]
            created = True
        else:
            pid = str(payload.get("pid") or "").strip()
            if pid not in self.registry:
                raise ConfigError("要追加导入的项目不存在")
            if any(self.active_jobs.values()) or any(bool(queue) for queue in self.job_queues.values()):
                raise EngineError("正在生成章节，等本轮完成后再导入外部文本")
            lock = self.project_locks.get(pid)
            if lock is not None and lock.locked():
                raise EngineError("正在生成章节，等本轮完成后再导入外部文本")
        try:
            appended = self._append_imported_chapters(pid, chapters, file_name=file_name)
        except Exception:
            if created:
                try:
                    path = self.registry.get(pid)
                    if path is not None and path.exists():
                        shutil.rmtree(path, ignore_errors=True)
                    self._meta.get("projects", {}).pop(pid, None)
                    self._save_meta()
                    self.registry.pop(pid, None)
                    self.invalidate_engine(pid)
                    self.refresh_registry()
                except Exception:
                    pass
            raise
        detail = self.project_detail(pid)
        library = self.library_payload()
        total = int(analysis["total_chars"])
        message = f"已从《{file_name}》导入 {len(chapters)} 章（约 {total} 字）到《{detail['title']}》"
        if mode == "new":
            message += "，并创建新项目"
        return {
            "ok": True,
            "mode": mode,
            "id": pid,
            "is_new": created,
            "title": detail["title"],
            "imported": {
                "file_name": file_name,
                "chapters": len(chapters),
                "total_chars": total,
                "first_round": appended["first_round"],
                "last_round": appended["last_round"],
                "titles": [item.get("title") or "" for item in chapters],
            },
            "message": message,
            "detail": detail,
            "library": library,
        }

    def rename_project(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Rename a project's title (world.json/shorthand/novel.md) and/or its folder/id."""
        if pid not in self.registry:
            raise ConfigError("项目不存在")
        if any(self.active_jobs.values()) or any(bool(queue) for queue in self.job_queues.values()):
            raise EngineError("正在生成章节，等本轮完成后再重命名项目")
        lock = self.project_locks.get(pid)
        if lock is not None and lock.locked():
            raise EngineError("正在生成章节，等本轮完成后再重命名项目")
        old_path = self.registry[pid]
        new_title: str | None = None
        if "title" in payload and payload.get("title") is not None:
            new_title = _validate_project_title(payload.get("title"))
        new_name: str | None = None
        if "name" in payload and payload.get("name") is not None and str(payload.get("name")).strip():
            new_name = _validate_project_folder_name(payload.get("name"))
        target_id = new_name or pid
        current_world = read_json(old_path / "world.json")
        current_title = str(current_world.get("title") or "")
        title_changed = new_title is not None and new_title != current_title
        renamed = target_id != pid
        if renamed:
            for existing_id, path in self.registry.items():
                if existing_id == pid:
                    continue
                if existing_id.lower() == target_id.lower() or path.name.lower() == target_id.lower():
                    raise ConfigError("项目目录名已存在：" + target_id)
            target_path = old_path.parent / target_id
            if target_path.exists() and target_path.resolve() != old_path.resolve():
                raise ConfigError("目标目录已存在：" + target_id)
            if target_path.resolve() == old_path.resolve():
                # Windows treats names differing only by case as the same directory; reject as a no-op rename.
                if target_id == pid:
                    renamed = False
                else:
                    raise ConfigError("仅修改目录大小写暂不支持；请换一个不同的目录名")
        if not title_changed and not renamed:
            return {"ok": True, "id": pid, "renamed": False, "title": current_title, "message": "没有需要修改的标题或目录名", "detail": self.project_detail(pid), "library": self.library_payload()}
        with self.state_lock(pid):
            if title_changed:
                world = dict(current_world)
                world["title"] = new_title
                _atomic_write_text(old_path / "world.json", json.dumps(world, ensure_ascii=False, indent=2) + "\n")
                self.invalidate_engine(pid)
                sh_path = old_path / "shorthand.json"
                if sh_path.exists():
                    try:
                        sh = read_json(sh_path)
                        if isinstance(sh, dict):
                            sh["title"] = new_title
                            _atomic_write_text(sh_path, json.dumps(sh, ensure_ascii=False, indent=2) + "\n")
                    except Exception:
                        pass
            new_pid = pid
            new_path = old_path
            if renamed:
                self.invalidate_engine(pid)
                target_path = old_path.parent / target_id
                shutil.move(str(old_path), str(target_path))
                meta_projects = self._meta.setdefault("projects", {})
                if pid in meta_projects:
                    meta_projects[target_id] = meta_projects.pop(pid)
                    self._save_meta()
                old_lock = self.project_locks.pop(pid, None)
                if old_lock is not None:
                    self.project_locks[target_id] = old_lock
                old_state_lock = self.state_locks.pop(pid, None)
                if old_state_lock is not None:
                    self.state_locks[target_id] = old_state_lock
                self.registry.pop(pid, None)
                self.registry[target_id] = target_path.resolve()
                if self._default_project_path is not None and self._default_project_path.resolve() == old_path.resolve():
                    self._default_project_path = target_path.resolve()
                new_pid, new_path = target_id, target_path.resolve()
                self.invalidate_engine(new_pid)
            engine = self.engine(new_pid)
            try:
                engine.shorthand = shorthand_mod.ensure_shorthand(new_path, engine.characters, engine.state, engine.project.title)
                shorthand_mod.save_shorthand(new_path, engine.shorthand, engine.project.title)
                engine._write_novel("md", new_path / "novel.md")
            except Exception:
                pass
        return {
            "ok": True,
            "id": new_pid,
            "old_id": pid,
            "renamed": renamed,
            "title": engine.project.title,
            "message": f"已重命名为《{engine.project.title}》" + (f"，目录 projects/{new_pid}" if renamed else ""),
            "detail": self.project_detail(new_pid),
            "library": self.library_payload(),
        }

    def project_detail(self, pid: str) -> dict[str, Any]:
        abbreviation_ledger, abbreviation_rule = self._ensure_name_abbreviation_table(pid)
        engine = self.engine(pid)
        try:
            live2d_info = live2d_mod.ensure_live2d_project(self.registry[pid])
            live2d_hd_count = len(live2d_mod.list_live2d_hd(self.registry[pid]))
        except Exception as exc:
            live2d_info = {"ok": False, "count": 0, "models": [], "rebuilt": 0, "error": f"{type(exc).__name__}: {exc}"}
            live2d_hd_count = 0
        state = engine.state
        world = asdict(engine.project)
        characters = [asdict(character) for character in engine.characters]
        settings = engine.settings
        memory_stats = engine.memory.stats() if engine.memory is not None else {"chunks": 0, "chapters": []}
        rounds = state["rounds"]
        role_by_name = {character.name: character.role for character in engine.characters}
        appearance_orders = project_appearance_orders(rounds, role_by_name)
        chapter_target_chars = int(engine.generation.get("chapter_target_chars") or 0)
        latest_chapter = engine.chapter_progress() if rounds else None
        return {
            "id": pid,
            "title": engine.project.title,
            "premise": engine.project.premise,
            "world": world,
            "characters": characters,
            "seed": state["seed"],
            "rounds": rounds,
            "appearance_orders": appearance_orders,
            "appearance_order_md": appearance_markdown(appearance_orders),
            "novel_md": engine.render_novel("md") if rounds else "",
            "descriptions": state.get("descriptions") or {},
            "relations": state.get("relations") or [],
            "relation_dimensions": list(RELATION_DIMENSIONS),
            "relation_history": state.get("relation_history") or [],
            "dice": {
                "categories": [{"name": c["name"], "count": len(c["events"]), "events": c["events"]} for c in engine.project.deck],
                "outcomes": engine.project.outcomes,
                "options_count": engine.generation["options_count"],
                "actors_per_round": engine.generation["actors_per_round"],
                "chapter_target_chars": chapter_target_chars,
            },
            "timing_report": engine.timing_report(),
            "memory": {
                "enabled": bool(settings["embedding"].get("enabled") and settings["features"].get("memory")),
                "model": settings["embedding"].get("model"),
                "auto_start": settings["embedding"].get("auto_start"),
                "stats": memory_stats,
            },
            "features": settings["features"],
            "name_abbreviations": {
                "rule": (abbreviation_ledger.get("name_abbreviations") or {}).get("rule") or abbreviation_rule.get("name_abbreviation_rule") or "",
                "source": (abbreviation_ledger.get("name_abbreviations") or {}).get("source") or "shorthand.json",
                "table": (abbreviation_ledger.get("name_abbreviations") or {}).get("table") or [],
                "by_code": (abbreviation_ledger.get("name_abbreviations") or {}).get("by_code") or {},
                "by_name": (abbreviation_ledger.get("name_abbreviations") or {}).get("by_name") or {},
                "console_uses_abbreviations": bool(abbreviation_rule.get("use_name_abbreviations_in_console", True)) and bool(abbreviation_ledger.get("roster")),
            },
            "models": {
                "primary": settings["llm"]["model"],
                "primary_mode": settings["llm"]["mode"],
                "primary_base_url": self.base_url_override or settings["llm"]["base_url"],
                "routing": settings.get("routing", {}),
                "providers": [
                    {
                        "name": str(provider_name),
                        "label": str(profile.get("label") or provider_name),
                        "model": str(profile.get("model") or ""),
                        "mode": str(profile.get("mode") or "chat"),
                    }
                    for provider_name, profile in (settings.get("providers") or {}).items()
                    if isinstance(profile, dict)
                ],
                "utility_configured": engine.utility_llm is not None,
            },
            "running": self.project_locks[pid].locked(),
            "next_round": len(rounds) + 1,
            "chapter_target_chars": chapter_target_chars,
            "latest_chapter": latest_chapter,
            "live2d": {
                "ok": bool(live2d_info.get("ok", True)),
                "engine": live2d_mod.ENGINE,
                "count": int(live2d_info.get("count") or 0),
                "hd_count": live2d_hd_count,
                "rebuilt": int(live2d_info.get("rebuilt") or 0),
                "models": live2d_info.get("models") or [],
                "error": live2d_info.get("error") or "",
            },
        }

    def live2d_payload(self, pid: str, name: str | None = None, *, force: bool = False) -> dict[str, Any]:
        if pid not in self.registry:
            raise ConfigError("项目不存在")
        if force and name and not any(character.name == name for character in self.engine(pid).characters):
            raise ConfigError(f"角色不存在：{name}")
        payload = live2d_mod.live2d_payload(self.registry[pid], name=name, force=force)
        hd_models = {item["name"]: item for item in live2d_mod.list_live2d_hd(self.registry[pid])}
        for item in payload.get("models", []):
            hd = hd_models.get(item["name"])
            if hd is not None:
                item["hd"] = {
                    **hd,
                    "model_url": f"/api/projects/{quote(pid)}/live2d-hd-file/{quote(hd['id'])}/{quote(hd['model_file'])}",
                }
            else:
                item["hd"] = {"available": False}
        payload["hd_count"] = sum(1 for item in payload.get("models", []) if (item.get("hd") or {}).get("available"))
        return payload

    def live2d_hd_payload(self, pid: str, name: str | None = None) -> dict[str, Any]:
        if pid not in self.registry:
            raise ConfigError("项目不存在")
        models: list[dict[str, Any]] = []
        for item in live2d_mod.list_live2d_hd(self.registry[pid], name=name):
            models.append({
                **item,
                "model_url": f"/api/projects/{quote(pid)}/live2d-hd-file/{quote(item['id'])}/{quote(item['model_file'])}",
            })
        return {"ok": True, "models": models, "count": len(models)}

    def live2d_hd_asset_path(self, pid: str, relative: str) -> tuple[Path, str]:
        if pid not in self.registry:
            raise ConfigError("项目不存在")
        root = (self.registry[pid] / live2d_mod.LIVE2D_HD_DIR).resolve()
        candidate = (root / unquote(relative).lstrip("/")).resolve()
        try:
            candidate.relative_to(root)
        except ValueError as exc:
            raise ConfigError("高保真模型文件路径无效") from exc
        if not candidate.is_file():
            raise ConfigError("高保真模型文件不存在：" + relative)
        mime = mimetypes.guess_type(str(candidate))[0] or "application/octet-stream"
        if candidate.suffix == ".moc3":
            mime = "application/octet-stream"
        elif candidate.suffix in (".json", ".motion3.json", ".model3.json"):
            mime = "application/json"
        return candidate, mime

    def live2d_hd_batch_status(self, pid: str) -> dict[str, Any]:
        if pid not in self.registry:
            raise ConfigError("项目不存在")
        with self.live2d_hd_batch_lock:
            state = copy.deepcopy(self.live2d_hd_batch_last.get(pid) or {})
        if not state:
            return {"ok": True, "status": "idle"}
        return {"ok": True, **state}

    def live2d_hd_batch_start(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Start the local PSD -> image2live2d -> .moc3 batch in a background thread."""
        from . import live2d_hd_batch as hd_batch
        if pid not in self.registry:
            raise ConfigError("项目不存在")
        base = self.registry[pid]
        from_source = bool(payload.get("from_source", False))
        regenerate_psd = bool(payload.get("regenerate_psd", False))
        try:
            s30_steps = int(payload.get("steps") or 30)
            s30_resolution = int(payload.get("resolution") or 512)
        except (TypeError, ValueError) as exc:
            raise ConfigError("steps/resolution 必须是整数") from exc
        with self.live2d_hd_batch_lock:
            cur = self.live2d_hd_batch_last.get(pid) or {}
            if cur.get("status") == "running":
                raise ConfigError("高保真HD批量生成正在进行中，请等待完成")

        names_raw = payload.get("names")
        if names_raw is None:
            only = None
        elif isinstance(names_raw, str):
            only = [part.strip() for part in names_raw.replace("，", ",").split(",") if part.strip()]
        elif isinstance(names_raw, list):
            only = [str(part).strip() for part in names_raw if str(part).strip()]
        else:
            raise ConfigError("names 应该是角色名列表")
        if only:
            known = set(hd_batch.character_names(base))
            unknown = [name for name in only if name not in known]
            if unknown:
                raise ConfigError("角色不存在：" + "，".join(unknown))
            only = list(dict.fromkeys(only))
        else:
            only = None

        psd_raw = payload.get("psd_root")
        if psd_raw:
            psd_root: Path | None = Path(str(psd_raw)).expanduser()
            if psd_root is not None and not psd_root.is_absolute():
                psd_root = (base / psd_root).resolve()
        else:
            candidate = base / "live2d_hd_psd"
            psd_root = candidate if (candidate.is_dir() or from_source) else None
        if psd_root is not None and not psd_root.is_dir():
            raise ConfigError("高保真 PSD 目录不存在：" + str(psd_root))

        force = bool(payload.get("force", False))
        dry_run = bool(payload.get("dry_run", False))
        try:
            limit = int(payload["limit"]) if payload.get("limit") is not None else None
        except (TypeError, ValueError) as exc:
            raise ConfigError("limit 必须是整数") from exc
        state: dict[str, Any] = {
            "ok": True,
            "job_id": "hd-batch-" + uuid.uuid4().hex[:12],
            "status": "running",
            "started_at": time.time(),
            "only": only or [],
            "from_source": from_source,
            "regenerate_psd": regenerate_psd,
            "steps": s30_steps,
            "resolution": s30_resolution,
            "force": force,
            "dry_run": dry_run,
            "psd_root": str(psd_root) if psd_root is not None else "",
            "counts": {},
            "tasks": [],
            "message": "高保真HD批量生成已开始",
        }
        with self.live2d_hd_batch_lock:
            self.live2d_hd_batch_last[pid] = state

        def worker() -> None:
            updated = dict(state)
            try:
                hd_batch.ensure_runtime()
                effective_only = only
                source_map_for_run = None
                if from_source:
                    from . import local_s30_bridge as s30_bridge
                    sm_raw = payload.get("source_map")
                    if sm_raw:
                        sm_path = Path(str(sm_raw)).expanduser()
                        if not sm_path.is_absolute():
                            sm_path = (base / sm_path).resolve()
                    else:
                        sm_path = base / "live2d_hd_psd" / "source_map.json"
                        if not sm_path.is_file():
                            sm_path = None
                    source_map_for_run = sm_path
                    chosen, _ = hd_batch.resolve_sources(base, sm_path)
                    overrides = payload.get("sources")
                    if isinstance(overrides, dict):
                        chosen.update({str(k): str(v) for k, v in overrides.items() if str(v).strip()})
                    targets = list(only) if only else [n for n in hd_batch.character_names(base) if n in chosen]
                    if not targets:
                        raise RuntimeError("没有可用的原画源；请用 sources 或 live2d_hd_psd/source_map.json 指定")
                    if psd_root is None:
                        raise RuntimeError("没有可用的 PSD 输出目录")
                    Path(psd_root).mkdir(parents=True, exist_ok=True)
                    for nm in targets:
                        src = chosen.get(nm)
                        if not src:
                            raise RuntimeError(f"角色 {nm} 没有原画源；可用 sources 指定")
                        psd_file = Path(psd_root) / f"{nm}.psd"
                        if regenerate_psd or not psd_file.is_file():
                            slug = hd_batch.slug_for(nm, hd_batch.existing_hd_by_name(base))
                            wd = s30_bridge.work_dir_for(slug)
                            s30_bridge.generate_psd(
                                source_path=Path(src), name=nm, out_psd=psd_file, work_dir=wd,
                                steps=s30_steps, resolution=s30_resolution,
                                log_path=wd / "s30_local.log",
                            )
                    effective_only = targets
                report = hd_batch.run_batch(
                    project_dir=base, only=effective_only, force=force, psd_root=psd_root,
                    source_map=source_map_for_run, limit=limit, dry_run=dry_run,
                )
                counts = report.get("counts") or {}
                updated.update({
                    "status": "done_with_errors" if counts.get("failed") else "done",
                    "finished_at": time.time(), "counts": counts,
                    "tasks": report.get("tasks") or [],
                    "message": "高保真HD批量生成完成",
                })
            except Exception as exc:  # keep the HTTP status observable in the UI
                import traceback
                traceback.print_exc()
                updated.update({
                    "status": "failed", "finished_at": time.time(),
                    "error": f"{type(exc).__name__}: {exc}",
                    "message": "高保真HD批量生成失败",
                })
            with self.live2d_hd_batch_lock:
                self.live2d_hd_batch_last[pid] = updated

        threading.Thread(target=worker, name=f"llama-ccp-live2d-hd-batch-{pid}", daemon=True).start()
        return dict(state)

    def resources_payload(self) -> dict[str, Any]:
        snapshot = self.resources.snapshot()
        gates: list[dict[str, Any]] = []
        with self.scheduler_lock:
            for pid, lock in sorted(self.project_locks.items()):
                if pid not in self.registry:
                    continue
                locked = bool(lock.locked()) if hasattr(lock, "locked") else bool(lock)
                waiting = int(getattr(lock, "waiting", 0) or 0)
                if locked or waiting or pid in self.active_jobs or self.job_queues.get(pid):
                    gates.append({
                        "project_id": pid, "locked": locked, "waiting": waiting,
                        "active_job": bool(self.active_jobs.get(pid)),
                        "queued_jobs": len(self.job_queues.get(pid) or []),
                    })
            active_runs = [self.auto_run.snapshot(pid) for pid in sorted(self._auto_run_pids())]
        snapshot["project_gates"] = gates
        snapshot["auto_runs"] = active_runs
        return snapshot

    def _auto_run_pids(self) -> list[str]:
        return [pid for pid in self.registry if self.auto_run.snapshot(pid).get("status") not in (None, "idle")]

    def memory_listing(self, pid: str) -> dict[str, Any]:
        engine = self.engine(pid)
        if engine.memory is None:
            return {"enabled": False, "stats": {"chunks": 0, "chapters": []}, "chunks": []}
        chunks = []
        for chunk in engine.memory.chunks:
            chunks.append(
                {
                    "id": chunk.get("id"),
                    "chapter": chunk.get("chapter"),
                    "kind": chunk.get("kind"),
                    "text": chunk.get("text", ""),
                    "witnesses": chunk.get("witnesses", []),
                    "model": chunk.get("model"),
                    "dim": chunk.get("dim"),
                }
            )
        return {"enabled": engine._memory_enabled(), "stats": engine.memory.stats(), "chunks": sorted(chunks, key=lambda c: (int(c.get("chapter") or 0), str(c.get("id"))))}

    def save_project_file(self, pid: str, name: str, content: str) -> dict[str, Any]:
        # Generation runs in an isolated snapshot, so editing settings never has to wait for it.
        with self.state_lock(pid):
            return self._save_project_file_unlocked(pid, name, content)

    def _save_project_file_unlocked(self, pid: str, name: str, content: str) -> dict[str, Any]:
        if name not in EDITABLE_FILES:
            raise ConfigError("只能编辑：" + "、".join(EDITABLE_FILES))
        project = self.registry[pid]
        try:
            parsed_content = json.loads(content)
        except json.JSONDecodeError as exc:
            raise ConfigError(f"JSON 格式错误（第 {exc.lineno} 行第 {exc.colno} 列）：{exc.msg}") from exc
        # Validate the prospective files in a throwaway directory before touching the real project.
        with tempfile.TemporaryDirectory(prefix="llama-ccp-validate-") as tmp:
            temp_project = Path(tmp)
            for filename in ("world.json", "characters.json", "relations.json", "settings.json"):
                source = project / filename
                if filename == name:
                    (temp_project / filename).write_text(content, encoding="utf-8")
                elif source.exists():
                    shutil.copy2(source, temp_project / filename)
            if name != "characters.json" and (project / CHARACTERS_DIR_NAME).is_dir():
                shutil.copytree(project / CHARACTERS_DIR_NAME, temp_project / CHARACTERS_DIR_NAME)
            _, characters = load_project(temp_project)
            load_settings(temp_project)
            relations = load_relations(temp_project, characters)
        if name == "characters.json":
            # The per-role cards are canonical; characters.json stays a generated mirror.
            write_character_cards(project, parsed_content)
        else:
            _atomic_write_text(project / name, content)
        # If relations were edited, apply them to saved state so the graph changes immediately.
        if name == "relations.json":
            state_path = project / "state.json"
            if state_path.exists():
                state = read_json(state_path)
                state["relations"] = relations
                _atomic_write_text(state_path, json.dumps(state, ensure_ascii=False, indent=2) + "\n")
        self.invalidate_engine(pid)
        return {"ok": True, "saved": name, "detail": self.project_detail(pid)}

    def save_chapter(self, pid: str, number: int, prose: Any) -> dict[str, Any]:
        # Manual chapter editing is merged three-way with the isolated generation at commit time.
        with self.state_lock(pid):
            return self._save_chapter_unlocked(pid, number, prose)

    def _save_chapter_unlocked(self, pid: str, number: int, prose: Any) -> dict[str, Any]:
        """Direct in-app manuscript editing: replace a chapter's prose and re-index it."""
        engine = self.engine(pid)
        if not isinstance(prose, str):
            raise ConfigError("prose 必须是字符串")
        text = prose.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
        if not text.strip():
            raise ConfigError("正文不能为空")
        record = next((item for item in engine.state["rounds"] if int(item["number"]) == int(number)), None)
        if record is None:
            raise ConfigError(f"第 {number} 章不存在")
        old = str(record.get("prose") or "")
        if text.strip() != old.strip():
            record["prose"] = text.strip()
            record["word_count"] = count_chars(record["prose"])
            record["manual_edit"] = True
            record["edited_at"] = _iso_time()
            engine.state.setdefault("edit_history", []).append(
                {"number": int(number), "edited_at": record["edited_at"], "chars_before": count_chars(old), "chars_after": record["word_count"]}
            )
            engine._save_state()
            engine._write_novel("md", engine.project_dir / "novel.md")
            # Make the edited prose searchable in long-term memory (best effort).
            try:
                engine._index_memory(force_rounds={int(number)})
            except Exception:
                pass
            engine._save_state()
            self.invalidate_engine(pid)
        return {
            "ok": True,
            "number": int(number),
            "changed": text.strip() != old.strip(),
            "chars": count_chars(text),
            "detail": self.project_detail(pid),
            "summary": self.project_summary(pid),
            "library": self.library_payload(),
        }

    # ---- AI comic-drama workbench: chapters -> screenplay -> shots/prompts -> handoff pack ----
    def _comic_guard(self, pid: str) -> None:
        if pid not in self.registry:
            raise ConfigError("项目不存在")

    def _comic_chapters(self, engine: NovelEngine, raw: Any) -> list[dict[str, Any]]:
        rounds = engine.state.get("rounds") or []
        if not rounds:
            raise EngineError("还没有小说正文章节，请先生成或导入章节")
        by_num = {int(r["number"]): r for r in rounds}
        numbers: list[int] = []
        if raw in (None, "", []):
            numbers = [int(rounds[-1]["number"])]
        elif isinstance(raw, list):
            for item in raw:
                numbers.append(int(item))
        else:
            text = str(raw).replace("，", ",").replace("、", ",")
            for part in text.split(","):
                part = part.strip()
                if not part:
                    continue
                if "-" in part:
                    lo, hi = part.split("-", 1)
                    numbers.extend(range(int(lo), int(hi) + 1))
                else:
                    numbers.append(int(part))
        numbers = sorted(set(numbers))
        if not numbers or len(numbers) > 5:
            raise ConfigError("章节选择需为 1–5 个有效章节号，例如 1 或 1-2 或 1,3")
        if any(n not in by_num for n in numbers):
            raise ConfigError("所选章节不存在：" + "、".join(str(n) for n in numbers if n not in by_num))
        out: list[dict[str, Any]] = []
        for n in numbers:
            rec = by_num[n]
            text = str(rec.get("prose") or "")
            if not text.strip():
                raise ConfigError(f"第 {n} 章没有正文，不能改编写剧")
            out.append({"number": n, "title": str(rec.get("chapter_title") or ""), "text": text})
        return out

    def _comic_json(self, engine: NovelEngine, label: str, messages: list[dict[str, str]], normalize, *, max_tokens: int | None = None, **kwargs) -> dict[str, Any]:
        last = ""
        system = messages[0]["content"]
        base_user = messages[1]["content"]
        attempts = 4 if label.startswith("AI漫剧") else 2
        requested_max = max_tokens
        budgets_tried: list[int] = []
        last_finish = ""
        last_budget = 0
        for attempt in range(attempts):
            if attempt:
                if last_finish.lower() in {"length", "max_tokens", "limit"}:
                    correction = (
                        f"上一次输出在 max_tokens={last_budget} 处被截断，JSON 没有闭合。"
                        f"本次输出预算已提高到 {requested_max or last_budget} tokens；请优先保证 JSON 完整闭合："
                        "压短 image_prompt / negative_prompt 与冗余描述，不要省略字段，但绝不中途停笔。"
                    )
                else:
                    correction = f"上一次输出有问题：{last}。请只重新输出一个合法完整的 JSON 对象，不要 Markdown 代码块或解释。"
                user = base_user + "\n\n【重要修正】" + correction
            else:
                user = base_user
            try:
                raw = engine._call("comic", system, user, label=label + (f" · 第{attempt + 1}稿" if attempt else ""), max_tokens=requested_max)
            except LLMError as exc:
                last = str(exc)
                last_finish = ""
                engine._timing_buffer = []
                if attempt < attempts - 1:
                    time.sleep(min(4.0, 1.0 * (attempt + 1)))
                    continue
                break
            timing_entry = engine._timing_buffer[-1] if engine._timing_buffer else {}
            last_finish = str(timing_entry.get("finish_reason") or "")
            last_budget = int(timing_entry.get("max_tokens") or requested_max or 0)
            if last_budget:
                budgets_tried.append(last_budget)
            try:
                parsed = normalize(comic_mod._extract_json(raw), **kwargs)
                engine._timing_buffer = []
                return parsed
            except (comic_mod.ComicError, KeyError, TypeError, ValueError) as exc:
                last = str(exc)
                if last_finish:
                    last += f"（finish_reason={last_finish}，max_tokens={last_budget or '未记录'}）"
                engine._timing_buffer = []
                if attempt < attempts - 1 and last_budget:
                    # A truncated JSON needs more room; retrying with the same
                    # 1.9k–3.4k budget always truncates at the same place.
                    requested_max = min(8192, max(last_budget + 600, int(round(last_budget * 1.6))))
        budget_note = f"；已尝试 max_tokens={budgets_tried}" if budgets_tried else ""
        raise EngineError(f"AI漫剧编导模型连续 {attempts} 次没有返回可用结构，未保存本阶段：{last}{budget_note}")

    def _comic_options(self, payload: dict[str, Any], existing: dict[str, Any] | None = None) -> dict[str, Any]:
        prev = dict((existing or {}).get("options") or {})
        opts = {
            "art_style": str(payload.get("art_style") or prev.get("art_style") or comic_mod.DEFAULT_ART_STYLE).strip()[:600],
            "aspect_ratio": str(payload.get("aspect_ratio") or prev.get("aspect_ratio") or comic_mod.DEFAULT_ASPECT).strip()[:16],
            "creative_brief": str(payload.get("creative_brief") if payload.get("creative_brief") is not None else prev.get("creative_brief") or "").strip()[:1500],
        }
        try:
            opts["target_duration"] = max(15, min(300, int(payload.get("target_duration") or prev.get("target_duration") or 60)))
        except (TypeError, ValueError):
            raise ConfigError("目标时长应为15–300秒的整数")
        raw_parallel = payload.get("parallel_batches")
        if raw_parallel in (None, ""):
            raw_parallel = prev.get("parallel_batches") or 1
        try:
            parallel = int(raw_parallel)
        except (TypeError, ValueError):
            raise ConfigError("分镜并发批次应为 1–4 的整数")
        if not 1 <= parallel <= 4:
            raise ConfigError("分镜并发批次应为 1–4 的整数")
        opts["parallel_batches"] = parallel
        return opts

    def _comic_parallel_default(self, pid: str) -> int:
        """Suggest safe batch concurrency: local llama-server slots or remote API headroom."""
        try:
            engine = self.engine(pid)
            client = engine._select_client("comic")
            cfg = getattr(client, "cfg", None) or engine.settings.get("llm") or {}
            host = (urlparse(str(cfg.get("base_url") or "")).hostname or "").lower()
            if host in ("127.0.0.1", "localhost", "::1", "0.0.0.0"):
                server_cfg = cfg.get("server") or engine.settings.get("llm", {}).get("server") or {}
                slots = int(server_cfg.get("parallel") or 1)
                return max(1, min(4, slots))
            return 3
        except Exception:
            return 1

    def _comic_script_budget(self, engine: NovelEngine) -> tuple[int, int]:
        """Return (source-char budget, output-token budget), respecting small local contexts."""
        budget, tokens = 18000, 3200
        try:
            client = engine._select_client("comic")
            cfg = getattr(client, "cfg", None) or engine.settings.get("llm") or {}
            host = (urlparse(str(cfg.get("base_url") or "")).hostname or "").lower()
            if host in ("127.0.0.1", "localhost", "::1", "0.0.0.0"):
                server_cfg = cfg.get("server") or engine.settings.get("llm", {}).get("server") or {}
                ctx = int(server_cfg.get("ctx_size") or 8192)
                if ctx <= 65536:
                    tokens = max(1000, min(2600, ctx - 5200))
                    budget = max(1500, min(18000, int((ctx - 1800 - tokens) / 1.35)))
        except Exception:
            pass
        return budget, tokens

    @staticmethod
    def _comic_invalidate_after_board_change(ep: dict[str, Any], before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
        """Drop only derived artifacts whose inputs changed; files remain on disk for recovery."""
        result: dict[str, Any] = {"images_cleared": [], "timing_cleared": False, "prompt_translation_cleared": False, "all_cleared": False}
        old_shots = {str(shot.get("id")): shot for shot in (before.get("shots") or []) if isinstance(shot, dict)}
        new_shots = {str(shot.get("id")): shot for shot in (after.get("shots") or []) if isinstance(shot, dict)}
        structural = (
            not old_shots
            or [str(s.get("id")) for s in before.get("shots") or []] != [str(s.get("id")) for s in after.get("shots") or []]
            or str(before.get("aspect_ratio") or "") != str(after.get("aspect_ratio") or "")
            or str(before.get("art_style") or "") != str(after.get("art_style") or "")
        )
        if structural:
            result["images_cleared"] = sorted((ep.get("generated_images") or {}).keys())
            result["all_cleared"] = True
            for key in ("generated_images", "images_updated_at", "gallery", "layers", "prompt_translation", "dubbing", "jianying", "soundtrack"):
                ep.pop(key, None)
            return result

        prompt_changed = False
        timing_changed = False
        for shot_id, new_shot in new_shots.items():
            old_shot = old_shots.get(shot_id) or {}
            prompt_keys = ("image_prompt", "negative_prompt")
            timing_keys = ("dialogue", "speaker", "narration", "duration")
            if any(old_shot.get(key) != new_shot.get(key) for key in prompt_keys):
                prompt_changed = True
                result["images_cleared"].append(shot_id)
                if isinstance(ep.get("generated_images"), dict):
                    ep["generated_images"].pop(shot_id, None)
                if isinstance((ep.get("gallery") or {}).get("selections"), dict):
                    ep["gallery"]["selections"].pop(shot_id, None)
                if isinstance((ep.get("layers") or {}).get("shots"), dict):
                    ep["layers"]["shots"].pop(shot_id, None)
            if any(old_shot.get(key) != new_shot.get(key) for key in timing_keys):
                timing_changed = True
        if prompt_changed:
            ep.pop("prompt_translation", None)
            result["prompt_translation_cleared"] = True
        if timing_changed:
            for key in ("dubbing", "jianying", "soundtrack"):
                ep.pop(key, None)
            result["timing_cleared"] = True
        # Any storyboard edit makes the old NLE draft a snapshot of stale input.
        ep.pop("jianying", None)
        return result

    def _comic_script_locked(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        engine = self.engine(pid); project_dir = self.registry[pid]
        eid = payload.get("episode_id")
        existing = comic_mod.load_episode(project_dir, str(eid)) if eid else None
        options = self._comic_options(payload, existing)
        chapters = self._comic_chapters(engine, payload.get("chapters") if payload.get("chapters") is not None else (existing or {}).get("source", {}).get("chapters"))
        budget, script_tokens = self._comic_script_budget(engine)
        combined = []
        for c in chapters:
            remain = budget - sum(len(x["text"]) for x in combined)
            if remain <= 0: break
            combined.append({**c, "text": c["text"][:remain]})
        opts_for_prompt = {**options, "title": str(payload.get("title") or (existing or {}).get("title") or "").strip()[:120]}
        messages = comic_mod.script_llm_messages(engine.project, engine.characters, combined, opts_for_prompt)
        script = self._comic_json(engine, "AI漫剧 · 生成中间剧本", messages, comic_mod.normalize_script,
                                  default_title=opts_for_prompt["title"] or f"{engine.project.title} · AI漫剧", options=options,
                                  max_tokens=script_tokens)
        if existing is None:
            existing = comic_mod.new_episode(project_dir, title=opts_for_prompt["title"] or script["title"], chapters=[c["number"] for c in chapters], options=options)
        existing["options"] = options; existing["source"] = {"project_id": pid, "chapters": [c["number"] for c in chapters]}
        existing["title"] = opts_for_prompt["title"] or script["title"]
        # Keep the previous export metadata until write_exports runs: it needs the
        # old file names to remove storyboard-era files from exports/ and handoff/.
        existing["script"] = script; existing["storyboard"] = None; existing["status"] = "script"; existing["review"] = {}
        for key in (
            "generated_images", "images_updated_at", "gallery", "dubbing", "jianying", "soundtrack",
            "layers", "prompt_translation", "storyboard_progress", "storyboard_stale",
        ):
            existing.pop(key, None)
        comic_mod.save_episode(project_dir, existing)
        meta = comic_mod.write_exports(project_dir, existing)
        try:
            dst = comic_mod.handoff_target(project_dir, payload.get("handoff_dir"))
            comic_mod.copy_export_to_handoff(project_dir, existing, dst)
        except OSError as exc:
            raise comic_mod.ComicError(f"写入交接目录失败：{exc}") from exc
        return {"ok": True, "episode": existing, "episodes": comic_mod.list_episodes(project_dir), "export": meta}

    def _comic_storyboard_locked(self, pid: str, payload: dict[str, Any], *, auto_handoff: bool = True) -> dict[str, Any]:
        engine = self.engine(pid); project_dir = self.registry[pid]
        ep = comic_mod.load_episode(project_dir, str(payload.get("episode_id") or "")) if payload.get("episode_id") else comic_mod.load_episode(project_dir)
        if not ep or not ep.get("script"):
            raise ConfigError("还没有可用的中间剧本，请先生成剧本")
        batches = comic_mod.storyboard_scene_batches(ep)
        if not batches:
            raise ConfigError("剧本里没有可拆解的场景")
        total_batches = len(batches)
        fingerprint = comic_mod.script_fingerprint(ep)
        try:
            parallel = int(payload.get("parallel_batches") or (ep.get("options") or {}).get("parallel_batches") or 1)
        except (TypeError, ValueError):
            parallel = 1
        parallel = max(1, min(4, parallel))
        if payload.get("fresh"):
            ep.pop("storyboard_progress", None)
        progress = ep.get("storyboard_progress") if isinstance(ep.get("storyboard_progress"), dict) else {}
        parts: dict[int, dict[str, Any]] = {}
        if progress.get("script_fingerprint") == fingerprint and isinstance(progress.get("parts"), dict):
            for raw_index, value in progress["parts"].items():
                try:
                    part_index = int(raw_index)
                except (TypeError, ValueError):
                    continue
                if 0 <= part_index < total_batches and isinstance(value, dict) and isinstance(value.get("shots"), list) and value["shots"]:
                    parts[part_index] = value

        def ordered_shots(*, before: int | None = None) -> list[dict[str, Any]]:
            ordered: list[dict[str, Any]] = []
            for part_index in sorted(parts):
                if before is not None and part_index >= before:
                    break
                ordered.extend(copy.deepcopy(shot) for shot in parts[part_index].get("shots") or [] if isinstance(shot, dict))
            return ordered

        def progress_snapshot() -> dict[str, Any]:
            preview = ordered_shots()
            for preview_index, preview_shot in enumerate(preview, 1):
                preview_shot["id"] = f"SH{preview_index:03d}"
            first_index = min(parts) if parts else None
            first = parts.get(first_index) if first_index is not None else {}
            board_preview = {
                key: first.get(key) for key in ("title", "art_style", "aspect_ratio", "negative_prompt")
            } if first else {}
            return {
                "script_fingerprint": fingerprint,
                "parts": copy.deepcopy(parts),
                "shots": preview,
                "board": board_preview,
                "batches_done": len(parts),
                "batches_total": total_batches,
                "percent": round(100 * len(parts) / total_batches) if total_batches else 0,
                "completed_scene_ids": [
                    str(scene.get("id") or "") for part_index in sorted(parts) for scene in batches[part_index]
                ],
                "updated_at": comic_mod._now(),
            }

        def save_progress() -> None:
            ep["storyboard_progress"] = progress_snapshot()
            comic_mod.save_episode(project_dir, ep)

        def batch_token_budget(batch: list[dict[str, Any]]) -> int:
            try:
                target_seconds = int((ep.get("options") or {}).get("target_duration") or 60)
            except (TypeError, ValueError):
                target_seconds = 60
            all_beats = sum(len(scene.get("beats") or []) for scene in (ep["script"].get("scenes") or []))
            batch_beats = sum(len(scene.get("beats") or []) for scene in batch)
            desired_total = max(6, min(40, int(round(target_seconds / 3.2))))
            share = batch_beats / all_beats if all_beats else 1.0
            shot_hint = max(2, min(12, int(round(desired_total * share))))
            # One shot typically needs 300–500 completion tokens (long English
            # image_prompt + Chinese action/dialogue + negative prompt).  The
            # old 500+280/shot budget cut 5–6 shot batches mid-JSON; start with
            # headroom and let _comic_json escalate again if the model is verbose.
            return min(4096, max(2500, 900 + shot_hint * 400))

        # Seed progress so a failed first call still exposes batches_total / fingerprint to polling clients.
        if not progress or not parts:
            save_progress()

        def run_batch(batch_engine: NovelEngine, batch_index: int) -> tuple[int, dict[str, Any]]:
            batch = batches[batch_index]
            ids = "、".join(str(s.get("id") or "") for s in batch)
            previous = ordered_shots(before=batch_index)[-2:]
            try:
                messages = comic_mod.shots_llm_messages(batch_engine.project, ep, scene_batch=batch, shot_start=1, previous_shots=previous)
                part = self._comic_json(
                    batch_engine, f"AI漫剧 · 分镜提示词 {batch_index + 1}/{total_batches}（{ids}）", messages,
                    comic_mod.normalize_shots, default_title=ep.get("title") or "AI漫剧", options=ep.get("options") or {},
                    require_english=True, max_tokens=batch_token_budget(batch),
                )
            except EngineError as exc:
                raise EngineError(f"分镜第 {batch_index + 1}/{total_batches} 批（场景 {ids}）失败：{exc}") from exc
            return batch_index, part

        pending = [index for index in range(total_batches) if index not in parts]
        worker_engines: list[NovelEngine] = []
        if parallel > 1 and len(pending) > 1:
            try:
                worker_engines = [self._build_engine(pid) for _ in range(min(parallel, len(pending)))]
            except Exception as exc:
                worker_engines = []
                self._runtime_emit(f"AI漫剧分镜：并发引擎初始化失败，回退为顺序生成（{type(exc).__name__}）")
        if parallel > 1 and len(pending) > 1 and worker_engines:
            self._runtime_emit(f"AI漫剧分镜：并发 {len(worker_engines)} 批启动（共 {total_batches} 批，已完成 {len(parts)} 批）")
            errors: list[tuple[int, Exception]] = []
            engine_pool: queue.Queue[NovelEngine] = queue.Queue()
            for worker_engine in worker_engines:
                engine_pool.put(worker_engine)

            def run_batch_with_pool(batch_index: int) -> tuple[int, dict[str, Any]]:
                pooled_engine = engine_pool.get()
                try:
                    return run_batch(pooled_engine, batch_index)
                finally:
                    engine_pool.put(pooled_engine)

            with ThreadPoolExecutor(max_workers=len(worker_engines)) as pool:
                futures = {
                    pool.submit(run_batch_with_pool, batch_index): batch_index for batch_index in pending
                }
                for future in as_completed(futures):
                    batch_index = futures[future]
                    try:
                        _finished_index, part = future.result()
                        parts[batch_index] = part
                        save_progress()
                        self._runtime_emit(
                            f"AI漫剧分镜：第 {batch_index + 1}/{total_batches} 批已完成（{len(parts)}/{total_batches}，累计 {len(ordered_shots())} 镜）"
                        )
                    except Exception as exc:  # collect all failures, keep successful parts for resume
                        errors.append((batch_index, exc))
            if errors:
                errors.sort(key=lambda item: item[0])
                failed_index, failure = errors[0]
                raise EngineError(
                    f"分镜有 {len(errors)} 批失败，已完成 {len(parts)}/{total_batches} 批并保留断点；再次点生成会自动续跑。首个错误：{failure}"
                ) from failure
        else:
            for batch_index in pending:
                _finished_index, part = run_batch(engine, batch_index)
                parts[batch_index] = part
                save_progress()
                self._runtime_emit(
                    f"AI漫剧分镜：第 {batch_index + 1}/{total_batches} 批已完成（累计 {len(ordered_shots())} 镜）"
                )

        if len(parts) != total_batches:
            raise EngineError(f"分镜仍缺 {total_batches - len(parts)} 批，断点已保留，可再次点击继续生成")
        shots: list[dict[str, Any]] = []
        board: dict[str, Any] = {}
        for batch_index, batch in enumerate(batches):
            part = parts[batch_index]
            allowed = {str(scene.get("id") or "") for scene in batch}
            if not board:
                board = {
                    "title": part.get("title"), "art_style": part.get("art_style"),
                    "aspect_ratio": part.get("aspect_ratio"), "negative_prompt": part.get("negative_prompt"),
                }
            for source_shot in part.get("shots") or []:
                if not isinstance(source_shot, dict):
                    continue
                shot = copy.deepcopy(source_shot)
                shot["id"] = f"SH{len(shots) + 1:03d}"
                if str(shot.get("scene_id") or "") not in allowed:
                    shot["scene_id"] = str(batch[0].get("id") or "")
                shots.append(shot)
        if not shots:
            raise EngineError("分镜没有可用镜头，断点已保留")
        comic_mod.fit_durations_to_target(shots, int((ep.get("options") or {}).get("target_duration") or 0))
        board = {**board, "shots": shots, "total_duration": round(sum(float(s.get("duration") or 0) for s in shots), 1), "generated_at": comic_mod._now(), "batches": total_batches}
        ep.pop("storyboard_progress", None)
        ep.pop("storyboard_stale", None)
        for key in (
            "generated_images", "images_updated_at", "gallery", "dubbing", "jianying", "soundtrack",
            "layers", "prompt_translation",
        ):
            ep.pop(key, None)
        ep["storyboard"] = board; ep["status"] = "storyboard"
        comic_mod.save_episode(project_dir, ep)
        meta = comic_mod.write_exports(project_dir, ep)
        if auto_handoff:
            try:
                dst = comic_mod.handoff_target(project_dir, payload.get("handoff_dir"))
                comic_mod.copy_export_to_handoff(project_dir, ep, dst)
            except OSError as exc:
                raise comic_mod.ComicError(f"写入交接目录失败：{exc}") from exc
        return {"ok": True, "episode": ep, "episodes": comic_mod.list_episodes(project_dir), "export": meta}

    def comic_state(self, pid: str, *, include_files: bool = False, episode_id: str | None = None) -> dict[str, Any]:
        if pid not in self.registry: raise ConfigError("项目不存在")
        project_dir = self.registry[pid]
        ep = comic_mod.load_episode(project_dir, str(episode_id) if episode_id else None)
        default_handoff = (project_dir / comic_mod.COMIC_DIR / "inbox").resolve()
        result: dict[str, Any] = {
            "ok": True, "episode": ep, "episodes": comic_mod.list_episodes(project_dir),
            "handoff_dir": str(default_handoff), "handoff_fallback": False, "export_dir": "",
            "dubbing_voices": dubbing_mod.catalog(), "recommended_parallel": self._comic_parallel_default(pid),
            "quality": None, "stats": {}, "timeline": [],
        }
        if ep:
            export_dir, handoff_dir, handoff_fallback = comic_mod.resolve_export_paths(project_dir, ep)
            result["handoff_dir"] = str(handoff_dir)
            result["handoff_fallback"] = handoff_fallback
            result["export_dir"] = str(export_dir)
            result["script_markdown"] = comic_mod.script_markdown(ep) if ep.get("script") else ""
            result["storyboard_markdown"] = comic_mod.storyboard_markdown(ep) if ep.get("storyboard") else ""
            result["prompts"] = comic_mod.prompt_lines(ep) if ep.get("storyboard") else []
            result["quality"] = comic_mod.audit_episode(ep)
            result["stats"] = comic_mod.episode_stats(ep)
            result["timeline"] = comic_mod.timeline_overview(ep)
            if include_files:
                result["export_files"] = comic_mod.export_files(ep)
            try:
                characters = self.engine(pid).characters
                result["dubbing_preview"] = dubbing_mod.assign_voices(characters)
                try:
                    result["dubbing_preview_ja"] = dubbing_mod.assign_voices(characters, language="ja")
                except Exception:
                    result["dubbing_preview_ja"] = {}
            except Exception:
                result["dubbing_preview"] = {}
                result["dubbing_preview_ja"] = {}
            try:
                result["layers_ready"] = layer_split_mod.layers_ready(project_dir, ep)
            except Exception:
                result["layers_ready"] = False
            try:
                result["dynamic_comic"] = dynamic_comic_mod.build_plan(ep, project_dir)
            except Exception:
                result["dynamic_comic"] = dynamic_comic_mod.build_plan({"storyboard": ep.get("storyboard") or {}, "dubbing": ep.get("dubbing") or {}})
        return result

    def _comic_run_locked(self, pid: str, action, payload: dict[str, Any], **kwargs):
        if pid not in self.registry:
            raise ConfigError("项目不存在")
        lock = self.project_locks[pid]
        # Wait for the current chapter / other task instead of failing the click.
        # FairLock wakes waiters in arrival order, so comic work cannot starve.
        lock.acquire()
        try: return action(pid, payload, **kwargs)
        finally: lock.release()

    def comic_generate_script(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._comic_run_locked(pid, self._comic_script_locked, payload)

    def comic_generate_storyboard(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._comic_run_locked(pid, self._comic_storyboard_locked, payload)

    def comic_pipeline(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        if pid not in self.registry:
            raise ConfigError("项目不存在")
        lock = self.project_locks[pid]
        lock.acquire()
        try:
            script_res = self._comic_script_locked(pid, payload)
            eid = script_res["episode"]["id"]
            return self._comic_storyboard_locked(
                pid, {"episode_id": eid, "handoff_dir": payload.get("handoff_dir")},
            )
        finally: lock.release()

    def comic_export(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        if pid not in self.registry: raise ConfigError("项目不存在")
        project_dir = self.registry[pid]
        eid = payload.get("episode_id")
        ep = comic_mod.load_episode(project_dir, str(eid)) if eid else comic_mod.load_episode(project_dir)
        if not ep: raise ConfigError("还没有AI漫剧剧集")
        meta = comic_mod.write_exports(project_dir, ep)
        handoff = None
        if comic_mod.clean_handoff_dir(payload.get("handoff_dir")) or ep.get("storyboard"):
            try:
                dst = comic_mod.handoff_target(project_dir, payload.get("handoff_dir"))
                handoff = comic_mod.copy_export_to_handoff(project_dir, ep, dst)
            except OSError as exc:
                raise comic_mod.ComicError(f"写入导入目录失败：{exc}") from exc
        return {"ok": True, "episode": ep, "export": meta, "handoff": handoff}

    def comic_save(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._comic_run_locked(pid, self._comic_save_locked, payload)

    def _comic_save_locked(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        if pid not in self.registry: raise ConfigError("项目不存在")
        ep = comic_mod.load_episode(self.registry[pid], str(payload.get("episode_id") or ""))
        if not ep: raise ConfigError("还没有AI漫剧剧集")
        script = payload.get("script"); board = payload.get("storyboard")
        before_board = copy.deepcopy(ep.get("storyboard")) or {}
        before_script = copy.deepcopy(ep.get("script"))
        invalidated: dict[str, Any] | None = None
        if script is not None:
            normalized_script = comic_mod.normalize_script(script, default_title=ep.get("title") or "AI漫剧", options=ep.get("options") or {})
            if ep.get("storyboard") and before_script is not None and normalized_script != before_script:
                ep["storyboard_stale"] = True
            ep["script"] = normalized_script
        if board is not None:
            if not ep.get("script"): raise ConfigError("请先生成剧本，再保存分镜")
            normalized_board = comic_mod.normalize_shots(board, default_title=ep.get("title") or "AI漫剧", options=ep.get("options") or {})
            invalidated = self._comic_invalidate_after_board_change(ep, before_board, normalized_board)
            ep["storyboard"] = normalized_board
            ep.pop("storyboard_stale", None)
            ep.pop("storyboard_progress", None)
        ep["status"] = "storyboard" if ep.get("storyboard") else "script" if ep.get("script") else "draft"
        comic_mod.save_episode(self.registry[pid], ep)
        return {
            "ok": True, "episode": ep, "episodes": comic_mod.list_episodes(self.registry[pid]),
            "quality": comic_mod.audit_episode(ep), "invalidated": invalidated,
        }

    def _comic_regenerate_shot_locked(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        project_dir = self.registry[pid]
        ep = comic_mod.load_episode(project_dir, str(payload.get("episode_id") or "")) if payload.get("episode_id") else comic_mod.load_episode(project_dir)
        if not ep or not ep.get("storyboard"):
            raise ConfigError("还没有分镜，不能重写单镜")
        shot_id = str(payload.get("shot_id") or "")
        shots = ep["storyboard"].get("shots") or []
        index = next((i for i, shot in enumerate(shots) if str(shot.get("id") or "") == shot_id), -1)
        if index < 0:
            raise ConfigError("镜头不存在：" + shot_id)
        engine = self.engine(pid)
        instructions = str(payload.get("instructions") or "").strip()[:1000]
        messages = comic_mod.regenerate_shot_messages(engine.project, ep, shot_id, instructions=instructions)
        part = self._comic_json(
            engine, f"AI漫剧 · 重写单镜 {shot_id}", messages, comic_mod.normalize_shots,
            default_title=ep.get("title") or "AI漫剧", options=ep.get("options") or {},
            require_english=True, max_tokens=1800,
        )
        replacement = copy.deepcopy(part["shots"][0])
        old_shot = shots[index]
        allowed_scenes = {str(scene.get("id") or "") for scene in (ep.get("script") or {}).get("scenes") or []}
        replacement["id"] = old_shot.get("id") or shot_id
        replacement["scene_id"] = old_shot.get("scene_id") or replacement.get("scene_id") or ""
        if allowed_scenes and str(replacement["scene_id"]) not in allowed_scenes:
            replacement["scene_id"] = next(iter(sorted(allowed_scenes)))
        try:
            requested_duration = float(payload["duration"]) if payload.get("duration") is not None else float(old_shot.get("duration") or replacement.get("duration") or 3)
        except (TypeError, ValueError):
            requested_duration = float(old_shot.get("duration") or replacement.get("duration") or 3)
        replacement["duration"] = max(1.0, min(15.0, round(requested_duration, 1)))
        before_board = copy.deepcopy(ep["storyboard"])
        shots[index] = replacement
        ep["storyboard"]["shots"] = shots
        ep["storyboard"]["total_duration"] = round(sum(float(shot.get("duration") or 0) for shot in shots), 1)
        ep["storyboard"]["generated_at"] = comic_mod._now()
        invalidated = self._comic_invalidate_after_board_change(ep, before_board, ep["storyboard"])
        # An explicit AI rewrite always supersedes the old picture/sound choice for this shot,
        # even when the retry happens to produce textually identical output.
        if isinstance(ep.get("generated_images"), dict):
            ep["generated_images"].pop(shot_id, None)
        if isinstance((ep.get("gallery") or {}).get("selections"), dict):
            ep["gallery"]["selections"].pop(shot_id, None)
        if isinstance((ep.get("layers") or {}).get("shots"), dict):
            ep["layers"]["shots"].pop(shot_id, None)
        for key in ("prompt_translation", "dubbing", "jianying", "soundtrack"):
            ep.pop(key, None)
        if shot_id not in invalidated["images_cleared"]:
            invalidated["images_cleared"].append(shot_id)
        invalidated["timing_cleared"] = True
        invalidated["prompt_translation_cleared"] = True
        ep.pop("storyboard_stale", None)
        ep.pop("storyboard_progress", None)
        ep["status"] = "storyboard"
        comic_mod.save_episode(project_dir, ep)
        return {
            "ok": True, "episode": ep, "episodes": comic_mod.list_episodes(project_dir),
            "quality": comic_mod.audit_episode(ep), "invalidated": invalidated,
        }

    def comic_regenerate_shot(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._comic_run_locked(pid, self._comic_regenerate_shot_locked, payload)

    def comic_repair(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._comic_run_locked(pid, self._comic_repair_locked, payload)

    def _comic_repair_locked(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        project_dir = self.registry[pid]
        ep = comic_mod.load_episode(project_dir, str(payload.get("episode_id") or "")) if payload.get("episode_id") else comic_mod.load_episode(project_dir)
        if not ep:
            raise ConfigError("还没有AI漫剧剧集")
        before_board = copy.deepcopy(ep.get("storyboard")) or {}
        result = comic_mod.repair_episode(ep)
        changes = list(result.get("changes") or [])
        invalidated = None
        if changes and ep.get("storyboard"):
            invalidated = self._comic_invalidate_after_board_change(ep, before_board, ep.get("storyboard") or {})
            ep["status"] = "storyboard"
            ep.pop("storyboard_stale", None)
            comic_mod.save_episode(project_dir, ep)
            if ep.get("exports"):
                comic_mod.write_exports(project_dir, ep)
        return {
            "ok": True, "episode": ep, "episodes": comic_mod.list_episodes(project_dir),
            "changes": changes, "quality": comic_mod.audit_episode(ep), "invalidated": invalidated,
        }

    def comic_episode_duplicate(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._comic_run_locked(pid, self._comic_episode_duplicate_locked, payload)

    def _comic_episode_duplicate_locked(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        project_dir = self.registry[pid]
        episode = comic_mod.duplicate_episode(
            project_dir, str(payload.get("episode_id") or "") or None, title=str(payload.get("title") or "").strip() or None,
        )
        return {"ok": True, "episode": episode, "episodes": comic_mod.list_episodes(project_dir)}

    def comic_episode_rename(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._comic_run_locked(pid, self._comic_episode_rename_locked, payload)

    def _comic_episode_rename_locked(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        episode = comic_mod.rename_episode(
            self.registry[pid], str(payload.get("episode_id") or "") or None, str(payload.get("title") or ""),
        )
        return {"ok": True, "episode": episode, "episodes": comic_mod.list_episodes(self.registry[pid])}

    def comic_episode_delete(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._comic_run_locked(pid, self._comic_episode_delete_locked, payload)

    def _comic_episode_delete_locked(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        result = comic_mod.trash_episode(self.registry[pid], str(payload.get("episode_id") or "") or None)
        return {"ok": True, **result, "episodes": comic_mod.list_episodes(self.registry[pid])}

    def comic_bundle_bytes(self, pid: str, episode_id: str | None = None) -> bytes:
        if pid not in self.registry:
            raise ConfigError("项目不存在")
        ep = comic_mod.load_episode(self.registry[pid], str(episode_id) if episode_id else None)
        if not ep or not ep.get("script"):
            raise ConfigError("还没有可导出的短剧剧集")
        return comic_mod.export_zip_bytes(ep)

    def _comic_dubbing_items(self, episode: dict[str, Any], include_narration: bool) -> list[dict[str, str]]:
        items: list[dict[str, str]] = []
        for shot in (episode.get("storyboard") or {}).get("shots") or []:
            sid = str(shot.get("id") or "")
            if str(shot.get("dialogue") or "").strip():
                items.append({"id": f"{sid}-dialogue", "kind": "dialogue", "speaker": str(shot.get("speaker") or "").strip(), "text": str(shot["dialogue"]).strip()})
            if include_narration and str(shot.get("narration") or "").strip():
                items.append({"id": f"{sid}-narration", "kind": "narration", "speaker": "旁白", "text": str(shot["narration"]).strip()})
        return items

    def _comic_translate_dubbing_lines(self, engine: NovelEngine, project_dir: Path, episode: dict[str, Any], items: list[dict[str, str]]) -> dict[str, str]:
        """Translate only cache-miss lines to Japanese in one batched LLM call."""
        root = episode.setdefault("translations", {})
        if not isinstance(root, dict):
            root = {}; episode["translations"] = root
        cache = root.setdefault("ja", {})
        if not isinstance(cache, dict):
            cache = {}; root["ja"] = cache
        translations: dict[str, str] = {}
        missing: list[dict[str, str]] = []
        for item in items:
            hit = cache.get(item["id"])
            if isinstance(hit, dict) and hit.get("source") == item["text"] and str(hit.get("translation") or "").strip():
                translations[item["id"]] = str(hit["translation"]).strip()
            else:
                missing.append(item)
        if missing:
            messages = dubbing_mod.translation_messages(missing)
            out = self._comic_json(
                engine, "AI漫剧 · 日语台词翻译", messages, dubbing_mod.normalize_translations,
                ids=[item["id"] for item in missing],
                max_tokens=max(1200, min(4000, 500 + len(missing) * 160)),
            )
            for item in missing:
                value = str(out[item["id"]]).strip()
                translations[item["id"]] = value
                cache[item["id"]] = {"source": item["text"], "translation": value}
            # Persist the translation cache even if a later TTS network attempt fails.
            comic_mod.save_episode(project_dir, episode)
        return translations

    def _comic_dubbing_locked(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        project_dir = self.registry[pid]
        ep = comic_mod.load_episode(project_dir, str(payload.get("episode_id") or "")) if payload.get("episode_id") else comic_mod.load_episode(project_dir)
        if not ep or not ep.get("storyboard"):
            raise ConfigError("还没有分镜，先完成分镜再配音")
        engine = self.engine(pid)
        overrides = payload.get("voices") if isinstance(payload.get("voices"), dict) else {}
        include_narration = bool(payload.get("include_narration", True))
        language = dubbing_mod.normalize_language(payload.get("language") or "zh")
        translations: dict[str, str] = {}
        if language == "ja":
            items = self._comic_dubbing_items(ep, include_narration)
            translations = self._comic_translate_dubbing_lines(engine, project_dir, ep, items)
        result = dubbing_mod.synthesize_episode(
            project_dir, ep, engine.characters, include_narration=include_narration,
            force=bool(payload.get("force", False)), overrides=overrides,
            language=language, translations=translations,
        )
        return {"ok": True, "episode": ep, "dubbing": result, "episodes": comic_mod.list_episodes(project_dir)}

    def comic_dubbing(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._comic_run_locked(pid, self._comic_dubbing_locked, payload)

    def comic_gallery_select(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        if pid not in self.registry: raise ConfigError("项目不存在")
        project_dir = self.registry[pid]
        ep = comic_mod.load_episode(project_dir, str(payload.get("episode_id") or "")) if payload.get("episode_id") else comic_mod.load_episode(project_dir)
        if not ep or not ep.get("storyboard"): raise ConfigError("还没有分镜图库")
        shot_id = str(payload.get("shot_id") or "")
        if not any(str(s.get("id")) == shot_id for s in ep["storyboard"].get("shots") or []): raise ConfigError("镜头不存在")
        entry = (ep.get("generated_images") or {}).get(shot_id) or {}
        candidates = entry.get("clean_images") or entry.get("images") or []
        try: index = int(payload.get("index", 0))
        except (TypeError, ValueError): raise ConfigError("候选图编号不正确")
        if index < 0 or index >= len(candidates): raise ConfigError("候选图不存在")
        ep.setdefault("gallery", {}).setdefault("selections", {})[shot_id] = index
        comic_mod.save_episode(project_dir, ep)
        return {"ok": True, "episode": ep}

    def _comic_split_layers_locked(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        if pid not in self.registry:
            raise ConfigError("项目不存在")
        project_dir = self.registry[pid]
        ep = comic_mod.load_episode(project_dir, str(payload.get("episode_id") or "")) if payload.get("episode_id") else comic_mod.load_episode(project_dir)
        if not ep:
            raise ConfigError("还没有剧集")
        if not ep.get("storyboard"):
            raise ConfigError("还没有分镜，不能自动拆层")
        try:
            result = layer_split_mod.split_episode(project_dir, ep, force=bool(payload.get("force", False)))
        except layer_split_mod.LayerSplitError:
            raise
        except Exception as exc:
            raise layer_split_mod.LayerSplitError(f"自动拆层失败：{type(exc).__name__}: {exc}") from exc
        return {"ok": True, "result": result, "episode": ep, "episodes": comic_mod.list_episodes(project_dir)}

    def comic_split_layers(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._comic_run_locked(pid, self._comic_split_layers_locked, payload)

    def _comic_export_jianying_locked(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        if pid not in self.registry: raise ConfigError("项目不存在")
        project_dir = self.registry[pid]
        ep = comic_mod.load_episode(project_dir, str(payload.get("episode_id") or "")) if payload.get("episode_id") else comic_mod.load_episode(project_dir)
        if not ep: raise ConfigError("还没有剧集")
        # One click: make the real split (cached per shot) then export the five-track draft.
        layer_split_mod.split_episode(project_dir, ep, force=bool(payload.get("force_layers", False)))
        root = payload.get("draft_root") or None
        result = jianying_export_mod.export_jianying(project_dir, ep, Path(root).expanduser() if root else None,
                                                    name=payload.get("name") or None, overwrite=True,
                                                    include_subtitles=bool(payload.get("include_subtitles", True)))
        comic_mod.save_episode(project_dir, ep)
        return {"ok": True, "result": result, "episode": ep}

    def comic_export_jianying(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._comic_run_locked(pid, self._comic_export_jianying_locked, payload)

    def _comic_render_dynamic_locked(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        if pid not in self.registry: raise ConfigError("项目不存在")
        project_dir = self.registry[pid]
        ep = comic_mod.load_episode(project_dir, str(payload.get("episode_id") or "")) if payload.get("episode_id") else comic_mod.load_episode(project_dir)
        if not ep: raise ConfigError("还没有剧集")
        if not (ep.get("storyboard") or {}).get("shots"): raise ConfigError("还没有分镜，不能生成动态漫画")
        try:
            result = dynamic_comic_mod.render_dynamic(
                project_dir, ep, force=bool(payload.get("force", False)),
                width=int(payload.get("width") or 540), height=int(payload.get("height") or 960), fps=int(payload.get("fps") or 30),
            )
        except dynamic_comic_mod.DynamicComicError:
            raise
        except Exception as exc:
            raise dynamic_comic_mod.DynamicComicError(f"动态漫画生成失败：{type(exc).__name__}: {exc}") from exc
        return {"ok": True, "result": result, "episode": ep}

    def comic_render_dynamic(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._comic_run_locked(pid, self._comic_render_dynamic_locked, payload)

    def music_library_payload(self, pid: str) -> dict[str, Any]:
        if pid not in self.registry: raise ConfigError("项目不存在")
        project_dir = self.registry[pid]
        return {"ok": True, "tracks": music_library_mod.list_tracks(project_dir),
                "library_dir": str(music_library_mod.library_dir(project_dir)),
                "allowed_extensions": list(music_library_mod.ALLOWED_EXTENSIONS),
                "max_file_bytes": music_library_mod.MAX_FILE_BYTES}

    def _music_import_locked(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        if pid not in self.registry: raise ConfigError("项目不存在")
        project_dir = self.registry[pid]
        try:
            imported = music_library_mod.import_files(project_dir, payload.get("files") if isinstance(payload.get("files"), list) else [])
        except music_library_mod.MusicLibraryError as exc:
            raise ConfigError(str(exc)) from exc
        return {"ok": True, "imported": imported, "tracks": music_library_mod.list_tracks(project_dir)}

    def music_import(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._comic_run_locked(pid, self._music_import_locked, payload)

    def _music_select_locked(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        if pid not in self.registry: raise ConfigError("项目不存在")
        project_dir = self.registry[pid]
        ep = comic_mod.load_episode(project_dir, str(payload.get("episode_id") or "")) if payload.get("episode_id") else comic_mod.load_episode(project_dir)
        if not ep: raise ConfigError("还没有剧集")
        track_id = str(payload.get("track_id") or "")
        track = None
        if track_id:
            track = music_library_mod.get_track(project_dir, track_id)
            if not track: raise ConfigError("音乐库里找不到这首音乐")
            try: volume = float(payload.get("volume") if payload.get("volume") is not None else 0.16)
            except (TypeError, ValueError): volume = 0.16
            volume = max(0.0, min(1.0, volume))
            ep["music"] = {"track_id": str(track["id"]), "title": str(track.get("title") or "未命名音乐"), "path": str(track["path"]), "volume": volume}
        else:
            ep.pop("music", None)
        # The music changed: old video / draft metadata is no longer current.
        ep.pop("dynamic_video", None); ep.pop("jianying", None)
        try:
            soundtrack_mod.ensure_soundtrack(project_dir, ep)
        except Exception as exc:
            raise ConfigError(f"音乐时间线准备失败：{type(exc).__name__}: {exc}") from exc
        comic_mod.save_episode(project_dir, ep)
        return {"ok": True, "episode": ep, "track": track, "tracks": music_library_mod.list_tracks(project_dir)}

    def music_select(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._comic_run_locked(pid, self._music_select_locked, payload)

    def _music_delete_locked(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        if pid not in self.registry: raise ConfigError("项目不存在")
        project_dir = self.registry[pid]
        track = music_library_mod.delete_track(project_dir, str(payload.get("track_id") or ""))
        if not track: raise ConfigError("音乐库里找不到这首音乐")
        cleared: list[str] = []
        for summary in comic_mod.list_episodes(project_dir):
            episode_id = str((summary or {}).get("id") or "")
            ep = comic_mod.load_episode(project_dir, episode_id)
            if not ep or (ep.get("music") or {}).get("track_id") != track.get("id"): continue
            ep.pop("music", None); ep.pop("dynamic_video", None); ep.pop("jianying", None); ep.pop("soundtrack", None)
            comic_mod.save_episode(project_dir, ep); cleared.append(episode_id)
        return {"ok": True, "deleted": track, "cleared_episodes": cleared, "tracks": music_library_mod.list_tracks(project_dir)}

    def music_delete(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._comic_run_locked(pid, self._music_delete_locked, payload)

    def comic_media_path(self, pid: str, relative: str) -> tuple[Path, str]:
        """Resolve an episode image/audio/video path strictly inside this project's comic dir."""
        if pid not in self.registry: raise ConfigError("项目不存在")
        project_dir = self.registry[pid].resolve()
        comic_root = (project_dir / comic_mod.COMIC_DIR).resolve()
        candidate = (project_dir / str(relative or "")).resolve()
        try:
            candidate.relative_to(comic_root)
        except ValueError as exc:
            raise ConfigError("媒体路径不属于当前作品") from exc
        if not candidate.is_file():
            raise ConfigError("媒体文件不存在")
        mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".mp3": "audio/mpeg", ".wav": "audio/wav", ".mp4": "video/mp4"}.get(candidate.suffix.lower())
        if not mime: raise ConfigError("不支持的媒体类型")
        return candidate, mime

    def _comic_image_providers(self, pid: str) -> dict[str, Any]:
        engine = self.engine(pid)
        raw = engine.settings
        providers = dict(raw.get("image_providers") or {})
        # Fall back to project settings.json raw so credentials in configured
        # image-provider entries are available only server-side.
        try:
            disk = read_json(self.registry[pid] / "settings.json") or {}
            if isinstance(disk.get("image_providers"), dict):
                providers = dict(disk["image_providers"])
        except Exception:
            pass
        return providers

    def comic_images_plan(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        if pid not in self.registry: raise ConfigError("项目不存在")
        project_dir = self.registry[pid]; ep = comic_mod.load_episode(project_dir, str(payload.get("episode_id") or "")) if payload.get("episode_id") else comic_mod.load_episode(project_dir)
        shots = (ep or {}).get("storyboard", {}).get("shots") or []
        count = len(shots) if payload.get("shot_count") is None else int(payload.get("shot_count"))
        try: hourly = float(payload.get("time_value_cny_per_hour", 20))
        except (TypeError, ValueError): hourly = 20.0
        try: budget = float(payload.get("budget_cny", 0) or 0)
        except (TypeError, ValueError): budget = 0.0
        try: wait = int(payload.get("max_wait_seconds", 0) or 0)
        except (TypeError, ValueError): wait = 0
        scan = imagegen_mod.scan_image_tools(self._comic_image_providers(pid))
        plan = imagegen_mod.plan_route(scan, count, time_value_cny_per_hour=max(0.0, hourly), budget_cny=max(0.0, budget), max_wait_seconds=max(0, wait))
        return {"ok": True, "scan": scan, "plan": plan, "shot_count": len(shots), "episode_id": (ep or {}).get("id")}

    def comic_images_submit(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        if pid not in self.registry: raise ConfigError("项目不存在")
        project_dir = self.registry[pid]; ep = comic_mod.load_episode(project_dir, str(payload.get("episode_id") or "")) if payload.get("episode_id") else comic_mod.load_episode(project_dir)
        if not ep or not ep.get("storyboard"): raise ConfigError("还没有分镜，不能提交生图")
        shots = ep["storyboard"].get("shots") or []
        provider_id = str(payload.get("provider_id") or "")
        providers = self._comic_image_providers(pid)
        scan = imagegen_mod.scan_image_tools(providers)
        tool = next((t for t in scan["tools"] if t["id"] == provider_id), None)
        if tool is None: raise ConfigError("找不到指定的生图工具")
        if not tool.get("auto_submit"):
            raise imagegen_mod.ImageGenerationError(str(tool.get("detail") or "该工具不支持自动提交"))
        if tool.get("engine") == "openai_images": tool["_config"] = dict(providers.get(tool.get("api_name")) or {})
        wanted = payload.get("shot_ids")
        selected = [s for s in shots if (not wanted or s.get("id") in wanted) and int((s.get("duration") or 0) * 1000) >= 0]
        if payload.get("only_missing", True):
            done = ep.get("generated_images") or {}
            selected = [s for s in selected if not (done.get(s.get("id")) or {}).get("images")]
        limit = max(1, min(len(shots), int(payload.get("limit") or len(selected) or 1)))
        selected = selected[:limit]
        if not selected: raise ConfigError("没有待提交的镜头")
        outdir = project_dir / comic_mod.COMIC_DIR / "episodes" / str(ep["id"]) / "images"
        generated = ep.setdefault("generated_images", {})
        done = []; failures = []
        for shot in selected:
            try:
                res = imagegen_mod.submit_to_tool(tool, str(shot.get("image_prompt") or ""), str(shot.get("id") or "shot"), outdir, negative_prompt=str(shot.get("negative_prompt") or ""), aspect_ratio=str(ep["storyboard"].get("aspect_ratio") or "9:16"))
                stored_images = []
                for image_path in res["images"]:
                    entry = {"path": image_path, "bytes": Path(image_path).stat().st_size}
                    try:
                        from PIL import Image
                        with Image.open(image_path) as img:
                            entry["width"], entry["height"] = img.size
                    except Exception:
                        pass
                    stored_images.append(entry)
                clean_images = []
                for idx, image_path in enumerate(res["images"], 1):
                    try:
                        clean_path = outdir / "clean" / f"{shot.get('id')}-clean-{idx}.png"
                        info = watermark_mod.clean_image(Path(image_path), clean_path)
                        from PIL import Image
                        with Image.open(clean_path) as clean_im:
                            cw, ch = clean_im.size
                        clean_images.append({"path": str(clean_path), "width": cw, "height": ch, "bytes": clean_path.stat().st_size, "method": info["method"], "mask_pixels": info["mask_pixels"]})
                    except Exception as wm_exc:
                        clean_images.append({"error": str(wm_exc), "source": image_path})
                generated[str(shot.get("id"))] = {"provider": provider_id, "model": res.get("model"), "images": stored_images, "clean_images": clean_images, "seconds": res["seconds"], "submitted_at": imagegen_mod._now()}
                done.append(str(shot.get("id")))
            except Exception as exc:
                failures.append({"shot_id": shot.get("id"), "error": str(exc)})
            try:
                comic_mod.save_episode(project_dir, ep)
            except Exception:
                pass
            if failures and payload.get("stop_on_error", True): break
        return {"ok": not failures, "submitted": done, "failures": failures, "provider_id": provider_id, "generated_images": generated, "remaining": max(0, len(shots) - sum(1 for x in shots if (generated.get(str(x.get("id"))) or {}).get("images")))}

    def models_payload(self, pid: str) -> dict[str, Any]:
        engine = self.engine(pid)
        settings = engine.settings
        providers = settings.get("providers") or {}
        routing = settings.get("routing") or {}
        return {
            "providers": [sanitize_provider(str(name), profile) for name, profile in providers.items()],
            "provider_presets": preset_catalog(),
            "routing": {
                "director": routing.get("director", "primary"),
                "actor": routing.get("actor", "primary"),
                "narrator": routing.get("narrator", "primary"),
                "description": routing.get("description", "primary"),
                "summary": routing.get("summary", "primary"),
                "relations": routing.get("relations", "primary"),
                "inspector": routing.get("inspector", "primary"),
                "reviewer": routing.get("reviewer", "auto"),
                "comic": routing.get("comic", "primary"),
                "actors": routing.get("actors") or {},
            },
            "purposes": [
                {"id": "director", "label": "导演构思", "hint": "为每章/每次分叉设计剧情走向"},
                {"id": "actor", "label": "角色演员（默认）", "hint": "未单独指定的角色使用此模型"},
                {"id": "narrator", "label": "旁白正文", "hint": "把表演与走向写成正式章节正文"},
                {"id": "relations", "label": "人物关系评估", "hint": "每章/每次分叉后更新信任、好感、张力"},
                {"id": "summary", "label": "前情摘要", "hint": "把旧章节压缩成前情提要"},
                {"id": "description", "label": "角色描写", "hint": "生成 characters.md 角色速写"},
                {"id": "inspector", "label": "3DGS 检查模型", "hint": "审查地形摘要与 3DGS 几何证据是否一致"},
                {"id": "reviewer", "label": "独立审查模型", "hint": "独立验收演员表演与旁白正文，未通过会退回重写（auto 自动避开被审查环节的模型）"},
                {"id": "comic", "label": "AI漫剧编导", "hint": "把小说章节改写成中间剧本、拆成分镜并写抽图提示词；建议用长上下文/云端强模型"},
            ],
            "characters": [{"name": character.name, "role": character.role} for character in engine.characters],
            "primary": {
                "model": settings["llm"]["model"],
                "mode": settings["llm"]["mode"],
                "base_url": self.base_url_override or settings["llm"]["base_url"],
                "model_path": settings["llm"].get("model_path", ""),
                "ctx_size": settings["llm"]["server"].get("ctx_size"),
            },
            "embedding": {
                "model": settings["embedding"].get("model", ""),
                "model_path": settings["embedding"].get("model_path", ""),
                "base_url": settings["embedding"].get("base_url", ""),
                "enabled": bool(settings["embedding"].get("enabled")),
                "ctx_size": settings["embedding"].get("ctx_size", 8192),
                "pooling": settings["embedding"].get("pooling", "cls"),
            },
            "utility_configured": engine.utility_llm is not None,
            "relation_matrix_template": matrix_template([character.name for character in engine.characters]),
        }

    def parse_relation_matrix_payload(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        engine = self.engine(pid)
        raw = payload.get("text", payload.get("matrix", ""))
        try:
            parsed = parse_relation_matrix(raw, [character.name for character in engine.characters])
            canonical = engine._normalize_relation_overrides(parsed)
        except ValueError as exc:
            raise ConfigError(str(exc)) from exc
        rows = {f"{row['a']}|{row['b']}": row for row in engine.state.get("relations", [])}
        pairs = []
        for key, dims in canonical.items():
            row = rows.get(key) or {}
            pairs.append({"key": key, "a": row.get("a", ""), "b": row.get("b", ""), **dims})
        return {"ok": True, "overrides": canonical, "pairs": pairs, "count": len(pairs)}

    def terrain_payload(self, pid: str, number: int, *, reroll: bool = False) -> dict[str, Any]:
        engine = self.engine(pid)
        rounds = engine.state["rounds"]
        chapter = int(number)
        if chapter < 1 or chapter > len(rounds) + 1:
            raise ConfigError(f"地形章节超出范围：只能查看/生成第 1 到第 {len(rounds) + 1} 章")
        previous_text = rounds[chapter - 2].get("prose", "") if chapter >= 2 and chapter - 2 < len(rounds) else ""
        if chapter > len(rounds):
            previous_text = rounds[-1].get("prose", "") if rounds else ""
        existing = load_terrain(self.project_dir_for_engine(engine), chapter)
        meta = ensure_terrain(
            self.project_dir_for_engine(engine), int(engine.state["seed"]), chapter, previous_text,
            reroll=((int(existing.get("reroll", 0)) + 1) if existing else 1) if reroll else None,
        )
        if chapter <= len(rounds):
            record = rounds[chapter - 1]
            if record.get("terrain", {}).get("id") != meta["id"]:
                record["terrain"] = terrain_summary(meta)
                engine._save_state()
        latest_progress = engine.chapter_progress() if rounds else None
        return {
            "ok": True,
            "terrain": meta,
            "target_chapter": chapter,
            "latest_chapter": len(rounds),
            "is_existing_chapter": chapter <= len(rounds),
            "is_next_chapter": chapter == len(rounds) + 1,
            "chapter_progress": latest_progress,
        }

    def project_dir_for_engine(self, engine: NovelEngine) -> Path:
        return engine.project_dir

    def terrain_previous_text(self, engine: NovelEngine, chapter: int) -> str:
        rounds = engine.state["rounds"]
        if chapter >= 2 and chapter - 2 < len(rounds):
            return str(rounds[chapter - 2].get("prose", ""))
        if chapter > len(rounds) and rounds:
            return str(rounds[-1].get("prose", ""))
        return ""

    def terrain_inspect(self, pid: str, chapter: int, *, mode: str = "text") -> dict[str, Any]:
        engine = self.engine(pid)
        data = self.terrain_payload(pid, chapter)
        meta = data["terrain"]
        previous_text = self.terrain_previous_text(engine, chapter)
        try:
            self._ensure_models_for_inspector(pid)
        except LLMError as exc:
            raise EngineError(f"检查模型调用失败：{exc}") from exc
        try:
            report = inspect_terrain(engine, self.registry[pid], chapter, meta, mode=mode, previous_text=previous_text)
        except LLMError as exc:
            raise EngineError(f"检查模型调用失败：{exc}") from exc
        except Exception as exc:
            if isinstance(exc, (ConfigError, EngineError)):
                raise
            raise EngineError(f"检查模型调用失败：{exc}") from exc
        return {"ok": True, "report": report, "terrain": meta, "target_chapter": chapter}

    def terrain_inspect_get(self, pid: str, chapter: int) -> dict[str, Any]:
        return {"ok": True, "report": load_inspection(self.registry[pid], chapter)}

    def terrain_render_png(self, pid: str, chapter: int) -> bytes:
        meta = self.terrain_payload(pid, chapter)["terrain"]
        _, ply_path = terrain_paths(self.registry[pid], chapter)
        try:
            ply_bytes = ply_path.read_bytes() if ply_path.is_file() else None
        except OSError:
            ply_bytes = None
        data = render_terrain_png(meta, ply_bytes=ply_bytes, distance=3.05, target_y=0.34)
        target = self.registry[pid] / "terrain" / f"chapter-{int(chapter)}.png"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return data

    def terrain_realign(self, pid: str, chapter: int, *, recheck: bool = True, mode: str | None = None) -> dict[str, Any]:
        if recheck:
            try:
                self._ensure_models_for_inspector(pid)
            except LLMError as exc:
                raise EngineError(f"检查模型调用失败：{exc}") from exc
        engine = self.engine(pid)
        project = self.registry[pid]
        data = self.terrain_payload(pid, chapter)
        meta = data["terrain"]
        report = load_inspection(project, chapter)
        if report is None:
            raise ConfigError("还没有模型检查结论；请先点“用模型检查 3DGS”，再按其结论重新对齐")
        if not report.get("parsed", bool(report.get("ok"))):
            raise ConfigError("上次模型结论无法解析（unparsed），无法据此对齐；请更换检查模型后重新检查")
        new_meta, actions, entry = apply_realignment(meta, report)
        _, ply_path = terrain_paths(project, chapter)
        ply_bytes = ply_path.read_bytes() if ply_path.is_file() else b""
        save_terrain(project, new_meta, ply_bytes)
        rounds = engine.state["rounds"]
        if 1 <= chapter <= len(rounds):
            rounds[chapter - 1]["terrain"] = terrain_summary(new_meta)
            engine._save_state()
        new_report: dict[str, Any] | None = None
        recheck_error = ""
        if recheck:
            previous_text = self.terrain_previous_text(engine, chapter)
            context = realignment_context(report, actions, entry)
            try:
                new_report = inspect_terrain(
                    engine, project, chapter, new_meta, mode=(mode or report.get("mode") or "text"),
                    previous_text=previous_text, realignment_context=context,
                )
                entry["recheck"] = {
                    "model": new_report.get("model"), "mode": new_report.get("mode"), "verdict": new_report.get("verdict"),
                    "score": new_report.get("score"), "parsed": new_report.get("parsed"), "inspected_at": new_report.get("inspected_at"),
                    "packet_sha1": new_report.get("packet_sha1"),
                }
                new_meta["realignment"]["recheck"] = entry["recheck"]
                if new_meta.get("realignment_history"):
                    new_meta["realignment_history"][-1]["recheck"] = entry["recheck"]
                save_terrain(project, new_meta, ply_bytes)
                if 1 <= chapter <= len(rounds):
                    rounds[chapter - 1]["terrain"] = terrain_summary(new_meta)
                    engine._save_state()
            except Exception as exc:
                recheck_error = str(exc)
                entry["recheck_error"] = recheck_error
                new_meta["realignment"]["recheck_error"] = recheck_error
                save_terrain(project, new_meta, ply_bytes)
        return {
            "ok": True, "actions": actions, "terrain": new_meta, "report": new_report or report,
            "rechecked": bool(new_report), "recheck_error": recheck_error,
            "before_summary": meta.get("summary"), "after_summary": new_meta.get("summary"),
            "target_chapter": chapter,
        }

    def save_models(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Update provider profiles and per-purpose / per-character routing for one project."""
        project = self.registry[pid]
        settings_path = project / "settings.json"
        raw = read_json(settings_path) if settings_path.exists() else {}
        if not isinstance(raw, dict):
            raise ConfigError("settings.json 顶层应该是 JSON 对象")
        current_providers = dict(raw.get("providers") or {})
        if "providers" in payload:
            incoming = payload["providers"]
            if not isinstance(incoming, dict):
                raise ConfigError("providers 应该是 JSON 对象")
            updated: dict[str, Any] = {}
            for name, value in incoming.items():
                if not isinstance(value, dict):
                    raise ConfigError("每个 provider 配置必须是 JSON 对象")
                existing = dict(current_providers.get(name) or {})
                preset = PROVIDER_PRESETS.get(str(name), {})
                profile: dict[str, Any] = {}
                for key in (
                    "label", "base_url", "model", "mode", "api_key_env", "timeout_seconds",
                    "note", "docs_url", "models", "max_tokens", "temperature", "top_p",
                    "top_k", "min_p", "repeat_penalty", "max_retries", "extra_body",
                ):
                    if key in existing:
                        profile[key] = existing[key]
                    elif key in preset:
                        profile[key] = preset[key]
                    if key in value and value[key] is not None:
                        profile[key] = value[key]
                if value.get("clear_api_key"):
                    profile.pop("api_key", None)
                elif isinstance(value.get("api_key"), str) and value["api_key"].strip():
                    profile["api_key"] = value["api_key"].strip()
                elif existing.get("api_key") and not value.get("clear_api_key"):
                    profile["api_key"] = existing["api_key"]
                updated[str(name)] = profile
            current_providers = updated
        raw["providers"] = current_providers
        if "routing" in payload:
            incoming_routing = payload["routing"]
            if not isinstance(incoming_routing, dict):
                raise ConfigError("routing 应该是 JSON 对象")
            current_routing = dict(raw.get("routing") or {})
            for purpose in ("director", "actor", "narrator", "description", "summary", "relations", "inspector", "reviewer", "comic"):
                if purpose in incoming_routing:
                    value = incoming_routing[purpose]
                    current_routing[purpose] = str(value) if value not in (None, "") else "primary"
            if "actors" in incoming_routing:
                actors = incoming_routing["actors"]
                if not isinstance(actors, dict):
                    raise ConfigError("routing.actors 应该是 {角色名: 模型} 对象")
                current_routing["actors"] = {str(name): str(route) for name, route in actors.items() if route}
            raw["routing"] = current_routing
        with tempfile.TemporaryDirectory(prefix="llama-ccp-settings-") as tmp:
            (Path(tmp) / "settings.json").write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            load_settings(Path(tmp))
        _atomic_write_text(settings_path, json.dumps(raw, ensure_ascii=False, indent=2) + "\n")
        self.invalidate_engine(pid)
        return {"ok": True, "models": self.models_payload(pid), "detail": self.project_detail(pid)}

    # ---- characters & per-character actor models (v0.6.3) -------------------
    def _actor_route_display(self, engine: NovelEngine, route: str | None) -> str:
        settings = engine.settings
        routing = settings.get("routing") or {}
        target = str(route or routing.get("actor") or "primary")
        if target == "primary":
            return f"本地 · {settings['llm']['model']}"
        if target == "utility":
            return "utility（第二本地模型）"
        profile = (settings.get("providers") or {}).get(target) or {}
        if isinstance(profile, dict) and profile:
            label = str(profile.get("label") or target)
            model = str(profile.get("model") or "")
            return f"{label} · {model}" if model else label
        return target

    def _allowed_actor_routes(self, settings: dict[str, Any]) -> set[str]:
        return {"primary", "utility"} | set((settings.get("providers") or {}).keys())

    def create_character(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Create a character card and optionally bind its actor model, all in one step."""
        if pid not in self.registry:
            raise ConfigError("项目不存在")
        name = str(payload.get("name") or "").strip()
        role = str(payload.get("role") or "").strip()
        if not name:
            raise ConfigError("角色名不能为空")
        if len(name) > 24:
            raise ConfigError("角色名不能超过 24 个字符")
        if any(token in name for token in ("|", "[", "]", "\n", "\r", "\t")):
            raise ConfigError("角色名不能包含 | [ ] 或换行符（这些符号用于设定路径/关系对）")
        if not role:
            raise ConfigError("角色定位/身份不能为空")
        if len(role) > 120:
            raise ConfigError("角色定位不能超过 120 个字符")
        text_fields = ("gender", "age", "appearance", "personality", "voice", "goal", "fear", "secret")
        clean_fields: dict[str, str] = {}
        for field_name in text_fields:
            value = payload.get(field_name)
            if value is None:
                value = ""
            if not isinstance(value, str):
                raise ConfigError(f"角色字段 {field_name} 必须是字符串")
            value = value.strip()
            if len(value) > 4000:
                raise ConfigError(f"角色字段 {field_name} 过长（最多 4000 字符）")
            clean_fields[field_name] = value
        character = {"name": name, "role": role, **clean_fields, "relationships": {}, "spotlight": 1.0}
        engine = self.engine(pid)
        settings = engine.settings
        allowed = self._allowed_actor_routes(settings)
        actor_model = str(payload.get("actor_model") or "").strip()
        if actor_model and actor_model not in allowed:
            raise ConfigError(f"未知演员模型路由「{actor_model}」；可用：{'、'.join(sorted(allowed))}")
        chars_path = self.registry[pid] / "characters.json"
        raw_chars = load_character_card_payloads(self.registry[pid])
        if not isinstance(raw_chars, list):
            raise ConfigError("characters.json 应该是角色卡列表")
        if any(isinstance(item, dict) and str(item.get("name") or "").strip() == name for item in raw_chars):
            raise ConfigError(f"角色名已存在：{name}")
        old_text = json.dumps(raw_chars, ensure_ascii=False, indent=2) + "\n"
        rel_path = self.registry[pid] / "relations.json"
        old_rel_text = rel_path.read_text(encoding="utf-8") if rel_path.is_file() else None
        raw_rel = read_json(rel_path) if rel_path.is_file() else {"pairs": []}
        if not isinstance(raw_rel, dict) or not isinstance(raw_rel.get("pairs"), list):
            raise ConfigError("relations.json 应该是形如 {\"pairs\": [...]} 的 JSON 对象")
        new_rel_text = None
        pairs = raw_rel["pairs"]
        existing_pair_keys = {
            frozenset((str(pair.get("a") or ""), str(pair.get("b") or "")))
            for pair in pairs if isinstance(pair, dict)
        }
        old_names = [str(item.get("name") or "").strip() for item in raw_chars if isinstance(item, dict) and str(item.get("name") or "").strip()]
        relations_added = False
        for other in old_names:
            key = frozenset((other, name))
            if other != name and key not in existing_pair_keys:
                pairs.append({"a": other, "b": name, "trust": 0, "affinity": 0, "tension": 0, "note": ""})
                existing_pair_keys.add(key)
                relations_added = True
        if relations_added:
            new_rel_text = json.dumps(raw_rel, ensure_ascii=False, indent=2) + "\n"
        self.save_project_file(pid, "characters.json", json.dumps([*raw_chars, character], ensure_ascii=False, indent=2) + "\n")
        try:
            if new_rel_text is not None:
                self.save_project_file(pid, "relations.json", new_rel_text)
            if actor_model:
                actors = dict((settings.get("routing") or {}).get("actors") or {})
                actors[name] = actor_model
                self.save_models(pid, {"routing": {"actors": actors}})
        except Exception:
            # Keep characters.json atomic with the actor-model assignment.
            try:
                self.save_project_file(pid, "characters.json", old_text)
            except Exception:
                pass
            try:
                if old_rel_text is None:
                    if rel_path.is_file():
                        rel_path.unlink()
                    self.invalidate_engine(pid)
                elif new_rel_text is not None:
                    self.save_project_file(pid, "relations.json", old_rel_text)
            except Exception:
                pass
            raise
        fresh = self.engine(pid)
        self._ensure_name_abbreviation_table(pid, engine=fresh)
        if actor_model:
            message = f"已创建角色「{name}」，演员模型：{self._actor_route_display(fresh, actor_model)}；可在资源管理器角色下方随时更换"
        else:
            message = f"已创建角色「{name}」；演员模型跟随默认（{self._actor_route_display(fresh, '')}），可在资源管理器角色下方自行挑选"
        return {
            "ok": True,
            "name": name,
            "character": character,
            "actor_model": actor_model,
            "message": message,
            "detail": self.project_detail(pid),
            "models": self.models_payload(pid),
            "library": self.library_payload(),
        }

    def set_character_actor_model(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Pick/clear the actor model for one character from the explorer (or API)."""
        if pid not in self.registry:
            raise ConfigError("项目不存在")
        name = str(payload.get("name") or "").strip()
        if not name:
            raise ConfigError("缺少角色名")
        route_raw = payload.get("route", payload.get("actor_model"))
        route = str(route_raw or "").strip()
        engine = self.engine(pid)
        if name not in {character.name for character in engine.characters}:
            raise ConfigError(f"角色不存在：{name}")
        settings = engine.settings
        allowed = self._allowed_actor_routes(settings)
        if route and route not in allowed:
            raise ConfigError(f"未知演员模型路由「{route}」；可用：{'、'.join(sorted(allowed))}")
        actors = dict((settings.get("routing") or {}).get("actors") or {})
        if route:
            actors[name] = route
        else:
            actors.pop(name, None)
        result = self.save_models(pid, {"routing": {"actors": actors}})
        if route:
            label = self._actor_route_display(engine, route)
            message = f"角色「{name}」的演员模型 → {label}；下一次生成生效"
        else:
            label = self._actor_route_display(engine, "")
            message = f"角色「{name}」的演员模型跟随默认 → {label}；下一次生成生效"
        return {
            "ok": True,
            "name": name,
            "route": route,
            "label": label,
            "message": message,
            "detail": result.get("detail") or self.project_detail(pid),
            "models": result.get("models") or self.models_payload(pid),
            "library": self.library_payload(),
        }

    def test_model_provider(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        engine = self.engine(pid)
        name = str(payload.get("provider") or "").strip()
        if not name:
            raise ConfigError("缺少 provider")
        try:
            self._ensure_models_for_provider(pid, name)
            client = engine._provider_client(name)
            started = time.perf_counter()
            reply = client.chat(
                [
                    {"role": "system", "content": "You are a concise API connectivity test."},
                    {"role": "user", "content": "只回复两个字：正常"},
                ],
                purpose="director",
                temperature=0.0,
                max_tokens=16,
            )
            latency = (time.perf_counter() - started) * 1000.0
            return {
                "ok": True,
                "provider": name,
                "model": getattr(client, "model_name", name),
                "base_url": getattr(client, "base_url", ""),
                "reply": str(reply or "").strip()[:120],
                "latency_ms": round(latency, 1),
            }
        except Exception as exc:
            raise EngineError(f"连接测试失败（{name}）：{exc}") from exc

    # ---- on-demand local llama.cpp lifecycle ---------------------------------
    def _runtime_project_path(self, pid: str | None = None) -> tuple[str, Path]:
        if pid and pid in self.registry:
            return pid, self.registry[pid]
        if self._default_project_path is not None and (self._default_project_path / "settings.json").is_file():
            return self._default_project_path.name, self._default_project_path
        for candidate_pid, path in self.registry.items():
            return candidate_pid, path
        raise ConfigError("没有可用项目")

    def _runtime_settings_for(self, pid: str | None = None) -> dict[str, Any]:
        _, path = self._runtime_project_path(pid)
        return load_settings(path)

    def _runtime_emit(self, text: str, service: str | None = None) -> None:
        entry = {"at": _iso_time(), "text": str(text), "service": service}
        with self.runtime_model_status_lock:
            self.runtime_model_log = (self.runtime_model_log + [entry])[-60:]
        callback = self._runtime_progress
        if callback is not None:
            try:
                callback(text)
            except Exception:
                pass

    @staticmethod
    def _url_is_local(url: str) -> bool:
        try:
            parsed = urlparse(str(url or ""))
            return parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "localhost", "::1")
        except Exception:
            return False

    def _safe_probe(self, url: str, api_key: str = "") -> tuple[bool, str]:
        if not url:
            return False, ""
        try:
            return probe_server(url, api_key=api_key, timeout=0.35)
        except Exception as exc:
            return False, str(exc)

    @staticmethod
    def _routing_uses_local_llm(settings: dict[str, Any]) -> bool:
        routing = settings.get("routing") or {}
        targets: list[Any] = [routing.get(key) for key in ("director", "actor", "narrator", "description", "summary", "relations")]
        targets.extend((routing.get("actors") or {}).values())
        return any(str(target or "primary") in ("primary", "utility") for target in targets)

    def _runtime_managed_alive(self, key: str) -> tuple[ManagedServer | None, bool]:
        server = self._runtime_servers.get(key)
        if server is None:
            return None, False
        try:
            if server.proc.poll() is None:
                return server, True
        except Exception:
            pass
        return server, False

    # ---- local model auto-discovery (GGUF scan) ---------------------------
    def _scan_configured_paths(self, pid: str | None = None) -> tuple[dict[str, str], list[str]]:
        """Return (current project configured paths, all configured paths across registered projects)."""
        paths: list[str] = []
        current: dict[str, str] = {"llm": "", "embedding": ""}
        current_pid, _ = self._runtime_project_path(pid)
        for item_pid, path in self.registry.items():
            try:
                settings = load_settings(path)
            except Exception:
                continue
            llm_path = str((settings.get("llm") or {}).get("model_path") or "")
            emb_path = str((settings.get("embedding") or {}).get("model_path") or "")
            if llm_path:
                paths.append(llm_path)
            if emb_path:
                paths.append(emb_path)
            if item_pid == current_pid:
                current = {"llm": llm_path, "embedding": emb_path}
        return current, paths

    def local_models_payload(self, pid: str | None = None) -> dict[str, Any]:
        """Scan configured model directories, project models/ and LLAMA_CCP_MODEL_DIRS for GGUF files."""
        current, configured_paths = self._scan_configured_paths(pid)
        self._runtime_project_path(pid)
        known = list(getattr(self, "_known_model_dirs", []) or [])
        roots = model_scan.collect_roots(
            configured_paths=configured_paths,
            models_dir=self.models_dir,
            extra_dirs=known,
        )
        discovered = [
            root["path"] for root in roots
            if root.get("exists") and root.get("label") in ("已配置模型目录", "LLAMA_CCP_MODEL_DIRS", "项目 models/ 目录", "已发现模型目录")
        ]
        merged: list[str] = []
        for folder in [*known, *discovered]:
            if folder not in merged:
                merged.append(folder)
        merged = merged[:16]
        if merged != known:
            self._known_model_dirs = merged
            self._meta["model_dirs"] = merged
            try:
                self._save_meta()
            except Exception:
                pass
        preset_map = {str(item.get("filename") or ""): str(item.get("id") or "") for item in SMALL_MODEL_PRESETS if item.get("filename")}
        models = model_scan.scan_roots(roots, configured=current, preset_map=preset_map)
        return {
            "models": models,
            "roots": roots,
            "counts": {
                "total": len(models),
                "llm": sum(1 for item in models if "llm" in (item.get("roles") or [])),
                "embedding": sum(1 for item in models if "embedding" in (item.get("roles") or [])),
            },
            "configured": {
                **current,
                "llm_model": ((load_settings(self.registry[self._runtime_project_path(pid)[0]]) or {}).get("llm") or {}).get("model", "") if self.registry else "",
                "embedding_model": ((load_settings(self.registry[self._runtime_project_path(pid)[0]]) or {}).get("embedding") or {}).get("model", "") if self.registry else "",
            },
            "scanned_at": _iso_time(),
            "scan_dirs": [str(item.get("path")) for item in roots if item.get("exists")],
        }

    def apply_scanned_model(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Apply an auto-discovered GGUF file as the project's local generation/embedding model."""
        if pid not in self.registry:
            raise ConfigError("项目不存在")
        role = str(payload.get("role") or "").strip().lower()
        if role not in ("llm", "embedding"):
            raise ConfigError("role 只能是 llm 或 embedding")
        raw_path = str(payload.get("path") or "").strip()
        if not raw_path:
            raise ConfigError("缺少模型路径 path")
        try:
            resolved = Path(raw_path).expanduser().resolve()
        except Exception as exc:
            raise ConfigError("模型路径不合法") from exc
        if not resolved.is_file() or resolved.suffix.lower() != ".gguf":
            raise ConfigError("模型文件不存在或不是 .gguf：" + str(resolved))
        scan = self.local_models_payload(pid)
        model = next((item for item in scan["models"] if Path(item["path"]).resolve() == resolved), None)
        if model is None:
            raise ConfigError("该文件不在本地模型扫描目录中；请放入项目 models/、已配置模型目录或 LLAMA_CCP_MODEL_DIRS 后重新扫描")
        roles = model.get("roles") or []
        if role == "embedding" and "embedding" not in roles:
            raise ConfigError("该模型不是向量/嵌入模型，不能设为向量模型")
        if role == "llm" and "llm" not in roles:
            raise ConfigError("向量/嵌入模型不能作为本地生成模型")
        if any(self.active_jobs.values()) or any(bool(queue) for queue in self.job_queues.values()):
            raise EngineError("正在生成章节，等本轮完成后再切换本地模型")
        project = self.registry[pid]
        settings_path = project / "settings.json"
        raw = read_json(settings_path) if settings_path.exists() else {}
        if not isinstance(raw, dict):
            raise ConfigError("settings.json 顶层应该是 JSON 对象")
        stopped = False
        if role == "llm":
            llm_cfg = dict(raw.get("llm") or {})
            llm_cfg["model_path"] = str(resolved)
            llm_cfg["model"] = model["alias"]
            llm_cfg["mode"] = "chat"
            llm_cfg["auto_start"] = True
            engine = resolve_engine_path(str(llm_cfg.get("engine_path") or ""), project)
            if engine.is_file():
                llm_cfg["engine_path"] = str(engine)
            llm_cfg["base_url"] = llm_cfg.get("base_url") or "http://127.0.0.1:18090/v1"
            server_cfg = dict(llm_cfg.get("server") or {})
            ctx = model.get("context_length") or server_cfg.get("ctx_size") or 4096
            try:
                server_cfg["ctx_size"] = int(min(max(int(ctx), 2048), 8192))
            except (TypeError, ValueError):
                server_cfg["ctx_size"] = 4096
            llm_cfg["server"] = server_cfg
            raw["llm"] = llm_cfg
        else:
            emb_cfg = dict(raw.get("embedding") or {})
            emb_cfg["model_path"] = str(resolved)
            emb_cfg["model"] = model["alias"]
            emb_cfg["enabled"] = True
            emb_cfg["auto_start"] = True
            engine = resolve_engine_path(str(emb_cfg.get("engine_path") or ""), project)
            if engine.is_file():
                emb_cfg["engine_path"] = str(engine)
            emb_cfg["base_url"] = emb_cfg.get("base_url") or "http://127.0.0.1:18092/v1"
            emb_ctx = model.get("context_length") or emb_cfg.get("ctx_size") or 8192
            try:
                emb_cfg["ctx_size"] = int(min(max(int(emb_ctx), 128), 8192))
            except (TypeError, ValueError):
                emb_cfg["ctx_size"] = 8192
            probe_name = f"{model.get('name', '')} {model.get('filename', '')} {model.get('architecture', '')}".lower()
            if "qwen3" in probe_name:
                emb_cfg["pooling"] = "last"
            elif "nomic" in probe_name:
                emb_cfg["pooling"] = "mean"
            else:
                emb_cfg["pooling"] = "cls"
            raw["embedding"] = emb_cfg
        with tempfile.TemporaryDirectory(prefix="llama-ccp-settings-") as tmp:
            (Path(tmp) / "settings.json").write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            load_settings(Path(tmp))
        _atomic_write_text(settings_path, json.dumps(raw, ensure_ascii=False, indent=2) + "\n")
        self.invalidate_engine(pid)
        with self.runtime_model_lock:
            old_server = self._runtime_servers.pop(role, None)
            if old_server is not None:
                try:
                    old_server.stop()
                    stopped = True
                except Exception:
                    pass
            with self.runtime_model_status_lock:
                self.runtime_model_started_at[role] = None
                self.runtime_model_errors.pop(role, None)
        label = "本地生成模型" if role == "llm" else "向量/嵌入模型"
        message = f"已把《{model['name']}》设为当前项目的{label}"
        runtime_after = self.runtime_models_payload(pid)
        external_old = (not stopped) and bool((runtime_after.get(role) or {}).get("ready")) and not bool((runtime_after.get(role) or {}).get("managed"))
        if stopped:
            message += "；旧的本地服务已停止，点击“启动本地模型”或下次生成时按需加载新模型。"
        elif external_old:
            message += "；注意：端口上已有外部启动的本地服务，本应用无法停止它；请自行重启外部服务以加载新模型。"
        else:
            message += "；下次启动/生成时按需加载。"
        if role == "embedding":
            message += " 长期记忆的旧向量会在下次生成或点“补索引”时按新向量模型自动重建。"
        return {
            "ok": True, "role": role, "model": model, "message": message,
            "runtime": runtime_after,
            "local_models": self.local_models_payload(pid),
        }

    def runtime_models_payload(self, pid: str | None = None) -> dict[str, Any]:
        """Status of the on-demand local llama.cpp services (never launches anything itself)."""
        try:
            project_id, project_dir = self._runtime_project_path(pid)
            settings = load_settings(project_dir)
        except Exception as exc:
            return {"lazy": True, "on_demand": True, "running": False, "starting": False, "error": str(exc), "llm": {}, "embedding": {}, "progress": [], "busy_generating": False, "can_stop": False}
        llm_cfg = settings.get("llm") or {}
        emb_cfg = settings.get("embedding") or {}
        llm_url = str(self.base_url_override or llm_cfg.get("base_url") or "").strip().rstrip("/")
        llm_local = self._url_is_local(llm_url)
        llm_key = str(llm_cfg.get("api_key") or os.environ.get(str(llm_cfg.get("api_key_env") or ""), "") or "")
        injected_llm = self.llm_factory is not None
        if injected_llm:
            llm_ready = True
        else:
            llm_ready = self._safe_probe(llm_url, llm_key)[0] if llm_local and llm_url else False
        emb_enabled = bool(emb_cfg.get("enabled"))
        emb_url = str(emb_cfg.get("base_url") or "").strip().rstrip("/")
        emb_local = self._url_is_local(emb_url)
        emb_key = str(emb_cfg.get("api_key") or os.environ.get(str(emb_cfg.get("api_key_env") or ""), "") or "")
        injected_emb = self.embedding_factory is not None
        if injected_emb:
            emb_ready = True
        else:
            emb_ready = self._safe_probe(emb_url, emb_key)[0] if emb_enabled and emb_local and emb_url else False
        with self.runtime_model_status_lock:
            starting = dict(self.runtime_model_starting)
            errors = dict(self.runtime_model_errors)
            started_at = dict(self.runtime_model_started_at)
            recent = list(self.runtime_model_log[-8:])
        llm_srv, llm_alive = self._runtime_managed_alive("llm")
        emb_srv, emb_alive = self._runtime_managed_alive("embedding")
        busy = bool(self.active_jobs) or any(bool(queue) for queue in self.job_queues.values())
        llm_obj = {
            "key": "llm", "label": "本地生成模型", "model": str(llm_cfg.get("model") or "local"),
            "role": "llm", "model_path": str(llm_cfg.get("model_path") or ""),
            "ctx_size": ((llm_cfg.get("server") or {}).get("ctx_size") if isinstance(llm_cfg.get("server"), dict) else None),
            "base_url": llm_url, "ready": bool(llm_ready), "managed": bool(llm_alive), "injected": injected_llm,
            "starting": bool(starting.get("llm")), "local": llm_local,
            "configured": bool(llm_cfg.get("auto_start")) and llm_local and not self.base_url_override and not injected_llm,
            "auto_start": bool(llm_cfg.get("auto_start")), "error": str(errors.get("llm") or ""),
            "started_at": started_at.get("llm"),
            "pid": getattr(getattr(llm_srv, "proc", None), "pid", None) if llm_alive else None,
        }
        emb_obj = {
            "key": "embedding", "label": "向量/记忆模型", "model": str(emb_cfg.get("model") or "bge-m3"),
            "role": "embedding", "model_path": str(emb_cfg.get("model_path") or ""),
            "ctx_size": int(emb_cfg.get("ctx_size") or 8192), "pooling": str(emb_cfg.get("pooling") or "cls"),
            "base_url": emb_url, "ready": bool(emb_ready), "managed": bool(emb_alive), "injected": injected_emb,
            "starting": bool(starting.get("embedding")), "local": emb_local, "enabled": emb_enabled,
            "configured": emb_enabled and bool(emb_cfg.get("auto_start")) and emb_local and not injected_emb,
            "auto_start": bool(emb_cfg.get("auto_start")), "error": str(errors.get("embedding") or ""),
            "started_at": started_at.get("embedding"),
            "pid": getattr(getattr(emb_srv, "proc", None), "pid", None) if emb_alive else None,
        }
        return {
            "lazy": True, "on_demand": True, "project_id": project_id,
            "starting": bool(llm_obj["starting"] or emb_obj["starting"]),
            "running": bool(llm_obj["ready"] or emb_obj["ready"]),
            "llm": llm_obj, "embedding": emb_obj, "progress": recent,
            "busy_generating": busy,
            "can_stop": bool((llm_alive or emb_alive) and not busy),
            "routes_use_local_llm": self._routing_uses_local_llm(settings),
        }

    def ensure_local_models(self, pid: str | None = None, target: str = "all", progress: Callable[[str], None] | None = None) -> dict[str, Any]:
        """Start the configured local llama.cpp servers on demand (blocking; safe to call concurrently)."""
        if target not in ("all", "llm", "embedding"):
            raise ConfigError("target 只能是 all / llm / embedding")
        with self.runtime_model_lock:
            project_id, project_dir = self._runtime_project_path(pid)
            settings = load_settings(project_dir)

            def emit(message: str) -> None:
                self._runtime_emit(message)
                if progress is not None:
                    try:
                        progress(message)
                    except Exception:
                        pass

            if target in ("all", "llm") and self.llm_factory is None:
                with self.runtime_model_status_lock:
                    self.runtime_model_starting["llm"] = True
                    self.runtime_model_errors.pop("llm", None)
                try:
                    started = ensure_server(settings, project_dir=project_dir, base_url_override=self.base_url_override, progress=emit)
                    with self.runtime_model_status_lock:
                        if started is not None:
                            self._runtime_servers["llm"] = started
                            if started not in self.managed_servers:
                                self.managed_servers.append(started)
                        self.runtime_model_started_at["llm"] = time.time()
                    if started is None:
                        emit("本地生成模型已在运行或当前项目未启用自动启动")
                except Exception as exc:
                    with self.runtime_model_status_lock:
                        self.runtime_model_errors["llm"] = str(exc)
                    raise
                finally:
                    with self.runtime_model_status_lock:
                        self.runtime_model_starting["llm"] = False
            if target in ("all", "embedding") and self.embedding_factory is None:
                with self.runtime_model_status_lock:
                    self.runtime_model_starting["embedding"] = True
                    self.runtime_model_errors.pop("embedding", None)
                try:
                    if (settings.get("embedding") or {}).get("enabled"):
                        started = ensure_embedding_server(settings, project_dir=project_dir, progress=emit)
                        with self.runtime_model_status_lock:
                            if started is not None:
                                self._runtime_servers["embedding"] = started
                                if started not in self.managed_servers:
                                    self.managed_servers.append(started)
                            self.runtime_model_started_at["embedding"] = time.time()
                        if started is None:
                            emit("向量模型已在运行或未启用自动启动")
                except Exception as exc:
                    # Memory embeddings are best-effort: generation still runs if the vector server fails.
                    with self.runtime_model_status_lock:
                        self.runtime_model_errors["embedding"] = str(exc)
                    emit(f"[提示] 向量模型未就绪：{exc}（正文仍可生成，长期记忆稍后补建）")
                finally:
                    with self.runtime_model_status_lock:
                        self.runtime_model_starting["embedding"] = False
        return self.runtime_models_payload(pid)

    def start_local_models_async(self, pid: str | None = None, target: str = "all") -> dict[str, Any]:
        if target not in ("all", "llm", "embedding"):
            raise ConfigError("target 只能是 all / llm / embedding")
        # Validate settings early so a bad pid returns a clear 400.
        self._runtime_project_path(pid)
        with self.runtime_model_status_lock:
            already = any(self.runtime_model_starting.values())
            if not already:
                if target in ("all", "llm"):
                    self.runtime_model_starting["llm"] = True
                    self.runtime_model_errors.pop("llm", None)
                if target in ("all", "embedding"):
                    self.runtime_model_starting["embedding"] = True
                    self.runtime_model_errors.pop("embedding", None)
        if already:
            return self.runtime_models_payload(pid)

        def runner() -> None:
            try:
                self.ensure_local_models(pid, target)
            except Exception as exc:
                with self.runtime_model_status_lock:
                    self.runtime_model_errors["llm"] = str(exc)
                self._runtime_emit(f"本地模型启动失败：{exc}")
            finally:
                with self.runtime_model_status_lock:
                    if target in ("all", "llm"):
                        self.runtime_model_starting["llm"] = False
                    if target in ("all", "embedding"):
                        self.runtime_model_starting["embedding"] = False

        self.runtime_model_thread = threading.Thread(target=runner, name="llama-ccp-local-model-start", daemon=True)
        self.runtime_model_thread.start()
        return self.runtime_models_payload(pid)

    def stop_local_models(self, pid: str | None = None, target: str = "all") -> dict[str, Any]:
        if target not in ("all", "llm", "embedding"):
            raise ConfigError("target 只能是 all / llm / embedding")
        if any(self.active_jobs.values()) or any(bool(queue) for queue in self.job_queues.values()):
            raise EngineError("正在生成章节，等本轮完成后才能停止本地模型")
        stopped: list[str] = []
        with self.runtime_model_lock:
            keys = ("llm", "embedding") if target == "all" else (target,)
            for key in keys:
                server = self._runtime_servers.pop(key, None)
                if server is not None:
                    try:
                        server.stop()
                        stopped.append(key)
                    except Exception as exc:
                        with self.runtime_model_status_lock:
                            self.runtime_model_errors[key] = str(exc)
                with self.runtime_model_status_lock:
                    self.runtime_model_started_at[key] = None
                    self.runtime_model_errors.pop(key, None)
            if stopped:
                self._runtime_emit("已停止本地模型：" + "、".join("生成" if key == "llm" else "向量" for key in stopped))
        return self.runtime_models_payload(pid)

    def _ensure_models_for_generation(self, pid: str, progress: Callable[[str], None] | None = None) -> None:
        """Lazily load local llama.cpp before a generation job needs it (injected/test clients are left alone)."""
        if self.llm_factory is not None or self.base_url_override:
            return
        settings = self._runtime_settings_for(pid)
        need_llm = self._routing_uses_local_llm(settings)
        emb_cfg = settings.get("embedding") or {}
        need_emb = bool(emb_cfg.get("enabled") and emb_cfg.get("auto_start") and self._url_is_local(str(emb_cfg.get("base_url") or "")))
        target = "all" if (need_llm and need_emb) else ("llm" if need_llm else ("embedding" if need_emb else ""))
        if target:
            self.ensure_local_models(pid, target, progress=progress)
        status = self.runtime_models_payload(pid)
        if need_llm and not status["llm"]["ready"]:
            detail = status["llm"].get("error") or "请在“模型中心”点击“启动本地模型”，并检查当前项目 llm.auto_start / engine_path / model_path。"
            raise LLMError("本地生成模型未就绪：" + detail)

    def _ensure_models_for_inspector(self, pid: str) -> None:
        if self.llm_factory is not None or self.base_url_override:
            return
        settings = self._runtime_settings_for(pid)
        route = str((settings.get("routing") or {}).get("inspector") or "primary")
        if route not in ("primary", "utility"):
            return
        self.ensure_local_models(pid, "llm")
        status = self.runtime_models_payload(pid)
        if not status["llm"]["ready"]:
            detail = status["llm"].get("error") or "请在“模型中心”点击“启动本地模型”。"
            raise LLMError("本地检查模型未就绪：" + detail)

    def _ensure_models_for_provider(self, pid: str, name: str) -> None:
        if self.llm_factory is not None or self.base_url_override:
            return
        if name not in ("primary", "utility"):
            return
        self.ensure_local_models(pid, "llm")
        status = self.runtime_models_payload(pid)
        if not status["llm"]["ready"]:
            detail = status["llm"].get("error") or "请在“模型中心”点击“启动本地模型”。"
            raise LLMError("本地模型未就绪：" + detail)

    def apply_local_model(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        preset_id = str(payload.get("preset_id") or "")
        preset = next((item for item in SMALL_MODEL_PRESETS if item["id"] == preset_id), None)
        if preset is None:
            raise ConfigError("未知的小模型：" + preset_id)
        role = str(preset.get("role") or "llm").strip().lower()
        if role not in ("llm", "embedding"):
            raise ConfigError("模型预设 role 只能是 llm 或 embedding")
        path = self.models_dir / preset["filename"]
        if not path.is_file():
            raise ConfigError("模型尚未下载完成：" + preset["name"])
        if path.stat().st_size != preset["size_bytes"]:
            raise ConfigError("模型文件大小不完整，请重新下载")
        with open(path, "rb") as handle:
            if handle.read(4) != b"GGUF":
                raise ConfigError("模型文件不是有效的 GGUF")
        project = self.registry[pid]
        settings_path = project / "settings.json"
        raw = read_json(settings_path) if settings_path.exists() else {}
        if not isinstance(raw, dict):
            raise ConfigError("settings.json 顶层应该是 JSON 对象")
        if role == "embedding":
            emb = dict(raw.get("embedding") or {})
            emb["model_path"] = str(path.resolve())
            emb["model"] = preset["alias"]
            emb["enabled"] = True
            emb["auto_start"] = True
            emb["base_url"] = emb.get("base_url") or "http://127.0.0.1:18092/v1"
            emb["ctx_size"] = int(preset.get("ctx_size") or 8192)
            emb["pooling"] = str(preset.get("pooling") or "cls")
            raw["embedding"] = emb
        else:
            llm = dict(raw.get("llm") or {})
            llm["model_path"] = str(path.resolve())
            llm["model"] = preset["alias"]
            llm["mode"] = "chat"
            llm["auto_start"] = True
            llm["base_url"] = raw.get("llm", {}).get("base_url") or "http://127.0.0.1:18090/v1"
            server = dict(llm.get("server") or {})
            server["ctx_size"] = int(preset["ctx_size"])
            llm["server"] = server
            raw["llm"] = llm
        with tempfile.TemporaryDirectory(prefix="llama-ccp-settings-") as tmp:
            (Path(tmp) / "settings.json").write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            load_settings(Path(tmp))
        _atomic_write_text(settings_path, json.dumps(raw, ensure_ascii=False, indent=2) + "\n")
        self.invalidate_engine(pid)
        stopped_old = False
        stop_key = "embedding" if role == "embedding" else "llm"
        if not (any(self.active_jobs.values()) or any(bool(queue) for queue in self.job_queues.values())):
            with self.runtime_model_lock:
                old_server = self._runtime_servers.pop(stop_key, None)
                if old_server is not None:
                    try:
                        old_server.stop()
                        stopped_old = True
                    except Exception:
                        pass
                    with self.runtime_model_status_lock:
                        self.runtime_model_started_at[stop_key] = None
                        self.runtime_model_errors.pop(stop_key, None)
        label = "向量/嵌入模型" if role == "embedding" else "本地生成模型"
        memory_note = ""
        if role == "embedding":
            memory_note = "；长期记忆的旧向量由旧模型生成，下次生成/记忆索引或点“补索引”时会按新模型自动重建（重建前旧向量不会被检索）。"
        if stopped_old:
            message = f"已把《{preset['name']}》写入当前项目{label}设置；已停止旧的本地服务，点击“启动本地模型”或下次生成/记忆时按需加载新模型。" + memory_note
        else:
            message = f"已把《{preset['name']}》写入当前项目{label}设置；重启应用或重新启动本地模型后加载新模型。" + memory_note
        return {
            "ok": True,
            "preset_id": preset_id,
            "role": role,
            "model": preset["alias"],
            "path": str(path.resolve()),
            "requires_restart": True,
            "message": message,
        }

    # ---- shorthand roster / relation notation / word-time AR / terrain bindings ----
    def _shorthand_terrain_meta(self, engine: NovelEngine, chapter: int | None = None) -> dict[str, Any] | None:
        rounds = engine.state.get("rounds") or []
        if not rounds:
            return None
        number = int(chapter) if chapter else int(rounds[-1].get("number") or len(rounds))
        meta = load_terrain(engine.project_dir, number)
        if meta is None and 1 <= number <= len(rounds):
            meta = rounds[number - 1].get("terrain")
        return meta

    @_state_locked
    def shorthand_payload(self, pid: str) -> dict[str, Any]:
        engine = self.engine(pid)
        ledger, abbreviation_rule = self._ensure_name_abbreviation_table(pid, engine=engine)
        rounds = engine.state.get("rounds") or []
        latest = int(rounds[-1].get("number") or len(rounds)) if rounds else 0
        terrain_meta = self._shorthand_terrain_meta(engine, latest) if latest else None
        entry = ((ledger.get("bindings") or {}).get("by_chapter") or {}).get(str(latest)) if latest else None
        bindings = ledger.setdefault("bindings", {"current": {}, "by_chapter": {}, "manual_override": False})
        if entry and not bindings.get("manual_override"):
            bindings["current"] = dict(entry.get("bindings") or {})
        payload = shorthand_mod.ledger_for_api(ledger, terrain_meta)
        payload["console_uses_abbreviations"] = bool(abbreviation_rule.get("use_name_abbreviations_in_console", True)) and bool(ledger.get("roster"))
        payload["next_round"] = latest + 1
        payload["latest_chapter"] = latest
        payload["cast"] = list(rounds[-1].get("cast") or []) if rounds else []
        payload["terrain"] = {"chapter": latest, "name": (terrain_meta or {}).get("name"), "id": (terrain_meta or {}).get("id")} if terrain_meta else None
        return payload

    @_state_locked
    def save_shorthand_notation(self, pid: str, text: Any) -> dict[str, Any]:
        if not isinstance(text, str):
            raise ConfigError("notation 必须是字符串")
        engine = self.engine(pid)
        ledger = shorthand_mod.ensure_shorthand(engine.project_dir, engine.characters, engine.state, engine.project.title)
        rounds = engine.state.get("rounds") or []
        terrain_meta = self._shorthand_terrain_meta(engine) if rounds else None
        available = [item["anchor"] for item in shorthand_mod.valid_anchors(terrain_meta)] if terrain_meta else None
        try:
            changes = shorthand_mod.parse_state_notation(text, ledger, available_anchors=available)
        except shorthand_mod.ShorthandError as exc:
            raise ConfigError(str(exc)) from exc
        shorthand_mod.save_shorthand(engine.project_dir, ledger, engine.project.title)
        engine.shorthand = ledger
        payload = self.shorthand_payload(pid)
        payload["changes"] = changes
        return payload

    @_state_locked
    def save_shorthand_events(self, pid: str, text: Any) -> dict[str, Any]:
        if not isinstance(text, str):
            raise ConfigError("events 文本必须是字符串")
        engine = self.engine(pid)
        ledger = shorthand_mod.ensure_shorthand(engine.project_dir, engine.characters, engine.state, engine.project.title)
        try:
            events = shorthand_mod.parse_event_lines(text, ledger)
            shorthand_mod.set_pending_events(ledger, events, "manual")
        except shorthand_mod.ShorthandError as exc:
            raise ConfigError(str(exc)) from exc
        shorthand_mod.save_shorthand(engine.project_dir, ledger, engine.project.title)
        engine.shorthand = ledger
        payload = self.shorthand_payload(pid)
        payload["events"] = events
        return payload

    @_state_locked
    def roll_shorthand_event(self, pid: str) -> dict[str, Any]:
        engine = self.engine(pid)
        ledger = shorthand_mod.ensure_shorthand(engine.project_dir, engine.characters, engine.state, engine.project.title)
        rounds = engine.state.get("rounds") or []
        cast = list(rounds[-1].get("cast") or []) if rounds else []
        next_round = (int(rounds[-1].get("number") or len(rounds)) + 1) if rounds else 1
        try:
            event = shorthand_mod.roll_event(ledger, int(engine.state.get("seed", 0)), next_round, cast)
        except shorthand_mod.ShorthandError as exc:
            raise ConfigError(str(exc)) from exc
        shorthand_mod.save_shorthand(engine.project_dir, ledger, engine.project.title)
        engine.shorthand = ledger
        payload = self.shorthand_payload(pid)
        payload["event"] = event
        payload["dice"] = event.get("dice")
        return payload

    @_state_locked
    def shorthand_auto_bindings(self, pid: str) -> dict[str, Any]:
        engine = self.engine(pid)
        ledger = shorthand_mod.ensure_shorthand(engine.project_dir, engine.characters, engine.state, engine.project.title)
        rounds = engine.state.get("rounds") or []
        latest = int(rounds[-1].get("number") or len(rounds)) if rounds else 0
        terrain_meta = self._shorthand_terrain_meta(engine, latest) if latest else None
        chapter = latest or 1
        if terrain_meta is None:
            terrain_meta = self.terrain_payload(pid, chapter)["terrain"]
        cast = [c.name for c in engine.characters]
        bindings = ledger.setdefault("bindings", {"current": {}, "by_chapter": {}, "manual_override": False})
        (bindings.get("by_chapter") or {}).pop(str(chapter), None)
        bindings["manual_override"] = False
        bindings["current"] = {}
        entry = shorthand_mod.assign_bindings(ledger, terrain_meta, cast, int(engine.state.get("seed", 0)), chapter, None)
        shorthand_mod.save_shorthand(engine.project_dir, ledger, engine.project.title)
        engine.shorthand = ledger
        payload = self.shorthand_payload(pid)
        payload["binding_entry"] = entry
        return payload

    def _normalize_job_relations(self, engine: NovelEngine, relation_overrides: Any, relation_matrix: Any) -> dict[str, Any]:
        manual_relations: dict[str, Any] = {}
        if relation_overrides:
            if not isinstance(relation_overrides, dict):
                raise ConfigError("relation_overrides 应该是 JSON 对象")
            manual_relations.update(relation_overrides)
        if relation_matrix:
            try:
                parsed = parse_relation_matrix(relation_matrix, [character.name for character in engine.characters])
            except ValueError as exc:
                raise ConfigError(str(exc)) from exc
            for pair, dims in parsed.items():
                merged = dict(manual_relations.get(pair) or {}) if isinstance(manual_relations.get(pair), dict) else {}
                merged.update(dims)
                manual_relations[pair] = merged
        return engine._normalize_relation_overrides(manual_relations)

    def _job_public(self, job: GenerationJob) -> dict[str, Any]:
        return {
            "id": job.id, "project_id": job.project_id, "queued": job.queued, "done": job.done,
            "number": job.number or None, "fork": job.fork, "chars_before": job.chars_before,
            "target_chars": job.target_chars, "note": job.note,
            "events_url": f"/api/jobs/{job.id}/events", "events": len(job.events),
            "created_at": job.created_at, "started_at": job.started_at,
        }

    def generation_state(self, pid: str) -> dict[str, Any]:
        if pid not in self.registry:
            raise ConfigError("项目不存在")
        with self.scheduler_lock:
            active = self.active_jobs.get(pid)
            queued = list(self.job_queues.get(pid) or [])
            deferred = list(self.deferred_actions.get(pid) or [])
        return {
            "running": bool(active or queued), "active": self._job_public(active) if active else None,
            "queued": [self._job_public(item) for item in queued],
            "deferred": [item.get("type") for item in deferred],
            "lock": bool(self.project_locks[pid].locked()),
        }

    def _cleanup_sandbox(self, job: GenerationJob) -> None:
        path = job.sandbox_dir
        if path is None:
            return
        try:
            shutil.rmtree(path, ignore_errors=True)
            parent = path.parent
            if parent.is_dir() and not any(parent.iterdir()):
                parent.rmdir()
        except OSError:
            pass

    def _launch_job(self, job: GenerationJob) -> None:
        """Snapshot the live project, build an isolated engine and start the worker (project lock held)."""
        pid = job.project_id
        with self.scheduler_lock:
            if job not in (self.job_queues.get(pid) or []) and self.active_jobs.get(pid) is not job:
                raise EngineError("任务队列状态异常")
            if job in (self.job_queues.get(pid) or []):
                self.job_queues[pid].remove(job)
            self.active_jobs[pid] = job
        job.queued = False
        try:
            live_dir = self.registry[pid]
            with self.state_lock(pid):
                engine_live = self.engine(pid)
                rounds = engine_live.state.get("rounds") or []
                progress = engine_live.chapter_progress() if rounds else None
                job.fork = bool(progress and progress["needs_fork"])
                job.number = int(progress["number"]) if job.fork else len(rounds) + 1
                job.chars_before = int(progress["chars"]) if progress else 0
                job.target_chars = int(engine_live.generation.get("chapter_target_chars") or 0)
                sandbox = self.sandbox_root / pid / job.id
                if sandbox.exists():
                    shutil.rmtree(sandbox, ignore_errors=True)
                sandbox.parent.mkdir(parents=True, exist_ok=True)
                ignore = shutil.ignore_patterns("*.log", "__pycache__", ".archive_source.json")
                shutil.copytree(live_dir, sandbox, ignore=ignore)
                job.sandbox_dir = sandbox
                job.base_state = read_json(sandbox / "state.json") if (sandbox / "state.json").exists() else {}
                job.base_shorthand = read_json(sandbox / "shorthand.json") if (sandbox / "shorthand.json").exists() else {}
                if (sandbox / "memory_vectors.json").exists():
                    mem = read_json(sandbox / "memory_vectors.json")
                    job.base_memory = list(mem.get("chunks") or []) if isinstance(mem, dict) else []
                job.base_trace = (sandbox / "trace.jsonl").read_text(encoding="utf-8") if (sandbox / "trace.jsonl").exists() else ""
                job.base_files = concurrent_mod.hash_tree(sandbox)
            job.engine = self._build_sandbox_engine(job, engine_live)
            job.started_at = time.time()
            threading.Thread(target=self._run_job_worker, args=(job,), name="llama-ccp-generation", daemon=True).start()
        except Exception:
            self._cleanup_sandbox(job)
            raise

    def _run_job_worker(self, job: GenerationJob) -> None:
        pid = job.project_id
        engine = job.engine
        assert engine is not None
        try:
            job.push({
                "type": "start", "job_id": job.id, "project_id": pid, "round": job.number,
                "fork": job.fork, "chars_before": job.chars_before, "target_chars": job.target_chars,
                "overrides": job.overrides or {}, "relation_overrides": job.relation_overrides,
                "note": job.note, "queued": False,
            })
            # Lazy local models: load llama.cpp only when a generation actually needs it.
            try:
                self._ensure_models_for_generation(pid, progress=lambda message: job.push({"type": "progress", "message": message}))
            except Exception as exc:
                deferred = self._run_deferred_if_idle(pid)
                event = {"type": "error", "project_id": pid, "job_id": job.id, "message": str(exc)}
                if deferred:
                    event["deferred"] = deferred
                self._finish_job_event(job, event)
                return
            try:
                if job.fork:
                    record = engine.step_fork(user_note=job.note, dice_overrides=job.overrides, relation_overrides=job.relation_overrides)
                    action = dict(engine.last_step_action or {})
                    job.push({"type": "fork_done", "record": record, "action": action, "fork": True})
                else:
                    record = engine.step(user_note=job.note, dice_overrides=job.overrides, relation_overrides=job.relation_overrides)
                    action = dict(engine.last_step_action or {})
                    job.push({"type": "round_done", "record": record, "action": action, "fork": False})
            except Exception as exc:
                deferred = self._run_deferred_if_idle(pid)
                event = {"type": "error", "project_id": pid, "job_id": job.id, "message": str(exc)}
                if deferred:
                    event["deferred"] = deferred
                self._finish_job_event(job, event)
                return
            try:
                merge_report = self._commit_generation(job, record)
            except Exception as exc:
                recovery = self._preserve_unmerged_sandbox(job)
                deferred = self._run_deferred_if_idle(pid)
                event = {
                    "type": "error", "project_id": pid, "job_id": job.id,
                    "message": f"生成完成，但合并到实时项目失败：{exc}；现场已保留：{recovery}",
                    "recovery": recovery,
                }
                if deferred:
                    event["deferred"] = deferred
                self._finish_job_event(job, event)
                return
            deferred = self._run_deferred_if_idle(pid)
            done = {
                "type": "done", "project_id": pid, "job_id": job.id, "fork": job.fork,
                "number": record["number"], "action": action, "progress": engine.chapter_progress(record),
                "merge_report": merge_report,
            }
            if deferred:
                done["deferred"] = deferred
            self._finish_job_event(job, done)
        except Exception as exc:  # never leave the SSE stream or the project lock hanging
            try:
                deferred = self._run_deferred_if_idle(pid)
            except Exception:
                deferred = {}
            event = {"type": "error", "project_id": pid, "job_id": job.id, "message": str(exc)}
            if deferred:
                event["deferred"] = deferred
            self._finish_job_event(job, event)
        finally:
            self._after_job_finished(job)

    def _finish_job_event(self, job: GenerationJob, event: dict[str, Any]) -> None:
        """For a terminal job release the project lock BEFORE notifying the client (no stale 'running')."""
        pid = job.project_id
        terminal = False
        with self.scheduler_lock:
            if not self.job_queues.get(pid):
                if self.active_jobs.get(pid) is job:
                    self.active_jobs.pop(pid, None)
                lock = self.project_locks.get(pid)
                if lock is not None:
                    try:
                        lock.release()
                    except RuntimeError:
                        pass
                job.terminal_released = True
                terminal = True
        if terminal:
            self._cleanup_sandbox(job)
        job.finish(event)

    def _after_job_finished(self, job: GenerationJob) -> None:
        pid = job.project_id
        if getattr(job, "terminal_released", False):
            try:
                self._run_deferred_if_idle(pid)
            except Exception:
                pass
            return
        self._cleanup_sandbox(job)
        with self.scheduler_lock:
            if self.active_jobs.get(pid) is job:
                self.active_jobs.pop(pid, None)
            queue = self.job_queues.get(pid) or []
            next_job = queue.pop(0) if queue else None
            if next_job is not None:
                self.active_jobs[pid] = next_job
        if next_job is not None:
            try:
                self._launch_job(next_job)
            except Exception as exc:
                self._cleanup_sandbox(next_job)
                next_job.finish({"type": "error", "project_id": pid, "job_id": next_job.id, "message": f"排队任务启动失败：{exc}"})
                self._after_job_finished(next_job)
            return
        lock = self.project_locks.get(pid)
        if lock is not None:
            try:
                lock.release()
            except RuntimeError:
                pass
        # Archive requests that arrived in the tiny window after the last job's idle check.
        try:
            self._run_deferred_if_idle(pid)
        except Exception:
            pass

    def _run_deferred_if_idle(self, pid: str) -> dict[str, Any]:
        """Run queued archive requests once no generation (active or queued) remains for the project."""
        with self.scheduler_lock:
            if self.job_queues.get(pid):
                return {}
            actions = self.deferred_actions.pop(pid, None) or []
            result: dict[str, Any] = {}
            for action in actions:
                if action.get("type") == "archive":
                    try:
                        res = self.archive_project(pid, force=True)
                        result["archive"] = res.get("archive_id")
                        if "library" in res:
                            result["library"] = res.get("library")
                    except Exception as exc:
                        result["archive_error"] = str(exc)
            return result

    def _preserve_unmerged_sandbox(self, job: GenerationJob) -> str:
        """Keep the generated sandbox for manual recovery if the live merge raised unexpectedly."""
        if job.sandbox_dir is None or not job.sandbox_dir.is_dir():
            return ""
        target = self.root / "logs" / f"unmerged-{job.project_id}-{job.id}"
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                shutil.rmtree(target, ignore_errors=True)
            shutil.copytree(job.sandbox_dir, target)
            return str(target)
        except Exception:
            return str(job.sandbox_dir)

    def _commit_generation(self, job: GenerationJob, record: dict[str, Any]) -> dict[str, Any]:
        """Fold the isolated generation result into the live project, preserving concurrent author edits."""
        pid = job.project_id
        live_dir = self.registry[pid]
        sandbox = job.sandbox_dir
        assert sandbox is not None
        report: dict[str, Any] = {}
        with self.state_lock(pid):
            live_state = read_json(live_dir / "state.json") if (live_dir / "state.json").exists() else {}
            sand_state = read_json(sandbox / "state.json") if (sandbox / "state.json").exists() else {}
            try:
                cards = load_character_card_payloads(live_dir)
                live_names = [c.get("name") for c in cards if isinstance(c, dict) and c.get("name")]
            except Exception:
                live_names = None
            merged_state, state_report = concurrent_mod.merge_state(job.base_state, live_state, sand_state, live_names)
            report["state"] = state_report
            _atomic_write_text(live_dir / "state.json", json.dumps(merged_state, ensure_ascii=False, indent=2) + "\n")

            # memory vectors: per-chunk three-way merge (new chapter chunks + re-embedded forks / edited chapter).
            live_chunks: list[dict[str, Any]] = []
            mem_version = 1
            if (live_dir / "memory_vectors.json").exists():
                try:
                    live_mem = read_json(live_dir / "memory_vectors.json")
                    if isinstance(live_mem, dict):
                        live_chunks = list(live_mem.get("chunks") or [])
                        mem_version = live_mem.get("version", 1)
                except Exception:
                    live_chunks = []
            sand_chunks: list[dict[str, Any]] = []
            if (sandbox / "memory_vectors.json").exists():
                try:
                    sand_mem = read_json(sandbox / "memory_vectors.json")
                    if isinstance(sand_mem, dict):
                        sand_chunks = list(sand_mem.get("chunks") or [])
                except Exception:
                    sand_chunks = []
            merged_chunks, memory_report = concurrent_mod.merge_memory(job.base_memory, live_chunks, sand_chunks)
            report["memory"] = memory_report
            if (live_dir / "memory_vectors.json").exists() or sand_chunks:
                _atomic_write_text(live_dir / "memory_vectors.json", json.dumps({"version": mem_version, "chunks": merged_chunks}, ensure_ascii=False, indent=2) + "\n")

            # shorthand: keep manual edits made during generation, apply generated AR/events on top.
            live_sh: dict[str, Any] = {}
            sand_sh: dict[str, Any] = {}
            if (live_dir / "shorthand.json").exists():
                try:
                    live_sh = read_json(live_dir / "shorthand.json")
                except Exception:
                    live_sh = {}
            if (sandbox / "shorthand.json").exists():
                try:
                    sand_sh = read_json(sandbox / "shorthand.json")
                except Exception:
                    sand_sh = {}
            if sand_sh:
                merged_sh, sh_report = concurrent_mod.merge_shorthand(job.base_shorthand, live_sh, sand_sh)
                report["shorthand"] = sh_report
                title = str(merged_sh.get("title") or "")
                shorthand_mod.save_shorthand(live_dir, merged_sh, title or None)
            else:
                report["shorthand"] = {"mode": "none"}

            # trace: append generated entries; keep any lines written manually meanwhile.
            live_trace = (live_dir / "trace.jsonl").read_text(encoding="utf-8") if (live_dir / "trace.jsonl").exists() else ""
            sand_trace = (sandbox / "trace.jsonl").read_text(encoding="utf-8") if (sandbox / "trace.jsonl").exists() else ""
            if sand_trace:
                _atomic_write_text(live_dir / "trace.jsonl", concurrent_mod.merge_trace(job.base_trace, live_trace, sand_trace))

            # terrain (new chapter) and other auxiliary files: copy generated changes unless live changed the same file.
            report["files"] = self._merge_aux_files(job, live_dir, sandbox)

            # regenerate novel.md from the merged state (so manual chapter edits and the new chapter coexist).
            try:
                merged_engine = self._reload_live_engine(pid)
                merged_engine._write_novel("md", live_dir / "novel.md")
                report["novel"] = "regenerated"
            except Exception as exc:
                report["novel_error"] = str(exc)
                try:
                    if (sandbox / "novel.md").exists() and (live_dir / "novel.md").read_bytes() == (sandbox / "novel.md").read_bytes():
                        pass
                except Exception:
                    pass
        return report

    def _merge_aux_files(self, job: GenerationJob, live_dir: Path, sandbox: Path) -> dict[str, Any]:
        """Copy generated aux files (terrain/*, characters.md, …) when live has not modified the same path."""
        special = {"state.json", "shorthand.json", "relations_short.md", "memory_vectors.json", "trace.jsonl", "novel.md"}
        report: dict[str, Any] = {"copied": [], "kept_live": [], "removed": []}
        base_files = job.base_files
        for sand_path in sorted(sandbox.rglob("*")):
            if not sand_path.is_file():
                continue
            rel = sand_path.relative_to(sandbox).as_posix()
            if rel in special or rel.endswith((".log", ".pyc")) or "__pycache__" in rel.split("/"):
                continue
            sand_hash = concurrent_mod.sha256_file(sand_path)
            if sand_hash == base_files.get(rel):
                continue
            live_path = live_dir / rel
            live_hash = concurrent_mod.sha256_file(live_path) if live_path.is_file() else None
            if live_hash == sand_hash:
                continue
            if live_hash == base_files.get(rel):
                live_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(sand_path, live_path)
                report["copied"].append(rel)
            else:
                report["kept_live"].append(rel)
        for rel, base_hash in base_files.items():
            if rel in special or rel.endswith((".log", ".pyc")) or "__pycache__" in rel.split("/"):
                continue
            if (sandbox / rel).exists():
                continue
            live_path = live_dir / rel
            if not live_path.is_file():
                continue
            if concurrent_mod.sha256_file(live_path) == base_hash:
                try:
                    live_path.unlink()
                    report["removed"].append(rel)
                except OSError:
                    pass
        return report

    def cancel_queued_job(self, pid: str, job_id: str, message: str = "排队任务已撤回") -> bool:
        """Withdraw one not-yet-started generation job (used by auto-run brakes)."""
        with self.scheduler_lock:
            queue = self.job_queues.get(pid) or []
            job = next((item for item in queue if item.id == job_id), None)
            if job is None:
                return False
            queue.remove(job)
            if not queue:
                self.job_queues.pop(pid, None)
            self.jobs.pop(job_id, None)
        job.queued = False
        job.finish({"type": "cancelled", "project_id": pid, "job_id": job_id, "message": message})
        return True

    def _dispatch_queued_generation(self, pid: str) -> None:
        """Wait for a non-chapter task to release the fair project lock, then launch the queued job."""
        lock = self.project_locks.get(pid)
        if lock is None:
            return
        while True:
            if not lock.acquire(timeout=0.25):
                with self.scheduler_lock:
                    if pid not in self.registry or not self.job_queues.get(pid) or self.active_jobs.get(pid):
                        return
                continue
            with self.scheduler_lock:
                queue = self.job_queues.get(pid) or []
                if self.active_jobs.get(pid) or not queue:
                    lock.release()
                    return
                job = queue[0]
            try:
                self._launch_job(job)
                return
            except Exception as exc:
                with self.scheduler_lock:
                    if job in (self.job_queues.get(pid) or []):
                        self.job_queues[pid].remove(job)
                    if self.active_jobs.get(pid) is job:
                        self.active_jobs.pop(pid, None)
                    if not self.job_queues.get(pid):
                        self.job_queues.pop(pid, None)
                self._cleanup_sandbox(job)
                job.queued = False
                job.finish({"type": "error", "project_id": pid, "job_id": job.id, "message": f"排队任务启动失败：{exc}"})
                try:
                    lock.release()
                except RuntimeError:
                    pass
                with self.scheduler_lock:
                    if not self.job_queues.get(pid):
                        return

    def start_generation(
        self,
        pid: str,
        note: str,
        overrides: dict[str, Any] | None,
        relation_overrides: dict[str, Any] | None = None,
        relation_matrix: Any = None,
    ) -> GenerationJob:
        """Start a generation, or enqueue it when this project already has active/queued jobs."""
        if pid not in self.registry:
            raise ConfigError("项目不存在")
        engine = self.engine(pid)
        manual_relations = self._normalize_job_relations(engine, relation_overrides, relation_matrix)
        rounds = engine.state.get("rounds") or []
        progress = engine.chapter_progress() if rounds else None
        fork_mode = bool(progress and progress["needs_fork"])
        predicted_number = int(progress["number"]) if fork_mode else len(rounds) + 1
        chars_before = int(progress["chars"]) if progress else 0
        job = GenerationJob(
            pid, predicted_number, note, overrides or {}, fork=fork_mode,
            chars_before=chars_before, target_chars=int(engine.generation.get("chapter_target_chars") or 0),
            relation_overrides=manual_relations,
        )
        self.jobs[job.id] = job
        dispatch = False
        with self.scheduler_lock:
            busy = pid in self.active_jobs or bool(self.job_queues.get(pid))
            if busy:
                job.queued = True
                self.job_queues.setdefault(pid, []).append(job)
                return job
            lock = self.project_locks[pid]
            if not lock.acquire(blocking=False):
                # A comic/import/rename task owns the fair project lock (or an
                # earlier waiter is first in line).  Keep the request instead of
                # throwing it away: a dispatcher starts it as soon as the lock
                # becomes available in FIFO order.
                job.queued = True
                self.job_queues.setdefault(pid, []).append(job)
                dispatch = True
            else:
                self.active_jobs[pid] = job
        if dispatch:
            threading.Thread(target=self._dispatch_queued_generation, args=(pid,), name="llama-ccp-generation-dispatch", daemon=True).start()
            return job
        try:
            self._launch_job(job)
            return job
        except Exception:
            self._cleanup_sandbox(job)
            with self.scheduler_lock:
                if self.active_jobs.get(pid) is job:
                    self.active_jobs.pop(pid, None)
            job.done = True
            self.jobs.pop(job.id, None)
            lock = self.project_locks.get(pid)
            if lock is not None:
                try:
                    lock.release()
                except RuntimeError:
                    pass
            raise


class WorkbenchHandler(BaseHTTPRequestHandler):
    server: WorkbenchServer
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
        pass

    # ---- responses -------------------------------------------------------
    def _send_json(self, status: int, payload: Any) -> None:
        self._send_bytes(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"))

    def _send_bytes(self, status: int, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionAbortedError):
            pass

    def _send_error_json(self, status: int, message: str) -> None:
        self._send_json(status, {"error": message})

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or "0")
        request_path = urlparse(self.path).path
        body_limit = 24 * 1024 * 1024 if request_path.startswith("/api/import/") else 4 * 1024 * 1024
        if request_path.startswith("/api/projects/") and request_path.endswith("/music/import"):
            body_limit = 128 * 1024 * 1024
        if length > body_limit:
            raise ConfigError("请求体太大；音频单次最多 80 MB，文本导入单次最多 12 MB")
        raw = self.rfile.read(length).decode("utf-8", errors="replace") if length else "{}"
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ConfigError("请求不是合法 JSON") from exc
        if not isinstance(payload, dict):
            raise ConfigError("请求体应该是 JSON 对象")
        return payload

    def _pid(self, path: str) -> str | None:
        parts = [unquote(part) for part in path.split("/") if part]
        if len(parts) >= 3 and parts[0] == "api" and parts[1] == "projects":
            return parts[2]
        return None

    def _require_project(self, pid: str | None) -> str:
        if pid is None or pid not in self.server.registry:
            raise ConfigError("项目不存在")
        return pid

    # ---- GET -------------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if path == "/" or path == "/index.html":
                # One frontend only: the old standalone library page was a
                # second implementation of project management. Redirect legacy
                # bookmarks to the maintained IDE.
                self.send_response(302)
                self.send_header("Location", "/ide/")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if path in ("/ide", "/ide/"):
                return self._serve_static("ide/index.html")
            if unquote(path.lstrip("/")) in IDE_STATIC_FILES:
                return self._serve_static(unquote(path.lstrip("/")))
            if path == "/favicon.ico":
                self.send_response(204)
                self.end_headers()
                return
            if path == "/api/projects":
                sig = tuple((pid, self.server.project_cache_signature(pid)) for pid in sorted(self.server.registry))
                body = self.server.cached_json_body("projects", lambda: {"projects": [self.server.project_summary(pid) for pid in self.server.registry]}, signature=sig)
                return self._send_bytes(200, body)
            if path == "/api/library":
                return self._send_json(200, self.server.library_payload())
            if path == "/api/resources":
                return self._send_json(200, self.server.resources_payload())
            if path == "/api/models/downloads":
                return self._send_json(200, self.server.download_manager.snapshot())
            if path == "/api/runtime/models":
                pid_query = (parse_qs(parsed.query).get("pid") or [None])[0]
                return self._send_json(200, self.server.runtime_models_payload(pid_query))
            if path == "/api/local-models":
                pid_query = (parse_qs(parsed.query).get("pid") or [None])[0]
                return self._send_json(200, self.server.local_models_payload(pid_query))
            if path == "/api/console/schema":
                pid_query = (parse_qs(parsed.query).get("pid") or [None])[0]
                if not pid_query or pid_query not in self.server.registry:
                    raise ConfigError("项目不存在")
                return self._send_json(200, self.server.console_schema(pid_query))
            if path.startswith("/api/projects/"):
                pid = self._pid(path)
                rest = path.split("/")[4:]
                if pid is not None and pid in self.server.registry and not rest:
                    running = bool(self.server.project_locks.get(pid) and self.server.project_locks[pid].locked())
                    body = self.server.cached_json_body("detail:" + pid, lambda: self.server.project_detail(pid), signature=() if running else self.server.project_cache_signature(pid))
                    return self._send_bytes(200, body)
                if pid is not None and pid in self.server.registry and rest == ["comic", "media"]:
                    media_path, media_mime = self.server.comic_media_path(pid, (parse_qs(parsed.query).get("path") or [""])[0])
                    data = media_path.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", media_mime)
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Accept-Ranges", "none")
                    self.end_headers()
                    self.wfile.write(data)
                    return
                if pid is not None and pid in self.server.registry and rest == ["memory"]:
                    return self._send_json(200, self.server.memory_listing(pid))
                if pid is not None and pid in self.server.registry and rest == ["music"]:
                    return self._send_json(200, self.server.music_library_payload(pid))
                if pid is not None and pid in self.server.registry and rest == ["models"]:
                    return self._send_json(200, self.server.models_payload(pid))
                if pid is not None and pid in self.server.registry and rest == ["live2d-hd"]:
                    name = (parse_qs(parsed.query).get("name") or [None])[0] or None
                    return self._send_json(200, self.server.live2d_hd_payload(pid, name))
                if pid is not None and pid in self.server.registry and rest == ["live2d-hd", "batch"]:
                    return self._send_json(200, self.server.live2d_hd_batch_status(pid))
                if pid is not None and pid in self.server.registry and rest and rest[0] == "live2d-hd-file" and len(rest) >= 2:
                    asset_path, asset_mime = self.server.live2d_hd_asset_path(pid, "/".join(rest[1:]))
                    data = asset_path.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", asset_mime)
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.end_headers()
                    try:
                        self.wfile.write(data)
                    except (BrokenPipeError, ConnectionAbortedError):
                        pass
                    return
                if pid is not None and pid in self.server.registry and rest == ["live2d"]:
                    name = (parse_qs(parsed.query).get("name") or [None])[0] or None
                    return self._send_json(200, self.server.live2d_payload(pid, name))
                if pid is not None and pid in self.server.registry and rest == ["auto-run"]:
                    return self._send_json(200, self.server.auto_run.api_payload(pid))
                if pid is not None and pid in self.server.registry and rest == ["shorthand"]:
                    body = self.server.cached_json_body("shorthand:" + pid, lambda: self.server.shorthand_payload(pid), signature=self.server.project_cache_signature(pid))
                    return self._send_bytes(200, body)
                if pid is not None and pid in self.server.registry and rest == ["generation"]:
                    return self._send_json(200, self.server.generation_state(pid))
                if pid is not None and pid in self.server.registry and rest == ["comic"]:
                    comic_query = parse_qs(parsed.query)
                    include_files = (comic_query.get("files") or [""])[0].lower() in ("1", "true", "yes")
                    episode_id = (comic_query.get("episode_id") or [""])[0] or None
                    body = self.server.cached_json_body(
                        f"comic:{pid}:{episode_id or '-'}:{int(include_files)}",
                        lambda: self.server.comic_state(pid, include_files=include_files, episode_id=episode_id),
                        signature=self.server.project_cache_signature(pid),
                    )
                    return self._send_bytes(200, body)
                if pid is not None and pid in self.server.registry and rest == ["comic", "bundle"]:
                    episode_id = (parse_qs(parsed.query).get("episode_id") or [""])[0] or None
                    data = self.server.comic_bundle_bytes(pid, episode_id)
                    download_name = f"spinning-mist-{episode_id or 'latest'}-package.zip"
                    self.send_response(200)
                    self.send_header("Content-Type", "application/zip")
                    self.send_header("Content-Disposition", f'attachment; filename="{download_name}"')
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(data)
                    return
                if pid is not None and pid in self.server.registry and len(rest) >= 2 and rest[0] == "terrain":
                    try:
                        chapter = int(rest[1])
                    except ValueError as exc:
                        raise ConfigError("地形章节编号必须是整数") from exc
                    if len(rest) == 3 and rest[2] == "ply":
                        self.server.terrain_payload(pid, chapter)
                        _, ply_path = terrain_paths(self.server.registry[pid], chapter)
                        data = ply_path.read_bytes()
                        self.send_response(200)
                        self.send_header("Content-Type", "application/octet-stream")
                        self.send_header("Content-Disposition", f'attachment; filename="terrain-chapter-{chapter}.ply"')
                        self.send_header("Content-Length", str(len(data)))
                        self.send_header("Cache-Control", "no-store")
                        self.end_headers()
                        self.wfile.write(data)
                        return
                    if len(rest) == 3 and rest[2] == "inspect":
                        return self._send_json(200, self.server.terrain_inspect_get(pid, chapter))
                    if len(rest) == 3 and rest[2] == "render.png":
                        data = self.server.terrain_render_png(pid, chapter)
                        self.send_response(200)
                        self.send_header("Content-Type", "image/png")
                        self.send_header("Content-Disposition", f'inline; filename="terrain-chapter-{chapter}.png"')
                        self.send_header("Content-Length", str(len(data)))
                        self.send_header("Cache-Control", "no-store")
                        self.end_headers()
                        self.wfile.write(data)
                        return
                    return self._send_json(200, self.server.terrain_payload(pid, chapter))
                if pid is not None and pid in self.server.registry and rest == ["memory", "search"]:
                    query = parse_qs(parsed.query)
                    q = (query.get("q") or [""])[0]
                    character = (query.get("character") or [""])[0] or None
                    try:
                        top_k = int((query.get("top_k") or ["5"])[0])
                    except ValueError:
                        top_k = 5
                    result = self.server.engine(pid).search_memory(q, character=character, top_k=top_k)
                    return self._send_json(200, result)
                if pid is not None and pid in self.server.registry and rest == ["file"]:
                    name = (parse_qs(parsed.query).get("name") or [""])[0]
                    if name not in READABLE_FILES:
                        return self._send_error_json(400, "只能读取：" + "、".join(READABLE_FILES))
                    file_path = self.server.registry[pid] / name
                    if not file_path.exists():
                        return self._send_json(200, {"name": name, "content": "", "missing": True})
                    return self._send_json(200, {"name": name, "content": file_path.read_text(encoding="utf-8")})
                if pid is not None and pid in self.server.registry and rest == ["export"]:
                    fmt = (parse_qs(parsed.query).get("format") or ["md"])[0]
                    engine = self.server.engine(pid)
                    if not engine.state["rounds"]:
                        return self._send_error_json(400, "还没有完成的章节")
                    text = engine.render_novel("txt" if fmt == "txt" else "md")
                    body = text.encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    download_name = f"novel-{pid}.{fmt}"
                    self.send_header(
                        "Content-Disposition",
                        f"attachment; filename=\"novel-export.{fmt}\"; filename*=UTF-8''{quote(download_name)}",
                    )
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
            if path.startswith("/api/jobs/") and path.endswith("/events"):
                parts = [part for part in path.split("/") if part]
                if len(parts) == 4:
                    job = self.server.jobs.get(parts[2])
                    if job is None:
                        return self._send_error_json(404, "任务不存在或已过期")
                    return self._serve_events(job)
            if path.startswith("/api/jobs/"):
                parts = [part for part in path.split("/") if part]
                if len(parts) == 3:
                    job = self.server.jobs.get(parts[2])
                    if job is None:
                        return self._send_error_json(404, "任务不存在")
                    return self._send_json(200, {"id": job.id, "done": job.done, "events": len(job.events)})
            return self._send_error_json(404, "未找到：" + path)
        except (ConfigError, EngineError, LLMError, comic_mod.ComicError, imagegen_mod.ImageGenerationError, dubbing_mod.DubbingError, jianying_export_mod.JianyingExportError, layer_split_mod.LayerSplitError, dynamic_comic_mod.DynamicComicError) as exc:
            return self._send_error_json(400, str(exc))
        except Exception as exc:
            return self._send_error_json(500, f"服务器内部错误：{type(exc).__name__}: {exc}")

    # ---- POST/PUT --------------------------------------------------------
    def do_POST(self) -> None:  # noqa: N802
        self.server.invalidate_json_cache()
        path = urlparse(self.path).path
        try:
            payload = self._read_json_body()
            if path == "/api/shutdown":
                self._send_json(200, {"ok": True, "message": "llama-ccp backend shutting down"})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            if path == "/api/runtime/models/start":
                return self._send_json(200, self.server.start_local_models_async(payload.get("pid"), str(payload.get("target") or "all")))
            if path == "/api/runtime/models/stop":
                return self._send_json(200, self.server.stop_local_models(payload.get("pid"), str(payload.get("target") or "all")))
            if path == "/api/models/scan/apply":
                pid = self._require_project(str(payload.get("pid") or self.server._runtime_project_path(None)[0]))
                return self._send_json(200, self.server.apply_scanned_model(pid, payload))
            if path == "/api/import/preview":
                return self._send_json(200, self.server.preview_import(payload))
            if path == "/api/import/apply":
                return self._send_json(200, self.server.import_external_text(payload))
            if path == "/api/console/exec":
                pid = self._require_project(str(payload.get("pid") or ""))
                return self._send_json(200, self.server.console_exec(pid, str(payload.get("command") or "")))
            if path == "/api/library/create":
                return self._send_json(200, self.server.create_project(payload))
            if path == "/api/library/clone":
                return self._send_json(200, self.server.clone_project(payload))
            if path == "/api/library/restore":
                return self._send_json(200, self.server.restore_archive(str(payload.get("archive_id") or "")))
            if path == "/api/library/delete_archived":
                return self._send_json(200, self.server.delete_archive(str(payload.get("archive_id") or ""), payload.get("confirm") or ""))
            if path == "/api/models/downloads/start":
                try:
                    result = self.server.download_manager.start(str(payload.get("preset_id") or ""))
                except ValueError as exc:
                    raise ConfigError(str(exc)) from exc
                return self._send_json(200, result)
            if path == "/api/models/downloads/cancel":
                try:
                    result = self.server.download_manager.cancel(str(payload.get("job_id") or ""))
                except ValueError as exc:
                    raise ConfigError(str(exc)) from exc
                return self._send_json(200, result)
            if path.startswith("/api/projects/"):
                pid = self._require_project(self._pid(path))
                rest = path.split("/")[4:]
                if rest == ["characters"]:
                    return self._send_json(200, self.server.create_character(pid, payload))
                if rest == ["characters", "actor-model"]:
                    return self._send_json(200, self.server.set_character_actor_model(pid, payload))
                if rest == ["live2d", "rebuild"]:
                    name = str(payload.get("name") or "").strip() or None
                    return self._send_json(200, self.server.live2d_payload(pid, name, force=True))
                if rest == ["live2d-hd", "batch"]:
                    return self._send_json(200, self.server.live2d_hd_batch_start(pid, payload))
                if rest and rest[0] == "auto-run" and len(rest) == 2 and rest[1] in ("start", "pause", "resume", "stop"):
                    action = rest[1]
                    if action == "start":
                        return self._send_json(200, self.server.auto_run.start(pid, payload))
                    return self._send_json(200, getattr(self.server.auto_run, action)(pid))
                if rest == ["generate"]:
                    note = str(payload.get("note") or "")
                    overrides = payload.get("overrides") or {}
                    if not isinstance(overrides, dict):
                        raise ConfigError("overrides 应该是 JSON 对象")
                    relation_overrides = payload.get("relation_overrides") or {}
                    if not isinstance(relation_overrides, dict):
                        raise ConfigError("relation_overrides 应该是 JSON 对象")
                    relation_matrix = payload.get("relation_matrix")
                    job = self.server.start_generation(pid, note, overrides, relation_overrides, relation_matrix)
                    return self._send_json(200, {
                        "job_id": job.id, "number": job.number or None, "queued": job.queued,
                        "events_url": f"/api/jobs/{job.id}/events",
                        "message": "已排队：当前生成结束后自动开始" if job.queued else "已开始生成",
                    })
                if rest == ["comic", "script"]:
                    return self._send_json(200, self.server.comic_generate_script(pid, payload))
                if rest == ["comic", "storyboard"]:
                    return self._send_json(200, self.server.comic_generate_storyboard(pid, payload))
                if rest == ["comic", "pipeline"]:
                    return self._send_json(200, self.server.comic_pipeline(pid, payload))
                if rest == ["comic", "export"]:
                    return self._send_json(200, self.server.comic_export(pid, payload))
                if rest == ["comic", "save"]:
                    return self._send_json(200, self.server.comic_save(pid, payload))
                if rest == ["comic", "quality", "repair"]:
                    return self._send_json(200, self.server.comic_repair(pid, payload))
                if rest == ["comic", "shots", "regenerate"]:
                    return self._send_json(200, self.server.comic_regenerate_shot(pid, payload))
                if rest == ["comic", "episodes", "duplicate"]:
                    return self._send_json(200, self.server.comic_episode_duplicate(pid, payload))
                if rest == ["comic", "episodes", "rename"]:
                    return self._send_json(200, self.server.comic_episode_rename(pid, payload))
                if rest == ["comic", "episodes", "delete"]:
                    return self._send_json(200, self.server.comic_episode_delete(pid, payload))
                if rest == ["comic", "images", "plan"]:
                    return self._send_json(200, self.server.comic_images_plan(pid, payload))
                if rest == ["comic", "images", "submit"]:
                    return self._send_json(200, self.server.comic_images_submit(pid, payload))
                if rest == ["comic", "dubbing"]:
                    return self._send_json(200, self.server.comic_dubbing(pid, payload))
                if rest == ["comic", "layers", "split"]:
                    return self._send_json(200, self.server.comic_split_layers(pid, payload))
                if rest == ["comic", "dynamic", "render"]:
                    return self._send_json(200, self.server.comic_render_dynamic(pid, payload))
                if rest == ["music", "import"]:
                    return self._send_json(200, self.server.music_import(pid, payload))
                if rest == ["music", "select"]:
                    return self._send_json(200, self.server.music_select(pid, payload))
                if rest == ["music", "delete"]:
                    return self._send_json(200, self.server.music_delete(pid, payload))
                if rest == ["comic", "gallery", "select"]:
                    return self._send_json(200, self.server.comic_gallery_select(pid, payload))
                if rest == ["comic", "jianying", "export"]:
                    return self._send_json(200, self.server.comic_export_jianying(pid, payload))
                if rest == ["relations", "parse-matrix"]:
                    return self._send_json(200, self.server.parse_relation_matrix_payload(pid, payload))
                if len(rest) == 3 and rest[0] == "terrain" and rest[2] == "roll":
                    try:
                        chapter = int(rest[1])
                    except ValueError as exc:
                        raise ConfigError("地形章节编号必须是整数") from exc
                    return self._send_json(200, self.server.terrain_payload(pid, chapter, reroll=True))
                if len(rest) == 3 and rest[0] == "terrain" and rest[2] == "inspect":
                    try:
                        chapter = int(rest[1])
                    except ValueError as exc:
                        raise ConfigError("地形章节编号必须是整数") from exc
                    mode = str(payload.get("mode") or "text")
                    if mode not in ("text", "vision"):
                        raise ConfigError("mode 只能是 text 或 vision")
                    return self._send_json(200, self.server.terrain_inspect(pid, chapter, mode=mode))
                if len(rest) == 3 and rest[0] == "terrain" and rest[2] == "realign":
                    try:
                        chapter = int(rest[1])
                    except ValueError as exc:
                        raise ConfigError("地形章节编号必须是整数") from exc
                    recheck = payload.get("recheck", True)
                    if not isinstance(recheck, bool):
                        raise ConfigError("recheck 应该是布尔值")
                    mode = payload.get("mode")
                    if mode is not None and mode not in ("text", "vision"):
                        raise ConfigError("mode 只能是 text 或 vision")
                    return self._send_json(200, self.server.terrain_realign(pid, chapter, recheck=recheck, mode=mode))
                if rest == ["memory", "index"]:
                    with self.server.state_lock(pid):
                        result = self.server.engine(pid).memory_index()
                    return self._send_json(200, {"ok": True, "stats": result})
                if rest == ["archive"]:
                    return self._send_json(200, self.server.archive_project(pid))
                if rest == ["delete"]:
                    return self._send_json(200, self.server.delete_project(pid, payload.get("confirm")))
                if rest == ["rename"]:
                    return self._send_json(200, self.server.rename_project(pid, payload))
                if rest == ["models", "test"]:
                    return self._send_json(200, self.server.test_model_provider(pid, payload))
                if rest == ["models", "use-local"]:
                    return self._send_json(200, self.server.apply_local_model(pid, payload))
                if rest == ["shorthand", "events"]:
                    return self._send_json(200, self.server.save_shorthand_events(pid, payload.get("text", "")))
                if rest == ["shorthand", "events", "roll"]:
                    return self._send_json(200, self.server.roll_shorthand_event(pid))
                if rest == ["shorthand", "bindings", "auto"]:
                    return self._send_json(200, self.server.shorthand_auto_bindings(pid))
                return self._send_error_json(404, "未知接口")
            return self._send_error_json(404, "未知接口")
        except (ConfigError, EngineError, LLMError, comic_mod.ComicError, imagegen_mod.ImageGenerationError, dubbing_mod.DubbingError, jianying_export_mod.JianyingExportError, layer_split_mod.LayerSplitError, dynamic_comic_mod.DynamicComicError) as exc:
            return self._send_error_json(400, str(exc))
        except Exception as exc:
            return self._send_error_json(500, f"服务器内部错误：{type(exc).__name__}: {exc}")

    def do_PUT(self) -> None:  # noqa: N802
        self.server.invalidate_json_cache()
        path = urlparse(self.path).path
        try:
            payload = self._read_json_body()
            if path.startswith("/api/projects/"):
                pid = self._require_project(self._pid(path))
                rest = path.split("/")[4:]
                if rest == ["file"]:
                    name = str(payload.get("name") or "")
                    content = payload.get("content")
                    if not isinstance(content, str):
                        raise ConfigError("content 必须是字符串")
                    result = self.server.save_project_file(pid, name, content)
                    return self._send_json(200, result)
                if rest == ["meta"]:
                    return self._send_json(200, self.server.update_project_meta(pid, payload))
                if rest == ["models"]:
                    return self._send_json(200, self.server.save_models(pid, payload))
                if rest == ["shorthand"]:
                    return self._send_json(200, self.server.save_shorthand_notation(pid, payload.get("notation", "")))
                if len(rest) == 2 and rest[0] == "chapters":
                    try:
                        number = int(rest[1])
                    except ValueError as exc:
                        raise ConfigError("章节编号必须是整数") from exc
                    return self._send_json(200, self.server.save_chapter(pid, number, payload.get("prose")))
                return self._send_error_json(404, "未知接口")
            return self._send_error_json(404, "未知接口")
        except (ConfigError, EngineError, LLMError, comic_mod.ComicError, imagegen_mod.ImageGenerationError, dubbing_mod.DubbingError, jianying_export_mod.JianyingExportError, layer_split_mod.LayerSplitError, dynamic_comic_mod.DynamicComicError) as exc:
            return self._send_error_json(400, str(exc))
        except Exception as exc:
            return self._send_error_json(500, f"服务器内部错误：{type(exc).__name__}: {exc}")

    # ---- static / SSE ----------------------------------------------------
    def _serve_static(self, filename: str) -> None:
        content_types = IDE_STATIC_FILES
        if filename not in content_types:
            return self._send_error_json(404, "not found")
        file_path = STATIC_DIR / filename
        if not file_path.is_file():
            return self._send_error_json(404, "界面静态文件缺失：" + filename)
        data = file_path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_types[filename] + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionAbortedError):
            pass

    def _serve_events(self, job: GenerationJob) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        try:
            for chunk in job.stream():
                self.wfile.write(chunk.encode("utf-8"))
                self.wfile.flush()
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            pass


def run_ui_server(args) -> int:
    """CLI entry for `novel.py ui`."""
    root = Path.cwd()
    project_arg = args.project
    project_path: Path | None = None
    if project_arg:
        candidate = Path(project_arg).expanduser()
        if not candidate.is_absolute():
            candidate = Path.cwd() / candidate
        if not candidate.is_dir():
            raise ConfigError(f"项目目录不存在：{candidate}")
        project_path = candidate.resolve()
    else:
        base = root / "projects"
        candidates = sorted([p for p in base.iterdir() if p.is_dir() and (p / "world.json").is_file()]) if base.is_dir() else []
        # A brand-new install (or a user who permanently deleted the last project)
        # still needs a working workbench: the UI can create the first project from
        # templates/blank. Individual project APIs continue to reject missing ids.
        project_path = candidates[0] if candidates else None
    # v0.4.7: the desktop/browser workbench is lazy by default.  Launching the app only starts
    # the UI/backend; local llama.cpp servers load on demand (first generation/inspection or the
    # “启动本地模型” button).  Pass --auto-start to restore the old eager startup.
    eager_models = bool(getattr(args, "auto_start", False)) and not getattr(args, "no_auto_start", False)
    servers: list[ManagedServer] = []
    try:
        server = WorkbenchServer(
            args.host,
            args.port,
            root=root,
            default_project=str(project_path) if project_path is not None else None,
            base_url=args.base_url,
        )
        server.managed_servers = servers
        server._runtime_progress = _ui_progress
        if eager_models and project_path is not None:
            server.ensure_local_models(project_path.name if project_path.name in server.registry else None, "all", progress=_ui_progress)
        else:
            server._runtime_emit("Spinning Mist 已就绪；本地模型按需启动（启动时不加载 llama.cpp）")
        # When the user closes the launcher console window, Windows does not always
        # deliver KeyboardInterrupt. Stop only the model processes this run started.
        console_callback = _install_console_cleanup(servers)
        url = f"http://{args.host}:{server.server_address[1]}/"
        print(f"\nSpinning Mist 已启动：{url}", flush=True)
        print("已发现项目：" + "、".join(f"{pid}（{path.name}）" for pid, path in server.registry.items()), flush=True)
        if not eager_models:
            print("本地模型按需启动：应用启动时不加载 llama-server；首次生成/检查或点击“启动本地模型”时加载。", flush=True)
        print("按 Ctrl+C 停止服务并释放由本程序启动的模型进程。", flush=True)
        if not getattr(args, "no_open", False):
            try:
                webbrowser.open(url)
            except Exception:
                pass
        try:
            server.serve_forever(poll_interval=0.4)
        except KeyboardInterrupt:
            print("\n正在关闭 Spinning Mist…", flush=True)
        finally:
            server.server_close()
        return 0
    finally:
        for item in reversed(servers):
            try:
                item.stop()
            except Exception:
                pass


def _install_console_cleanup(servers: list[ManagedServer]):
    """Register a Windows console close handler so double-click launchers do not leak model processes."""
    if os.name != "nt":
        return None
    try:
        import ctypes

        handler_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_uint)

        def handler(ctrl_type: int) -> bool:
            if ctrl_type in (2, 5, 6):  # CTRL_CLOSE_EVENT, CTRL_LOGOFF_EVENT, CTRL_SHUTDOWN_EVENT
                for item in reversed(servers):
                    try:
                        item.stop()
                    except Exception:
                        pass
                os._exit(0)
            return False

        callback = handler_type(handler)
        ctypes.windll.kernel32.SetConsoleCtrlHandler(callback, True)
        return callback  # keep a strong reference for the lifetime of the console
    except Exception:
        return None


def _ui_progress(message: str) -> None:
    print(f"  · {message}", flush=True)
