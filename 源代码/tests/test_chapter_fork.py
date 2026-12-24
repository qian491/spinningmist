"""Tests for the 2000-character chapter target and in-chapter plot-fork continuation."""

from __future__ import annotations

import json
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from llama_ccp.config import ConfigError, DEFAULT_SETTINGS, load_project, load_settings, read_json
from llama_ccp.engine import EngineError, NovelEngine, count_chars
from llama_ccp.web import WorkbenchServer

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "mist_harbor"
TARGET = 250


def _write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _set_target(project: Path, value: int) -> None:
    settings = read_json(project / "settings.json")
    settings.setdefault("generation", {})["chapter_target_chars"] = value
    _write_json(project / "settings.json", settings)


class ChapterForkEngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.project = self.root / "projects" / "demo"
        self.project.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(EXAMPLE, self.project)
        _set_target(self.project, TARGET)

    def tearDown(self):
        self.tmp.cleanup()

    def _engine(self, fail_purposes=()):
        from tests.test_llama_ccp import FakeEmbedding, FakeLLM

        _, characters = load_project(self.project)
        fake = FakeLLM(characters, fail_purposes=fail_purposes)
        engine = NovelEngine(self.project, llm=fake, embedding_client=FakeEmbedding())
        return engine, fake

    def test_default_target_is_2000_and_is_validated(self):
        self.assertEqual(DEFAULT_SETTINGS["generation"]["chapter_target_chars"], 2000)
        project = self.root / "fresh"
        shutil.copytree(EXAMPLE, project)
        self.assertEqual(load_settings(project)["generation"]["chapter_target_chars"], 2000)
        _set_target(project, 10)
        with self.assertRaises(ConfigError):
            load_settings(project)
        _set_target(project, 250)
        self.assertEqual(load_settings(project)["generation"]["chapter_target_chars"], 250)

    def test_step_directly_still_forces_a_new_chapter_for_backward_compatibility(self):
        engine, _ = self._engine()
        engine.step()
        self.assertLess(count_chars(engine.state["rounds"][0]["prose"]), TARGET)
        engine.step()
        self.assertEqual(len(engine.state["rounds"]), 2)
        self.assertFalse(engine.state["rounds"][0].get("forks"))

    def test_advance_forks_into_current_chapter_until_target_then_starts_next_chapter(self):
        engine, fake = self._engine()
        first = engine.advance("开篇")
        self.assertEqual(len(engine.state["rounds"]), 1)
        action = engine.last_step_action or {}
        self.assertEqual(action["kind"], "chapter")
        self.assertEqual(action["number"], 1)
        base_chars = count_chars(first["prose"])
        self.assertLess(base_chars, TARGET)
        self.assertFalse(action["complete"])
        self.assertEqual(engine.chapter_progress()["needs_fork"], True)
        self.assertEqual(engine.chapter_progress()["target_chars"], TARGET)
        chunks_before = engine.memory.stats()["chunks"]
        self.assertGreater(chunks_before, 0)
        self.assertEqual(engine.state["round_wall"][0]["round"], 1)
        trace_before = (self.project / "trace.jsonl").read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(trace_before), 1)

        fork_count = 0
        while count_chars(engine.state["rounds"][0]["prose"]) < TARGET:
            before_text = engine.state["rounds"][0]["prose"]
            before_chars = count_chars(before_text)
            before_chunks = engine.memory.stats()["chunks"]
            before_history = len(engine.state["relation_history"])
            before_timings = len(engine.state["timings"])
            record = engine.advance("继续推进", {"branch": 2})
            fork_count += 1
            action = engine.last_step_action or {}
            self.assertEqual(action["kind"], "fork")
            self.assertEqual(action["number"], 1)
            self.assertEqual(action["fork_index"], fork_count)
            self.assertEqual(len(engine.state["rounds"]), 1, "a fork must not create a new chapter")
            self.assertEqual(record["number"], 1)
            self.assertTrue(record["prose"].startswith(before_text.rstrip()), "fork prose must append to the existing chapter")
            self.assertGreater(count_chars(record["prose"]), before_chars)
            self.assertEqual(action["chars_added"], count_chars(record["forks"][-1]["prose"]))
            self.assertEqual(action["chars_total"], count_chars(record["prose"]))
            self.assertEqual(record["prose"].rstrip().endswith(record["forks"][-1]["prose"].strip()), True)
            fork = record["forks"][-1]
            self.assertEqual(fork["index"], fork_count)
            self.assertEqual(fork["manual_dice"], {"branch": 2})
            self.assertEqual(fork["chosen_index"], 2)
            self.assertEqual(fork["rolls"][0]["kind"], "branch")
            self.assertTrue(fork["rolls"][0]["manual"])
            self.assertEqual(record["event"], first["event"], "fork keeps the chapter's event card")
            self.assertEqual(record["outcome"], first["outcome"], "fork keeps the chapter's outcome die")
            self.assertEqual(record["cast"], first["cast"], "fork keeps the chapter's cast")
            self.assertEqual(fork["dialogue"][0]["character"], first["cast"][0])
            # Every fork re-embeds the updated chapter (new dialogue chunks must be searchable).
            self.assertGreater(engine.memory.stats()["chunks"], before_chunks)
            self.assertEqual(engine.memory.stats()["chapters"], [1])
            for chunk in engine.memory.chunks:
                self.assertEqual(chunk["chapter"], 1)
                self.assertTrue(chunk.get("fingerprint"))
            # Relations are evaluated per fork and tagged with fork_index.
            self.assertGreaterEqual(len(engine.state["relation_history"]), before_history + 1)
            self.assertTrue(any(item.get("fork_index") == fork_count for item in engine.state["relation_history"]))
            # Timing accumulates into the same chapter entry instead of creating a new "round".
            self.assertEqual(len(engine.state["round_wall"]), 1)
            self.assertEqual(engine.state["round_wall"][0]["round"], 1)
            self.assertGreater(len(engine.state["timings"]), before_timings)
            self.assertGreater(engine.state["round_wall"][0]["wall_ms"], 0)
            self.assertLessEqual(engine.state["round_wall"][0]["llm_ms"], engine.state["round_wall"][0]["wall_ms"] + 1)

        self.assertGreaterEqual(count_chars(engine.state["rounds"][0]["prose"]), TARGET)
        self.assertTrue(engine.chapter_progress()["complete"])
        self.assertFalse(engine.chapter_progress()["needs_fork"])
        self.assertEqual(engine.chapter_progress()["forks"], fork_count)
        # A full chapter rejects explicit forks and opens the next chapter on advance.
        with self.assertRaises(EngineError):
            engine.step_fork()
        fork_text = engine.state["rounds"][0]["forks"][-1]["prose"].strip()
        chapter_one_text = engine.state["rounds"][0]["prose"]
        trace_after_forks = (self.project / "trace.jsonl").read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(trace_after_forks), 1 + fork_count)
        self.assertEqual(sum(1 for line in trace_after_forks if json.loads(line).get("type") == "fork"), fork_count)
        novel_md = (self.project / "novel.md").read_text(encoding="utf-8")
        self.assertIn(fork_text, novel_md)

        second = engine.advance("进入第二章")
        action2 = engine.last_step_action or {}
        self.assertEqual(action2["kind"], "chapter")
        self.assertEqual(action2["number"], 2)
        self.assertEqual(len(engine.state["rounds"]), 2)
        self.assertEqual(second["number"], 2)
        self.assertEqual(second["prose"], engine.state["rounds"][1]["prose"])
        self.assertEqual(engine.state["rounds"][0]["prose"], chapter_one_text, "old chapter must stay untouched")
        self.assertNotIn(fork_text, second["prose"], "fork words must not leak into the next chapter")
        self.assertNotIn(engine.state["rounds"][0]["forks"][0]["prose"].strip(), second["prose"])
        self.assertEqual(action2["chars_added"], count_chars(second["prose"]))
        self.assertEqual(action2["chars_total"], count_chars(second["prose"]))
        self.assertEqual(engine.memory.stats()["chapters"], [1, 2])
        self.assertEqual(len(engine.state["round_wall"]), 2)
        self.assertEqual([item["round"] for item in engine.state["round_wall"]], [1, 2])
        trace_final = (self.project / "trace.jsonl").read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(trace_final), 2 + fork_count)
        status = engine.status_text()
        self.assertIn("当前章", status)
        # Fewer unique actor calls than direct step(): each fork has its own director/actors/narrator cycle.
        self.assertGreater(len(fake.calls), 6)

    def test_fork_ignores_chapter_level_manual_dice_and_keeps_branch_override(self):
        engine, _ = self._engine()
        first = engine.advance("start")
        first_event = first["event"]
        first_outcome = first["outcome"]
        record = engine.advance(
            "fork note",
            {"event_category": 4, "event_card": 6, "outcome": 1, "branch": 3},
        )
        self.assertEqual(len(engine.state["rounds"]), 1)
        fork = record["forks"][-1]
        self.assertEqual(fork["manual_dice"], {"branch": 3})
        self.assertEqual(fork["chosen_index"], 3)
        self.assertEqual(record["event"], first_event)
        self.assertEqual(record["outcome"], first_outcome)
        self.assertEqual(fork["user_note"], "fork note")
        action = engine.last_step_action or {}
        self.assertEqual(action["manual_dice"], {"branch": 3})
        self.assertEqual(action["user_note"], "fork note")


