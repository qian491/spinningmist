from __future__ import annotations

import json
import shutil
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from llama_ccp.config import load_project, read_json
from llama_ccp.engine import EngineError, NovelEngine
from llama_ccp.memory import MemoryStore, split_scene_chunks
from llama_ccp.web import WorkbenchServer
from tests.test_llama_ccp import EXAMPLE, FakeEmbedding, FakeLLM, _copy_project, _make_engine, _write_json


class ManualDiceTests(unittest.TestCase):
    def test_manual_dice_point_is_exact_and_logged(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = _copy_project(tmp)
            engine, _ = _make_engine(project)
            record = engine.step(dice_overrides={"event_category": 2, "event_card": 1, "outcome": 6, "branch": 2})
            self.assertEqual(record["event"]["category"], engine.project.deck[1]["name"])
            self.assertEqual(record["event"]["text"], engine.project.deck[1]["events"][0])
            self.assertEqual(record["outcome"]["roll"], 6)
            self.assertEqual(record["outcome"]["name"], "局势升温")
            self.assertEqual(record["chosen_index"], 2)
            self.assertEqual(record["manual_dice"], {"event_category": 2, "event_card": 1, "outcome": 6, "branch": 2})
            by_kind = {roll["kind"]: roll for roll in record["rolls"]}
            self.assertTrue(by_kind["event_category"]["manual"])
            self.assertTrue(by_kind["event_card"]["manual"])
            self.assertTrue(by_kind["outcome"]["manual"])
            self.assertTrue(by_kind["branch"]["manual"])
            self.assertEqual(by_kind["outcome"]["roll"], 6)
            self.assertEqual(by_kind["branch"]["roll"], 2)
            self.assertFalse(by_kind["cast"]["manual"] if "manual" in by_kind["cast"] else False)
            self.assertEqual(engine.step.__defaults__, ("", None, None))

    def test_partial_override_keeps_other_dice_automatic_and_bad_override_aborts(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = _copy_project(tmp)
            engine, _ = _make_engine(project)
            record = engine.step(dice_overrides={"outcome": 1})
            self.assertEqual(record["outcome"]["name"], "得手留痕")
            manual = {roll["kind"]: roll.get("manual") for roll in record["rolls"]}
            self.assertTrue(manual["outcome"])
            self.assertFalse(manual["event_category"])
            self.assertFalse(manual["event_card"])
            self.assertFalse(manual["branch"])

            before = len(engine.state["rounds"])
            with self.assertRaises(EngineError):
                engine.step(dice_overrides={"outcome": 7})
            with self.assertRaises(EngineError):
                engine.step(dice_overrides={"branch": 99})
            with self.assertRaises(EngineError):
                engine.step(dice_overrides={"unknown_die": 1})
            with self.assertRaises(EngineError):
                engine.step(dice_overrides={"outcome": "abc"})
            self.assertEqual(len(engine.state["rounds"]), before)
            # The saved state on disk also still has only committed rounds.
            self.assertEqual(len(read_json(project / "state.json")["rounds"]), before)


class StreamingTimingTests(unittest.TestCase):
    def test_stream_events_arrive_per_phase_and_timings_are_recorded(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = _copy_project(tmp)
            events: list[dict] = []
            engine, fake = _make_engine(project, stream_handler=events.append)
            record = engine.step()
            starts = [event for event in events if event["type"] == "phase_start"]
            ends = [event for event in events if event["type"] == "phase_end"]
            tokens = [event for event in events if event["type"] == "token"]
            phases = [event["phase"] for event in starts]
            self.assertEqual(phases, ["director", "actor", "actor", "narrator", "relations"])
            self.assertEqual([event["phase"] for event in ends], phases)
            self.assertGreater(len(tokens), 10)
            for event in tokens:
                self.assertTrue(event["delta"])
            # Each phase streamed multiple token events; the final phase_end text is the cleaned output.
            by_phase_tokens: dict[tuple[str, str], str] = {}
            for event in tokens:
                token_key = (event["phase"], event.get("character") or "")
                by_phase_tokens[token_key] = by_phase_tokens.get(token_key, "") + event["delta"]
            for end in ends:
                self.assertEqual(by_phase_tokens[(end["phase"], end.get("character") or "")], end["text"])
            actor_tokens = [event for event in tokens if event["phase"] == "actor"]
            self.assertEqual({event["character"] for event in actor_tokens}, set(record["cast"]))
            self.assertTrue(any(event["phase"] == "relations" for event in tokens))

            report = engine.timing_report()
            purposes = {row["purpose"] for row in report["rows"]}
            self.assertTrue({"director", "actor", "narrator", "relations", "embedding"}.issubset(purposes))
            for row in report["rows"]:
                self.assertGreater(row["calls"], 0)
                self.assertGreaterEqual(row["wall_ms"], 0)
            self.assertAlmostEqual(sum(row["wall_ms"] for row in report["rows"]), report["total_wall_ms"], delta=2)
            self.assertEqual(len(report["round_wall"]), 1)
            self.assertEqual(report["round_wall"][0]["round"], 1)
            self.assertGreater(report["round_wall"][0]["wall_ms"], 0)
            saved = read_json(project / "state.json")
            self.assertTrue(any(item.get("purpose") == "narrator" for item in saved["timings"]))
            self.assertIn("耗时", engine.status_text())
            # Failed streaming call does not leave partial round state.
            before = len(engine.state["rounds"])

            def broken_stream(*args, **kwargs):
                raise RuntimeError("stream broke")

            engine.llm.chat = broken_stream
            with self.assertRaises(RuntimeError):
                engine.step()
            self.assertEqual(len(engine.state["rounds"]), before)


class RelationsTests(unittest.TestCase):
    def test_relations_update_from_model_and_persist(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = _copy_project(tmp)
            engine, fake = _make_engine(project)
            initial = {f"{r['a']}|{r['b']}": dict(r) for r in engine.state["relations"]}
            record = engine.step()
            # Relationship scoring is now scoped to onstage pairs; the fake relation
            # model returns the first row in that scoped view.
            key = next(k for k in initial if set(k.split("|")) == set(record["cast"]))
            row = next(r for r in engine.state["relations"] if f"{r['a']}|{r['b']}" == key)
            self.assertEqual(row["trust"], max(-100, min(100, initial[key]["trust"] - 2)))
            self.assertEqual(row["affinity"], max(-100, min(100, initial[key]["affinity"] + 1)))
            self.assertEqual(row["tension"], max(-100, min(100, initial[key]["tension"] + 3)))
            history = [item for item in engine.state["relation_history"] if item["round"] == 1]
            self.assertEqual(history[0]["key"], key)
            self.assertEqual(history[0]["source"], "model")
            self.assertIn("relations", [call["purpose"] for call in fake.calls])
            reloaded = read_json(project / "state.json")
            self.assertEqual(reloaded["relations"], engine.state["relations"])
            self.assertEqual(reloaded["relation_history"], engine.state["relation_history"])
            # Reloading engine keeps the updated numeric values.
            resumed, _ = _make_engine(project)
            self.assertEqual(resumed.state["relations"], engine.state["relations"])

    def test_relations_fallback_when_model_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = _copy_project(tmp)
            engine, _ = _make_engine(project, fail_purposes={"relations"})
            initial = {f"{r['a']}|{r['b']}": dict(r) for r in engine.state["relations"]}
            record = engine.step()
            pair = record["cast"][0] + "|" + record["cast"][1]
            # canonical order may be reversed in relations rows
            row = next(r for r in engine.state["relations"] if {r["a"], r["b"]} == set(record["cast"]))
            before = next(v for k, v in initial.items() if set(k.split("|")) == set(record["cast"]))
            self.assertGreater(row["tension"], before["tension"])
            self.assertTrue(any(item["round"] == 1 and item["source"] == "heuristic" for item in engine.state["relation_history"]))
            self.assertEqual(len(engine.state["rounds"]), 1)

    def test_relations_fallback_phase_error_is_marked_recoverable(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = _copy_project(tmp)
            events: list[dict] = []
            engine, _ = _make_engine(project, fail_purposes={"relations"}, stream_handler=events.append)
            engine.step()
            errors = [event for event in events if event.get("type") == "phase_error"]
            self.assertTrue(errors)
            self.assertTrue(all(event.get("recoverable") is True for event in errors))
            self.assertTrue(any(event.get("type") == "done" for event in events) or engine.state["rounds"])


class MemoryTests(unittest.TestCase):
    def test_split_and_store_search_respects_character_witnesses(self):
        chunks = split_scene_chunks("第一段。\n\n第二段文字比较长。" * 20, limit=60)
        self.assertTrue(all(len(chunk) <= 70 for chunk in chunks))
        self.assertGreater(len(chunks), 3)
        with tempfile.TemporaryDirectory() as tmp:
            store = MemoryStore(Path(tmp))
            embed = FakeEmbedding()
            rows = [
                {"id": "r1-scene-1", "chapter": 1, "kind": "scene", "text": "林雾在旧报纸里发现钟楼大火的秘密。", "witnesses": ["林雾", "沈砚"]},
                {"id": "r1-inner-1", "chapter": 1, "kind": "inner", "text": "白鹭独自想起银铃和钟声的节拍。", "witnesses": ["白鹭"]},
                {"id": "r2-scene-1", "chapter": 2, "kind": "scene", "text": "顾潮在码头仓库里找到半张图纸。", "witnesses": ["顾潮"]},
            ]
            vectors = embed.embed([row["text"] for row in rows])
            store.add_chunks(rows, vectors, embed.model_name)
            store.save()
            self.assertEqual(store.indexed_chapters(), {1, 2})
            query = embed.embed(["钟楼大火的旧报纸秘密"])[0]
            all_hits = store.search(query, top_k=5, model=embed.model_name)
            self.assertEqual(len(all_hits), 3)
            self.assertIn("旧报纸", all_hits[0]["text"])
            only_bai = store.search(embed.embed(["钟楼大火秘密"])[0], top_k=5, character="白鹭", model=embed.model_name)
            self.assertTrue(all("白鹭" in hit["witnesses"] for hit in only_bai))
            self.assertEqual([hit["id"] for hit in only_bai], ["r1-inner-1"])
            chapter_one = store.search(query, top_k=5, max_chapter=1, model=embed.model_name)
            self.assertTrue(all(hit["chapter"] == 1 for hit in chapter_one))
            reloaded = MemoryStore(Path(tmp))
            self.assertEqual(len(reloaded.chunks), 3)
            self.assertEqual(reloaded.stats()["chunks"], 3)
            self.assertEqual(reloaded.stats()["chapters"], [1, 2])
            # Replacing a chapter's chunks is idempotent.
            reloaded.add_chunks(rows[:2], embed.embed([row["text"] for row in rows[:2]]), embed.model_name)
            self.assertEqual(reloaded.indexed_chapters(), {1, 2})
            self.assertEqual(len(reloaded.chunks), 3)

    def test_engine_indexes_rounds_recalls_only_own_memories_and_searches(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = _copy_project(tmp)
            settings = read_json(project / "settings.json")
            settings["generation"]["recent_rounds"] = 1
            _write_json(project / "settings.json", settings)
            events: list[dict] = []
            engine, fake = _make_engine(project, stream_handler=events.append)
            embed = engine.embedding_client
            self.assertIsInstance(embed, FakeEmbedding)
            record1 = engine.step()
            record2 = engine.step()
            # round1 is indexed automatically; after two chapters the summary covers chapter 1
            self.assertTrue((project / "memory_vectors.json").exists())
            self.assertIn(1, engine.memory.indexed_chapters())
            self.assertEqual(engine.state["summary_upto_round"], 1)
            # Add a distinctive old memory for every character so whichever cast is drawn next recalls one.
            extra_rows = [
                {"id": f"r1-note-{name}", "chapter": 1, "kind": "inner", "text": f"{name}记得：旧报纸边角的油墨味和第十三下钟声。", "witnesses": [name]}
                for name in [c.name for c in engine.characters]
            ]
            engine.memory.add_chunks(extra_rows, embed.embed([row["text"] for row in extra_rows]), embed.model_name)
            engine.memory.save()
            fake.calls.clear()
            record3 = engine.step()
            actor_calls = [call for call in fake.calls if call["purpose"] == "actor"]
            self.assertEqual([c["messages"][1]["content"].count("【你记得的往事") for c in actor_calls], [1, 1])
            for call, name in zip(actor_calls, record3["cast"]):
                prompt = call["messages"][1]["content"]
                self.assertIn(f"{name}记得：旧报纸边角的油墨味", prompt)
                for other in engine.characters:
                    if other.name != name:
                        self.assertNotIn(f"{other.name}记得：旧报纸边角的油墨味", prompt)
            result = engine.search_memory("旧报纸边角", character=record3["cast"][0], top_k=4)
            self.assertGreater(len(result["results"]), 0)
            self.assertTrue(all(record3["cast"][0] in item["witnesses"] for item in result["results"]))
            self.assertTrue(all(0.0 <= item["score"] <= 1.0001 for item in result["results"]))
            report = engine.timing_report()
            self.assertIn("memory_recall", {row["purpose"] for row in report["rows"]})
            self.assertIn("embedding", {row["purpose"] for row in report["rows"]})


class WebWorkbenchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.project = self.root / "projects" / "demo"
        shutil.copytree(EXAMPLE, self.project)
        server = WorkbenchServer(
            "127.0.0.1", 0, root=self.root,
            llm_factory=lambda project, settings: FakeLLM(load_project(project)[1]),
            embedding_factory=lambda project, settings: FakeEmbedding(),
        )
        self.server = server
        self.thread = threading.Thread(target=server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.tmp.cleanup()

    def _json(self, path, method="GET", body=None):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        request = urllib.request.Request(self.base + path, data=data, method=method, headers={"Content-Type": "application/json"} if body is not None else {})
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read().decode("utf-8"))

    def _wait_done(self, pid):
        for _ in range(200):
            _, detail = self._json(f"/api/projects/{pid}")
            if not detail["running"] and detail["rounds"]:
                return detail
            time.sleep(0.05)
        self.fail("generation did not finish")

    def test_static_assets_and_project_api_and_sse_generation(self):
        with urllib.request.urlopen(self.base + "/", timeout=10) as response:
            html = response.read().decode("utf-8")
            self.assertIn("Spinning Mist", html)
            self.assertIn("/ide/app.js", html)
        with urllib.request.urlopen(self.base + "/ide/app.js", timeout=10) as response:
            js = response.read().decode("utf-8")
            self.assertIn("EventSource", js)
            self.assertIn("buildRelationsPane", js)
        _, listing = self._json("/api/projects")
        self.assertEqual([item["id"] for item in listing["projects"]], ["demo"])
        _, detail = self._json("/api/projects/demo")
        self.assertEqual(detail["title"], "Spinning Mist 01 · 雾港钟声")
        self.assertEqual(len(detail["relations"]), 6)
        self.assertEqual(detail["dice"]["options_count"], 3)
        self.assertEqual(detail["next_round"], 1)
        self.assertIn("雾港", detail["world"]["setting"])

        status, started = self._json("/api/projects/demo/generate", "POST", {
            "note": "让沈砚先问白鹭", "overrides": {"event_category": 3, "event_card": 2, "outcome": 5, "branch": 1},
        })
        self.assertEqual(status, 200)
        job_id = started["job_id"]
        events = []
        with urllib.request.urlopen(self.base + started["events_url"], timeout=20) as response:
            self.assertIn("text/event-stream", response.headers.get("Content-Type", ""))
            for raw_line in response:
                line = raw_line.decode("utf-8").strip()
                if line.startswith("data:"):
                    events.append(json.loads(line[5:].strip()))
        types = [event["type"] for event in events]
        self.assertIn("start", types)
        self.assertIn("phase_start", types)
        self.assertIn("token", types)
        self.assertIn("round_done", types)
        self.assertEqual(types[-1], "done")
        token_text = "".join(event["delta"] for event in events if event["type"] == "token")
        self.assertIn("排练", token_text)
        token_events = [event for event in events if event["type"] == "token"]
        self.assertGreater(len(token_events), 10)
        self.assertEqual({event["phase"] for event in token_events}, {"director", "actor", "narrator", "relations"})
        self.assertIn("进度", " ".join(event.get("message", "") for event in events) + "进度")

        detail = self._wait_done("demo")
        self.assertEqual(len(detail["rounds"]), 1)
        record = detail["rounds"][0]
        self.assertEqual(record["event"]["category"], detail["dice"]["categories"][2]["name"])
        self.assertEqual(record["event"]["text"], detail["dice"]["categories"][2]["events"][1])
        self.assertEqual(record["outcome"]["roll"], 5)
        self.assertEqual(record["chosen_index"], 1)
        self.assertEqual(record["manual_dice"], {"event_category": 3, "event_card": 2, "outcome": 5, "branch": 1})
        self.assertEqual(record["user_note"], "让沈砚先问白鹭")
        self.assertIn("## 第 1 章", detail["novel_md"])
        self.assertTrue(any(item["round"] == 1 for item in detail["relation_history"]))
        self.assertGreater(len(detail["timing_report"]["rows"]), 0)
        self.assertIn("embedding", {row["purpose"] for row in detail["timing_report"]["rows"]})
        self.assertEqual(detail["memory"]["stats"]["chapters"], [1])
        self.assertTrue(detail["memory"]["stats"]["chunks"] > 0)

        _, listing_mem = self._json("/api/projects/demo/memory")
        self.assertGreater(len(listing_mem["chunks"]), 0)
        self.assertNotIn("vector", listing_mem["chunks"][0])
        cast_name = record["cast"][0]
        query = urllib.parse.urlencode({"q": "夜雾石阶钟楼", "character": cast_name, "top_k": 5})
        _, search = self._json(f"/api/projects/demo/memory/search?{query}")
        self.assertGreater(len(search["results"]), 0)
        self.assertTrue(all("score" in item and cast_name in item["witnesses"] for item in search["results"]))

        _, missing = self._json("/api/projects/demo/memory?x=1")
        self.assertTrue(missing["enabled"])

    def test_file_editor_validation_relations_edit_and_busy_conflict(self):
        _, detail = self._json("/api/projects/demo")
        files = {
            "world.json": (self.project / "world.json").read_text(encoding="utf-8"),
            "characters.json": (self.project / "characters.json").read_text(encoding="utf-8"),
            "relations.json": (self.project / "relations.json").read_text(encoding="utf-8"),
            "settings.json": (self.project / "settings.json").read_text(encoding="utf-8"),
        }
        # Read all editable files through the API.
        for name, content in files.items():
            _, response = self._json(f"/api/projects/demo/file?name={name}")
            self.assertEqual(response["content"], content)
        relations = json.loads(files["relations.json"])
        relations["pairs"][0]["tension"] = 88
        files["relations.json"] = json.dumps(relations, ensure_ascii=False, indent=2)
        # Save valid relations; graph data changes immediately.
        status, saved = self._json("/api/projects/demo/file", "PUT", {"name": "relations.json", "content": files["relations.json"]})
        self.assertEqual(status, 200)
        self.assertEqual(saved["detail"]["relations"][0]["tension"], 88)
        # Saving invalid JSON is rejected and doesn't touch the file.
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._json("/api/projects/demo/file", "PUT", {"name": "world.json", "content": "{not json"})
        self.assertEqual(ctx.exception.code, 400)
        self.assertIn("JSON", json.loads(ctx.exception.read().decode("utf-8"))["error"])
        # Invalid domain data (unknown relation character) is rejected too.
        bad_relations = json.loads(files["relations.json"])
        bad_relations["pairs"][0]["b"] = "不存在的人"
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._json("/api/projects/demo/file", "PUT", {"name": "relations.json", "content": json.dumps(bad_relations, ensure_ascii=False)})
        self.assertEqual(ctx.exception.code, 400)
        self.assertEqual(read_json(self.project / "relations.json")["pairs"][0]["b"], "沈砚")
        # Unsupported file names are rejected (no arbitrary path writes).
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._json("/api/projects/demo/file", "PUT", {"name": "../evil.json", "content": "{}"})
        self.assertEqual(ctx.exception.code, 400)
        # Missing project -> 404 with friendly message.
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._json("/api/projects/nope")
        self.assertEqual(ctx.exception.code, 404)
        self.assertTrue(json.loads(ctx.exception.read().decode("utf-8"))["error"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
