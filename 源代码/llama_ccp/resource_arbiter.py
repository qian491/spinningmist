"""Fair resource scheduling for a single desktop workbench.

The application has several independent producers: chapter generation, comic
scripts/storyboards, translations, review models and image prompts.  They can
all reach the *same* local llama.cpp server.  A server started with
``--parallel 1`` only has one decode slot, so blindly firing concurrent requests
turns a throughput problem into timeouts, queue thrash and 503s.

This module deliberately contains no FastAPI/HTTP/pydantic dependencies.  It is
small enough to unit-test directly and is used from both the engine and the web
workbench:

* :class:`ResourceArbiter` is a capacity-aware FIFO gate.  A caller waits for a
  named resource, receives a :class:`ResourceLease`, and releases it even when
  the model call raises.  Waiters never starve behind newer arrivals.
* :class:`FairLock` is a tiny cross-thread FIFO mutex with the same surface as
  ``threading.Lock`` for the small subset used by the workbench.  Cross-thread
  release matters because a chapter starts on an HTTP thread and finishes on
  its background worker.
"""
from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any, Callable


class ResourceBusyTimeout(RuntimeError):
    """Raised when a caller gives up waiting for a named resource."""


class FairLock:
    """A non-reentrant cross-thread mutex that wakes waiters in FIFO order.

    It supports ``acquire(blocking=True, timeout=-1)``, ``acquire(False)``,
    ``release()``, ``locked()`` and the context-manager protocol, matching the
    subset of :class:`threading.Lock` used by the workbench.  Release is
    intentionally not owner-checked: generation snapshots are taken on the HTTP
    thread and their worker threads perform the final release.
    """

    def __init__(self) -> None:
        self._condition = threading.Condition(threading.Lock())
        self._locked = False
        self._waiters: deque[object] = deque()

    def locked(self) -> bool:
        with self._condition:
            return self._locked

    @property
    def waiting(self) -> int:
        with self._condition:
            return len(self._waiters)

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        with self._condition:
            if not self._locked and not self._waiters:
                self._locked = True
                return True
            if not blocking or timeout == 0:
                return False
            waiter = object()
            self._waiters.append(waiter)
            deadline = None if timeout is None or timeout < 0 else time.monotonic() + float(timeout)
            try:
                while True:
                    if not self._locked and self._waiters and self._waiters[0] is waiter:
                        self._waiters.popleft()
                        self._locked = True
                        return True
                    if deadline is not None:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            return False
                        self._condition.wait(remaining)
                    else:
                        self._condition.wait()
            finally:
                # Timeout/cancellation: forget our reservation and let the next
                # waiter become eligible immediately.
                if waiter in self._waiters:
                    try:
                        self._waiters.remove(waiter)
                    except ValueError:
                        pass
                    self._condition.notify_all()

    def release(self) -> None:
        with self._condition:
            if not self._locked:
                raise RuntimeError("release unlocked fair lock")
            self._locked = False
            self._condition.notify_all()

    def __enter__(self) -> "FairLock":
        self.acquire()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()


@dataclass
class ResourceLease:
    """A held slot for one named resource.  Release is idempotent."""

    arbiter: "ResourceArbiter"
    resource: str
    token: int
    owner: str
    label: str
    acquired_at: float = field(default_factory=time.time)
    _released: bool = False

    @property
    def held_seconds(self) -> float:
        return max(0.0, time.time() - self.acquired_at)

    def release(self) -> None:
        if self._released:
            return
        self._released = True
        self.arbiter._release(self.resource, self.token)

    def __enter__(self) -> "ResourceLease":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()


@dataclass
class _Spec:
    capacity: int = 1
    label: str = ""
    configured_at: float = field(default_factory=time.time)