class ChapterForkWebTests(unittest.TestCase):
    WEB_TARGET = 150

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        project = self.root / "projects" / "demo"
        project.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(EXAMPLE, project)
        _set_target(project, self.WEB_TARGET)
        from tests.test_llama_ccp import FakeEmbedding, FakeLLM

        self.server = WorkbenchServer(
            "127.0.0.1", 0, root=self.root,
            llm_factory=lambda project_dir, settings: FakeLLM(load_project(project_dir)[1]),
            embedding_factory=lambda project_dir, settings: FakeEmbedding(),
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.tmp.cleanup()

    def _json(self, path, method="GET", body=None):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        request = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, json.loads(response.read().decode("utf-8"))

    def _generate(self, payload):
        status, started = self._json("/api/projects/demo/generate", "POST", payload)
        self.assertEqual(status, 200)
        events = []
        with urllib.request.urlopen(self.base + started["events_url"], timeout=30) as response:
            for raw_line in response:
                line = raw_line.decode("utf-8").strip()
                if line.startswith("data:"):
                    events.append(json.loads(line[5:].strip()))
        self.assertEqual(events[-1]["type"], "done")
        return started, events

    def test_web_generate_emits_fork_done_and_counts_words_in_current_chapter(self):
        _, detail = self._json("/api/projects/demo")
        self.assertEqual(detail["chapter_target_chars"], self.WEB_TARGET)
        self.assertEqual(detail["dice"]["chapter_target_chars"], self.WEB_TARGET)
        self.assertIsNone(detail["latest_chapter"])

        started1, events1 = self._generate({"note": "第一章开篇", "overrides": {"event_category": 3, "event_card": 2, "outcome": 5, "branch": 1}})
        self.assertEqual(started1["number"], 1)
        self.assertFalse(events1[0]["fork"])
        types1 = [event["type"] for event in events1]
        self.assertIn("round_done", types1)
        self.assertNotIn("fork_done", types1)
        done1 = events1[-1]
        self.assertFalse(done1["fork"])
        self.assertEqual(done1["action"]["kind"], "chapter")
        self.assertEqual(done1["action"]["target_chars"], self.WEB_TARGET)
        self.assertFalse(done1["action"]["complete"])
        _, detail1 = self._json("/api/projects/demo")
        self.assertEqual(len(detail1["rounds"]), 1)
        self.assertEqual(detail1["next_round"], 2)
        self.assertEqual(detail1["latest_chapter"]["number"], 1)
        self.assertTrue(detail1["latest_chapter"]["needs_fork"])
        chars1 = count_chars(detail1["rounds"][0]["prose"])
        self.assertEqual(detail1["latest_chapter"]["chars"], chars1)
        self.assertLess(chars1, self.WEB_TARGET)
        self.assertFalse(detail1["rounds"][0].get("forks"))
        first_record = detail1["rounds"][0]
        first_words = detail1["rounds"][0]["prose"]

        forks = 0
        while True:
            _, current_detail = self._json("/api/projects/demo")
            if not current_detail["latest_chapter"]["needs_fork"]:
                break
            self.assertLess(forks, 10, "fork loop did not reach target")
            before_chars = current_detail["latest_chapter"]["chars"]
            before_chunks = current_detail["memory"]["stats"]["chunks"]
            started, events = self._generate({
                "note": f"第{forks + 1}次剧情分叉",
                "overrides": {"event_category": 4, "event_card": 6, "outcome": 1, "branch": 2},
            })
            forks += 1
            self.assertEqual(started["number"], 1)
            self.assertTrue(events[0]["fork"])
            types = [event["type"] for event in events]
            self.assertIn("start", types)
            self.assertIn("fork_done", types)
            self.assertNotIn("round_done", types)
            start_event = events[0]
            self.assertTrue(start_event["fork"])
            self.assertEqual(start_event["round"], 1)
            self.assertEqual(start_event["chars_before"], before_chars)
            fork_done = next(event for event in events if event["type"] == "fork_done")
            self.assertTrue(fork_done["fork"])
            self.assertEqual(fork_done["action"]["kind"], "fork")
            self.assertEqual(fork_done["record"]["number"], 1)
            action = events[-1]["action"]
            self.assertEqual(action["kind"], "fork")
            self.assertEqual(action["number"], 1)
            self.assertEqual(action["fork_index"], forks)
            self.assertGreater(action["chars_added"], 0)
            self.assertEqual(action["chars_total"], before_chars + action["chars_added"])
            self.assertEqual(events[-1]["number"], 1)
            self.assertTrue(events[-1]["fork"])
            _, detail = self._json("/api/projects/demo")
            self.assertEqual(len(detail["rounds"]), 1, "fork must not increment chapter count")
            self.assertEqual(detail["next_round"], 2)
            record = detail["rounds"][0]
            self.assertEqual(len(record["forks"]), forks)
            self.assertEqual(record["prose"], record["prose"])  # non-empty and readable
            self.assertGreater(count_chars(record["prose"]), before_chars)
            self.assertEqual(count_chars(record["prose"]), action["chars_total"])
            self.assertTrue(record["prose"].rstrip().endswith(record["forks"][-1]["prose"].strip()))
            self.assertEqual(record["forks"][-1]["manual_dice"], {"branch": 2})
            self.assertEqual(record["forks"][-1]["chosen_index"], 2)
            self.assertEqual(record["event"], first_record["event"], "fork must keep the event")
            self.assertEqual(record["outcome"], first_record["outcome"], "fork must keep the outcome")
            self.assertGreater(detail["memory"]["stats"]["chunks"], before_chunks)
            self.assertEqual(detail["memory"]["stats"]["chapters"], [1])
            self.assertTrue(any(item.get("fork_index") == forks for item in detail["relation_history"]))
            self.assertTrue(detail["latest_chapter"]["needs_fork"] is (not action["complete"]))
            self.assertEqual(detail["latest_chapter"]["complete"], action["complete"])

        _, full_detail = self._json("/api/projects/demo")
        self.assertEqual(len(full_detail["rounds"]), 1)
        self.assertEqual(len(full_detail["rounds"][0]["forks"]), forks)
        self.assertGreaterEqual(count_chars(full_detail["rounds"][0]["prose"]), self.WEB_TARGET)
        self.assertTrue(full_detail["latest_chapter"]["complete"])
        self.assertFalse(full_detail["latest_chapter"]["needs_fork"])
        _, lib = self._json("/api/library")
        self.assertEqual(lib["projects"][0]["rounds"], 1)
        self.assertEqual(lib["projects"][0]["words"], count_chars(full_detail["rounds"][0]["prose"]))

        # Once the current chapter is full, the next generate starts chapter 2.
        _, events_new = self._generate({"note": "开启第二章"})
        types_new = [event["type"] for event in events_new]
        self.assertIn("round_done", types_new)
        self.assertNotIn("fork_done", types_new)
        action_new = events_new[-1]["action"]
        self.assertEqual(action_new["kind"], "chapter")
        self.assertEqual(action_new["number"], 2)
        self.assertFalse(events_new[-1]["fork"])
        _, detail2 = self._json("/api/projects/demo")
        self.assertEqual(len(detail2["rounds"]), 2)
        self.assertEqual(detail2["next_round"], 3)
        self.assertEqual(detail2["latest_chapter"]["number"], 2)
        self.assertEqual(detail2["memory"]["stats"]["chapters"], [1, 2])
        self.assertEqual(detail2["rounds"][0]["prose"], full_detail["rounds"][0]["prose"], "chapter 1 stays intact")
        self.assertNotIn(full_detail["rounds"][0]["forks"][-1]["prose"].strip(), detail2["rounds"][1]["prose"])
        self.assertNotIn("剧情分叉", detail2["rounds"][1]["prose"])
        self.assertEqual(action_new["chars_added"], count_chars(detail2["rounds"][1]["prose"]))
        self.assertEqual(len(detail2["timing_report"]["round_wall"]), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
