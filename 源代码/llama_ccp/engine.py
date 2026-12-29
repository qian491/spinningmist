"""Novel engine: RNG rolls -> director options -> RNG pick -> actors -> narrator -> memory."""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from .config import (
    RELATION_DIMENSIONS,
    Character,
    ConfigError,
    Project,
    load_project,
    load_relations,
    load_settings,
    read_json,
)
from .embedding import EmbeddingClient
from .llm import LLMError, LlamaClient, clean_model_text
from .memory import MemoryStore
from .model_hub import provider_llm_config
from .prompts import (
    build_actor_messages,
    build_description_messages,
    build_director_messages,
    build_narrator_messages,
    build_relations_messages,
    build_reviewer_messages,
    build_summary_messages,
)
from .review import ReviewParseError, parse_review, review_feedback, summarize_run
from .rng import choose_branch, draw_event, fork_rng, pick_cast, roll_outcome, round_rng
from .terrain import ensure_terrain, load_terrain, terrain_summary
from . import shorthand as shorthand_mod
from .shorthand_engine import ShorthandEngine
from .staging import normalize_stored_order, parse_appearance_order, parse_cast_selection

VERSION = 1
RUNTIME_FILES = (
    "state.json",
    "novel.md",
    "novel.txt",
    "characters.md",
    "trace.jsonl",
    "llama-server.log",
    "embedding-server.log",
    "memory_vectors.json",
)
_ALLOWED_DICE_KEYS = ("event_category", "event_card", "outcome", "branch")
_FORK_DICE_KEYS = ("branch",)
_PURPOSE_LABELS = {
    "director": "导演构思",
    "actor": "角色表演",
    "narrator": "旁白成文",
    "relations": "关系评估",
    "summary": "前情摘要",
    "description": "角色描写",
    "reviewer": "独立审查",
    "comic": "AI漫剧编导",
    "embedding": "向量嵌入（写入）",
    "memory_recall": "向量嵌入（检索）",
}
_REVIEW_MIN_TOKENS = 1600
_REVIEW_RETRY_MAX_TOKENS = 4096
_REVIEW_FORMAT_ATTEMPTS = 3


class EngineError(RuntimeError):
    """A user-facing failure during planning or generation."""


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def _strip_prose_wrappers(text: str) -> str:
    """Remove headings/labels a local model might add despite instructions."""
    text = clean_model_text(text)
    patterns = [
        r"^(?:正文|章节正文|本章正文|小说正文|章节内容|正文如下)\s*[:：]?\s*\n*",
        r"^#{1,6}\s+[^\n]*\n+",
        r"^第[0-9零〇一二三四五六七八九十百千两]+章[^\n]*\n+",
    ]
    changed = True
    while changed and text:
        changed = False
        for pattern in patterns:
            new_text = re.sub(pattern, "", text, count=1).strip()
            if new_text != text:
                text = new_text
                changed = True
    return text.strip()


_OPTION_MARKER = re.compile(
    r"^\s*(?:(?:[-*•]\s+)(?P<bullet>.+)|(?:(?:\d+|[一二三四五六七八九十]+)[\.、\):：]|(?:走向|选项|分支)[一二三四五六七八九十\d]+\s*[:：])\s*(?P<numbered>.+))$"
)


def parse_options(raw: str, limit: int) -> list[str]:
    """Parse director output: JSON array, numbered list, or bulleted list."""
    text = clean_model_text(raw)
    options: list[str] = []
    match = re.search(r"\[[\s\S]*\]", text)
    if match:
        try:
            payload = json.loads(match.group(0))
        except json.JSONDecodeError:
            payload = None
        if isinstance(payload, list) and all(isinstance(item, str) for item in payload):
            options = [item.strip() for item in payload if item.strip()]
        elif isinstance(payload, dict) and isinstance(payload.get("options"), list):
            options = [str(item).strip() for item in payload["options"] if str(item).strip()]
    if not options:
        for line in text.split("\n"):
            stripped = line.strip()
            if not stripped:
                continue
            marker = _OPTION_MARKER.match(stripped)
            if marker:
                options.append((marker.group("bullet") or marker.group("numbered")).strip())
            elif options and not stripped.startswith(("#", "以上", "注意", "说明", "要求", "【")):
                options[-1] = options[-1].rstrip() + " " + stripped
    cleaned: list[str] = []
    for option in options:
        option = re.sub(r"\*\*|__|^[“”\"'‘’]|[“”\"'‘’]$", "", option).strip()
        option = re.sub(r"^(?:走向|选项|分支)[一二三四五六七八九十\d]+\s*[:：]\s*", "", option).strip()
        if option:
            cleaned.append(option)
    return cleaned[:limit]


def _normalize_dice_overrides(overrides: Any) -> dict[str, int]:
    if overrides in (None, "", {}):
        return {}
    if not isinstance(overrides, dict):
        raise EngineError("dice_overrides 应该是 JSON 对象，例如 {\"outcome\": 6, \"branch\": 2}")
    result: dict[str, int] = {}
    for key, value in overrides.items():
        if key not in _ALLOWED_DICE_KEYS:
            raise EngineError("不支持的手动骰子项：" + str(key) + "；可用：" + "、".join(_ALLOWED_DICE_KEYS))
        if value in (None, "", "auto", "自动"):
            continue
        if isinstance(value, bool):
            raise EngineError(f"手动点数 {key} 必须是整数")
        try:
            number = int(value)
        except (TypeError, ValueError) as exc:
            raise EngineError(f"手动点数 {key} 必须是整数") from exc
        if isinstance(value, float) and not value.is_integer():
            raise EngineError(f"手动点数 {key} 必须是整数")
        if isinstance(value, str) and not re.fullmatch(r"[+-]?\d+", value.strip()):
            raise EngineError(f"手动点数 {key} 必须是整数")
        if number < 1:
            raise EngineError(f"手动点数 {key} 必须大于等于 1")
        result[key] = number
    return result


def count_chars(text: Any) -> int:
    """Visible character count used for the 2000-character chapter target (whitespace excluded)."""
    return len(re.sub(r"\s+", "", str(text or "")))


def _parse_relations_json(raw: str, valid_keys: set[str], max_delta: int) -> dict[str, dict[str, Any]] | None:
    text = clean_model_text(raw)
    match = re.search(r"\{[\s\S]*\}", text)
    if not match:
        return None
    try:
        payload = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    lookup: dict[str, str] = {}
    for key in valid_keys:
        a, b = key.split("|", 1)
        lookup[key] = key
        lookup[f"{b}|{a}"] = key
        lookup[f"{b}/{a}"] = key
    result: dict[str, dict[str, Any]] = {}
    for raw_key, value in payload.items():
        key = lookup.get(str(raw_key).strip())
        if key is None or not isinstance(value, dict):
            continue
        row: dict[str, Any] = {}
        for dim in RELATION_DIMENSIONS:
            delta = value.get(dim, 0)
            if isinstance(delta, bool) or not isinstance(delta, (int, float)):
                delta = 0
            row[dim] = max(-max_delta, min(max_delta, int(round(delta))))
        row["reason"] = str(value.get("reason") or "")[:180]
        result[key] = row
    return result


def _heuristic_relation_deltas(
    relations: list[dict[str, Any]], record: dict[str, Any], max_delta: int
) -> dict[str, dict[str, Any]]:
    cast = set(record.get("cast", []))
    outcome_roll = int(record.get("outcome", {}).get("roll", 3))
    category = record.get("event", {}).get("category", "")
    deltas: dict[str, dict[str, Any]] = {}
    for row in relations:
        if row["a"] not in cast or row["b"] not in cast:
            continue
        trust = 2 if category == "线索" or outcome_roll >= 3 else 1
        affinity = 2 if category == "关系" else (1 if outcome_roll <= 2 else 0)
        tension = 2 + (1 if outcome_roll >= 5 else 0) + (1 if category in ("异兆", "阻碍") else 0)
        deltas[f"{row['a']}|{row['b']}"] = {
            "trust": max(-max_delta, min(max_delta, trust)),
            "affinity": max(-max_delta, min(max_delta, affinity)),
            "tension": max(-max_delta, min(max_delta, tension)),
            "reason": "规则回退：同场互动按事件类别与结局强度小幅调整",
        }
    return deltas


