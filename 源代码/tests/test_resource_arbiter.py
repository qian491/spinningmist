"""Tests for the fair shared-model gate and project lock queueing."""

from __future__ import annotations

import json
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path

from llama_ccp.config import load_project
from llama_ccp.engine import NovelEngine
from llama_ccp.resource_arbiter import FairLock, ResourceArbiter, ResourceBusyTimeout
from tests.test_llama_ccp import FakeEmbedding, FakeLLM

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "mist_harbor"


class ResourceArbiterUnitTests(unittest.TestCase):
    def test_fair_lock_wakes_waiters_in_arrival_order(self):
        lock = FairLock()
        lock.acquire()
        order: list[str] = []

        def worker(name: str) -> None:
            lock.acquire()
            order.append(name)
            time.sleep(0.02)
            lock.release()

        first = threading.Thread(target=worker, args=("first",))
        first.start()
        deadline = time.monotonic() + 2
        while lock.waiting < 1 and time.monotonic() < deadline:
            time.sleep(0.005)
        second = threading.Thread(target=worker, args=("second",))
        second.start()
        while lock.waiting < 2 and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertEqual(lock.waiting, 2)
        lock.release()
        first.join(2)
        second.join(2)
        self.assertEqual(order, ["first", "second"])
        self.assertFalse(lock.locked())

    def test_capacity_fifo_snapshot_timeout_and_release_on_error(self):
        arbiter = ResourceArbiter()
        arbiter.configure("llm:local:test", capacity=1, label="本地模型 · test")
        held = arbiter.acquire("llm:local:test", owner="first")
        snap = arbiter.snapshot()
        self.assertEqual(snap["active_count"], 1)
        self.assertEqual(snap["resources"][0]["active"][0]["owner"], "first")

        with self.assertRaises(ResourceBusyTimeout):
            arbiter.acquire("llm:local:test", owner="timeout", timeout=0.04)
        self.assertEqual(arbiter.snapshot()["waiting"], 0, "timed out waiter must leave the queue")

        moments: list[tuple[str, str]] = []
        queued: dict[str, threading.Event] = {"second": threading.Event(), "third": threading.Event()}
        held_go = {"second": threading.Event(), "third": threading.Event()}
        warnings: dict[str, dict] = {}

        def worker(name: str, pause: float) -> None:
            lease = arbiter.acquire("llm:local:test", owner=name, label=name, on_wait=lambda info: warnings.setdefault(name, info))
            queued[name].set()
            moments.append((name, "acquired"))
            held_go[name].wait(2)
            time.sleep(pause)
            moments.append((name, "released"))
            lease.release()

        second = threading.Thread(target=worker, args=("second", 0.06))
        second.start()
        deadline = time.monotonic() + 2
        while arbiter.snapshot()["waiting"] < 1 and time.monotonic() < deadline:
            time.sleep(0.005)
        third = threading.Thread(target=worker, args=("third", 0.02))
        third.start()
        while arbiter.snapshot()["waiting"] < 2 and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertEqual(warnings["second"]["position"], 1)
        self.assertEqual(warnings["third"]["position"], 2)
        self.assertFalse(queued["second"].is_set())
        held.release()
        self.assertTrue(queued["second"].wait(2))
        self.assertFalse(queued["third"].is_set(), "third must wait for second, not start in parallel")
        snapshot = arbiter.snapshot()
        self.assertEqual(snapshot["resources"][0]["active"][0]["owner"], "second")
        held_go["second"].set()
        self.assertTrue(queued["third"].wait(2))
        held_go["third"].set()
        second.join(2)
        third.join(2)
        self.assertEqual([name for name, state in moments if state == "acquired"], ["second", "third"])
        self.assertEqual(moments[-1], ("third", "released"))
        self.assertEqual(arbiter.snapshot()["active_count"], 0)
        self.assertEqual(arbiter.snapshot()["waiting"], 0)

        # A lease is released even when the guarded work raises.
        with self.assertRaises(RuntimeError):
            with arbiter.acquire("llm:local:test", owner="failing"):
                raise RuntimeError("boom")
        self.assertEqual(arbiter.snapshot()["active_count"], 0)


