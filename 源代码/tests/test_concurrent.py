"""Tests for the v0.4.6 concurrent workbench: isolated generation + three-way merge, queued jobs, deferred archive."""

from __future__ import annotations

import copy
import json
import re
import shutil
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from llama_ccp import concurrent as merge_mod
from llama_ccp.config import load_project
from llama_ccp.engine import count_chars
from llama_ccp.web import WorkbenchServer

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "mist_harbor"


class _HttpError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


class GatedLLM:
    """Blocking FakeLLM: the first N director calls wait on a gate so tests can edit during generation."""

    def __init__(self, characters):
        from tests.test_llama_ccp import FakeLLM
        self._fake = FakeLLM(characters)
        self.gate = threading.Event()
        self.started = threading.Event()
        self._lock = threading.Lock()
        self.block_enabled = False
        self.blocked_count = 0
        self.waiting_target = 1
        self.calls = self._fake.calls
        self.narrator_calls = 0

    def arm(self, target: int = 1) -> None:
        with self._lock:
            self.block_enabled = True
            self.blocked_count = 0
            self.waiting_target = target
            self.gate.clear()
            self.started.clear()

    def disarm(self) -> None:
        with self._lock:
            self.block_enabled = False
        self.gate.set()

    def chat(self, messages, *, purpose, **kwargs):
        should_block = False
        with self._lock:
            if self.block_enabled and purpose == "director" and self.blocked_count < self.waiting_target:
                self.blocked_count += 1
                should_block = True
                if self.blocked_count >= self.waiting_target:
                    self.started.set()
        if should_block:
            self.gate.wait(timeout=20)
        return self._fake.chat(messages, purpose=purpose, **kwargs)