class ResourceArbiter:
    """Capacity-aware, FIFO acquisition of named shared resources."""

    def __init__(self) -> None:
        self._condition = threading.Condition(threading.RLock())
        self._specs: dict[str, _Spec] = {}
        self._active: dict[str, dict[int, ResourceLease]] = defaultdict(dict)
        self._queues: dict[str, deque[dict[str, Any]]] = defaultdict(deque)
        self._next_token = 1

    def configure(self, resource: str, *, capacity: int = 1, label: str = "") -> None:
        capacity = int(capacity)
        if capacity < 1:
            raise ValueError("resource capacity must be >= 1")
        with self._condition:
            spec = self._specs.get(resource)
            if spec is None:
                self._specs[resource] = _Spec(capacity=capacity, label=label or resource)
            else:
                if spec.capacity != capacity:
                    spec.capacity = capacity
                if label:
                    spec.label = label
                spec.configured_at = time.time()
            self._condition.notify_all()

    def _info_locked(self, resource: str, now: float, limit: int = 48) -> dict[str, Any]:
        spec = self._specs.get(resource) or _Spec()
        active = [lease for lease in self._active.get(resource, {}).values()]
        queue = self._queues.get(resource, deque())
        return {
            "name": resource,
            "label": spec.label or resource,
            "capacity": spec.capacity,
            "active_count": len(active),
            "waiting": len(queue),
            "active": [
                {"owner": lease.owner, "label": lease.label, "held_seconds": round(max(0.0, now - lease.acquired_at), 2)}
                for lease in active[:limit]
            ],
            "queued": [
                {"ticket": item["ticket"], "owner": item["owner"], "label": item["label"], "queued_seconds": round(max(0.0, now - item["enqueued_at"]), 2)}
                for item in list(queue)[:limit]
            ],
        }

    def acquire(
        self,
        resource: str,
        *,
        owner: str,
        label: str = "",
        timeout: float | None = None,
        capacity: int = 1,
        on_wait: Callable[[dict[str, Any]], None] | None = None,
    ) -> ResourceLease:
        """Acquire one slot; wait in FIFO order and return a lease.

        ``on_wait`` (if supplied) is called once, outside the internal lock,
        after the caller had to queue.  Its argument is a snapshot containing
        ``position``, ``active_count``, ``capacity`` and ``label``.
        """
        if timeout is not None and timeout < 0:
            timeout = None
        with self._condition:
            spec = self._specs.get(resource)
            if spec is None:
                spec = _Spec(capacity=max(1, int(capacity)), label=label or resource)
                self._specs[resource] = spec
            elif label and spec.label == resource:
                spec.label = label
            token = self._next_token
            self._next_token += 1
            now = time.time()
            waiter = {
                "ticket": token,
                "owner": owner,
                "label": label or owner,
                "enqueued_at": now,
            }
            queue = self._queues[resource]
            immediately = not spec.capacity or (not self._active.get(resource) and not queue and spec.capacity >= 1)
            queue.append(waiter)
            snapshot = self._info_locked(resource, now)
            snapshot["position"] = snapshot["waiting"]

        if on_wait is not None and not immediately:
            try:
                on_wait(snapshot)
            except Exception:
                pass

        deadline = None if timeout is None else time.monotonic() + float(timeout)
        with self._condition:
            try:
                while True:
                    queue = self._queues[resource]
                    spec = self._specs[resource]
                    if queue and queue[0]["ticket"] == token and len(self._active.get(resource, {})) < spec.capacity:
                        queue.popleft()
                        lease = ResourceLease(
                            arbiter=self,
                            resource=resource,
                            token=token,
                            owner=owner,
                            label=label or owner,
                        )
                        self._active.setdefault(resource, {})[token] = lease
                        return lease
                    if deadline is not None:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise ResourceBusyTimeout(
                                f"等待共享资源超时（{spec.label or resource}，前面 {len(queue) - 1 if waiter in queue else len(queue)} 个任务）"
                            )
                        self._condition.wait(remaining)
                    else:
                        self._condition.wait()
            finally:
                queue = self._queues.get(resource)
                if queue is not None and waiter in queue:
                    try:
                        queue.remove(waiter)
                    except ValueError:
                        pass
                self._condition.notify_all()

    def _release(self, resource: str, token: int) -> None:
        with self._condition:
            leases = self._active.get(resource)
            if not leases or token not in leases:
                return
            leases.pop(token, None)
            self._condition.notify_all()

    def snapshot(self, *, limit: int = 48) -> dict[str, Any]:
        """Return a JSON-safe view of active leases and wait queues."""
        now = time.time()
        with self._condition:
            names = sorted(set(self._specs) | set(self._active) | set(self._queues))
            resources = [self._info_locked(name, now, limit=limit) for name in names]
        return {
            "resources": resources,
            "active_count": sum(item["active_count"] for item in resources),
            "waiting": sum(item["waiting"] for item in resources),
            "updated_at": now,
        }
