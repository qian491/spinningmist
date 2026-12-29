"""Server-side automatic continuation with explicit brake points.

The desktop ``/write`` page can already queue one manual generation.  This
manager adds a bounded automatic run with *brakes*:

* a brake after every ``brake_every`` completed rounds (default: every round)
  which pauses and waits for an explicit Resume;
* hard ceilings for rounds, newly generated characters and wall-clock minutes;
* manual Pause / Stop that let the in-flight round finish and save, then stop
  before the next model call;
* cooperation with the fair project lock: if another task is waiting for this
  project, auto-run yields instead of starving it.

It is coordinated by the same :class:`WorkbenchServer` that owns generation,
so every completed round still goes through the normal sandbox merge, memory
update, relation update and SSE stream.
"""
from __future__ import annotations

import copy
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from .config import ConfigError

ACTIVE_STATES = {"running", "waiting", "braking"}
DEFAULT_CONFIG = {"max_rounds": 3, "brake_every": 1, "max_chars": 3000, "max_minutes": 30}


def _int_in(value: Any, default: int, low: int, high: int, label: str) -> int:
    if value in (None, ""):
        return default
    if isinstance(value, bool):
        raise ConfigError(f"{label} 必须是整数")
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{label} 必须是整数") from exc
    if number < low or number > high:
        raise ConfigError(f"{label} 必须在 {low}–{high} 之间")
    return number


def parse_auto_config(payload: dict[str, Any]) -> dict[str, int]:
    raw = payload.get("config") if isinstance(payload.get("config"), dict) else payload
    config = {
        "max_rounds": _int_in(raw.get("max_rounds"), DEFAULT_CONFIG["max_rounds"], 1, 50, "最多推进轮数"),
        "brake_every": _int_in(raw.get("brake_every"), DEFAULT_CONFIG["brake_every"], 0, 20, "刹车间隔"),
        "max_chars": _int_in(raw.get("max_chars"), DEFAULT_CONFIG["max_chars"], 50, 200000, "字数额度"),
        "max_minutes": _int_in(raw.get("max_minutes"), DEFAULT_CONFIG["max_minutes"], 1, 1440, "时间额度"),
    }
    return config


@dataclass
class AutoRunState:
    project_id: str
    run_id: str
    config: dict[str, int]
    note: str = ""
    overrides: dict[str, Any] = field(default_factory=dict)
    relation_overrides: dict[str, Any] = field(default_factory=dict)
    relation_matrix: Any = None
    status: str = "running"
    reason: str = ""
    pending_action: str = ""
    started_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    completed_rounds: int = 0
    chars_added: int = 0
    chapters_added: int = 0
    forks_added: int = 0
    brake_count: int = 0
    current_job_id: str | None = None
    current_round: int | None = None
    last_round: int | None = None
    last_action: dict[str, Any] | None = None
    last_error: str = ""

    def public(self) -> dict[str, Any]:
        now = time.time()
        return {
            "project_id": self.project_id,
            "run_id": self.run_id,
            "status": self.status,
            "reason": self.reason,
            "pending_action": self.pending_action,
            "config": copy.deepcopy(self.config),
            "note": self.note,
            "started_at": self.started_at,
            "updated_at": self.updated_at,
            "finished_at": self.finished_at,
            "elapsed_seconds": round(max(0.0, (self.finished_at or now) - self.started_at), 2),
            "completed_rounds": self.completed_rounds,
            "chars_added": self.chars_added,
            "chapters_added": self.chapters_added,
            "forks_added": self.forks_added,
            "brake_count": self.brake_count,
            "current_job_id": self.current_job_id,
            "current_round": self.current_round,
            "last_round": self.last_round,
            "last_action": copy.deepcopy(self.last_action) if isinstance(self.last_action, dict) else None,
            "last_error": self.last_error,
            "active": self.status in ACTIVE_STATES or self.status == "paused",
        }