class NovelEngine:
    def __init__(
        self,
        project_dir: str | Path,
        *,
        llm: Any | None = None,
        utility_llm: Any | None = None,
        embedding_client: Any | None = None,
        seed: int | None = None,
        progress: Callable[[str], None] | None = None,
        base_url: str | None = None,
        stream_handler: Callable[[dict[str, Any]], None] | None = None,
        resource_arbiter: Any | None = None,
        resource_owner: str | None = None,
    ):
        self.project_dir = Path(project_dir).resolve()
        if not self.project_dir.is_dir():
            raise ConfigError(f"项目目录不存在：{self.project_dir}")
        self.project, self.characters = load_project(self.project_dir)
        self.settings = load_settings(self.project_dir)
        self.generation = self.settings["generation"]
        self._progress = progress or (lambda message: None)
        self.llm = llm if llm is not None else LlamaClient(self.settings, base_url=base_url)
        self.utility_llm = utility_llm
        self._provider_clients: dict[str, Any] = {}
        if embedding_client is not None:
            self.embedding_client = embedding_client
        elif self.settings["embedding"].get("enabled"):
            self.embedding_client = EmbeddingClient(self.settings)
        else:
            self.embedding_client = None
        self.stream_handler = stream_handler
        self.resource_arbiter = resource_arbiter
        self.resource_owner = resource_owner or f"writer:{self.project_dir.name}"
        self._timing_buffer: list[dict[str, Any]] = []
        self._active_round: int | None = None
        self.initial_relations = load_relations(self.project_dir, self.characters)
        self.state_path = self.project_dir / "state.json"
        self.trace_path = self.project_dir / "trace.jsonl"
        self._load_state(seed)
        self.shorthand = shorthand_mod.ensure_shorthand(self.project_dir, self.characters, self.state, self.project.title)
        self.memory: MemoryStore | None = MemoryStore(self.project_dir) if self.settings["features"].get("memory") else None
        self.last_step_action: dict[str, Any] | None = None

    # ---- infrastructure ------------------------------------------------
    def _emit(self, message: str) -> None:
        self._progress(message)

    def _stream(self, event: dict[str, Any]) -> None:
        if self.stream_handler is not None:
            try:
                self.stream_handler(event)
            except Exception:
                pass

    def _load_state(self, seed: int | None) -> None:
        if self.state_path.exists():
            loaded = read_json(self.state_path)
            if not isinstance(loaded, dict) or not isinstance(loaded.get("rounds"), list):
                raise ConfigError("state.json 格式损坏：缺少 rounds 列表。可用 reset 备份并重开。")
            if loaded.get("version") != VERSION:
                raise ConfigError(f"不支持的 state.json 版本：{loaded.get('version')!r}")
            if not isinstance(loaded.get("seed"), int) or isinstance(loaded["seed"], bool):
                raise ConfigError("state.json 的 seed 必须是整数")
            state = {
                "version": VERSION,
                "seed": loaded["seed"],
                "summary": str(loaded.get("summary") or ""),
                "summary_upto_round": loaded.get("summary_upto_round", 0),
                "rounds": loaded["rounds"],
                "descriptions": loaded.get("descriptions") or {},
                "timings": loaded.get("timings") if isinstance(loaded.get("timings"), list) else [],
                "round_wall": loaded.get("round_wall") if isinstance(loaded.get("round_wall"), list) else [],
                "relations": loaded.get("relations") if isinstance(loaded.get("relations"), list) else [],
                "relation_history": loaded.get("relation_history")
                if isinstance(loaded.get("relation_history"), list)
                else [],
            }
            if not isinstance(state["descriptions"], dict):
                raise ConfigError("state.json 的 descriptions 应该是对象")
            if not isinstance(state["summary_upto_round"], int):
                raise ConfigError("state.json 的 summary_upto_round 必须是整数")
            for index, record in enumerate(state["rounds"], 1):
                if not isinstance(record, dict) or record.get("number") != index or "prose" not in record:
                    raise ConfigError(f"state.json 的第 {index} 章记录不完整")
        else:
            state = {
                "version": VERSION,
                "seed": self.project.seed if seed is None else int(seed),
                "summary": "",
                "summary_upto_round": 0,
                "rounds": [],
                "descriptions": {},
                "timings": [],
                "round_wall": [],
                "relations": [],
                "relation_history": [],
            }
        if seed is not None and state["rounds"] and int(seed) != state["seed"]:
            raise ConfigError(
                f"本项目已有 {len(state['rounds'])} 章进度，随机种子固定为 {state['seed']}。"
                "如确实要换种子重开，请先运行 reset（旧进度会移入 archive 备份）。"
            )
        if seed is not None and not state["rounds"]:
            state["seed"] = int(seed)
        # Merge saved numeric relations with the project's current pair list.
        existing: dict[tuple[str, str], dict[str, Any]] = {}
        for row in state["relations"]:
            if isinstance(row, dict) and row.get("a") and row.get("b"):
                existing[(str(row["a"]), str(row["b"]))] = row
        merged: list[dict[str, Any]] = []
        for default_row in self.initial_relations:
            key = (default_row["a"], default_row["b"])
            saved = existing.get(key)
            if saved is None:
                merged.append(copy.deepcopy(default_row))
            else:
                row = copy.deepcopy(default_row)
                for dim in RELATION_DIMENSIONS:
                    value = saved.get(dim, row[dim])
                    row[dim] = int(max(-100, min(100, value))) if isinstance(value, (int, float)) and not isinstance(value, bool) else row[dim]
                row["note"] = str(saved.get("note") if saved.get("note") is not None else row.get("note", ""))
                merged.append(row)
        state["relations"] = merged
        if state["relations"] != self.initial_relations and not state["relations"]:
            state["relations"] = copy.deepcopy(self.initial_relations)
        self.state = state

    def _save_state(self) -> None:
        text = json.dumps(self.state, ensure_ascii=False, indent=2) + "\n"
        _atomic_write(self.state_path, text)

    def _append_trace(self, record: dict[str, Any]) -> None:
        with open(self.trace_path, "a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    def _flush_timings(self) -> None:
        if self._timing_buffer:
            self.state.setdefault("timings", []).extend(self._timing_buffer)
            self._timing_buffer = []

    # ---- LLM ------------------------------------------------------------
    def _provider_client(self, name: str) -> Any:
        """Resolve a routing target: primary, utility, or a configured API provider."""
        if name in ("primary", ""):
            return self.llm
        if name == "utility":
            return self.utility_llm if self.utility_llm is not None else self.llm
        if name in self._provider_clients:
            return self._provider_clients[name]
        providers = self.settings.get("providers") or {}
        profile = providers.get(name)
        if not isinstance(profile, dict):
            raise EngineError(
                f"未配置模型路由「{name}」。请在该项目的「模型中心 → 云端 API 与角色分工」里添加模型接口，或检查 settings.json 的 providers / routing。"
            )
        try:
            cfg = provider_llm_config(self.settings["llm"], name, profile)
        except ValueError as exc:
            raise EngineError(str(exc)) from exc
        client_settings = copy.deepcopy(self.settings)
        client_settings["llm"] = cfg
        client = LlamaClient(client_settings)
        self._provider_clients[name] = client
        return client

    def route_for(self, purpose: str, character: str | None = None) -> str:
        routing = self.settings.get("routing") or {}
        if purpose == "actor" and character:
            actors = routing.get("actors") or {}
            return str(actors.get(character) or routing.get("actor", "primary"))
        if purpose == "reviewer":
            route, _independent = self._reviewer_route_for(character)
            if route:
                return route
            return str(routing.get("reviewer") or "primary")
        return str(routing.get(purpose, "primary"))

    def _reviewer_route_for(self, character: str | None = None) -> tuple[str | None, bool]:
        """Choose the independent reviewer model and report whether it differs from the reviewed role.

        "auto" tries to select a configured route different from the actor
        (or narrator for final prose). Tests/local-only installs without a
        second route therefore skip review instead of silently using the actor
        model. An explicitly configured route is honoured even if it matches.
        """
        routing = self.settings.get("routing") or {}
        configured = str(routing.get("reviewer") or "auto")
        if character:
            reviewed_route = self.route_for("actor", character)
        else:
            reviewed_route = str(routing.get("narrator") or "primary")
        if configured != "auto":
            return configured, configured != reviewed_route
        candidates: list[str] = []
        if self.utility_llm is not None:
            candidates.append("utility")
        candidates.append("primary")
        candidates.extend(str(name) for name in (self.settings.get("providers") or {}))
        for candidate in candidates:
            if candidate != reviewed_route:
                return candidate, True
        return None, False

    def _select_client(self, purpose: str, character: str | None = None) -> Any:
        return self._provider_client(self.route_for(purpose, character))

    def _shared_resource_for(self, client: Any) -> tuple[str, int, str] | None:
        """Describe the single decode slot behind an OpenAI-compatible client.

        Only clients with a real endpoint and config participate.  Lightweight
        test doubles and CLI-only engines therefore keep their old behaviour,
        while every workbench task reaching the same local llama-server shares
        one FIFO gate sized from ``llm.server.parallel``.
        """
        base_url = str(getattr(client, "base_url", "") or "").strip().rstrip("/")
        cfg = getattr(client, "cfg", None)
        if not base_url or not isinstance(cfg, dict):
            return None
        parsed = urlparse(base_url)
        host = (parsed.hostname or "").lower()
        local = host in ("127.0.0.1", "localhost", "::1", "0.0.0.0")
        model = str(cfg.get("model") or host or "model")
        if local:
            server = cfg.get("server") if isinstance(cfg.get("server"), dict) else {}
            try:
                capacity = int(server.get("parallel") or cfg.get("parallel") or 1)
            except (TypeError, ValueError):
                capacity = 1
            label = f"本地模型 · {model}"
            key = f"llm:local:{base_url}"
        else:
            try:
                capacity = int(cfg.get("max_concurrency") or 4)
            except (TypeError, ValueError):
                capacity = 4
            label = f"云端模型 · {model}"
            key = f"llm:api:{base_url}"
        return key, max(1, min(64, capacity)), label

    def _shared_embedding_resource_for(self, client: Any) -> tuple[str, int, str] | None:
        """The embedding llama-server is also started with one slot by default."""
        base_url = str(getattr(client, "base_url", "") or "").strip().rstrip("/")
        cfg = getattr(client, "cfg", None)
        if not base_url or not isinstance(cfg, dict):
            return None
        host = (urlparse(base_url).hostname or "").lower()
        local = host in ("127.0.0.1", "localhost", "::1", "0.0.0.0")
        model = str(cfg.get("model") or "embedding")
        try:
            capacity = 1 if local else int(cfg.get("max_concurrency") or 4)
        except (TypeError, ValueError):
            capacity = 1
        return f"embedding:{base_url}", max(1, min(32, capacity)), f"向量模型 · {model}"

    def _temperature(self, purpose: str, client: Any | None = None) -> float:
        base = float((getattr(client, "cfg", None) or self.settings["llm"])["temperature"])
        if purpose == "summary":
            return min(base, 0.3)
        if purpose == "description":
            return min(base, 0.55)
        if purpose == "relations":
            return min(base, 0.25)
        if purpose == "reviewer":
            return min(base, 0.1)
        if purpose == "comic":
            return min(base, 0.4)
        return base

    def _call(
        self,
        purpose: str,
        system: str,
        user: str,
        *,
        label: str | None = None,
        character: str | None = None,
        max_tokens: int | None = None,
        soft_errors: bool = False,
    ) -> str:
        client = self._select_client(purpose, character)
        phase_label = label or _PURPOSE_LABELS.get(purpose, purpose)
        start_event = {
            "type": "phase_start",
            "phase": purpose,
            "label": phase_label,
            "character": character,
            "round": self._active_round,
        }
        self._stream(start_event)
        on_token = None
        if self.stream_handler is not None:
            def on_token(delta: str) -> None:
                self._stream(
                    {
                        "type": "token",
                        "phase": purpose,
                        "label": phase_label,
                        "character": character,
                        "round": self._active_round,
                        "delta": delta,
                    }
                )
        started = time.perf_counter()
        try:
            client_cfg = getattr(client, "cfg", None) or self.settings["llm"]
            configured_tokens = int(
                (client_cfg.get("max_tokens") or {}).get(
                    purpose, (self.settings["llm"].get("max_tokens") or {}).get(purpose, 320)
                )
            )
            call_max_tokens = int(max_tokens) if max_tokens is not None else configured_tokens
            if purpose == "reviewer" and max_tokens is None:
                # A rejection often contains 2–4 long quote/reason/fix objects.
                # 480 (the legacy default) frequently truncates the JSON mid-string;
                # never run an independent-review call with a smaller JSON budget.
                call_max_tokens = max(call_max_tokens, _REVIEW_MIN_TOKENS)
            call_kwargs: dict[str, Any] = {
                "purpose": purpose,
                "temperature": self._temperature(purpose, client),
                "max_tokens": call_max_tokens,
            }
            if on_token is not None:
                call_kwargs["on_token"] = on_token
            lease = None
            if self.resource_arbiter is not None:
                target = self._shared_resource_for(client)
                if target is not None:
                    resource_key, capacity, resource_label = target
                    self.resource_arbiter.configure(resource_key, capacity=capacity, label=resource_label)

                    def waiting(snapshot: dict[str, Any]) -> None:
                        ahead = max(0, int(snapshot.get("position") or 1) - 1)
                        self._emit(
                            f"共享模型闸门：{snapshot.get('label') or resource_label} "
                            f"{snapshot.get('active_count', 0)}/{snapshot.get('capacity', capacity)} 在运行，"
                            f"前面 {ahead} 个任务；已按 FIFO 排队，轮到后自动继续…"
                        )

                    lease = self.resource_arbiter.acquire(
                        resource_key,
                        owner=self.resource_owner,
                        label=f"{self.resource_owner} · {purpose}",
                        on_wait=waiting,
                    )
            try:
                text = client.chat(
                    [{"role": "system", "content": system}, {"role": "user", "content": user}],
                    **call_kwargs,
                )
            finally:
                if lease is not None:
                    lease.release()
        except Exception as exc:
            self._stream(
                {
                    "type": "phase_error",
                    "phase": purpose,
                    "label": phase_label,
                    "character": character,
                    "round": self._active_round,
                    "message": str(exc),
                    "recoverable": bool(soft_errors),
                }
            )
            raise
        wall_ms = (time.perf_counter() - started) * 1000.0
        text = clean_model_text(text)
        if not text:
            raise LLMError(f"模型没有返回有效内容（阶段：{purpose}）")
        metrics = dict(getattr(client, "last_metrics", {}) or {})
        entry: dict[str, Any] = {
            "purpose": purpose,
            "label": _PURPOSE_LABELS.get(purpose, purpose),
            "round": self._active_round,
            "model": str(getattr(client, "model_name", type(client).__name__)),
            "wall_ms": round(wall_ms, 2),
            "max_tokens": call_max_tokens,
        }
        for key in ("prompt_tokens", "completion_tokens", "prompt_ms", "predicted_ms", "tokens_per_second", "finish_reason"):
            if metrics.get(key) is not None:
                entry[key] = metrics[key]
        self._timing_buffer.append(entry)
        self._stream(
            {
                "type": "phase_end",
                "phase": purpose,
                "label": phase_label,
                "character": character,
                "round": self._active_round,
                "text": text,
                "metrics": entry,
            }
        )
        return text

    def _embed(self, texts: list[str], *, purpose: str, label: str) -> list[list[float]]:
        if self.embedding_client is None:
            raise LLMError("本地向量记忆未启用；请在 settings.json 中开启 embedding.enabled 与 features.memory。")
        started = time.perf_counter()
        lease = None
        if self.resource_arbiter is not None:
            target = self._shared_embedding_resource_for(self.embedding_client)
            if target is not None:
                resource_key, capacity, resource_label = target
                self.resource_arbiter.configure(resource_key, capacity=capacity, label=resource_label)

                def waiting(snapshot: dict[str, Any]) -> None:
                    ahead = max(0, int(snapshot.get("position") or 1) - 1)
                    self._emit(
                        f"共享向量模型闸门：{resource_label} 忙，前面 {ahead} 个任务；已按 FIFO 排队，轮到后自动继续…"
                    )

                lease = self.resource_arbiter.acquire(
                    resource_key, owner=self.resource_owner,
                    label=f"{self.resource_owner} · {label}", on_wait=waiting,
                )
        try:
            vectors = self.embedding_client.embed(texts)
        finally:
            if lease is not None:
                lease.release()
        wall_ms = (time.perf_counter() - started) * 1000.0
        metrics = dict(getattr(self.embedding_client, "last_metrics", {}) or {})
        entry: dict[str, Any] = {
            "purpose": purpose,
            "label": label,
            "round": self._active_round,
            "model": str(getattr(self.embedding_client, "model_name", "embedding")),
            "wall_ms": round(wall_ms, 2),
            "items": len(texts),
        }
        if metrics.get("prompt_tokens"):
            entry["prompt_tokens"] = int(metrics["prompt_tokens"])
        self._timing_buffer.append(entry)
        return vectors

    def _history_text(self) -> str:
        parts: list[str] = []
        summary = str(self.state.get("summary") or "").strip()
        if summary:
            parts.append("【前情提要】\n" + summary)
        upto = int(self.state.get("summary_upto_round") or 0)
        unsummarized = [record for record in self.state["rounds"] if record["number"] > upto]
        if unsummarized:
            budget = int(self.generation["history_chars"])
            per_excerpt = max(300, budget // len(unsummarized))
            excerpts = [
                f"【第 {record['number']} 章】\n{(record.get('prose') or '').strip()[:per_excerpt]}"
                for record in unsummarized
            ]
            total = sum(len(excerpt) for excerpt in excerpts)
            while total > budget and len(excerpts) > 1:
                total -= len(excerpts.pop(0))
            parts.append("【前情与最近正文】\n" + "\n\n".join(excerpts))
        if not parts:
            return "（故事尚未开始，这是第一章。请依据开场处境直接开篇。）"
        return "\n\n".join(parts)

    # ---- character descriptions ---------------------------------------
    def _write_characters_md(self) -> Path:
        path = self.project_dir / "characters.md"
        lines = [f"# 《{self.project.title}》角色描写", ""]
        for character in self.characters:
            description = str(self.state["descriptions"].get(character.name) or "").strip()
            if not description:
                continue
            lines.extend([f"## {character.name}", "", f"> {character.role}", "", description, ""])
        _atomic_write(path, "\n".join(lines).rstrip() + "\n")
        return path

    def describe_characters(self, *, force: bool = False, only: str | None = None) -> dict[str, str]:
        if only is not None:
            targets = [item for item in self.characters if item.name == only]
            if not targets:
                raise ConfigError("找不到角色「" + only + "」。可选：" + "、".join(item.name for item in self.characters))
        else:
            targets = list(self.characters)
        generated: dict[str, str] = {}
        self._active_round = None
        self._timing_buffer = []
        try:
            for character in targets:
                if character.name in self.state["descriptions"] and not force:
                    self._emit(f"角色「{character.name}」已有描写，跳过（加 --force 可重写）")
                    continue
                self._emit(f"正在为「{character.name}」写角色描写…")
                messages = build_description_messages(self.project, character, self.generation, shorthand_context=self._shorthand_context_engine().description(character))
                text = _strip_prose_wrappers(
                    self._call(
                        "description",
                        messages[0]["content"],
                        messages[1]["content"],
                        label=f"角色描写 · {character.name}",
                        character=character.name,
                    )
                )
                text = re.sub(r"^(?:角色描写|人物速写|角色速写)\s*[:：]\s*", "", text).strip()
                if not text:
                    raise EngineError(f"模型没有为「{character.name}」生成有效描写")
                self.state["descriptions"][character.name] = text
                generated[character.name] = text
                self._flush_timings()
                self._save_state()
            if self.state["descriptions"]:
                self._write_characters_md()
        finally:
            self._flush_timings()
        return generated

    # ---- relations ------------------------------------------------------
    def relation_key_map(self) -> dict[str, str]:
        lookup: dict[str, str] = {}
        for row in self.state["relations"]:
            key = f"{row['a']}|{row['b']}"
            lookup[key] = key
            lookup[f"{row['b']}|{row['a']}"] = key
        return lookup

    def _update_relations(self, record: dict[str, Any]) -> None:
        if not self.settings["features"].get("relations"):
            return
        self._timing_buffer = []
        self._active_round = record["number"]
        max_delta = int(self.settings["features"]["relationship_max_delta"])
        lookup = self.relation_key_map()
        deltas: dict[str, dict[str, Any]] | None = None
        source = "model"
        try:
            if self.settings["features"].get("relations_llm", True):
                messages = build_relations_messages(
                    self.project, self.characters, self.state["relations"], record, max_delta,
                    shorthand_context=self._shorthand_context_engine().relations(record, self.state["relations"]),
                )
                raw = self._call(
                    "relations",
                    messages[0]["content"],
                    messages[1]["content"],
                    label="人物关系评估",
                    soft_errors=True,
                )
                deltas = _parse_relations_json(raw, set(lookup.keys()), max_delta)
                if deltas is None:
                    raise LLMError("关系评估输出不是可解析的 JSON")
            else:
                raise LLMError("关系评估 LLM 已关闭")
        except (LLMError, EngineError) as exc:
            if self.settings["features"].get("relations_llm", True):
                self._emit(f"[提示] 关系评估改用确定性规则：{exc}")
            source = "heuristic"
            deltas = _heuristic_relation_deltas(self.state["relations"], record, max_delta)
        if not deltas:
            self._flush_timings()
            self._save_state()
            self._active_round = None
            return
        rows = {f"{row['a']}|{row['b']}": row for row in self.state["relations"]}
        history = self.state.setdefault("relation_history", [])
        for raw_key, delta in deltas.items():
            key = lookup.get(raw_key)
            if key is None or key not in rows:
                continue
            row = rows[key]
            applied: dict[str, int] = {}
            for dim in RELATION_DIMENSIONS:
                value = delta.get(dim, 0)
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    continue
                change = max(-max_delta, min(max_delta, int(round(value))))
                if change == 0:
                    continue
                old_value = int(row[dim])
                new_value = max(-100, min(100, old_value + change))
                row[dim] = new_value
                if new_value != old_value:
                    applied[dim] = new_value - old_value
            if applied:
                entry = {
                    "round": record["number"],
                    "key": key,
                    "deltas": applied,
                    "after": {dim: int(row[dim]) for dim in RELATION_DIMENSIONS},
                    "reason": str(delta.get("reason") or "")[:180],
                    "source": source,
                }
                if record.get("fork_index"):
                    entry["fork_index"] = int(record["fork_index"])
                history.append(entry)
        self._flush_timings()
        self._save_state()
        self._active_round = None

    # ---- memory ---------------------------------------------------------
    def _memory_enabled(self) -> bool:
        return bool(
            self.settings["features"].get("memory")
            and self.memory is not None
            and self.embedding_client is not None
        )

    def _index_memory(self, *, force_rounds: set[int] | None = None) -> int:
        """Index any unindexed chapters; safe to call repeatedly (idempotent by chapter)."""
        if not self._memory_enabled():
            return 0
        assert self.memory is not None
        pending = self.memory.pending_rounds(
            self.state["rounds"],
            model=str(getattr(self.embedding_client, "model_name", "embedding")),
        )
        if force_rounds:
            known = {int(record["number"]) for record in pending}
            for record in self.state["rounds"]:
                number = int(record["number"])
                if number in force_rounds and number not in known:
                    pending.append(record)
                    known.add(number)
            pending.sort(key=lambda record: int(record["number"]))
        if not pending:
            return 0
        self._timing_buffer = []
        indexed = 0
        for record in pending:
            chunks = MemoryStore.build_round_chunks(record)
            if not chunks:
                continue
            self._active_round = record["number"]
            self._emit(f"正在把第 {record['number']} 章写入角色长期记忆…")
            try:
                vectors = self._embed([chunk["text"] for chunk in chunks], purpose="embedding", label="长期记忆写入（向量嵌入）")
                self.memory.add_chunks(chunks, vectors, str(getattr(self.embedding_client, "model_name", "embedding")))
                self.memory.save()
                indexed += 1
                self._emit(f"第 {record['number']} 章已写入长期记忆（{len(chunks)} 个片段）")
            except (LLMError, EngineError) as exc:
                self._emit(f"[提示] 第 {record['number']} 章写入长期记忆失败，下次会自动重试：{exc}")
                break
        self._flush_timings()
        self._save_state()
        self._active_round = None
        return indexed

    def memory_index(self) -> dict[str, Any]:
        """Public helper: index pending rounds, returning counts (used by CLI/UI)."""
        self._active_round = None
        indexed = self._index_memory()
        stats = self.memory.stats() if self.memory is not None else {"chunks": 0, "chapters": []}
        return {"indexed_rounds": indexed, **stats}

    def _recall(self, character: str, query: str, upto: int) -> list[dict[str, Any]]:
        if upto <= 0 or not self._memory_enabled():
            return []
        assert self.memory is not None and self.embedding_client is not None
        top_k = int(self.settings["features"].get("memory_top_k", 3))
        try:
            vectors = self._embed([query], purpose="memory_recall", label=f"长期记忆检索 · {character}")
            if not vectors:
                return []
            return self.memory.search(
                vectors[0],
                top_k=top_k,
                character=character,
                max_chapter=upto,
                model=str(getattr(self.embedding_client, "model_name", "embedding")),
            )
        except (LLMError, EngineError) as exc:
            self._emit(f"[提示] 角色长期记忆检索失败，本轮只用最近正文：{exc}")
            return []

    def search_memory(self, query: str, *, character: str | None = None, top_k: int = 5) -> dict[str, Any]:
        """Semantic search over all indexed chunks (or only chunks witnessed by `character`)."""
        query = (query or "").strip()
        if not self._memory_enabled():
            raise EngineError("长期记忆向量库未启用：请检查 settings.json 的 embedding.enabled 与 features.memory。")
        assert self.memory is not None and self.embedding_client is not None
        if character is not None and character not in {item.name for item in self.characters}:
            raise EngineError("找不到角色：" + character)
        if not query:
            return {"query": "", "character": character, "results": [], "stats": self.memory.stats()}
        self._timing_buffer = []
        self._active_round = None
        try:
            vectors = self._embed([query], purpose="memory_recall", label="记忆语义检索")
            results = self.memory.search(
                vectors[0],
                top_k=max(1, min(int(top_k), 20)),
                character=character or None,
                model=str(getattr(self.embedding_client, "model_name", "embedding")),
            )
        finally:
            self._flush_timings()
            self._save_state()
        return {"query": query, "character": character, "results": results, "stats": self.memory.stats()}

    # ---- one round ------------------------------------------------------
    def _plan_options(
        self,
        cast: list[Character],
        history: str,
        category: str,
        event: str,
        outcome: dict[str, Any],
        note: str,
        number: int,
        fork_context: dict[str, Any] | None = None,
        relation_directives: str = "",
        terrain_context: str = "",
        shorthand_context: str = "",
        allow_cast_selection: bool = False,
    ) -> tuple[list[str], dict[str, Any], list[Character]]:
        """Ask the director for the cast order table and plot options.

        New chapters: the director selects 1..actors_per_round characters from
        the full roster and orders them. The dice-weighted cast is only the
        fallback when the model omits or invalidates the table. Forks keep the
        existing cast and only request continuation options.
        """
        all_names = [item.name for item in self.characters]
        by_name = {item.name: item for item in self.characters}
        fallback_names = [item.name for item in cast]
        fallback_order = normalize_stored_order({"source": "fallback", "entries": []}, fallback_names)
        max_actors = max(1, int(self.generation.get("actors_per_round") or 2))
        required = [item.name for item in self.characters if item.name in event]
        wanted = int(self.generation["options_count"])
        last_raw = ""
        saw_options = False
        best_valid: list[str] = []
        best_order = fallback_order
        best_cast = list(cast)
        prompt_cast = list(cast)
        for attempt in range(2):
            messages = build_director_messages(
                self.project, self.characters, prompt_cast, history, category, event, outcome, note, self.generation,
                fork_context=fork_context, relation_directives=relation_directives, terrain_context=terrain_context,
                shorthand_context=shorthand_context, allow_cast_selection=allow_cast_selection and not fork_context,
            )
            if attempt > 0:
                if allow_cast_selection and not fork_context:
                    messages[1]["content"] += (
                        f"\n\n【重要修正】上一次的输出不合要求：请先从【全部候选人物】中选 1 到 {max_actors} 位，写出有效的【人物出场顺序表】"
                        f"（不可重复、不可选候选外角色，事件点名角色必须选入），再给 {wanted} 个合规的剧情走向。"
                        "走向中只能由你在出场顺序表里选中的角色行动、说话和做决定；不可把未选中角色当作在场行动者。"
                    )
                else:
                    context_label = "剧情分叉的走向" if fork_context else "剧情走向"
                    messages[1]["content"] += (
                        f"\n\n【重要修正】上一次的输出不合要求：要么让不在出镜名单里的角色出场或行动了，要么合规的{context_label}不足 {wanted} 个。"
                        f"本次必须给出 {wanted} 个编号清晰、彼此不同且都合规的走向；只能让以下角色行动、说话、做出决定："
                        + "、".join(item.name for item in prompt_cast) + "。"
                        "名单外的角色最多只能被背景提及，绝不能出场、发言或推动情节。"
                    )
            raw = self._call(
                "director",
                messages[0]["content"],
                messages[1]["content"],
                label=(
                    f"第 {number} 章 · 剧情分叉 {fork_context['fork_index']} · 导演设计分叉走向"
                    if fork_context
                    else f"第 {number} 章 · 导演选角并设计剧情分支"
                ),
            )
            last_raw = raw
            selected_cast = list(prompt_cast) if not allow_cast_selection else list(cast)
            order = fallback_order
            if allow_cast_selection and not fork_context:
                found, option_text = parse_cast_selection(raw, all_names, max_actors, required)
                if found:
                    selected_cast = [by_name[row["name"]] for row in found]
                    selected_names = [item.name for item in selected_cast]
                    order = normalize_stored_order(
                        {"source": "director", "entries": found}, selected_names,
                        {item.name: item.role for item in self.characters},
                    )
                    order["source"] = "director"
                    prompt_cast = list(selected_cast)
                else:
                    selected_cast = list(cast)
                    order = fallback_order
                    prompt_cast = list(cast)
            else:
                order, option_text = parse_appearance_order(raw, fallback_names)
                if fork_context:
                    order = normalize_stored_order({"source": "fallback", "entries": []}, fallback_names)
            options = parse_options(option_text, wanted)
            if not options:
                continue
            saw_options = True
            selected_names = {item.name for item in selected_cast}
            outsiders = [name for name in all_names if name not in selected_names and name not in event]
            valid = [option for option in options if not any(name in option for name in outsiders)]
            if len(valid) > len(best_valid):
                best_valid = valid
                best_order = order
                best_cast = list(selected_cast)
            if len(valid) >= min(2, wanted):
                if allow_cast_selection and order.get("source") != "director":
                    self._emit("导演没有给出有效的人物出场顺序表，本轮按骰选出镜顺序入场。")
                return valid, order, selected_cast
            self._emit(
                "剧情分叉的合规格走向不足，正在按出镜名单与分支数量重写…"
                if fork_context
                else "导演的合规格走向不足，正在按候选名单与分支数量重写（同时重新选角并排定出场顺序）…"
            )
        if best_valid:
            if allow_cast_selection and best_order.get("source") != "director":
                self._emit("导演没有给出有效的人物出场顺序表，本轮按骰选出镜顺序入场。")
            return best_valid, best_order, best_cast
        if not saw_options:
            raise EngineError("导演没有给出可解析的剧情走向，请重试这一轮。模型原始输出片段：" + last_raw[:160])
        raise EngineError(
            "导演连续两次安排未入选角色出场或未给出足够合规走向，这一轮已中止且没有保存。请重试，或在 world.json 里检查事件卡。"
        )

    def _run_review(
        self,
        *,
        stage: str,
        draft: str,
        direction: str,
        category: str,
        event: str,
        outcome: dict[str, Any],
        cast: list[Character],
        character: Character | None = None,
        prior_dialogue: list[dict[str, str]] | None = None,
        shorthand_context: str = "",
    ) -> dict[str, Any]:
        """Call the independent reviewer with bounded, budget-increasing JSON recovery."""
        if not bool((self.settings.get("features") or {}).get("independent_review", True)):
            return {"stage": stage, "status": "skipped", "reason": "feature_disabled"}
        char_name = character.name if character is not None else None
        route, independent = self._reviewer_route_for(char_name)
        if route is None:
            return {
                "stage": stage, "status": "skipped", "reason": "no_independent_model", "independent": False,
                **({"actor": char_name} if char_name else {}),
            }
        if not independent:
            self._emit("独立审查提示：审查模型与被审查对象共用同一路由，本次不具备模型独立性。请在模型中心更换审查模型。")
        messages = build_reviewer_messages(
            self.project, cast, stage=stage, direction=direction, category=category, event=event,
            outcome=outcome, draft=draft, character=character, prior_dialogue=prior_dialogue or [],
            shorthand_context=shorthand_context,
        )
        label = (f"独立审查 · {char_name}表演" if char_name else "独立审查 · 旁白正文") + f"（{route}）"
        client = self._provider_client(route)
        client_cfg = getattr(client, "cfg", None) or self.settings["llm"]
        try:
            configured_budget = int(
                (client_cfg.get("max_tokens") or {}).get(
                    "reviewer", (self.settings["llm"].get("max_tokens") or {}).get("reviewer", _REVIEW_MIN_TOKENS)
                )
            )
        except (TypeError, ValueError):
            configured_budget = _REVIEW_MIN_TOKENS
        base_budget = max(_REVIEW_MIN_TOKENS, configured_budget)
        review: dict[str, Any] | None = None
        raw = ""
        parse_error: ReviewParseError | None = None
        finish_reason = ""
        used_budget = base_budget
        format_attempt = 1
        for format_attempt in range(1, _REVIEW_FORMAT_ATTEMPTS + 1):
            if format_attempt == 1:
                user_text = messages[1]["content"]
                attempt_label = label
                used_budget = base_budget
            else:
                # A truncated rejection can never become valid by appending text.  Retry
                # the same independent verdict with a larger completion budget; if it was
                # merely malformed, explicitly ask for a compact, strict JSON rewrite.
                used_budget = max(base_budget, min(_REVIEW_RETRY_MAX_TOKENS, base_budget * (2 ** (format_attempt - 1))))
                was_truncated = finish_reason.lower() in {"length", "max_tokens", "limit"}
                problem = (
                    "上一次输出在结束前被截断（到达 max_tokens 上限）"
                    if was_truncated else f"上一次输出不是合法 JSON：{parse_error}"
                )
                user_text = messages[1]["content"] + (
                    "\n\n【独立审查格式修复——必须重新输出完整 JSON】\n"
                    f"{problem}。\n"
                    "只输出一个合法 JSON 对象，不要 Markdown 代码块、思维过程或任何额外文字。\n"
                    "为了确保能完整结束：只保留最关键的 1–2 条 violation；quote 不超过30字，"
                    "reason 与 fix 各不超过50字，不要重复长段落；不要省掉结尾的引号和闭合括号。\n"
                    "【上一次输出（仅供修复格式，不要照抄其中的错误）】\n" + raw[:1200]
                )
                attempt_label = f"{label} · 格式重试 {format_attempt}"
            raw = self._call(
                "reviewer", messages[0]["content"], user_text,
                label=attempt_label, character=char_name, max_tokens=used_budget,
            )
            finish_reason = str((getattr(client, "last_metrics", {}) or {}).get("finish_reason") or "")
            try:
                review = parse_review(raw)
                break
            except ReviewParseError as exc:
                parse_error = exc
                if format_attempt < _REVIEW_FORMAT_ATTEMPTS:
                    cause = "到达 token 上限被截断" if finish_reason.lower() in {"length", "max_tokens", "limit"} else str(exc)[:120]
                    self._emit(
                        f"独立审查输出未通过 JSON 校验（{cause}），自动提高预算重试 "
                        f"（{format_attempt + 1}/{_REVIEW_FORMAT_ATTEMPTS}，{used_budget} → "
                        f"{max(base_budget, min(_REVIEW_RETRY_MAX_TOKENS, base_budget * (2 ** format_attempt)))} tokens）…"
                    )
        if review is None:
            if finish_reason.lower() in {"length", "max_tokens", "limit"}:
                reason = "（最终仍因到达 max_tokens 上限而被截断）"
            else:
                reason = ""
            raise EngineError(
                f"独立审查模型连续 {_REVIEW_FORMAT_ATTEMPTS} 次没有返回可解析的 JSON{reason}，本轮尚未保存。"
                f"已自动将审查预算从 {base_budget} 提高到 {used_budget} tokens 仍失败；请重试，"
                "或在模型中心把 reviewer 换成更稳定的模型。"
                f"最后错误：{parse_error}。模型原始输出片段：{raw[:240]}"
            ) from parse_error
        return {
            "stage": stage, "status": "passed" if review["approved"] else "rejected",
            "independent": bool(independent), "reviewer_route": route,
            "reviewer_model": str(getattr(client, "model_name", type(client).__name__)),
            "review": review, "review_attempts": format_attempt, "review_budget": used_budget,
            **({"actor": char_name} if char_name else {}),
        }

    def _review_or_raise(self, result: dict[str, Any], *, label: str) -> None:
        if result["status"] == "rejected":
            reasons = "；".join(
                f"{item.get('code_label')}: {item.get('reason')}" for item in result["review"].get("violations", [])[:3]
            )
            raise EngineError(f"{label}连续若干稿未通过独立审查，本轮中止且没有保存：{reasons or '未满足导演要求'}")
        if result["status"] == "skipped":
            reason = "独立审查已关闭" if result.get("reason") == "feature_disabled" else "没有与演员/旁白路由不同的可用审查模型"
            self._emit(f"[独立审查未执行] {reason}；本轮标记为未审查。")

    def _actor_turn(
        self,
        character: Character,
        cast: list[Character],
        history: str,
        category: str,
        event: str,
        outcome: dict[str, Any],
        direction: str,
        prior_dialogue: list[dict[str, str]],
        note: str,
        memories: list[dict[str, Any]] | None = None,
        fork_context: dict[str, Any] | None = None,
        relation_directives: str = "",
        terrain_context: str = "",
        shorthand_context: str = "",
    ) -> tuple[str, dict[str, Any]]:
        review_retries = max(0, int(self.generation.get("review_retries", 1)))
        total_attempts = review_retries + 1
        reviews: list[dict[str, Any]] = []
        meta: dict[str, Any] = {}
        for attempt in range(1, total_attempts + 1):
            messages = build_actor_messages(
                self.project, character, self.characters, cast, history, category, event, outcome, direction,
                prior_dialogue, note, self.generation, memories, fork_context=fork_context,
                relation_directives=relation_directives, terrain_context=terrain_context,
                shorthand_context=shorthand_context,
            )
            if reviews:
                messages[1]["content"] += "\n\n" + review_feedback(reviews[-1], stage="actor")
            raw = self._call(
                "actor",
                messages[0]["content"],
                messages[1]["content"],
                label=(
                    f"第 {fork_context['number']} 章 · 剧情分叉 {fork_context['fork_index']} · 「{character.name}」继续入戏"
                    + (f" · 第{attempt}稿" if attempt > 1 else "")
                    if fork_context
                    else f"{character.name} 入戏表演" + (f" · 第{attempt}稿" if attempt > 1 else "")
                ),
                character=character.name,
            )
            text = _strip_prose_wrappers(raw)
            text = re.sub(rf"^(?:【{re.escape(character.name)}】|{re.escape(character.name)})\s*[:：]\s*", "", text).strip()
            if not text:
                raise EngineError(f"角色「{character.name}」没有给出有效的表演，请重试这一轮")
            meta = self._run_review(
                stage="actor", draft=text, direction=direction, category=category, event=event,
                outcome=outcome, cast=cast, character=character, prior_dialogue=prior_dialogue,
                shorthand_context=shorthand_context,
            )
            if meta["status"] == "skipped":
                meta.update({"actor": character.name, "attempts": attempt})
                return text, meta
            reviews.append(meta["review"])
            if meta["status"] == "passed":
                meta.update({"actor": character.name, "attempts": attempt, "reviews": reviews})
                return text, meta
            if attempt < total_attempts:
                self._emit(f"第 {self._active_round or '?'} 章 · 「{character.name}」第 {attempt} 稿未通过独立审查，正在带修改意见重写…")
                continue
        last = meta.get("review") or {}
        meta.update({"actor": character.name, "attempts": total_attempts, "reviews": reviews})
        self._review_or_raise(meta, label=f"角色「{character.name}」的表演")
        return text, meta

    def _narrate(
        self,
        cast: list[Character],
        history: str,
        category: str,
        event: str,
        outcome: dict[str, Any],
        direction: str,
        dialogue: list[dict[str, str]],
        note: str,
        fork_context: dict[str, Any] | None = None,
        relation_directives: str = "",
        terrain_context: str = "",
        shorthand_context: str = "",
    ) -> tuple[str, dict[str, Any]]:
        review_retries = max(0, int(self.generation.get("review_retries", 1)))
        total_attempts = review_retries + 1
        reviews: list[dict[str, Any]] = []
        meta: dict[str, Any] = {}
        prose = ""
        for attempt in range(1, total_attempts + 1):
            messages = build_narrator_messages(
                self.project, self.characters, history, category, event, outcome, direction, cast, dialogue,
                note, self.generation, fork_context=fork_context, relation_directives=relation_directives,
                terrain_context=terrain_context, shorthand_context=shorthand_context,
            )
            if reviews:
                messages[1]["content"] += "\n\n" + review_feedback(reviews[-1], stage="narrator")
            raw = self._call(
                "narrator",
                messages[0]["content"],
                messages[1]["content"],
                label=(
                    f"第 {fork_context['number']} 章 · 剧情分叉 {fork_context['fork_index']} · 旁白续写正文"
                    + (f" · 第{attempt}稿" if attempt > 1 else "")
                    if fork_context
                    else "旁白写成正文" + (f" · 第{attempt}稿" if attempt > 1 else "")
                ),
            )
            prose = _strip_prose_wrappers(raw)
            if not prose:
                raise EngineError("旁白没有生成有效正文，请重试这一轮")
            meta = self._run_review(
                stage="narrator", draft=prose, direction=direction, category=category, event=event,
                outcome=outcome, cast=cast, prior_dialogue=dialogue, shorthand_context=shorthand_context,
            )
            if meta["status"] == "skipped":
                meta.update({"attempts": attempt})
                return prose, meta
            reviews.append(meta["review"])
            if meta["status"] == "passed":
                meta.update({"attempts": attempt, "reviews": reviews})
                return prose, meta
            if attempt < total_attempts:
                self._emit(f"第 {self._active_round or '?'} 章 · 旁白第 {attempt} 稿未通过独立审查，正在按意见重写正文…")
                continue
        meta.update({"attempts": total_attempts, "reviews": reviews})
        self._review_or_raise(meta, label="旁白正文")
        return prose, meta

    def _round_llm_ms(self, number: int) -> float:
        return sum(
            float(entry.get("wall_ms") or 0)
            for entry in self.state.get("timings", [])
            if isinstance(entry, dict) and entry.get("round") == number
        )

    def _terrain_for(self, number: int, previous_text: str) -> dict[str, Any] | None:
        """Dice + previous-chapter-text driven 3DGS terrain; never blocks prose."""
        try:
            return ensure_terrain(self.project_dir, int(self.state["seed"]), int(number), previous_text or "")
        except Exception as exc:  # terrain is an assist; prose generation must continue
            self._emit(f"[提示] 地形 3DGS 生成失败，本轮跳过地形注入（不影响正文）：{exc}")
            return None

    def _shorthand_context_engine(self) -> ShorthandEngine:
        if not isinstance(getattr(self, "shorthand", None), dict):
            self.shorthand = shorthand_mod.ensure_shorthand(self.project_dir, self.characters, self.state, self.project.title)
        return ShorthandEngine(self.shorthand)

    # ---- shorthand roster / relation notation / word-time AR / terrain bindings ----
    def _shorthand_prepare(self, number: int, cast: list[Any], terrain: dict[str, Any] | None, fork_index: int = 0) -> tuple[str, dict[str, Any] | None]:
        self.shorthand = shorthand_mod.ensure_shorthand(self.project_dir, self.characters, self.state, self.project.title)
        bindings_entry = None
        if terrain:
            try:
                bindings_entry = shorthand_mod.assign_bindings(
                    self.shorthand, terrain, [character.name for character in self.characters], int(self.state["seed"]), int(number),
                    fork_index=(fork_index or None),
                )
            except Exception as exc:
                self._emit(f"[提示] 地形锚点绑定失败（不影响正文）：{exc}")
        pending = list(self.shorthand.get("pending_events") or [])
        context = self._shorthand_context_engine().director(fork=bool(fork_index), cast=cast, bindings=bindings_entry, events=pending, terrain=terrain)
        shorthand_mod.save_shorthand(self.project_dir, self.shorthand, self.project.title)
        return context, bindings_entry

    def _shorthand_finalize(self, record: dict[str, Any], delta_words: int, number: int, fork_index: int = 0) -> dict[str, Any] | None:
        try:
            self.shorthand = shorthand_mod.ensure_shorthand(self.project_dir, self.characters, self.state, self.project.title)
            ar_entry = shorthand_mod.ar_update(
                self.shorthand, self.state.get("relations") or [], max(0, int(delta_words or 0)), int(number),
                fork_index=(fork_index or None),
            )
            beat_entry = shorthand_mod.semantic_beat_update(
                self.shorthand, self.state.get("relations") or [], self.state.get("relation_history") or [],
                int(number), fork_index=(fork_index or None),
            )
            applied = shorthand_mod.apply_pending_events(self.shorthand, int(number), fork_index=(fork_index or None))
            shorthand_mod.save_shorthand(self.project_dir, self.shorthand, self.project.title)
            chapter_meta = ((self.shorthand.get("bindings") or {}).get("by_chapter") or {}).get(str(number)) or {}
            summary = {
                "codes": {item["name"]: item["code"] for item in self.shorthand.get("roster") or []},
                "bindings": chapter_meta.get("bindings") or {},
                "binding_source": chapter_meta.get("source"),
                "events_applied": applied,
                "ar": {"round": int(number), "fork_index": (int(fork_index) if fork_index else None), "delta_words": int(delta_words or 0), "rho": ar_entry.get("rho"), "tau_words": ar_entry.get("tau_words"), "words_before": ar_entry.get("words_before"), "words_after": ar_entry.get("words_after")},
                "semantic_beats": {"model": beat_entry.get("model"), "round": beat_entry.get("round"), "fork_index": beat_entry.get("fork_index"), "beats": [{"pair": b.get("pair"), "edge": b.get("edge"), "before": b.get("before"), "after": b.get("after"), "delta": b.get("delta"), "tags": b.get("tags"), "reason": b.get("reason")} for b in beat_entry.get("beats") or []], "held": len(beat_entry.get("held") or [])},
                "notation_hash": shorthand_mod.notation_hash(self.shorthand),
            }
            record["shorthand"] = summary
            self._save_state()
            return summary
        except Exception as exc:
            self._emit(f"[提示] 速记表 AR/语义节拍/事件更新失败（不影响正文）：{exc}")
            return None

    # ---- author-specified relationship deltas (manual guidance) -----------
    def _normalize_relation_overrides(self, raw: Any) -> dict[str, dict[str, int]]:
        """Validate author-specified relationship deltas.

        Accepts {pair: {trust/affinity/tension: delta}} or a list of
        {a, b, trust, affinity, tension} rows. Returns canonical pair keys.
        """
        if raw in (None, "", {}, []):
            return {}
        rows = self.state.get("relations") or []
        lookup: dict[str, str] = {}
        for row in rows:
            canonical = f"{row['a']}|{row['b']}"
            lookup[canonical] = canonical
            lookup[f"{row['b']}|{row['a']}"] = canonical
        items: list[tuple[Any, Any]] = []
        if isinstance(raw, dict):
            items = list(raw.items())
        elif isinstance(raw, list):
            for entry in raw:
                if not isinstance(entry, dict):
                    raise EngineError("relation_overrides 列表的每一项应该是 JSON 对象")
                a = str(entry.get("a") or entry.get("from") or "").strip()
                b = str(entry.get("b") or entry.get("to") or "").strip()
                items.append((f"{a}|{b}", {dim: entry.get(dim) for dim in RELATION_DIMENSIONS if entry.get(dim) not in (None, "")}))
        else:
            raise EngineError("relation_overrides 应该是 JSON 对象或列表，例如 {\"林雾|沈砚\": {\"trust\": 10, \"tension\": 8}}")
        result: dict[str, dict[str, int]] = {}
        for pair, values in items:
            key_text = str(pair).replace(" ", "").replace("↔", "|")
            key = lookup.get(key_text)
            if key is None:
                raise EngineError("未知的关系对：" + str(pair) + "；可用：" + "、".join(sorted(lookup)))
            if not isinstance(values, dict):
                raise EngineError(f"关系对 {pair} 的变化值应该是 JSON 对象")
            clean: dict[str, int] = {}
            for dim in values:
                if dim not in RELATION_DIMENSIONS:
                    raise EngineError(f"未知的关系维度：{pair}.{dim}；可用：trust / affinity / tension")
            for dim in RELATION_DIMENSIONS:
                value = values.get(dim)
                if value in (None, ""):
                    continue
                if isinstance(value, bool):
                    raise EngineError(f"人工关系变化 {pair}.{dim} 必须是整数")
                try:
                    number = float(value)
                except (TypeError, ValueError) as exc:
                    raise EngineError(f"人工关系变化 {pair}.{dim} 必须是整数") from exc
                if not number.is_integer():
                    raise EngineError(f"人工关系变化 {pair}.{dim} 必须是整数")
                number = int(number)
                if abs(number) > 100:
                    raise EngineError("人工关系变化量必须在 -100 到 100 之间")
                if number != 0:
                    clean[dim] = number
            if clean:
                result[key] = clean
        return result

    def _relation_directive_text(self, changes: dict[str, dict[str, int]]) -> str:
        if not changes:
            return ""
        rows = {f"{row['a']}|{row['b']}": row for row in self.state.get("relations", [])}
        labels = {"trust": "信任", "affinity": "好感/亲近", "tension": "张力/对抗"}
        lines = ["【作者指定的人物关系变化——必须在本次剧情中通过具体互动体现】"]
        for key, dims in changes.items():
            row = rows.get(key)
            if row is None:
                continue
            bits = []
            for dim in RELATION_DIMENSIONS:
                if dim in dims:
                    bits.append(f"{labels[dim]} {'+' if dims[dim] > 0 else ''}{dims[dim]}")
            lines.append(
                f"- {row['a']} ↔ {row['b']}：{'，'.join(bits)}。请通过台词、动作、态度或冲突让这些关系变化自然发生在本次正文中，不要直接罗列数值或写成结算表。"
            )
        lines.append("这些变化量已由作者指定，生成完成后系统也会按变化量强制写入关系记录（与模型评估叠加）；你只需要让变化在剧情中有因有果。")
        return "\n".join(lines)

    def _apply_manual_relations(self, record: dict[str, Any], changes: dict[str, dict[str, int]]) -> None:
        """Apply author-specified deltas after the model/heuristic relation evaluation."""
        if not changes:
            return
        rows = {f"{row['a']}|{row['b']}": row for row in self.state.get("relations", [])}
        history = self.state.setdefault("relation_history", [])
        changed = False
        for key, dims in changes.items():
            row = rows.get(key)
            if row is None:
                continue
            applied: dict[str, int] = {}
            for dim in RELATION_DIMENSIONS:
                change = int(dims.get(dim, 0))
                if change == 0:
                    continue
                old_value = int(row[dim])
                new_value = max(-100, min(100, old_value + change))
                row[dim] = new_value
                if new_value != old_value:
                    applied[dim] = new_value - old_value
            if applied:
                entry = {
                    "round": record["number"],
                    "key": key,
                    "deltas": applied,
                    "after": {dim: int(row[dim]) for dim in RELATION_DIMENSIONS},
                    "reason": "作者手动指定关系变化（辅助文本生成，已强制写入）",
                    "source": "manual",
                    "manual": True,
                }
                if record.get("fork_index"):
                    entry["fork_index"] = int(record["fork_index"])
                history.append(entry)
                changed = True
        if changed:
            self._save_state()

    def _record_round_wall(self, number: int, step_started: float, llm_before: float) -> None:
        """Accumulate wall/LLM time into the single round_wall entry of this chapter."""
        llm_delta = max(0.0, self._round_llm_ms(number) - llm_before)
        wall_ms = (time.perf_counter() - step_started) * 1000.0
        walls = self.state.setdefault("round_wall", [])
        for item in walls:
            if isinstance(item, dict) and item.get("round") == number:
                total_wall = float(item.get("wall_ms") or 0) + wall_ms
                total_llm = float(item.get("llm_ms") or 0) + llm_delta
                item["wall_ms"] = round(total_wall, 1)
                item["llm_ms"] = round(total_llm, 1)
                item["overhead_ms"] = round(max(0.0, total_wall - total_llm), 1)
                return
        walls.append(
            {
                "round": number,
                "wall_ms": round(wall_ms, 1),
                "llm_ms": round(llm_delta, 1),
                "overhead_ms": round(max(0.0, wall_ms - llm_delta), 1),
            }
        )

    def chapter_progress(self, record: dict[str, Any] | None = None) -> dict[str, Any]:
        """Progress of a chapter against generation.chapter_target_chars (default 2000)."""
        target = int(self.generation.get("chapter_target_chars") or 0)
        rounds = self.state.get("rounds", [])
        if record is None:
            record = rounds[-1] if rounds else None
        if record is None:
            return {
                "number": 1,
                "chars": 0,
                "target_chars": target,
                "remaining_chars": target,
                "needs_fork": False,
                "complete": False,
                "is_latest": True,
                "progress_pct": 0.0,
                "forks": 0,
            }
        chars = count_chars(record.get("prose"))
        imported = bool(record.get("imported"))
        needs_fork = bool(target > 0 and chars < target and not imported)
        return {
            "number": int(record["number"]),
            "chars": chars,
            "target_chars": target,
            "remaining_chars": 0 if imported else max(0, target - chars),
            "needs_fork": needs_fork,
            "complete": not needs_fork,
            "is_latest": bool(rounds and record is rounds[-1]),
            "progress_pct": 100.0 if imported else (round(min(100.0, 100.0 * chars / target), 1) if target > 0 else 100.0),
            "forks": len(record.get("forks") or []),
            "imported": imported,
        }

    def _fork_history_text(self, record: dict[str, Any], fork_index: int) -> str:
        """Earlier context plus the FULL current chapter so far, for in-chapter fork prompts."""
        parts: list[str] = []
        summary = str(self.state.get("summary") or "").strip()
        if summary:
            parts.append("【前情提要】\n" + summary)
        number = int(record["number"])
        upto = int(self.state.get("summary_upto_round") or 0)
        earlier = [
            item
            for item in self.state["rounds"]
            if int(item["number"]) > upto and int(item["number"]) < number
        ]
        current_prose = (record.get("prose") or "").strip()
        current_chars = count_chars(current_prose)
        if earlier:
            budget = max(600, int(self.generation["history_chars"]) - current_chars)
            per_excerpt = max(200, budget // len(earlier))
            excerpts = [
                f"【第 {item['number']} 章】\n{(item.get('prose') or '').strip()[:per_excerpt]}"
                for item in earlier
            ]
            parts.append("【前情与最近正文】\n" + "\n\n".join(excerpts))
        parts.append(
            f"【第 {number} 章现有正文（已写 {current_chars} 字，尚未写满；剧情分叉 {fork_index} 接在最后一句之后继续，不得重复或总结已有内容）】\n"
            + current_prose
        )
        return "\n\n".join(parts)

    def step(self, user_note: str = "", dice_overrides: dict[str, Any] | None = None, relation_overrides: Any = None) -> dict[str, Any]:
        """Generate and commit a new chapter. A failed round commits nothing.

        This method always starts a new chapter (kept for direct callers/tests). Use
        ``advance()`` for the 2000-character target behavior: while the latest chapter
        is under target, ``advance()`` runs an in-chapter plot fork instead.
        """
        step_started = time.perf_counter()
        overrides = _normalize_dice_overrides(dice_overrides)
        manual_relations = self._normalize_relation_overrides(relation_overrides)
        relation_directives = self._relation_directive_text(manual_relations)
        number = len(self.state["rounds"]) + 1
        self.last_step_action = None
        llm_before = self._round_llm_ms(number)
        note = shorthand_mod.expand_mentions((user_note or "").strip(), self.shorthand)
        rng = round_rng(int(self.state["seed"]), number)
        rolls: list[dict[str, Any]] = []
        self._timing_buffer = []
        self._active_round = number

        try:
            try:
                category, event, event_logs = draw_event(
                    rng, self.project.deck, overrides.get("event_category"), overrides.get("event_card")
                )
                rolls.extend(event_logs)
                outcome, outcome_log = roll_outcome(rng, self.project.outcomes, overrides.get("outcome"))
            except ValueError as exc:
                raise EngineError(str(exc)) from exc
            rolls.append(outcome_log)
            mentioned = [character.name for character in self.characters if character.name in event]
            cast, cast_logs = pick_cast(
                rng, self.characters, int(self.generation["actors_per_round"]), required=mentioned
            )
            rolls.extend(cast_logs)
            history = self._history_text()
            previous_text = self.state["rounds"][-1].get("prose", "") if self.state["rounds"] else ""
            terrain = self._terrain_for(number, previous_text)
            terrain_context = terrain["prompt"] if terrain else ""
            shorthand_context, bindings_entry = self._shorthand_prepare(number, cast, terrain, 0)

            self._emit(f"第 {number} 章 · 导演正在设计 {self.generation['options_count']} 个剧情分支…（先选角并排定人物出场顺序）")
            options, appearance_order, cast = self._plan_options(
                cast, history, category, event, outcome, note, number,
                relation_directives=relation_directives, terrain_context=terrain_context, shorthand_context=shorthand_context,
                allow_cast_selection=True,
            )
            if appearance_order.get("source") == "director":
                # The director's table replaced the fallback dice cast: do not present dice as the reason for the cast.
                rolls[:] = [entry for entry in rolls if entry.get("kind") != "cast"]
                rolls.append({"kind": "cast_order", "label": "导演排定人物出场顺序", "notation": "导演", "result": " → ".join(item.name for item in cast), "source": "director"})
            self._emit("人物出场顺序表（导演）：" + " → ".join(f"{row['order']}.{row['name']}" for row in appearance_order.get("entries", [])))
            cast_shorthand_context = self._shorthand_context_engine().cast(cast, bindings_entry)
            try:
                chosen_index, direction, branch_log = choose_branch(rng, options, overrides.get("branch"))
            except ValueError as exc:
                raise EngineError(str(exc)) from exc
            rolls.append(branch_log)
            self._emit(f"第 {number} 章 · 骰子选中分支 {chosen_index}/{len(options)}：{direction}")

            summary_upto = int(self.state.get("summary_upto_round") or 0)
            dialogue: list[dict[str, str]] = []
            review_items: list[dict[str, Any]] = []
            for character in cast:
                self._emit(f"第 {number} 章 · 「{character.name}」正在入戏表演…")
                memories: list[dict[str, Any]] = []
                if summary_upto > 0 and self._memory_enabled():
                    query = f"{character.name} 在第 {number} 章面对：{event}\n本轮走向：{direction}"
                    memories = self._recall(character.name, query, summary_upto)
                text, review_info = self._actor_turn(
                    character, cast, history, category, event, outcome, direction, dialogue, note, memories,
                    relation_directives=relation_directives, terrain_context=terrain_context,
                    shorthand_context=self._shorthand_context_engine().actor(character, cast, bindings_entry),
                )
                dialogue.append({"character": character.name, "text": text})
                review_items.append(review_info)

            self._emit(f"第 {number} 章 · 旁白正在写成正文…")
            prose, narration_review = self._narrate(cast, history, category, event, outcome, direction, dialogue, note, relation_directives=relation_directives, terrain_context=terrain_context, shorthand_context=cast_shorthand_context)
            review_items.append(narration_review)
        except Exception:
            self._timing_buffer = []
            self._active_round = None
            raise

        record: dict[str, Any] = {
            "number": number,
            "seed": f"{self.state['seed']}:{number}",
            "rolls": rolls,
            "event": {"category": category, "text": event},
            "outcome": outcome,
            "cast": [item.name for item in cast],
            "appearance_order": appearance_order,
            "options": options,
            "chosen_index": chosen_index,
            "direction": direction,
            "user_note": note,
            "manual_dice": dict(overrides),
            "manual_relation_changes": manual_relations,
            "dialogue": dialogue,
            "prose": prose,
            "terrain": terrain_summary(terrain) if terrain else None,
            "independent_review": summarize_run(review_items),
        }
        self.state["rounds"].append(record)
        self._flush_timings()
        self._save_state()
        self._write_novel("md", self.project_dir / "novel.md")
        self._active_round = None

        # Post-commit enrichment (all non-fatal).
        self._update_relations(record)
        self._apply_manual_relations(record, manual_relations)
        shorthand_summary = self._shorthand_finalize(record, count_chars(prose), number, 0)
        self._append_trace(record)
        self._fold_summary(trigger_round=number)
        self._index_memory()

        self._record_round_wall(number, step_started, llm_before)
        self._save_state()
        target_chars = int(self.generation.get("chapter_target_chars") or 0)
        chars_total = count_chars(record.get("prose"))
        self.last_step_action = {
            "kind": "chapter",
            "number": number,
            "fork_index": 0,
            "chars_added": count_chars(prose),
            "chars_total": chars_total,
            "target_chars": target_chars,
            "remaining_chars": max(0, target_chars - chars_total),
            "complete": bool(target_chars <= 0 or chars_total >= target_chars),
            "options": options,
            "chosen_index": chosen_index,
            "direction": direction,
            "manual_relation_changes": manual_relations,
            "shorthand": shorthand_summary,
        }
        return record

    def advance(self, user_note: str = "", dice_overrides: dict[str, Any] | None = None, relation_overrides: Any = None) -> dict[str, Any]:
        """Target-aware generation entry used by CLI / web / desktop.

        While the latest chapter has fewer than ``generation.chapter_target_chars``
        characters (default 2000), the new text is generated as an in-chapter plot
        fork and appended to THAT chapter; only a chapter at/above target lets the
        next call start a new chapter. Pass ``step()`` directly to force a new chapter.
        """
        target = int(self.generation.get("chapter_target_chars") or 0)
        rounds = self.state["rounds"]
        latest = rounds[-1] if rounds else None
        if latest is not None and target > 0 and count_chars(latest.get("prose")) < target and not latest.get("imported"):
            return self.step_fork(user_note, dice_overrides, relation_overrides)
        return self.step(user_note, dice_overrides, relation_overrides)

    def step_fork(self, user_note: str = "", dice_overrides: dict[str, Any] | None = None, relation_overrides: Any = None) -> dict[str, Any]:
        """Write one in-chapter plot fork and append it to the latest chapter.

        Returns the updated chapter record. The number of chapters does not change;
        the appended segment's words count toward the current chapter only. The
        chapter's event, outcome and cast stay fixed; the fork designs and dice-picks
        a new direction among the existing cast. Only the branch die is honoured from
        ``dice_overrides`` (the other dice were already fixed for this chapter).
        """
        step_started = time.perf_counter()
        overrides = _normalize_dice_overrides(dice_overrides)
        manual_relations = self._normalize_relation_overrides(relation_overrides)
        relation_directives = self._relation_directive_text(manual_relations)
        target = int(self.generation.get("chapter_target_chars") or 0)
        rounds = self.state["rounds"]
        if not rounds:
            raise EngineError("还没有第一章，请先生成第一章，再进行剧情分叉")
        record = rounds[-1]
        number = int(record["number"])
        current_chars = count_chars(record.get("prose"))
        if target <= 0:
            raise EngineError("当前项目未启用章节目标字数（settings.json 的 generation.chapter_target_chars）")
        if current_chars >= target:
            raise EngineError(f"第 {number} 章已写满 {target} 字（当前 {current_chars} 字），无需剧情分叉；请直接生成下一章")
        cast_names = [str(name) for name in (record.get("cast") or [])]
        by_name = {character.name: character for character in self.characters}
        cast = [by_name[name] for name in cast_names if name in by_name]
        if not cast:
            raise EngineError(f"第 {number} 章缺少可用的出镜角色，无法进行剧情分叉")
        event_info = record.get("event") or {}
        category = str(event_info.get("category") or "")
        event = str(event_info.get("text") or "")
        outcome = record.get("outcome") or {}
        forks = record.get("forks")
        if not isinstance(forks, list):
            forks = []
            record["forks"] = forks
        fork_index = len(forks) + 1
        note = shorthand_mod.expand_mentions((user_note or "").strip(), self.shorthand)
        branch_override = overrides.get("branch")
        manual = {"branch": branch_override} if branch_override is not None else {}
        rng = fork_rng(int(self.state["seed"]), number, fork_index)
        remaining = max(0, target - current_chars)
        target_words = max(200, min(remaining, max(int(self.generation["words_per_round"]), 600), 900))
        fork_context = {
            "number": number,
            "fork_index": fork_index,
            "current_chars": current_chars,
            "target_chars": target,
            "remaining_chars": remaining,
            "target_words": target_words,
        }
        self._timing_buffer = []
        self._active_round = number
        self.last_step_action = None
        llm_before = self._round_llm_ms(number)
        review_items: list[dict[str, Any]] = []
        history = self._fork_history_text(record, fork_index)
        terrain = load_terrain(self.project_dir, number) or self._terrain_for(
            number, self.state["rounds"][-2].get("prose", "") if len(self.state["rounds"]) > 1 else ""
        )
        terrain_context = terrain["prompt"] if terrain else ""
        if terrain and not record.get("terrain"):
            record["terrain"] = terrain_summary(terrain)
        shorthand_context, bindings_entry = self._shorthand_prepare(number, cast, terrain, fork_index)
        try:
            self._emit(
                f"第 {number} 章尚未写满 {target} 字（当前 {current_chars} 字）· 开始剧情分叉 {fork_index}，新字数只续入本章…"
            )
            options, _appearance_order, _selected_cast = self._plan_options(cast, history, category, event, outcome, note, number, fork_context=fork_context, relation_directives=relation_directives, terrain_context=terrain_context, shorthand_context=shorthand_context)
            cast_shorthand_context = self._shorthand_context_engine().cast(cast, bindings_entry)
            try:
                chosen_index, direction, branch_log = choose_branch(rng, options, branch_override)
            except ValueError as exc:
                raise EngineError(str(exc)) from exc
            self._emit(
                f"第 {number} 章 · 剧情分叉 {fork_index} 选中走向 {chosen_index}/{len(options)}：{direction}"
            )
            dialogue: list[dict[str, str]] = []
            summary_upto = int(self.state.get("summary_upto_round") or 0)
            for character in cast:
                self._emit(f"第 {number} 章 · 剧情分叉 {fork_index} · 「{character.name}」继续入戏…")
                memories: list[dict[str, Any]] = []
                if summary_upto > 0 and self._memory_enabled():
                    query = f"{character.name} 在第 {number} 章面对：{event}\n剧情分叉走向：{direction}"
                    try:
                        memories = self._recall(character.name, query, summary_upto)
                    except Exception as exc:  # memory recall must never block prose
                        self._emit(f"[提示] 角色长期记忆检索失败，本轮只用最近正文：{exc}")
                        memories = []
                text, review_info = self._actor_turn(
                    character,
                    cast,
                    history,
                    category,
                    event,
                    outcome,
                    direction,
                    dialogue,
                    note,
                    memories,
                    fork_context=fork_context,
                    relation_directives=relation_directives,
                    terrain_context=terrain_context,
                    shorthand_context=self._shorthand_context_engine().actor(character, cast, bindings_entry),
                )
                dialogue.append({"character": character.name, "text": text})
                review_items.append(review_info)
            self._emit(f"第 {number} 章 · 剧情分叉 {fork_index} · 旁白继续写成正文…")
            prose, narration_review = self._narrate(
                cast, history, category, event, outcome, direction, dialogue, note, fork_context=fork_context, relation_directives=relation_directives, terrain_context=terrain_context, shorthand_context=cast_shorthand_context
            )
            review_items.append(narration_review)
        except Exception:
            self._timing_buffer = []
            self._active_round = None
            raise
        added_chars = count_chars(prose)
        combined = (record.get("prose") or "").rstrip() + "\n\n" + prose.strip()
        new_total = count_chars(combined)
        fork_entry: dict[str, Any] = {
            "index": fork_index,
            "seed": f"{self.state['seed']}:{number}:fork:{fork_index}",
            "rolls": [branch_log],
            "options": options,
            "chosen_index": chosen_index,
            "direction": direction,
            "user_note": note,
            "manual_dice": manual,
            "manual_relation_changes": manual_relations,
            "dialogue": dialogue,
            "prose": prose,
            "words_added": added_chars,
            "words_total": new_total,
            "target_chars": target,
            "independent_review": summarize_run(review_items),
        }
        forks.append(fork_entry)
        record["independent_review"] = fork_entry["independent_review"]
        record["prose"] = combined
        record["word_count"] = new_total
        segment_record = {
            "number": number,
            "fork_index": fork_index,
            "rolls": [branch_log],
            "event": {"category": category, "text": event},
            "outcome": outcome,
            "cast": [character.name for character in cast],
            "options": options,
            "chosen_index": chosen_index,
            "direction": direction,
            "user_note": note,
            "manual_dice": manual,
            "manual_relation_changes": manual_relations,
            "dialogue": dialogue,
            "prose": prose,
            "independent_review": fork_entry["independent_review"],
        }
        self._flush_timings()
        self._save_state()
        self._write_novel("md", self.project_dir / "novel.md")
        self._active_round = None
        # Post-commit enrichment for the new segment only: relations get the new
        # interactions; memory re-embeds the whole updated chapter so forks are
        # searchable too. Summary folding waits for a future new chapter.
        self._update_relations(segment_record)
        self._apply_manual_relations(segment_record, manual_relations)
        shorthand_summary = self._shorthand_finalize(segment_record, added_chars, number, fork_index)
        if shorthand_summary is not None:
            fork_entry["shorthand"] = shorthand_summary
            record["shorthand"] = shorthand_summary
        self._append_trace({"type": "fork", "chapter": number, "fork_index": fork_index, **fork_entry})
        self._index_memory(force_rounds={number})
        self._record_round_wall(number, step_started, llm_before)
        self._save_state()
        complete = new_total >= target
        self.last_step_action = {
            "kind": "fork",
            "number": number,
            "fork_index": fork_index,
            "chars_added": added_chars,
            "chars_total": new_total,
            "target_chars": target,
            "remaining_chars": max(0, target - new_total),
            "complete": complete,
            "options": options,
            "chosen_index": chosen_index,
            "direction": direction,
            "user_note": note,
            "manual_dice": manual,
            "manual_relation_changes": manual_relations,
            "target_words": target_words,
            "fork": fork_entry,
            "shorthand": shorthand_summary,
        }
        self._emit(
            f"第 {number} 章 · 剧情分叉 {fork_index} 已续入 +{added_chars} 字（本章共 {new_total}/{target} 字，"
            + ("已写满，可生成下一章）" if complete else "尚未写满，可继续剧情分叉）")
        )
        return record

    def _fold_summary(self, trigger_round: int | None = None) -> None:
        recent = int(self.generation["recent_rounds"])
        self._timing_buffer = []
        self._active_round = trigger_round
        changed = False
        try:
            while True:
                upto = int(self.state["summary_upto_round"])
                pending = [record for record in self.state["rounds"] if record["number"] > upto]
                if len(pending) <= recent:
                    break
                oldest = pending[0]
                self._emit(f"正在把第 {oldest['number']} 章并入前情提要…")
                try:
                    messages = build_summary_messages(self.project, self.state["summary"], oldest, self.generation, shorthand_context=self._shorthand_context_engine().summary(oldest))
                    summary = self._call(
                        "summary",
                        messages[0]["content"],
                        messages[1]["content"],
                        label=f"压缩前情摘要 · 第 {oldest['number']} 章",
                    )
                    summary = re.sub(r"^(?:【?前情提要】?|摘要)\s*[:：]\s*", "", summary).strip()
                    if not summary:
                        raise LLMError("摘要为空")
                except (LLMError, EngineError) as exc:
                    self._emit(f"[提示] 前情提要压缩暂时失败，已完成章节已保存，不受影响：{exc}")
                    break
                self.state["summary"] = summary
                self.state["summary_upto_round"] = oldest["number"]
                changed = True
                self._flush_timings()
                self._save_state()
        finally:
            self._flush_timings()
            if changed:
                self._save_state()
            self._active_round = None

    # ---- timing report --------------------------------------------------
    def timing_report(self) -> dict[str, Any]:
        timings = [entry for entry in self.state.get("timings", []) if isinstance(entry, dict)]
        order = ["director", "actor", "reviewer", "narrator", "relations", "summary", "description", "embedding", "memory_recall"]
        purposes = list(order) + sorted({str(entry.get("purpose")) for entry in timings if entry.get("purpose") not in order})
        rows: list[dict[str, Any]] = []
        total_wall_ms = sum(float(entry.get("wall_ms") or 0) for entry in timings)
        for purpose in purposes:
            entries = [entry for entry in timings if entry.get("purpose") == purpose]
            if not entries:
                continue
            wall_ms = sum(float(entry.get("wall_ms") or 0) for entry in entries)
            prompt_ms = sum(float(entry.get("prompt_ms") or 0) for entry in entries)
            predicted_ms = sum(float(entry.get("predicted_ms") or 0) for entry in entries)
            measured_ms = prompt_ms + predicted_ms
            other_ms = sum(
                max(0.0, float(entry.get("wall_ms") or 0) - float(entry.get("prompt_ms") or 0) - float(entry.get("predicted_ms") or 0))
                for entry in entries
            )
            prompt_tokens = sum(int(entry.get("prompt_tokens") or 0) for entry in entries)
            completion_tokens = sum(int(entry.get("completion_tokens") or 0) for entry in entries)
            rows.append(
                {
                    "purpose": purpose,
                    "label": _PURPOSE_LABELS.get(purpose, purpose),
                    "calls": len(entries),
                    "wall_ms": round(wall_ms, 1),
                    "share_pct": round(100.0 * wall_ms / total_wall_ms, 1) if total_wall_ms > 0 else 0.0,
                    "avg_ms": round(wall_ms / len(entries), 1),
                    "prompt_ms": round(prompt_ms, 1),
                    "predicted_ms": round(predicted_ms, 1),
                    "other_ms": round(other_ms, 1),
                    "has_server_timings": measured_ms > 0,
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "models": sorted({str(entry.get("model")) for entry in entries if entry.get("model")}),
                }
            )
        round_wall = [item for item in self.state.get("round_wall", []) if isinstance(item, dict)]
        total_round_ms = sum(float(item.get("wall_ms") or 0) for item in round_wall)
        return {
            "rows": rows,
            "total_wall_ms": round(total_wall_ms, 1),
            "total_calls": len(timings),
            "total_round_wall_ms": round(total_round_ms, 1),
            "round_wall": round_wall,
            "timings": timings,
        }

    # ---- views / export -------------------------------------------------
    def roll_summary(self, record: dict[str, Any]) -> str:
        by_kind: dict[str, list[dict[str, Any]]] = {}
        for log in record.get("rolls", []):
            by_kind.setdefault(log["kind"], []).append(log)
        bits: list[str] = []
        if by_kind.get("event_category") and by_kind.get("event_card"):
            cat = by_kind["event_category"][0]
            card = by_kind["event_card"][0]
            mark = "手动" if cat.get("manual") or card.get("manual") else ""
            bits.append(f"事件卡[{cat['result']}]{mark} {card['roll']}/{card['notation'][2:]}")
        if by_kind.get("outcome"):
            item = by_kind["outcome"][0]
            bits.append(f"结局骰 d6={item['roll']}→{item['result']}" + ("（手动）" if item.get("manual") else ""))
        if by_kind.get("cast"):
            bits.append("出镜=" + "、".join(item["result"] for item in by_kind["cast"]))
        options = record.get("options", [])
        if options:
            mark = "手动" if by_kind.get("branch") and by_kind["branch"][0].get("manual") else ""
            bits.append(f"分支 d{len(options)}={record.get('chosen_index')}{mark}（{record.get('direction', '')[:36]}…）")
        return " | ".join(bits)

    def status_text(self) -> str:
        rounds = self.state["rounds"]
        word_count = sum(len(re.sub(r"\s+", "", record.get("prose") or "")) for record in rounds)
        total_chars = len(self.state["descriptions"])
        base_url = getattr(self.llm, "base_url", self.settings["llm"]["base_url"])
        report = self.timing_report()
        lines = [
            f"《{self.project.title}》",
            f"进度：已完成 {len(rounds)} 章，正文约 {word_count} 字；下一章为第 {len(rounds) + 1} 章",
            f"随机种子：{self.state['seed']}（各章独立派生：种子:章号）",
            f"模型服务：{base_url}（{self.settings['llm']['mode']} 模式）",
            "角色：" + "、".join(f"{item.name}（{item.role}）" for item in self.characters),
        ]
        if rounds:
            progress = self.chapter_progress(rounds[-1])
            if progress["needs_fork"]:
                lines.insert(
                    2,
                    f"当前章：第 {progress['number']} 章 {progress['chars']}/{progress['target_chars']} 字（未满；"
                    f"已剧情分叉 {progress['forks']} 次）——下次生成继续在本章内进行剧情分叉，新字数计入本章；"
                    f"写满 {progress['target_chars']} 字后才会开启第 {len(rounds) + 1} 章",
                )
            else:
                lines.insert(
                    2,
                    f"当前章：第 {progress['number']} 章 {progress['chars']}/{progress['target_chars']} 字（已满）",
                )
            latest = rounds[-1]
            lines.append("最近一章：")
            lines.append(f"  事件卡[{latest['event']['category']}]：{latest['event']['text']}")
            lines.append(f"  结局骰：{latest['outcome']['roll']} → {latest['outcome']['name']}")
            lines.append(f"  分支：{latest['chosen_index']}/{len(latest['options'])} → {latest['direction']}")
            lines.append(f"  {self.roll_summary(latest)}")
        lines.append(
            f"角色描写：已生成 {total_chars}/{len(self.characters)} 个"
            + ("；前情提要已覆盖至第 " + str(self.state["summary_upto_round"]) + " 章" if self.state["summary"] else "")
        )
        if report["rows"]:
            lines.append(f"已记录耗时：{report['total_calls']} 次模型/向量调用，累计 {report['total_wall_ms'] / 1000:.1f} 秒（用 ui 或 report 查看时间分布）")
        lines.append(f"项目目录：{self.project_dir}")
        return "\n".join(lines)

    def render_novel(self, fmt: str = "md") -> str:
        fmt = fmt.lower()
        if fmt not in ("md", "txt"):
            raise EngineError("导出格式只支持 md 或 txt")
        rounds = self.state["rounds"]
        if not rounds:
            raise EngineError("还没有完成的章节，先运行 run 生成章节再导出。")
        if fmt == "md":
            lines = [f"# 《{self.project.title}》", ""]
            if self.project.premise:
                lines.extend([f"> {self.project.premise}", ""])
            for record in rounds:
                chapter_title = str(record.get("chapter_title") or "").strip()
                heading = f"第 {record['number']} 章" + (f" {chapter_title}" if chapter_title else "")
                lines.extend([f"## {heading}", "", (record.get("prose") or "").strip(), ""])
            return "\n".join(lines).rstrip() + "\n"
        lines = [f"《{self.project.title}》", ""]
        if self.project.premise:
            lines.extend([self.project.premise, ""])
        for record in rounds:
            chapter_title = str(record.get("chapter_title") or "").strip()
            heading = f"第 {record['number']} 章" + (f" {chapter_title}" if chapter_title else "")
            lines.extend([heading, "", (record.get("prose") or "").strip(), ""])
        return "\n".join(lines).rstrip() + "\n"

    def _write_novel(self, fmt: str, path: Path) -> Path:
        _atomic_write(path, self.render_novel(fmt))
        return path

    def export_novel(self, fmt: str | None = None, out_path: str | Path | None = None) -> Path:
        if fmt is not None:
            fmt = fmt.lower()
            if fmt not in ("md", "txt"):
                raise EngineError("导出格式只支持 md 或 txt")
        if out_path is not None:
            target = Path(out_path)
            if not target.is_absolute():
                target = Path.cwd() / target
            fmt = fmt or (target.suffix.lstrip(".").lower() or "md")
            if fmt not in ("md", "txt"):
                raise EngineError("导出文件后缀只支持 .md 或 .txt")
        else:
            fmt = fmt or "md"
            target = self.project_dir / ("novel.txt" if fmt == "txt" else "novel.md")
        self._write_novel(fmt, target)
        return target


def reset_project(project_dir: str | Path) -> Path | None:
    """Archive runtime files (never delete them). Returns archive directory or None."""
    root = Path(project_dir).resolve()
    if not root.is_dir():
        raise ConfigError(f"项目目录不存在：{root}")
    existing = [root / name for name in RUNTIME_FILES if (root / name).exists()]
    if not existing:
        return None
    archive_root = root / "archive"
    stamp = datetime.now().strftime("run-%Y%m%d-%H%M%S")
    archive = archive_root / stamp
    suffix = 2
    while archive.exists():
        archive = archive_root / f"{stamp}-{suffix}"
        suffix += 1
    archive.mkdir(parents=True, exist_ok=False)
    for path in existing:
        shutil.move(str(path), str(archive / path.name))
    return archive
