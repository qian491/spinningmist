"""Auto progress brakes: checkpoint pause/resume, hard budgets, errors and yielding."""

from __future__ import annotations

import json
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path

from llama_ccp.auto_run import DEFAULT_CONFIG, parse_auto_config
from llama_ccp.config import ConfigError, load_project
from llama_ccp.web import WorkbenchServer
from tests.test_llama_ccp import FakeEmbedding, FakeLLM

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "mist_harbor"


class AutoRunConfigTests(unittest.TestCase):
    def test_defaults_and_bounds(self):
        self.assertEqual(parse_auto_config({}), DEFAULT_CONFIG)
        self.assertEqual(parse_auto_config({"max_rounds": "4", "brake_every": "2", "max_chars": "88", "max_minutes": "3"}), {"max_rounds": 4, "brake_every": 2, "max_chars": 88, "max_minutes": 3})
        for payload in (
            {"max_rounds": 0}, {"max_rounds": 51}, {"brake_every": 21}, {"max_chars": 49}, {"max_minutes": 0}, {"max_rounds": True},
        ):
            with self.subTest(payload=payload), self.assertRaises(ConfigError):
                parse_auto_config(payload)


class AutoRunWebTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.project = self.root / "projects" / "demo"
        self.project.parent.mkdir(parents=True)
        shutil.copytree(EXAMPLE, self.project)
        settings = json.loads((self.project / "settings.json").read_text(encoding="utf-8"))
        settings.setdefault("generation", {}).update({"chapter_target_chars": 50, "actors_per_round": 4})
        (self.project / "settings.json").write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        self.llm = FakeLLM(load_project(self.project)[1])
        self.server = WorkbenchServer(
            "127.0.0.1", 0, root=self.root,
            llm_factory=lambda project_dir, settings: self.llm,
            embedding_factory=lambda project_dir, settings: FakeEmbedding(),
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        try:
            self.server.auto_run.stop("demo")
        except Exception:
            pass
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(4)
        self.tmp.cleanup()

    def _wait(self, predicate, timeout=20):
        deadline = time.monotonic() + timeout
        last = None
        while time.monotonic() < deadline:
            last = self.server.auto_run.snapshot("demo")
            if predicate(last):
                return last
            time.sleep(0.03)
        self.fail(f"auto-run did not reach expected state: {last}")

    def test_brakes_at_checkpoint_and_waits_for_confirm_then_stops(self):
        started = self.server.auto_run.start("demo", {"max_rounds": 4, "brake_every": 1, "max_chars": 1000, "max_minutes": 30})
        self.assertEqual(started["status"], "running")
        paused = self._wait(lambda s: s["status"] == "paused")
        self.assertEqual(paused["completed_rounds"], 1)
        self.assertEqual(paused["chapters_added"], 1)
        self.assertGreaterEqual(paused["chars_added"], 50)
        self.assertEqual(paused["brake_count"], 1)
        self.assertIn("刹车点", paused["reason"])
        self.assertIsNone(paused["current_job_id"])
        self.assertEqual(len(self.server.project_detail("demo")["rounds"]), 1)
        # No timer or background loop may start round 2 without explicit Continue.
        time.sleep(0.35)
        self.assertEqual(self.server.auto_run.snapshot("demo")["completed_rounds"], 1)
        self.assertNotIn("demo", self.server.active_jobs)
        self.assertFalse(self.server.project_locks["demo"].locked())

        resumed = self.server.auto_run.resume("demo")
        self.assertEqual(resumed["status"], "running")
        second = self._wait(lambda s: s["status"] == "paused" and s["completed_rounds"] == 2)
        self.assertEqual(second["chapters_added"], 2)
        self.assertEqual(len(self.server.project_detail("demo")["rounds"]), 2)
        # Pausing again without a new run_id/token resets from pause state.
        self.assertEqual(self.server.auto_run.snapshot("demo")["run_id"], started["run_id"])

        stopped = self.server.auto_run.stop("demo")
        self.assertEqual(stopped["status"], "stopped")
        time.sleep(0.25)
        self.assertEqual(self.server.auto_run.snapshot("demo")["completed_rounds"], 2)
        self.assertNotIn("demo", self.server.active_jobs)

    def test_round_limit_and_character_budget_auto_stop(self):
        self.server.auto_run.start("demo", {"max_rounds": 3, "brake_every": 0, "max_chars": 1000, "max_minutes": 30})
        done = self._wait(lambda s: s["status"] == "completed")
        self.assertEqual(done["completed_rounds"], 3)
        self.assertEqual(done["brake_count"], 0, "brake_every=0 disables scheduled confirmations; hard limits still stop")
        self.assertIn("安全上限", done["reason"])
        self.assertIn("3/3", done["reason"])
        self.assertEqual(done["chars_added"], 54 * 3)

        # Character budget: two 54-char chapters exceed 60 and stop before round 3.
        self.server.auto_run.start("demo", {"max_rounds": 20, "brake_every": 0, "max_chars": 60, "max_minutes": 30})
        chars_done = self._wait(lambda s: s["status"] == "completed" and s["config"]["max_chars"] == 60)
        self.assertEqual(chars_done["completed_rounds"], 2)
        self.assertGreaterEqual(chars_done["chars_added"], 60)
        self.assertIn("新写", chars_done["reason"])
        self.assertNotIn("demo", self.server.active_jobs)

        # Clock budget is checked before starting another round: backdate the run and resume a brake.
        self.server.auto_run.start("demo", {"max_rounds": 20, "brake_every": 1, "max_chars": 100000, "max_minutes": 1})
        paused = self._wait(lambda s: s["status"] == "paused" and s["config"]["max_minutes"] == 1)
        self.server.auto_run._states["demo"].started_at = time.time() - 120
        self.server.auto_run.resume("demo")
        timed = self._wait(lambda s: s["status"] == "completed" and "分钟" in s["reason"])
        self.assertIn("安全上限", timed["reason"])

    def test_failed_generation_hits_error_brake_and_does_not_retry(self):
        self.llm.fail_purposes.add("director")
        self.server.auto_run.start("demo", {"max_rounds": 5, "brake_every": 0, "max_chars": 1000, "max_minutes": 30})
        failed = self._wait(lambda s: s["status"] == "error")
        self.assertEqual(failed["completed_rounds"], 0)
        self.assertIn("自动刹车", failed["reason"])
        self.assertIn("fake failure", failed["last_error"])
        calls = len(self.llm.calls)
        time.sleep(0.3)
        self.assertEqual(len(self.llm.calls), calls, "error brake must not spin or silently retry")
        self.assertNotIn("demo", self.server.active_jobs)
        self.assertFalse(self.server.project_locks["demo"].locked())

    def test_start_rejects_invalid_config_and_duplicate_run(self):
        self.server.auto_run.start("demo", {"max_rounds": 20, "brake_every": 1, "max_chars": 100000, "max_minutes": 30})
        self._wait(lambda s: s["status"] == "paused")
        with self.assertRaises(ConfigError):
            self.server.auto_run.start("demo", {"max_rounds": 3})
        self.server.auto_run.stop("demo")
        with self.assertRaises(ConfigError):
            self.server.auto_run.start("demo", {"max_rounds": 0})


class AutoRunRunningBrakeTests(unittest.TestCase):
    """Pause/stop pressed *during* a model call: save that round, never start the next."""

    def setUp(self):
        from tests.test_concurrent import GatedLLM

        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        project = root / "projects" / "demo"
        project.parent.mkdir(parents=True)
        shutil.copytree(EXAMPLE, project)
        settings = json.loads((project / "settings.json").read_text(encoding="utf-8"))
        settings.setdefault("generation", {}).update({"chapter_target_chars": 50, "actors_per_round": 4})
        (project / "settings.json").write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        self.llm = GatedLLM(load_project(project)[1])
        self.server = WorkbenchServer(
            "127.0.0.1", 0, root=root,
            llm_factory=lambda project_dir, settings: self.llm,
            embedding_factory=lambda project_dir, settings: FakeEmbedding(),
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.llm.disarm()
        try:
            self.server.auto_run.stop("demo")
        except Exception:
            pass
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(4)
        self.tmp.cleanup()

    def _wait(self, predicate, timeout=20):
        deadline = time.monotonic() + timeout
        last = None
        while time.monotonic() < deadline:
            last = self.server.auto_run.snapshot("demo")
            if predicate(last):
                return last
            time.sleep(0.03)
        self.fail(f"auto-run did not reach expected state: {last}")

    def test_pause_during_model_call_brakes_after_round_and_resume_works(self):
        self.llm.arm(1)
        self.server.auto_run.start("demo", {"max_rounds": 4, "brake_every": 0, "max_chars": 1000, "max_minutes": 30})
        self.assertTrue(self.llm.started.wait(10), "auto-run should be in the director call")
        self.assertEqual(self.server.auto_run.snapshot("demo")["status"], "running")
        braking = self.server.auto_run.pause("demo")
        self.assertEqual(braking["status"], "braking")
        self.assertIn("本轮保存后停车", braking["reason"])
        self.assertEqual(len(self.server.project_detail("demo")["rounds"]), 0, "the in-flight round must finish; no partial save")
        self.llm.disarm()
        paused = self._wait(lambda s: s["status"] == "paused")
        self.assertEqual(paused["completed_rounds"], 1)
        self.assertEqual(len(self.server.project_detail("demo")["rounds"]), 1)
        self.assertEqual(self.server.auto_run.stop("demo")["status"], "stopped")

    def test_stop_during_model_call_finishes_saved_round_then_stops(self):
        self.llm.arm(1)
        self.server.auto_run.start("demo", {"max_rounds": 4, "brake_every": 0, "max_chars": 1000, "max_minutes": 30})
        self.assertTrue(self.llm.started.wait(10))
        braking = self.server.auto_run.stop("demo")
        self.assertEqual(braking["status"], "braking")
        self.assertIn("停止中", braking["reason"])
        self.llm.disarm()
        stopped = self._wait(lambda s: s["status"] == "stopped")
        self.assertEqual(stopped["completed_rounds"], 1)
        self.assertEqual(len(self.server.project_detail("demo")["rounds"]), 1)
        time.sleep(0.3)
        self.assertEqual(self.server.auto_run.snapshot("demo")["completed_rounds"], 1)
        self.assertNotIn("demo", self.server.active_jobs)
        self.assertFalse(self.server.project_locks["demo"].locked())

    def test_resume_queues_behind_another_project_task_instead_of_dropping(self):
        # First round completes and hits the configured brake. While paused,
        # another project task takes the fair lock and a second waiter queues.
        # Resume must enter the project queue and start only after both finish.
        self.server.auto_run.start("demo", {"max_rounds": 4, "brake_every": 1, "max_chars": 1000, "max_minutes": 30})
        paused = self._wait(lambda s: s["status"] == "paused")
        self.assertEqual(paused["completed_rounds"], 1)
        lock = self.server.project_locks["demo"]
        lock.acquire()  # simulate another project task holding the lock
        waited: dict[str, object] = {}

        def queued_writer() -> None:
            try:
                # Put this caller into FairLock's waiter queue. It never runs until
                # the simulated holder releases the lock below.
                lock.acquire()
                waited["acquired"] = True
                lock.release()
            except Exception as exc:  # pragma: no cover
                waited["error"] = exc

        waiter = threading.Thread(target=queued_writer)
        waiter.start()
        deadline = time.monotonic() + 2
        while lock.waiting < 1 and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertEqual(lock.waiting, 1)
        self.server.auto_run.resume("demo")
        waiting = self._wait(lambda s: s["status"] == "waiting", timeout=5)
        self.assertTrue(waiting["current_job_id"], "auto-run should have a queued generation job")
        self.assertEqual(waiting["completed_rounds"], 1)
        lock.release()
        waiter.join(5)
        self.assertTrue(waited.get("acquired"))
        self.assertNotIn("error", waited)
        paused_again = self._wait(lambda s: s["status"] == "paused" and s["completed_rounds"] == 2, timeout=15)
        self.assertEqual(paused_again["brake_count"], 2)
        self.assertNotIn("demo", self.server.active_jobs)
        self.assertFalse(self.server.project_locks["demo"].locked())


if __name__ == "__main__":
    unittest.main(verbosity=2)