class ConcurrentMergeUnitTests(unittest.TestCase):
    def test_merge_state_rounds_and_relations_delta_on_manual_edits(self):
        relations = [{"a": "林雾", "b": "沈砚", "trust": 0, "affinity": 0, "tension": 0, "reason": ""}]
        round1 = {"number": 1, "prose": "第一章原文。", "word_count": 5, "event": {"category": "a", "text": "t"}, "forks": []}
        base = {"version": 1, "seed": 7, "summary": "", "summary_upto_round": 0, "rounds": [round1], "descriptions": {}, "timings": [], "round_wall": {}, "relations": copy.deepcopy(relations), "relation_history": []}
        live = copy.deepcopy(base)
        live["rounds"][0]["prose"] = "第一章原文。\n\n【手工并发改写】"
        live["rounds"][0]["word_count"] = count_chars(live["rounds"][0]["prose"])
        live["rounds"][0]["manual_edit"] = True
        live["rounds"][0]["edited_at"] = "2026-12-24T22:30:00+08:00"
        live["edit_history"] = [{"number": 1, "edited_at": "2026-12-24T22:30:00+08:00", "chars_before": 5, "chars_after": 16}]
        live["relations"][0]["trust"] = 30
        live["relation_history"] = [{"round": 1, "key": "林雾|沈砚", "source": "manual", "reason": "手工"}]
        sandbox = copy.deepcopy(base)
        round2 = {"number": 2, "prose": "第二章生成正文。", "word_count": 8, "event": {"category": "b", "text": "u"}, "forks": []}
        sandbox["rounds"].append(round2)
        sandbox["rounds"][0]["timings"] = [{"phase": "x"}]
        sandbox["relations"][0]["trust"] = 10
        sandbox["summary"] = "前情摘要"
        sandbox["summary_upto_round"] = 1
        sandbox["round_wall"] = {"1": 1.0, "2": 2.0}
        sandbox["relation_history"].append({"round": 2, "key": "林雾|沈砚", "source": "model", "reason": "生成"})
        merged, report = merge_mod.merge_state(base, live, sandbox, ["林雾", "沈砚"])
        self.assertEqual(len(merged["rounds"]), 2)
        self.assertIn("【手工并发改写】", merged["rounds"][0]["prose"])
        self.assertTrue(merged["rounds"][0]["manual_edit"])
        self.assertEqual(merged["rounds"][0]["word_count"], count_chars(merged["rounds"][0]["prose"]))
        self.assertEqual(merged["rounds"][0]["edited_at"], "2026-12-24T22:30:00+08:00")
        self.assertEqual(merged["rounds"][1]["prose"], "第二章生成正文。")
        self.assertEqual(merged["rounds"][0]["timings"], [{"phase": "x"}])
        # manual trust 30 + generated delta (10 - 0) = 40
        self.assertEqual(merged["relations"][0]["trust"], 40)
        self.assertEqual(merged["summary"], "前情摘要")
        self.assertEqual(merged["relation_history"], live["relation_history"] + sandbox["relation_history"][len(base["relation_history"]):])
        self.assertEqual(len(merged["edit_history"]), 1)
        self.assertGreaterEqual(report["rounds_live_edits"], 1)
        self.assertGreaterEqual(report["relations_delta"], 1)

    def test_merge_fork_into_manually_edited_chapter_and_untouched_chapter(self):
        base_round = {"number": 1, "prose": "甲。", "word_count": 2, "forks": [], "shorthand": {"ar": {"last_round": 0}}}
        base = {"version": 1, "seed": 3, "rounds": [base_round], "summary": "", "relations": [], "relation_history": []}
        live = copy.deepcopy(base)
        live["rounds"][0]["prose"] = "甲（手工改写）。"
        live["rounds"][0]["word_count"] = count_chars("甲（手工改写）。")
        live["rounds"][0]["manual_edit"] = True
        live["rounds"][0]["edited_at"] = "now"
        sandbox = copy.deepcopy(base)
        fork = {"index": 1, "seed": "s:1:fork:1", "prose": "乙。", "words_added": 2}
        sandbox["rounds"][0]["forks"] = [fork]
        sandbox["rounds"][0]["prose"] = "甲。\n\n乙。"
        sandbox["rounds"][0]["word_count"] = count_chars("甲。\n\n乙。")
        sandbox["rounds"][0]["shorthand"] = {"ar": {"last_round": 1}}
        merged, report = merge_mod.merge_state(base, live, sandbox)
        record = merged["rounds"][0]
        self.assertEqual(record["prose"], "甲（手工改写）。\n\n乙。")
        self.assertEqual(record["word_count"], count_chars(record["prose"]))
        self.assertEqual(len(record["forks"]), 1)
        self.assertEqual(record["forks"][0]["words_total"], record["word_count"])
        self.assertTrue(record["manual_edit"])
        self.assertEqual(record["edited_at"], "now")
        self.assertEqual(record["shorthand"], {"ar": {"last_round": 1}})
        self.assertEqual(report["rounds_live_edits"], 1)
        # Untouched live chapter takes the generated result verbatim.
        live2 = copy.deepcopy(base)
        merged2, _ = merge_mod.merge_state(base, live2, sandbox)
        self.assertEqual(merged2["rounds"][0]["prose"], "甲。\n\n乙。")
        self.assertEqual(len(merged2["rounds"][0]["forks"]), 1)

    def test_merge_shorthand_keeps_manual_values_and_applies_generated_effects(self):
        base = {
            "version": 1, "title": "t", "roster": [{"code": "L", "name": "林雾"}, {"code": "S", "name": "沈砚"}, {"code": "G", "name": "顾潮"}],
            "code_by_name": {"林雾": "L", "沈砚": "S", "顾潮": "G"},
            "symmetric": {"L|S": {"P": 50, "H": 20, "C": 30}, "L|G": {"P": 10, "H": 10, "C": 10}},
            "directed": {
                "L>S": {"from": "L", "to": "S", "T": 40, "D": 10, "K": 0, "R": 5, "killed": False, "kill_round": None, "R_count": 1, "R_events": [{"round": 1, "value": 5}]},
                "L>G": {"from": "L", "to": "G", "T": 20, "D": 0, "K": 0, "R": 0, "killed": False, "kill_round": None, "R_count": 0},
            },
            "bindings": {"current": {"L": "structures/landmark"}, "manual_override": False, "by_chapter": {}},
            "pending_events": [{"line": "L -D(5)-> S", "code": "D", "from": "L", "to": "S", "value": 5, "kind": "directed"}],
            "events_log": [], "ar": {"tau_words": 800, "last_total_words": 100, "last_round": 1, "history": [{"round": 1, "fork_index": None, "delta_words": 100, "rho": 0.88}]},
            "history": [{"source": "init"}],
        }
        live = copy.deepcopy(base)
        live["symmetric"]["L|S"]["P"] = 80
        live["directed"]["L>S"]["D"] = 20
        live["pending_events"].append({"line": "S -R(10)-> L", "code": "R", "from": "S", "to": "L", "value": 10, "kind": "directed"})
        live["bindings"]["current"] = {"L": "structures/landmark/modifier"}
        live["bindings"]["manual_override"] = True
        live["history"].append({"source": "notation", "changes": [{"type": "symmetric", "after": 80}]})
        sandbox = copy.deepcopy(base)
        sandbox["symmetric"]["L|S"] = {"P": 60, "H": 25, "C": 35}
        sandbox["symmetric"]["L|G"] = {"P": 12, "H": 10, "C": 10}
        sandbox["directed"]["L>S"].update({"T": 45, "D": 25, "R": 15, "R_count": 2, "R_events": [{"round": 1, "value": 5}, {"round": 2, "value": 10}]})
        sandbox["directed"]["L>G"].update({"killed": True, "K": 100, "kill_round": 2})
        sandbox["pending_events"] = []
        sandbox["events_log"] = [
            {"round": 2, "code": "D", "from": "L", "to": "S", "delta": 10, "status": "applied"},
            {"round": 2, "code": "K", "from": "L", "to": "G", "status": "applied"},
        ]
        sandbox["ar"] = {"tau_words": 800, "last_total_words": 160, "last_round": 2, "history": [{"round": 1, "fork_index": None, "delta_words": 100, "rho": 0.88}, {"round": 2, "fork_index": None, "delta_words": 60, "rho": 0.92}]}
        sandbox["history"].append({"source": "generation-events", "round": 2})
        sandbox["bindings"]["current"] = {"L": "structures/landmark", "S": "structures/hazard"}
        sandbox["bindings"]["by_chapter"] = {"2": {"bindings": {"L": "structures/landmark", "S": "structures/hazard"}, "terrain_id": "x"}}
        merged, report = merge_mod.merge_shorthand(base, live, sandbox)
        self.assertEqual(report["mode"], "merge")
        self.assertEqual(merged["symmetric"]["L|S"]["P"], 80, "manual P edit survives AR")
        self.assertEqual(merged["symmetric"]["L|S"]["H"], 25)
        self.assertEqual(merged["symmetric"]["L|S"]["C"], 35)
        self.assertEqual(merged["symmetric"]["L|G"]["P"], 12)
        self.assertEqual(merged["directed"]["L>S"]["T"], 45)
        self.assertEqual(merged["directed"]["L>S"]["D"], 35, "manual D 20 + generated delta 15")
        self.assertEqual(merged["directed"]["L>S"]["R"], 15, "manual R 5 + generated delta 10")
        self.assertEqual(merged["directed"]["L>S"]["R_count"], 2)
        self.assertTrue(merged["directed"]["L>G"]["killed"])
        self.assertEqual(merged["directed"]["L>G"]["kill_round"], 2)
        self.assertEqual([e["line"] for e in merged["pending_events"]], ["S -R(10)-> L"])
        self.assertEqual(len(merged["events_log"]), 2)
        self.assertEqual(len(merged["ar"]["history"]), 2)
        self.assertEqual(merged["ar"]["last_total_words"], 160)
        self.assertEqual(merged["ar"]["last_round"], 2)
        self.assertEqual(merged["bindings"]["current"], {"L": "structures/landmark/modifier"})
        self.assertTrue(merged["bindings"]["manual_override"])
        self.assertIn("2", merged["bindings"]["by_chapter"])
        self.assertEqual(len(merged["history"]), 3)
        self.assertGreaterEqual(report["events_applied"], 2)
        self.assertGreaterEqual(report["live_values_kept"], 1)
        # When live shorthand is unchanged the generated ledger is copied verbatim.
        same, copy_report = merge_mod.merge_shorthand(base, copy.deepcopy(base), sandbox)
        self.assertEqual(copy_report["mode"], "copy")
        self.assertEqual(same["pending_events"], [])
        self.assertEqual(same["symmetric"]["L|S"]["P"], 60)

    def test_merge_memory_chunks_and_trace_three_way(self):
        base = [{"id": "c1", "text": "old", "vector": [0.1]}, {"id": "c2", "text": "old2", "vector": [0.2]}]
        live = [{"id": "c1", "text": "live edit", "vector": [0.3]}, {"id": "c2", "text": "old2", "vector": [0.2]}, {"id": "c3", "text": "live new", "vector": [0.4]}]
        sandbox = [{"id": "c1", "text": "gen", "vector": [0.5]}, {"id": "c2", "text": "gen2", "vector": [0.6]}, {"id": "c4", "text": "gen new", "vector": [0.7]}]
        chunks, report = merge_mod.merge_memory(base, live, sandbox)
        by_id = {c["id"]: c for c in chunks}
        self.assertEqual(by_id["c1"]["text"], "live edit")
        self.assertEqual(by_id["c2"]["text"], "gen2")
        self.assertEqual(by_id["c3"]["text"], "live new")
        self.assertEqual(by_id["c4"]["text"], "gen new")
        self.assertEqual(report["added"], 1)
        self.assertEqual(report["kept_live"], 1)
        self.assertEqual(report["updated"], 1)
        # untouched live: deletion and update by generation are honored
        chunks2, _ = merge_mod.merge_memory(base, copy.deepcopy(base), [{"id": "c1", "text": "gen", "vector": [0.5]}])
        self.assertEqual([c["id"] for c in chunks2], ["c1"])
        self.assertEqual(chunks2[0]["text"], "gen")
        # trace: generated lines appended while live lines survive
        base_trace = '{"a":1}\n'
        live_trace = '{"a":1}\n{"manual":true}\n'
        sand_trace = '{"a":1}\n{"gen":2}\n'
        merged = merge_mod.merge_trace(base_trace, live_trace, sand_trace)
        self.assertIn('"manual":true', merged)
        self.assertIn('"gen":2', merged)
        self.assertEqual(merged.count('{"a":1}'), 1)


class ConcurrentWebTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.project = self.root / "projects" / "demo"
        self.project.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(EXAMPLE, self.project)
        settings = json.loads((self.project / "settings.json").read_text(encoding="utf-8"))
        settings.setdefault("generation", {}).update({"chapter_target_chars": 50, "actors_per_round": 4})
        (self.project / "settings.json").write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        from tests.test_llama_ccp import FakeEmbedding, FakeLLM
        chars = load_project(self.project)[1]
        self.llm = GatedLLM(chars)
        # A second untouched project for cross-project concurrency.
        self.project_b = self.root / "projects" / "demo_b"
        shutil.copytree(self.project, self.project_b)
        self.server = WorkbenchServer(
            "127.0.0.1", 0, root=self.root,
            llm_factory=lambda project_dir, settings: self.llm,
            embedding_factory=lambda project_dir, settings: FakeEmbedding(),
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.llm.disarm()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=4)
        self.tmp.cleanup()

    def _json(self, path, method="GET", body=None):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=40) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise _HttpError(exc.code, exc.read().decode("utf-8", "replace")) from exc

    def _consume(self, events_url: str, timeout: int = 45) -> list[dict]:
        events: list[dict] = []
        with urllib.request.urlopen(self.base + events_url, timeout=timeout) as response:
            for raw in response:
                line = raw.decode("utf-8").strip()
                if line.startswith("data:"):
                    events.append(json.loads(line[5:].strip()))
        return events

    def _pre_generate_first_chapter(self, pid: str = "demo") -> dict:
        _, started = self._json(f"/api/projects/{pid}/generate", "POST", {"note": "第一章", "overrides": {}})
        events = self._consume(started["events_url"])
        self.assertEqual(events[-1]["type"], "done", events[-1])
        _, detail = self._json(f"/api/projects/{pid}")
        self.assertEqual(len(detail["rounds"]), 1)
        return detail

    def test_edit_chapter_settings_shorthand_memory_during_generation_are_merged(self):
        detail0 = self._pre_generate_first_chapter()
        original_prose = detail0["rounds"][0]["prose"]
        self.assertTrue(detail0["latest_chapter"]["complete"], "target 50 makes chapter 1 complete so next is chapter 2")
        chunks_before = detail0["memory"]["stats"]["chunks"]

        self.llm.arm(1)
        _, started = self._json("/api/projects/demo/generate", "POST", {"note": "并发生成第二章", "overrides": {}})
        self.assertFalse(started["queued"])
        self.assertEqual(started["number"], 2)
        self.assertTrue(self.llm.started.wait(15), "generation should be blocked in director")
        _, gen_state = self._json("/api/projects/demo/generation")
        self.assertTrue(gen_state["running"])
        self.assertEqual(gen_state["active"]["number"], 2)
        self.assertFalse(gen_state["active"]["queued"])

        # 1) Edit chapter 1 (manual prose) while chapter 2 is being generated.
        edited_prose = original_prose.rstrip() + "\n\n【手工并发改写】这段文字是在生成第二章期间写入的。"
        status, saved = self._json("/api/projects/demo/chapters/1", "PUT", {"prose": edited_prose})
        self.assertEqual(status, 200)
        self.assertTrue(saved["changed"])
        # 2) Edit world.json (setting file) while generating.
        world = json.loads((self.project / "world.json").read_text(encoding="utf-8"))
        world["title"] = "雾港钟声·并发版"
        world["premise"] = str(world.get("premise") or "") + "（生成期间改写）"
        status, file_saved = self._json("/api/projects/demo/file", "PUT", {"name": "world.json", "content": json.dumps(world, ensure_ascii=False, indent=2)})
        self.assertEqual(status, 200)
        self.assertTrue(file_saved["ok"])
        # 3) Edit shorthand notation P(L,S)=77 and queue pending events while generating.
        _, sh = self._json("/api/projects/demo/shorthand")
        notation = re.sub(r"L ↔P S\(\d+\)", "L ↔P S(77)", sh["notation"], count=1)
        self.assertIn("L ↔P S(77)", notation)
        status, sh_saved = self._json("/api/projects/demo/shorthand", "PUT", {"notation": notation})
        self.assertEqual(status, 200)
        self.assertEqual(sh_saved["symmetric"]["L|S"]["P"], 77)
        self.assertTrue(any(c["type"] == "symmetric" for c in sh_saved["changes"]))
        status, ev_saved = self._json("/api/projects/demo/shorthand/events", "POST", {"text": "L -D(20)-> G\nS -R(30)-> L"})
        self.assertEqual(status, 200)
        self.assertEqual(len(ev_saved["pending_events"]), 2)
        status, rolled = self._json("/api/projects/demo/shorthand/events/roll", "POST", {})
        self.assertEqual(status, 200)
        self.assertEqual(len(rolled["pending_events"]), 3)
        pending_lines = [e["line"] for e in rolled["pending_events"]]
        # 4) Existing memory index endpoint no longer answers 409 while generating.
        status, indexed = self._json("/api/projects/demo/memory/index", "POST", {})
        self.assertEqual(status, 200)
        self.assertIn("chunks", indexed["stats"])

        # Release the director: generated chapter 2 commits and merges with everything above.
        self.llm.disarm()
        events = self._consume(started["events_url"])
        self.assertEqual(events[-1]["type"], "done", events[-1])
        done = events[-1]
        self.assertIn("merge_report", done)
        self.assertNotIn("deferred", done)
        self.assertGreaterEqual(done["merge_report"]["state"]["rounds_live_edits"], 1)
        self.assertEqual(done["merge_report"]["shorthand"]["mode"], "merge")
        self.assertGreaterEqual(done["merge_report"]["memory"].get("added", 0), 1)

        _, detail = self._json("/api/projects/demo")
        self.assertFalse(detail["running"])
        self.assertEqual(len(detail["rounds"]), 2)
        record1, record2 = detail["rounds"]
        self.assertEqual(record1["prose"], edited_prose.strip())
        self.assertEqual(record1["word_count"], count_chars(edited_prose))
        self.assertTrue(record1["manual_edit"])
        self.assertTrue(json.loads((self.project / "state.json").read_text(encoding="utf-8"))["edit_history"])
        self.assertIn("旁白记录2", record2["prose"])
        self.assertEqual(detail["world"]["title"], "雾港钟声·并发版")
        self.assertIn("生成期间改写", detail["world"]["premise"])
        # Shorthand: manual P survives; the three pending events were queued during this generation and remain pending.
        _, sh_after = self._json("/api/projects/demo/shorthand")
        self.assertEqual(sh_after["symmetric"]["L|S"]["P"], 77)
        self.assertEqual([e["line"] for e in sh_after["pending_events"]], pending_lines)
        self.assertEqual(sh_after["events_log"], [], "pending events queued during generation must not be consumed by the current run")
        # AR's word clock advances by generated text only: chapter 1 (original 54 chars) + chapter 2 (54 chars).
        self.assertEqual(sh_after["ar"]["last_total_words"], count_chars(original_prose) + count_chars(record2["prose"]))
        self.assertEqual([item["delta_words"] for item in sh_after["ar"]["history"]], [count_chars(original_prose), count_chars(record2["prose"])])
        self.assertEqual(len(sh_after["ar"]["history"]), 2)
        self.assertEqual(len(sh_after["history"]) >= 2, True)
        self.assertTrue(sh_after["notation"].startswith("# 人物速记表"))
        # Long-term memory contains both chapters; chapter 2 chunks came from the sandbox merge, chapter 1 from live edit.
        self.assertEqual(detail["memory"]["stats"]["chapters"], [1, 2])
        self.assertGreaterEqual(detail["memory"]["stats"]["chunks"], chunks_before)
        self.assertEqual(self._json("/api/projects/demo/generation")[1]["running"], False)

    def test_second_generation_is_queued_and_archive_runs_after_queue(self):
        self._pre_generate_first_chapter()
        self.llm.arm(1)
        _, started2 = self._json("/api/projects/demo/generate", "POST", {"note": "第二章（活动）", "overrides": {}})
        self.assertFalse(started2["queued"])
        self.assertEqual(started2["number"], 2)
        self.assertTrue(self.llm.started.wait(15))
        # Queue the next generation while the current one is blocked.
        status, queued = self._json("/api/projects/demo/generate", "POST", {"note": "第三章（排队）", "overrides": {}})
        self.assertEqual(status, 200)
        self.assertTrue(queued["queued"])
        self.assertNotEqual(queued["job_id"], started2["job_id"])
        # Queue archive while generation + queue are active: accepted, deferred, project still live.
        status, arch = self._json("/api/projects/demo/archive", "POST", {})
        self.assertEqual(status, 200)
        self.assertTrue(arch["queued"])
        self.assertIsNone(arch.get("archive_id"))
        self.assertTrue(self.project.is_dir())
        _, state = self._json("/api/projects/demo/generation")
        self.assertTrue(state["running"])
        self.assertIn("archive", state["deferred"])
        self.assertEqual(len(state["queued"]), 1)
        # Pending events set now stay for the queued third chapter (not the already-snapshotted second).
        self._json("/api/projects/demo/shorthand/events", "POST", {"text": "L -D(15)-> S\nS -R(20)-> L"})

        self.llm.disarm()
        events2 = self._consume(started2["events_url"])
        self.assertEqual(events2[-1]["type"], "done", events2[-1])
        self.assertNotIn("deferred", events2[-1], "archive must wait until the queued job also finishes")
        self.assertEqual(events2[-1]["number"], 2)
        self.assertTrue(self.project.is_dir())
        # The queued job starts automatically after the active one finishes.
        events3 = self._consume(queued["events_url"])
        self.assertEqual(events3[0]["type"], "start", events3[0])
        self.assertEqual(events3[0]["round"], 3, "queued job decides fork/number when it actually starts")
        self.assertEqual(events3[-1]["type"], "done", events3[-1])
        self.assertEqual(events3[-1]["number"], 3)
        deferred = events3[-1].get("deferred") or {}
        archive_id = deferred.get("archive")
        self.assertTrue(archive_id, "final done event carries the executed deferred archive")

        # Project has been moved out of the active registry into _archive, with all three chapters intact.
        self.assertFalse(self.project.is_dir())
        with self.assertRaises(_HttpError):
            self._json("/api/projects/demo")
        _, library = self._json("/api/library")
        archived_ids = [item.get("archive_id") or item.get("id") for item in library["archived"]]
        self.assertIn(archive_id, archived_ids)
        archived_dir = self.root / "projects" / "_archive" / archive_id
        archived_state = json.loads((archived_dir / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(len(archived_state["rounds"]), 3)
        self.assertIn("第二章（活动）", (archived_dir / "state.json").read_text(encoding="utf-8"))
        # Pending events set before chapter 3 were consumed by it; D/R reflect them.
        _, sh_arch = self._json("/api/projects/demo/shorthand") if False else (0, json.loads((archived_dir / "shorthand.json").read_text(encoding="utf-8")))
        self.assertEqual(sh_arch["pending_events"], [])
        self.assertEqual(sh_arch["directed"]["L>S"]["D"], 15)
        self.assertEqual(sh_arch["directed"]["S>L"]["R"], 20)
        # No jobs/locks left behind.
        self.assertNotIn("demo", self.server.active_jobs)
        self.assertFalse(self.server.project_locks.get("demo").locked() if self.server.project_locks.get("demo") else False)

    def test_two_projects_generate_concurrently(self):
        self._pre_generate_first_chapter("demo")
        self._pre_generate_first_chapter("demo_b")
        self.llm.arm(2)
        _, started_a = self._json("/api/projects/demo/generate", "POST", {"note": "A 第二章", "overrides": {}})
        _, started_b = self._json("/api/projects/demo_b/generate", "POST", {"note": "B 第二章", "overrides": {}})
        self.assertFalse(started_a["queued"])
        self.assertFalse(started_b["queued"])
        self.assertTrue(self.llm.started.wait(15), "both projects should reach the director gate concurrently")
        _, ga = self._json("/api/projects/demo/generation")
        _, gb = self._json("/api/projects/demo_b/generation")
        self.assertTrue(ga["running"] and gb["running"])
        self.assertIsNotNone(ga["active"])
        self.assertIsNotNone(gb["active"])
        self.llm.disarm()
        events_a = self._consume(started_a["events_url"])
        events_b = self._consume(started_b["events_url"])
        self.assertEqual(events_a[-1]["type"], "done", events_a[-1])
        self.assertEqual(events_b[-1]["type"], "done", events_b[-1])
        self.assertEqual(events_a[-1]["number"], 2)
        self.assertEqual(events_b[-1]["number"], 2)
        _, da = self._json("/api/projects/demo")
        _, db = self._json("/api/projects/demo_b")
        self.assertEqual(len(da["rounds"]), 2)
        self.assertEqual(len(db["rounds"]), 2)
        self.assertFalse(da["running"])
        self.assertFalse(db["running"])
        self.assertTrue(self._json("/api/projects/demo/generation")[1]["active"] is None)


if __name__ == "__main__":
    unittest.main(verbosity=2)