class BlockingLocalClient:
    """A real-endpoint-shaped client so NovelEngine activates its resource gate."""

    def __init__(self):
        self.base_url = "http://127.0.0.1:18090/v1"
        self.cfg = {
            "model": "local-test", "mode": "chat", "server": {"parallel": 1},
            "temperature": 0.7, "max_tokens": {"director": 420}, "timeout_seconds": 30,
        }
        self.last_metrics = {}
        self.entered = threading.Event()
        self.gate = threading.Event()
        self.calls = 0
        self._lock = threading.Lock()

    def chat(self, messages, *, purpose, **kwargs):
        with self._lock:
            self.calls += 1
        self.entered.set()
        self.gate.wait(timeout=5)
        self.last_metrics = {"completion_tokens": 2}
        return "一段用于测试的模型输出"


class BlockingEmbeddingClient:
    def __init__(self):
        self.base_url = "http://127.0.0.1:18092/v1"
        self.cfg = {"model": "embed-test"}
        self.model_name = "embed-test"
        self.last_metrics = {}
        self.entered = threading.Event()
        self.gate = threading.Event()
        self.calls = 0

    def embed(self, texts):
        self.calls += 1
        self.entered.set()
        self.gate.wait(timeout=5)
        self.last_metrics = {"prompt_tokens": len(texts)}
        return [[0.1, 0.2] for _ in texts]


class EngineResourceGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.project = Path(self.tmp.name) / "demo"
        shutil.copytree(EXAMPLE, self.project)
        self.arbiter = ResourceArbiter()
        self.client = BlockingLocalClient()
        self.engine = NovelEngine(
            self.project, llm=self.client, embedding_client=FakeEmbedding(),
            resource_arbiter=self.arbiter, resource_owner="章节 demo",
        )

    def tearDown(self):
        self.client.gate.set()
        self.tmp.cleanup()

    def test_two_model_calls_on_single_local_slot_queue_in_fifo_order(self):
        results: dict[str, str] = {}

        def first() -> None:
            results["first"] = self.engine._call("director", "system", "first")

        t1 = threading.Thread(target=first)
        t1.start()
        self.assertTrue(self.client.entered.wait(2))
        self.assertEqual(self.arbiter.snapshot()["active_count"], 1)

        progress: list[str] = []
        waiter = NovelEngine(
            self.project, llm=self.client, embedding_client=FakeEmbedding(),
            resource_arbiter=self.arbiter, resource_owner="短剧 demo",
            progress=progress.append,
        )
        t2_result: dict[str, str] = {}

        def second() -> None:
            t2_result["value"] = waiter._call("comic", "system", "second")

        t2 = threading.Thread(target=second)
        t2.start()
        deadline = time.monotonic() + 2
        while self.arbiter.snapshot()["waiting"] < 1 and time.monotonic() < deadline:
            time.sleep(0.005)
        snapshot = self.arbiter.snapshot()
        self.assertEqual(snapshot["active_count"], 1)
        self.assertEqual(snapshot["waiting"], 1)
        self.assertEqual(snapshot["resources"][0]["capacity"], 1)
        self.assertEqual(snapshot["resources"][0]["queued"][0]["owner"], "短剧 demo")
        self.assertEqual(self.client.calls, 1, "second model call must not reach the single local slot yet")
        self.assertTrue(any("共享模型闸门" in line and "FIFO" in line for line in progress), progress)

        self.client.gate.set()
        t1.join(3)
        t2.join(3)
        self.assertEqual(self.client.calls, 2)
        self.assertIn("first", results)
        self.assertIn("value", t2_result)
        self.assertEqual(self.arbiter.snapshot()["active_count"], 0)
        self.assertEqual(self.arbiter.snapshot()["waiting"], 0)

    def test_embedding_server_single_slot_is_also_shared_fairly(self):
        embedder = BlockingEmbeddingClient()
        engine = NovelEngine(
            self.project, llm=self.client, embedding_client=embedder,
            resource_arbiter=self.arbiter, resource_owner="记忆索引",
        )
        results: list[list[list[float]]] = []

        def embed() -> None:
            results.append(engine._embed(["测试片段"], purpose="embedding", label="写入记忆"))

        first = threading.Thread(target=embed)
        first.start()
        self.assertTrue(embedder.entered.wait(2))
        second = threading.Thread(target=embed)
        second.start()
        deadline = time.monotonic() + 2
        while self.arbiter.snapshot()["waiting"] < 1 and time.monotonic() < deadline:
            time.sleep(0.005)
        snap = self.arbiter.snapshot()
        embed_resource = next(item for item in snap["resources"] if item["name"].startswith("embedding:"))
        self.assertEqual(embed_resource["capacity"], 1)
        self.assertEqual(embed_resource["active_count"], 1)
        self.assertEqual(embed_resource["waiting"], 1)
        self.assertEqual(embedder.calls, 1)
        embedder.gate.set()
        first.join(3)
        second.join(3)
        self.assertEqual(embedder.calls, 2)
        self.assertEqual(len(results), 2)
        self.assertEqual(self.arbiter.snapshot()["active_count"], 0)
        self.assertEqual(self.arbiter.snapshot()["waiting"], 0)