class AutoRunManager:
    """One auto-run per project, run in a daemon thread beside normal jobs."""

    def __init__(self, server: Any):
        self.server = server
        self._lock = threading.RLock()
        self._states: dict[str, AutoRunState] = {}
        self._tokens: dict[str, str] = {}

    # ---- snapshots / control ------------------------------------------------
    def snapshot(self, pid: str) -> dict[str, Any]:
        with self._lock:
            state = self._states.get(pid)
            if state is None:
                return {
                    "project_id": pid, "run_id": None, "status": "idle", "reason": "",
                    "pending_action": "", "config": None, "note": "",
                    "started_at": None, "updated_at": None, "finished_at": None,
                    "elapsed_seconds": 0.0, "completed_rounds": 0, "chars_added": 0,
                    "chapters_added": 0, "forks_added": 0, "brake_count": 0,
                    "current_job_id": None, "current_round": None, "last_round": None,
                    "last_action": None, "last_error": "", "active": False,
                }
            return state.public()

    def api_payload(self, pid: str) -> dict[str, Any]:
        snap = self.snapshot(pid)
        snap["defaults"] = dict(DEFAULT_CONFIG)
        snap["resources"] = self.server.resources.snapshot() if hasattr(self.server, "resources") else {"resources": [], "active_count": 0, "waiting": 0}
        return snap

    def _finish_locked(self, state: AutoRunState, status: str, reason: str, error: str = "") -> None:
        state.status = status
        state.reason = reason
        state.pending_action = ""
        state.finished_at = time.time()
        state.updated_at = state.finished_at
        state.current_job_id = None
        state.current_round = None
        if error:
            state.last_error = error

    def _spawn(self, pid: str, token: str) -> None:
        threading.Thread(target=self._worker, args=(pid, token), name=f"llama-ccp-autorun-{pid}", daemon=True).start()

    def start(self, pid: str, payload: dict[str, Any]) -> dict[str, Any]:
        if pid not in self.server.registry:
            raise ConfigError("项目不存在")
        config = parse_auto_config(payload)
        note = str(payload.get("note") or "").strip()
        if len(note) > 2000:
            raise ConfigError("自动推进的导演指示过长（最多 2000 字符）")
        overrides = payload.get("overrides") if isinstance(payload.get("overrides"), dict) else {}
        relation_overrides = payload.get("relation_overrides") if isinstance(payload.get("relation_overrides"), dict) else {}
        relation_matrix = payload.get("relation_matrix")
        with self._lock:
            old = self._states.get(pid)
            if old is not None and (old.status in ACTIVE_STATES or old.status == "paused"):
                raise ConfigError("该项目的自动推进已在进行或停在刹车点；请先继续或停止它")
            now = time.time()
            state = AutoRunState(
                project_id=pid, run_id=uuid.uuid4().hex[:12], config=config,
                note=note, overrides=copy.deepcopy(overrides),
                relation_overrides=copy.deepcopy(relation_overrides), relation_matrix=copy.deepcopy(relation_matrix),
                status="running", reason="自动推进已启动，将在每个刹车点等你确认。",
                started_at=now, updated_at=now,
            )
            self._states[pid] = state
            token = state.run_id
            self._tokens[pid] = token
        self._spawn(pid, token)
        return self.api_payload(pid)

    def pause(self, pid: str) -> dict[str, Any]:
        queued_job_id: str | None = None
        with self._lock:
            state = self._states.get(pid)
            if state is None or state.status in ("idle", "completed", "stopped", "error"):
                raise ConfigError("当前没有正在运行的自动推进")
            if state.status == "paused":
                return self.api_payload(pid)
            if state.pending_action != "stop":
                state.pending_action = "pause"
                state.status = "braking"
                state.reason = "刹车中：本轮保存后停车，不再发起下一轮。"
                state.updated_at = time.time()
            current = state.current_job_id
            queued_job_id = current if current and getattr(self.server.jobs.get(current), "queued", False) else None
        if queued_job_id:
            self.server.cancel_queued_job(pid, queued_job_id, "自动推进已踩刹车：撤回尚未开始的排队任务")
        return self.api_payload(pid)

    def stop(self, pid: str) -> dict[str, Any]:
        queued_job_id: str | None = None
        with self._lock:
            state = self._states.get(pid)
            if state is None:
                return self.api_payload(pid)
            if state.status in ACTIVE_STATES:
                state.pending_action = "stop"
                state.status = "braking"
                state.reason = "停止中：正在等待本轮收尾（已生成内容会保存），不会再发起下一轮。"
                state.updated_at = time.time()
                current = state.current_job_id
                queued_job_id = current if current and getattr(self.server.jobs.get(current), "queued", False) else None
            elif state.status == "paused":
                self._finish_locked(state, "stopped", "已停止自动推进；已完成的内容已保存。")
            else:
                return self.api_payload(pid)
        if queued_job_id:
            self.server.cancel_queued_job(pid, queued_job_id, "自动推进已停止：撤回尚未开始的排队任务")
        return self.api_payload(pid)

    def resume(self, pid: str) -> dict[str, Any]:
        with self._lock:
            state = self._states.get(pid)
            if state is None or state.status != "paused":
                raise ConfigError("当前不在刹车暂停状态，无需继续")
            state.status = "running"
            state.pending_action = ""
            state.reason = "已放行，从刹车点继续自动推进。"
            state.finished_at = None
            state.updated_at = time.time()
            token = state.run_id
            self._tokens[pid] = token
        self._spawn(pid, token)
        return self.api_payload(pid)

    # ---- worker ------------------------------------------------------------
    def _limits_reason(self, state: AutoRunState) -> str | None:
        cfg = state.config
        if state.completed_rounds >= cfg["max_rounds"]:
            return f"达到安全上限：已完成 {state.completed_rounds}/{cfg['max_rounds']} 轮，自动收车。"
        if state.chars_added >= cfg["max_chars"]:
            return f"达到安全上限：本轮累计新写 {state.chars_added} 字（额度 {cfg['max_chars']}），自动收车。"
        elapsed_min = (time.time() - state.started_at) / 60.0
        if elapsed_min >= cfg["max_minutes"]:
            return f"达到安全上限：自动推进已运行 {elapsed_min:.1f} 分钟（额度 {cfg['max_minutes']}），自动收车。"
        return None

    def _worker(self, pid: str, token: str) -> None:
        while True:
            with self._lock:
                state = self._states.get(pid)
                if state is None or self._tokens.get(pid) != token or state.status not in ("running", "waiting"):
                    return
                limit = self._limits_reason(state)
                if limit:
                    self._finish_locked(state, "completed", limit)
                    return
                note = state.note
                overrides = copy.deepcopy(state.overrides)
                relation_overrides = copy.deepcopy(state.relation_overrides)
                relation_matrix = copy.deepcopy(state.relation_matrix)
            try:
                job = self.server.start_generation(pid, note, overrides, relation_overrides, relation_matrix)
            except Exception as exc:
                with self._lock:
                    state = self._states.get(pid)
                    if state is not None and self._tokens.get(pid) == token and state.status in ("running", "waiting", "braking"):
                        self._finish_locked(state, "error", f"自动刹车：无法发起下一轮：{exc}", error=str(exc))
                return
            with self._lock:
                state = self._states.get(pid)
                if state is None or self._tokens.get(pid) != token:
                    return
                state.current_job_id = job.id
                state.current_round = job.number or None
                # A pause/stop may have arrived between the launch decision and
                # this assignment.  Keep the braking state for the in-flight job.
                if state.status not in ("braking",):
                    state.status = "waiting" if job.queued else "running"
                state.updated_at = time.time()
            with job.cond:
                while not job.done:
                    job.cond.wait(timeout=0.25)
            last = dict(job.events[-1]) if job.events else {"type": "error", "message": "生成任务没有返回事件"}
            event_type = str(last.get("type") or "error")
            with self._lock:
                state = self._states.get(pid)
                if state is None or self._tokens.get(pid) != token:
                    return
                state.current_job_id = None
                state.current_round = None
                state.updated_at = time.time()
                if event_type == "cancelled":
                    if state.pending_action == "stop":
                        self._finish_locked(state, "stopped", "已按停止请求撤回排队中的任务，不再推进。")
                    elif state.pending_action == "pause":
                        state.status = "paused"
                        state.pending_action = ""
                        state.brake_count += 1
                        state.updated_at = time.time()
                        state.reason = "已在任务开始前刹车，等待你确认后继续。"
                    else:
                        self._finish_locked(state, "stopped", "排队任务已撤回。")
                    return
                if event_type != "done":
                    message = str(last.get("message") or "生成失败")
                    self._finish_locked(state, "error", f"自动刹车：本轮生成出错，已停止：{message}", error=message)
                    return
                action = last.get("action") if isinstance(last.get("action"), dict) else {}
                state.completed_rounds += 1
                state.chars_added += int(action.get("chars_added") or 0)
                if last.get("fork"):
                    state.forks_added += 1
                else:
                    state.chapters_added += 1
                state.last_round = int(last.get("number") or action.get("number") or 0) or None
                state.last_action = {
                    "kind": action.get("kind") or ("fork" if last.get("fork") else "chapter"),
                    "number": state.last_round,
                    "fork": bool(last.get("fork")),
                    "chars_added": int(action.get("chars_added") or 0),
                    "chars_total": int(action.get("chars_total") or 0),
                    "target_chars": int(action.get("target_chars") or 0),
                    "complete": bool(action.get("complete")),
                }
                state.last_error = ""
                # The deferred archive can execute inside the generation worker
                # before this wake-up; never chase a project that has left the registry.
                deferred = last.get("deferred") if isinstance(last.get("deferred"), dict) else {}
                if deferred.get("archive") or pid not in self.server.registry:
                    self._finish_locked(state, "completed", "项目已按归档队列归档，自动推进结束。")
                    return
                if state.pending_action == "stop":
                    self._finish_locked(state, "stopped", "已按停止请求刹车：本轮已保存，不再继续下一轮。")
                    return
                if state.pending_action == "pause":
                    state.status = "paused"
                    state.pending_action = ""
                    state.brake_count += 1
                    state.reason = "手动刹车：本轮已保存，等待你确认后继续。"
                    return
                limit = self._limits_reason(state)
                if limit:
                    self._finish_locked(state, "completed", limit)
                    return
                lock = self.server.project_locks.get(pid)
                waiting = int(getattr(lock, "waiting", 0) or 0)
                if waiting > 0:
                    state.status = "paused"
                    state.brake_count += 1
                    state.reason = f"资源礼让刹车：检测到 {waiting} 个其他任务在等待本项目，先让路；它们结束后点“继续”再放行。"
                    return
                brake_every = int(state.config.get("brake_every") or 0)
                if brake_every > 0 and state.completed_rounds % brake_every == 0:
                    state.status = "paused"
                    state.brake_count += 1
                    elapsed_sec = max(0.0, time.time() - state.started_at)
                    reason = (
                        f"到达刹车点：已自动推进 {state.completed_rounds} 轮，"
                        f"新写 {state.chars_added} 字 / {state.chapters_added} 章 / {state.forks_added} 次分叉，"
                        f"用时 {elapsed_sec:.1f} 秒。检查正文后再点“继续”放行。"
                    )
                    state.reason = reason
                    state.updated_at = time.time()
                    return
                state.status = "running"
                state.updated_at = time.time()