class ProjectLockQueueTests(unittest.TestCase):
    """A comic request arriving while a chapter is generating waits instead of failing."""

    def setUp(self):
        from tests.test_concurrent import GatedLLM
        from llama_ccp.web import WorkbenchServer

        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.project = root / "projects" / "demo"
        self.project.parent.mkdir(parents=True)
        shutil.copytree(EXAMPLE, self.project)
        settings = json.loads((self.project / "settings.json").read_text(encoding="utf-8"))
        settings.setdefault("generation", {}).update({"chapter_target_chars": 50, "actors_per_round": 4})
        (self.project / "settings.json").write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        chars = load_project(self.project)[1]
        self.llm = GatedLLM(chars)
        self.server = WorkbenchServer(
            "127.0.0.1", 0, root=root,
            llm_factory=lambda project_dir, settings: self.llm,
            embedding_factory=lambda project_dir, settings: FakeEmbedding(),
        )
        self.server_thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.server_thread.start()

    def tearDown(self):
        self.llm.disarm()
        self.server.shutdown()
        self.server.server_close()
        self.server_thread.join(3)
        self.tmp.cleanup()

    def _wait_job(self, job, timeout=15):
        with job.cond:
            limit = time.monotonic() + timeout
            while not job.done and time.monotonic() < limit:
                job.cond.wait(timeout=0.1)
        self.assertTrue(job.done)
        return job.events[-1]

    def test_comic_pipeline_waits_for_generation_then_runs(self):
        first = self.server.start_generation("demo", "第一章", {}, {})
        self.assertEqual(self._wait_job(first)["type"], "done", "pre-generation should finish")

        self.llm.arm(1)
        generation = self.server.start_generation("demo", "并发第二章", {}, {})
        self.assertTrue(self.llm.started.wait(10))
        comic_result: dict[str, object] = {}

        def run_comic() -> None:
            try:
                comic_result["script"] = self.server.comic_generate_script("demo", {"custom_title": "雾港试稿"})
            except Exception as exc:  # pragma: no cover - assertion below reports it
                comic_result["error"] = exc

        comic_thread = threading.Thread(target=run_comic)
        comic_thread.start()
        deadline = time.monotonic() + 3
        while self.server.project_locks["demo"].waiting < 1 and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertGreaterEqual(self.server.project_locks["demo"].waiting, 1, "comic request should queue for the project lock")
        self.assertTrue(comic_thread.is_alive(), "comic must wait, not fail immediately")
        self.assertNotIn("script", comic_result)

        self.llm.disarm()
        self.assertEqual(self._wait_job(generation)["type"], "done")
        comic_thread.join(15)
        self.assertNotIn("error", comic_result, comic_result.get("error"))
        self.assertIn("script", comic_result)
        self.assertTrue(any(call["purpose"] == "comic" for call in self.llm.calls))


if __name__ == "__main__":
    unittest.main(verbosity=2)
