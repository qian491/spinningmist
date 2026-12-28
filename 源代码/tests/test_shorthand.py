"""Tests for character shorthand roster, relation notation, events, word-time AR(1) and terrain anchors."""

from __future__ import annotations

import json
import math
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from llama_ccp import shorthand as sm
from llama_ccp.config import load_project, load_relations
from llama_ccp.engine import NovelEngine
from llama_ccp.terrain import generate_terrain
from llama_ccp.web import WorkbenchServer

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "mist_harbor"


def _copy_example(tmp: str) -> tuple[Path, Path]:
    root = Path(tmp)
    project = root / "projects" / "demo"
    project.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(EXAMPLE, project)
    return root, project


class ShorthandRosterNotationTests(unittest.TestCase):
    def test_initials_duplicates_and_multi_letter_exhaustion(self):
        names = ["林雾", "沈砚", "顾潮", "白鹭"]
        self.assertEqual([sm.name_initial(n) for n in names], ["L", "S", "G", "B"])
        self.assertEqual(sm.assign_codes(names), {"林雾": "L", "沈砚": "S", "顾潮": "G", "白鹭": "B"})
        # Same initial -> next free alphabet letter (L taken by 林雾, 李默 gets M, 林岚 gets N).
        self.assertEqual(sm.assign_codes(["林雾", "李默", "林岚", "沈砚"]), {"林雾": "L", "李默": "M", "林岚": "N", "沈砚": "S"})
        # Existing known codes are stable even if roster order changes / a new collision is inserted.
        known = {"林雾": "L", "沈砚": "S"}
        self.assertEqual(sm.assign_codes(["沈砚", "林雾", "李默"], known), {"沈砚": "S", "林雾": "L", "李默": "M"})
        # 26 same-initial names consume all single letters, the 27th/28th get AA / AB.
        many = [f"林{i}" for i in range(1, 29)]
        codes = sm.assign_codes(many)
        self.assertEqual(len(set(codes.values())), 28)
        self.assertTrue(all(len(code) == 1 for code in list(codes.values())[:26]))
        self.assertEqual([codes[many[26]], codes[many[27]]], ["AA", "AB"])
        # After all single letters are in use, a new initial also falls back to multi-letter codes.
        more = sm.assign_codes(many + ["沈甲"])
        self.assertGreaterEqual(len(more["沈甲"]), 2)
        self.assertNotIn(more["沈甲"], set(codes.values()))

    def test_initial_ledger_notation_roundtrip_and_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, project = _copy_example(tmp)
            world, characters = load_project(project)
            ledger = sm.ensure_shorthand(project)
            self.assertTrue((project / "shorthand.json").is_file())
            self.assertTrue((project / "relations_short.md").is_file())
            self.assertEqual([(r["code"], r["name"]) for r in ledger["roster"]], [("L", "林雾"), ("S", "沈砚"), ("G", "顾潮"), ("B", "白鹭")])
            self.assertEqual(len(ledger["symmetric"]), 6)
            self.assertEqual(len(ledger["directed"]), 12)
            rows = load_relations(project, characters)
            row = next(r for r in rows if {r["a"], r["b"]} == {"林雾", "沈砚"})
            expected = sm._observations(row["trust"], row["affinity"], row["tension"])
            self.assertEqual(ledger["symmetric"]["L|S"], {k: expected[k] for k in ("P", "H", "C")})
            self.assertEqual(ledger["directed"]["L>S"]["T"], expected["T"])
            self.assertEqual(ledger["directed"]["L>S"]["D"], 0)
            text = sm.render_notation(ledger)
            self.assertIn("L = 林雾", text)
            self.assertRegex(text, r"L ↔P S\(\d+\)")
            self.assertIn("L -T(", text)
            md = sm.render_markdown(ledger)
            self.assertIn("| **L** | 林雾 | L |", md)
            self.assertIn("有向关系/事件", md)
            # Apply all requested notation forms.
            changes = sm.parse_state_notation(
                "L ↔P S(70)\nL ↔H S(30)\nL ↔C S(50)\nL -D(15)-> S\nL -K-> G\nB -R-> A\n".replace("B -R-> A", "B -R-> L")
                + "L -T(60)-> S\nL @ structures/landmark/modifier\n",
                ledger,
            )
            types = [c["type"] for c in changes]
            self.assertEqual(types.count("symmetric"), 3)
            self.assertIn("binding", types)
            self.assertEqual(ledger["symmetric"]["L|S"], {"P": 70, "H": 30, "C": 50})
            self.assertEqual(ledger["directed"]["L>S"]["D"], 15)
            self.assertEqual(ledger["directed"]["L>S"]["T"], 60)
            self.assertTrue(ledger["directed"]["L>G"]["killed"])
            self.assertEqual(ledger["directed"]["L>G"]["K"], 100)
            self.assertEqual(ledger["directed"]["B>L"]["R"], 50)
            self.assertEqual(ledger["bindings"]["current"]["L"], "structures/landmark/modifier")
            self.assertTrue(ledger["bindings"]["manual_override"])
            again = sm.render_notation(ledger)
            for needle in ("L ↔P S(70)", "L ↔H S(30)", "L ↔C S(50)", "L -D(15)-> S", "L -K-> G", "B -R(50)-> L", "L -T(60)-> S", "L @ structures/landmark/modifier"):
                self.assertIn(needle, again)
            # K is one-shot; repeating the line is a noop.
            k_changes = sm.parse_state_notation("L -K-> G", ledger)
            self.assertEqual(k_changes[0]["type"], "noop")
            # Unknown code / out of range / unknown anchor / malformed line are rejected with line info.
            for bad in ("Z -D(10)-> L", "L -D(101)-> S", "L ↔P S(999)", "L @ structures/ghost", "这是一行乱写"):
                with self.assertRaises(sm.ShorthandError):
                    sm.parse_state_notation(bad, ledger, available_anchors=["structures/landmark/modifier"])
            self.assertEqual(ledger["directed"]["B>L"]["R"], 50)

    def test_pending_events_accumulate_clamp_and_kill_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, project = _copy_example(tmp)
            ledger = sm.ensure_shorthand(project)
            events = sm.parse_event_lines("L -D(15)-> S; L -K-> G; B -R-> L; L -T(60)-> S; L ↔P S(80)", ledger)
            self.assertEqual(len(events), 5)
            sm.set_pending_events(ledger, events, "manual")
            applied = sm.apply_pending_events(ledger, 3)
            by_code = {item["code"]: item for item in applied}
            self.assertEqual((by_code["D"]["before"], by_code["D"]["after"]), (0, 15))
            self.assertEqual(by_code["K"]["status"], "applied")
            self.assertTrue(ledger["directed"]["L>G"]["killed"])
            self.assertEqual(ledger["directed"]["L>G"]["kill_round"], 3)
            self.assertEqual(ledger["directed"]["B>L"]["R"], 50)
            self.assertEqual(ledger["directed"]["B>L"]["R_count"], 1)
            self.assertEqual(ledger["directed"]["L>S"]["T"], 60)
            self.assertEqual(ledger["symmetric"]["L|S"]["P"], 80)
            self.assertEqual(ledger["pending_events"], [])
            self.assertEqual(len(ledger["events_log"]), 5)
            # D/R accumulate and clamp at 100; repeating K is ignored (one-shot).
            sm.set_pending_events(ledger, sm.parse_event_lines("L -D(95)-> S; L -D(10)-> S; B -R(70)-> L; L -K-> G", ledger), "manual")
            applied2 = sm.apply_pending_events(ledger, 4)
            self.assertEqual(ledger["directed"]["L>S"]["D"], 100)
            self.assertEqual(ledger["directed"]["B>L"]["R"], 100)
            self.assertEqual(ledger["directed"]["B>L"]["R_count"], 2)
            k_item = next(item for item in applied2 if item["code"] == "K")
            self.assertEqual(k_item["status"], "noop")
            self.assertIn("already killed", k_item["note"])
            self.assertEqual(len(ledger["events_log"]), 9)
            # Invalid events are rejected.
            for bad in ("L -D(200)-> S", "Q -R-> L", "随便写点什么", "L -T-> S"):
                with self.assertRaises(sm.ShorthandError):
                    sm.parse_event_lines(bad, ledger)
            # Dice roll chooses a valid event from the cast and appends to pending.
            ev = sm.roll_event(ledger, 20261224, 5, ["林雾", "沈砚", "顾潮", "白鹭"])
            self.assertIn(ev["code"], ("D", "K", "R", "T", "P", "H"))
            self.assertEqual(len(ledger["pending_events"]), 1)
            self.assertEqual(ledger["pending_events"][0]["line"], ev["line"])
            self.assertTrue(ev["dice"])

    def test_word_time_ar_formula_and_conservation(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, project = _copy_example(tmp)
            ledger = sm.ensure_shorthand(project)
            ledger["directed"]["L>S"]["D"] = 33
            ledger["directed"]["L>G"]["killed"] = True
            before_sym = {k: dict(v) for k, v in ledger["symmetric"].items()}
            before_t = {k: v["T"] for k, v in ledger["directed"].items()}
            relations = [
                {"a": "林雾", "b": "沈砚", "trust": 60, "affinity": 80, "tension": 20},
                {"a": "林雾", "b": "顾潮", "trust": 20, "affinity": 40, "tension": 60},
                {"a": "林雾", "b": "白鹭", "trust": 50, "affinity": 70, "tension": 10},
                {"a": "沈砚", "b": "顾潮", "trust": 0, "affinity": 10, "tension": 80},
                {"a": "沈砚", "b": "白鹭", "trust": 70, "affinity": 50, "tension": 10},
                {"a": "顾潮", "b": "白鹭", "trust": 30, "affinity": 60, "tension": 30},
            ]
            delta = 800
            hist = sm.ar_update(ledger, relations, delta, 2)
            rho = math.exp(-delta / 800)
            self.assertAlmostEqual(hist["rho"], rho, places=5)
            obs_ls = sm._observations(60, 80, 20)
            for code in ("P", "H", "C"):
                expected = round(rho * before_sym["L|S"][code] + (1 - rho) * obs_ls[code])
                self.assertEqual(ledger["symmetric"]["L|S"][code], expected)
            # T no longer uses the word-time AR model: without a semantic beat it is unchanged.
            self.assertEqual(ledger["directed"]["L>S"]["T"], before_t["L>S"])
            self.assertEqual(hist["scope"], ["P", "H", "C"])
            self.assertTrue(hist["directed_T_unchanged"])
            self.assertEqual(ledger["directed"]["L>S"]["D"], 33, "damage accumulates and is not decayed by AR")
            self.assertTrue(ledger["directed"]["L>G"]["killed"], "kill is one-shot and not decayed by AR")
            self.assertEqual(hist["words_before"], 0)
            self.assertEqual(hist["words_after"], 800)
            self.assertEqual(ledger["ar"]["last_total_words"], 800)
            self.assertEqual(ledger["ar"]["last_round"], 2)
            self.assertEqual(len(ledger["ar"]["history"]), 1)
            self.assertIn("x_t = rho*x_{t-1}", hist["formula"])
            # Delta 0 => rho=1, no change, words unchanged (word count is the clock).
            snapshot = {k: dict(v) for k, v in ledger["symmetric"].items()}
            hist0 = sm.ar_update(ledger, relations, 0, 2, fork_index=1)
            self.assertEqual(hist0["rho"], 1.0)
            self.assertEqual(ledger["symmetric"], snapshot)
            self.assertEqual(ledger["ar"]["last_total_words"], 800)
            # A smaller word delta retains more of the old state than a larger one.
            h_small = sm.ar_update(ledger, relations, 100, 3)
            self.assertGreater(h_small["rho"], 0.8)
            # Larger delta pulls the state closer to the new text observation.
            ledger2 = sm.ensure_shorthand(project)
            h_big = sm.ar_update(ledger2, relations, 5000, 3)
            self.assertLess(h_big["rho"], 0.01)
            self.assertEqual(ledger2["symmetric"]["L|S"], {k: obs_ls[k] for k in ("P", "H", "C")})

    def test_semantic_beats_replace_t_ar_and_are_event_driven(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, project = _copy_example(tmp)
            ledger = sm.ensure_shorthand(project)
            before_t = {k: v["T"] for k, v in ledger["directed"].items()}
            relations = [{"a": "林雾", "b": "沈砚", "trust": 60, "affinity": 80, "tension": 20}]
            # Even a huge word delta cannot move T or change P/H/C through the T path.
            sm.ar_update(ledger, relations, 5000, 2)
            self.assertEqual({k: v["T"] for k, v in ledger["directed"].items()}, before_t)
            before_sym = {k: dict(v) for k, v in ledger["symmetric"].items()}
            hist = [{"round": 2, "key": "林雾|沈砚", "deltas": {"trust": 6, "affinity": 4, "tension": -2}, "reason": "两人配合默契，彼此更信任", "source": "model"}]
            beat = sm.semantic_beat_update(ledger, relations, hist, 2)
            self.assertFalse(beat["word_clock_dependent"])
            self.assertEqual(len(beat["beats"]), 2)  # both directions L>S and S>L
            self.assertEqual(ledger["directed"]["L>S"]["T"], before_t["L>S"] + 5)
            self.assertEqual(ledger["directed"]["S>L"]["T"], before_t["S>L"] + 5)
            self.assertTrue(any("信任/好感升温" in t for t in beat["beats"][0]["tags"]))
            self.assertIn("配合", beat["beats"][0]["reason"])
            self.assertEqual(ledger["symmetric"], before_sym)
            # Re-finalizing the same round/fork must not apply the same evidence twice.
            sm.semantic_beat_update(ledger, relations, hist, 2)
            self.assertEqual(ledger["directed"]["L>S"]["T"], before_t["L>S"] + 5)
            # Zero added words does not block a new semantic beat; the beat itself is the clock.
            second = sm.semantic_beat_update(ledger, relations, hist + [{"round": 3, "key": "林雾|沈砚", "deltas": {"trust": -6, "affinity": -4, "tension": 2}, "reason": "争执后冷淡疏远", "source": "model"}], 3)
            self.assertEqual(second["beats"][0]["delta"], -5)
            self.assertEqual(ledger["directed"]["L>S"]["T"], before_t["L>S"])
            # A tension-only beat is held, not converted into affection change.
            held = sm.semantic_beat_update(ledger, relations, hist + [{"round": 4, "key": "林雾|沈砚", "deltas": {"tension": 5}, "reason": "气氛紧绷"}], 4)
            self.assertFalse(held["beats"]); self.assertTrue(held["held"])
            self.assertEqual(ledger["directed"]["L>S"]["T"], before_t["L>S"])
            md = sm.render_markdown(ledger)
            self.assertIn("T 信任/好感 · 语义节拍", md)
            self.assertIn("不再使用字数", md)

    def test_terrain_anchor_bindings_and_prompt_context(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, project = _copy_example(tmp)
            ledger = sm.ensure_shorthand(project)
            meta, _, _ = generate_terrain(20261224, 1, "钟楼石阶广场", gaussian_count=900, preview_limit=60)
            anchors = sm.valid_anchors(meta)
            anchor_ids = [item["anchor"] for item in anchors]
            self.assertIn("structures/landmark/modifier", anchor_ids)
            self.assertIn("structures/landmark", anchor_ids)
            self.assertIn("structures/hazard", anchor_ids)
            self.assertTrue(any(a.startswith("structures/ambient-") for a in anchor_ids))
            entry = sm.assign_bindings(ledger, meta, ["林雾", "沈砚", "顾潮", "白鹭"], 20261224, 1)
            self.assertEqual(set(entry["bindings"]), {"L", "S", "G", "B"})
            self.assertEqual(entry["bindings"]["L"], "structures/landmark/modifier")
            self.assertEqual(entry["bindings"]["S"], "structures/hazard")
            for code, anchor in entry["bindings"].items():
                self.assertIn(anchor, anchor_ids)
            self.assertTrue(all(item["gaussians"] > 0 for item in anchors))
            self.assertEqual(ledger["bindings"]["by_chapter"]["1"]["terrain_id"], meta["id"])
            # Same chapter/fork reuses bindings; a new chapter re-assigns from its own terrain.
            again = sm.assign_bindings(ledger, meta, ["林雾", "沈砚"], 20261224, 1, fork_index=1)
            self.assertEqual(again["bindings"], entry["bindings"])
            # Manual override: provided code keeps its anchor; remaining cast is filled automatically.
            ledger["bindings"]["manual_override"] = True
            ledger["bindings"]["current"] = {"B": "structures/landmark"}
            manual_entry = sm.assign_bindings(ledger, meta, ["林雾", "沈砚", "顾潮", "白鹭"], 20261224, 2)
            self.assertEqual(manual_entry["source"], "manual")
            self.assertEqual(manual_entry["bindings"]["B"], "structures/landmark")
            self.assertEqual(set(manual_entry["bindings"]), {"L", "S", "G", "B"})
            self.assertIn(manual_entry["bindings"]["L"], anchor_ids)
            # Prompt context includes roster, all relation codes/values, bindings and pending events.
            sm.set_pending_events(ledger, sm.parse_event_lines("L -D(15)-> S", ledger), "manual")
            context = sm.prompt_context(ledger, entry, ledger["pending_events"], meta)
            for needle in ("人物速记表", "L=林雾", "L↔S: P(同行)", "T(信任/好感)", "structures/landmark/modifier", "L -D(15)-> S", "伤害", "不要直接写字母代号"):
                self.assertIn(needle, context)
            self.assertIn("L @ structures/landmark/modifier", sm.render_notation(ledger))


class ShorthandEngineWebTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root, self.project = _copy_example(self.tmp.name)
        shutil.copytree(ROOT / "templates", self.root / "templates", dirs_exist_ok=True)
        settings = json.loads((self.project / "settings.json").read_text(encoding="utf-8"))
        settings.setdefault("generation", {}).update({"chapter_target_chars": 300, "actors_per_round": 4})
        (self.project / "settings.json").write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        from tests.test_llama_ccp import FakeEmbedding, FakeLLM

        self.factory_llms: list = []

        def factory(project_dir, _settings):
            llm = FakeLLM(load_project(project_dir)[1])
            self.factory_llms.append(llm)
            return llm

        self.server = WorkbenchServer(
            "127.0.0.1", 0, root=self.root,
            llm_factory=factory,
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
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise _HttpError(exc.code, exc.read().decode("utf-8")) from exc

    def _generate(self):
        _, started = self._json("/api/projects/demo/generate", "POST", {"note": "按速记表写", "overrides": {}})
        events = []
        with urllib.request.urlopen(self.base + started["events_url"], timeout=30) as response:
            for raw in response:
                line = raw.decode("utf-8").strip()
                if line.startswith("data:"):
                    events.append(json.loads(line[5:].strip()))
        self.assertIn(events[-1]["type"], ("done",))
        return events

    def test_project_creation_has_shorthand_files_and_api_loads(self):
        status, created = self._json("/api/library/create", "POST", {"name": "fresh_novel", "title": "速记新作", "template": "blank"})
        self.assertEqual(status, 200)
        fresh = self.root / "projects" / "fresh_novel"
        self.assertTrue((fresh / "shorthand.json").is_file())
        self.assertTrue((fresh / "relations_short.md").is_file())
        status, payload = self._json("/api/projects/fresh_novel/shorthand")
        self.assertEqual(status, 200)
        self.assertTrue(payload["roster"])
        self.assertIn("notation", payload)
        self.assertIn("algorithm", payload)
        # Clone also gets its own shorthand table.
        status, cloned = self._json("/api/library/clone", "POST", {"source_id": "demo", "name": "clone_novel", "title": "克隆速记"})
        self.assertEqual(status, 200)
        clone = self.root / "projects" / "clone_novel"
        self.assertTrue((clone / "shorthand.json").is_file())
        self.assertEqual([r["code"] for r in json.loads((clone / "shorthand.json").read_text(encoding="utf-8"))["roster"]], ["L", "S", "G", "B"])

    def test_shorthand_api_notation_events_and_generation_ar_bindings(self):
        status, data = self._json("/api/projects/demo/shorthand")
        self.assertEqual(status, 200)
        self.assertEqual([(r["code"], r["name"]) for r in data["roster"]], [("L", "林雾"), ("S", "沈砚"), ("G", "顾潮"), ("B", "白鹭")])
        self.assertEqual(data["next_round"], 1)
        self.assertIn("L ↔P S(", data["notation"])
        self.assertTrue((self.project / "shorthand.json").is_file())
        # Save notation (current state).
        status, saved = self._json("/api/projects/demo/shorthand", "PUT", {"notation": "L ↔P S(70)\nL ↔H S(30)\nL -D(15)-> S\nL -T(60)-> S\nL @ structures/landmark/modifier"})
        self.assertEqual(status, 200)
        self.assertEqual(saved["symmetric"]["L|S"]["P"], 70)
        self.assertEqual(saved["directed"]["L>S"]["D"], 15)
        self.assertEqual(saved["directed"]["L>S"]["T"], 60)
        self.assertTrue(saved["bindings"]["manual_override"])
        self.assertEqual(saved["bindings"]["current"]["L"], "structures/landmark/modifier")
        self.assertTrue(any(c["type"] == "binding" for c in saved["changes"]))
        # Invalid notation -> 400 with line message.
        with self.assertRaises(_HttpError) as ctx:
            self._json("/api/projects/demo/shorthand", "PUT", {"notation": "L -D(500)-> S"})
        self.assertEqual(ctx.exception.status, 400)
        self.assertIn("0–100", ctx.exception.body)
        # Pending dice roll appends an event and is persisted.
        status, rolled = self._json("/api/projects/demo/shorthand/events/roll", "POST", {})
        self.assertEqual(status, 200)
        self.assertEqual(len(rolled["pending_events"]), 1)
        self.assertTrue(rolled["event"]["line"])
        self.assertTrue(rolled["event"]["dice"])
        # Manually set pending events for the next generation (D additive, R additive).
        status, set_ev = self._json("/api/projects/demo/shorthand/events", "POST", {"text": "L -D(15)-> S\nS -R-> L"})
        self.assertEqual(status, 200)
        self.assertEqual([e["line"] for e in set_ev["pending_events"]], ["L -D(15)-> S", "S -R(50)-> L"])
        with self.assertRaises(_HttpError) as bad:
            self._json("/api/projects/demo/shorthand/events", "POST", {"text": "X -D(5)-> Y"})
        self.assertEqual(bad.exception.status, 400)
        # Generate chapter 1: prompts carry shorthand table + pending events + bindings; commit applies events.
        events = self._generate()
        self.assertEqual(events[-1]["type"], "done")
        _, detail = self._json("/api/projects/demo")
        record = detail["rounds"][0]
        self.assertIn("shorthand", record)
        self.assertEqual(record["shorthand"]["ar"]["delta_words"], __import__("re").sub(r"\s+", "", record["prose"]).__len__())
        self.assertEqual(record["shorthand"]["ar"]["words_before"], 0)
        self.assertEqual(record["shorthand"]["ar"]["words_after"], record["shorthand"]["ar"]["delta_words"])
        self.assertEqual(record["shorthand"]["bindings"]["L"], "structures/landmark/modifier")
        self.assertEqual(set(record["shorthand"]["bindings"]), {"L", "S", "G", "B"})
        self.assertTrue(all(a.startswith("structures/") for a in record["shorthand"]["bindings"].values()))
        applied = {item["code"]: item for item in record["shorthand"]["events_applied"]}
        self.assertEqual((applied["D"]["before"], applied["D"]["after"]), (15, 30))
        self.assertEqual((applied["R"]["before"], applied["R"]["after"]), (0, 50))
        # Generation now runs in an isolated snapshot with its own engine; the live engine is reloaded after merge.
        llm = next(item for item in reversed(self.factory_llms) if item.calls)
        director = next(c for c in llm.calls if c["purpose"] == "director")
        actor = next(c for c in llm.calls if c["purpose"] == "actor")
        narrator = next(c for c in llm.calls if c["purpose"] == "narrator")
        for call in (director, actor, narrator):
            content = call["messages"][1]["content"]
            self.assertIn("人物速记表", content)
            self.assertIn("L=林雾", content)
            self.assertIn("structures/landmark/modifier", content)
            self.assertIn("L -D(15)-> S", content)
            self.assertIn("S -R(50)-> L", content)
        _, after = self._json("/api/projects/demo/shorthand")
        self.assertEqual(after["pending_events"], [])
        self.assertEqual(after["directed"]["L>S"]["D"], 30)
        self.assertEqual(after["directed"]["S>L"]["R"], 50)
        self.assertEqual(len(after["ar"]["history"]), 1)
        self.assertEqual(after["events_log"][-1]["round"], 1)
        # Chapter 1 is under the 300-char target -> next generation is a fork reusing bindings & AR.
        status, set_k = self._json("/api/projects/demo/shorthand/events", "POST", {"text": "L -K-> G"})
        self.assertEqual(status, 200)
        events2 = self._generate()
        self.assertEqual(events2[-1]["type"], "done")
        self.assertTrue(events2[-1]["action"]["fork"])
        _, detail2 = self._json("/api/projects/demo")
        fork = detail2["rounds"][0]["forks"][-1]
        self.assertEqual(fork["shorthand"]["bindings"], record["shorthand"]["bindings"])
        self.assertEqual(fork["shorthand"]["ar"]["fork_index"], 1)
        self.assertGreater(fork["shorthand"]["ar"]["words_before"], 0)
        self.assertEqual(fork["shorthand"]["events_applied"][0]["code"], "K")
        self.assertEqual(fork["shorthand"]["events_applied"][0]["status"], "applied")
        _, after2 = self._json("/api/projects/demo/shorthand")
        self.assertTrue(after2["directed"]["L>G"]["killed"])
        self.assertEqual(len(after2["ar"]["history"]), 2)
        # Repeat K is a one-shot noop on the next fork; AR continues by added words.
        self._json("/api/projects/demo/shorthand/events", "POST", {"text": "L -K-> G"})
        events3 = self._generate()
        self.assertEqual(events3[-1]["type"], "done")
        _, detail3 = self._json("/api/projects/demo")
        fork3 = detail3["rounds"][0]["forks"][-1]
        k_again = fork3["shorthand"]["events_applied"][0]
        self.assertEqual(k_again["code"], "K")
        self.assertIn(k_again["status"], ("noop", "capped"))
        self.assertIn("already killed", k_again.get("note", ""))
        _, after3 = self._json("/api/projects/demo/shorthand")
        self.assertEqual(len(after3["ar"]["history"]), 3)
        # Auto-bindings endpoint re-rolls valid terrain anchors for the current chapter.
        status, rebound = self._json("/api/projects/demo/shorthand/bindings/auto", "POST", {})
        self.assertEqual(status, 200)
        self.assertEqual(set(rebound["bindings"]["current"]), {"L", "S", "G", "B"})
        valid = {item["anchor"] for item in rebound["available_anchors"]}
        self.assertTrue(set(rebound["bindings"]["current"].values()) <= valid)
        # Binding notation is validated against available anchors once terrain exists.
        with self.assertRaises(_HttpError) as badbind:
            self._json("/api/projects/demo/shorthand", "PUT", {"notation": "L @ structures/does-not-exist"})
        self.assertEqual(badbind.exception.status, 400)

    def test_desktop_shorthand_ui_assets_exist(self):
        with urllib.request.urlopen(self.base + "/ide", timeout=10) as response:
            html = response.read().decode("utf-8")
        for token in ('data-view="shorthand"', 'id="i-hash"'):
            self.assertIn(token, html)
        with urllib.request.urlopen(self.base + "/ide/app.js", timeout=10) as response:
            js = response.read().decode("utf-8")
        for token in ("buildShorthandPane", "buildShorthandSidebar", "ensureShorthand", "saveShorthandNotation", "rollShorthandEvent", "structures/landmark/modifier", "人物速记表"):
            self.assertIn(token, js)
        with urllib.request.urlopen(self.base + "/ide/style.css", timeout=10) as response:
            css = response.read().decode("utf-8")
        for token in (".shorthand-layout", ".sh-roster", ".sh-sym-row", ".sh-dir-row", ".sh-binding-row"):
            self.assertIn(token, css)

    def test_vscode_dark_modern_minimal_theme_assets(self):
        with urllib.request.urlopen(self.base + "/ide/theme.css", timeout=10) as response:
            theme = response.read().decode("utf-8")
        self.assertEqual(response.status, 200)
        self.assertIn("VS Code Dark Modern minimal", theme)
        for token in ("#181818", "#1f1f1f", "#0078d4", "#2b2b2b", "#cccccc", "#9d9d9d"):
            self.assertIn(token, theme)
        # One flat visual language across every screen family, not only the newest panels.
        for selector in (
            "#titlebar", "#activitybar", "#tabs-bar", "#statusbar", ".vsc-card", ".welcome-workspace",
            ".chapter-prose", ".chapter-edit-area", ".provider-card", ".model-badge", ".model-preset",
            ".terrain-canvas", ".terrain-align-card", ".terrain-realign-box", ".shorthand-layout",
            ".sh-sym-row", ".sh-dir-row", ".sh-binding-row", ".palette-box", ".modal-box", ".toast",
            ".ww-quick .vsc-btn.secondary", ".tab.icon-terrain .tab-icon",
        ):
            self.assertIn(selector, theme, f"theme missing selector {selector}")
        # Minimal = flat: no legacy gradients / glows / rounded card treatment in the override layer.
        self.assertNotIn("linear-gradient", theme)
        self.assertNotIn("text-shadow", theme)
        self.assertGreaterEqual(theme.count("background: transparent"), 20)
        self.assertGreaterEqual(theme.count("border-radius: 0"), 15)
        self.assertIn("box-shadow: none", theme)
        with urllib.request.urlopen(self.base + "/ide", timeout=10) as response:
            html = response.read().decode("utf-8")
        self.assertIn('<link rel="stylesheet" href="/ide/theme.css">', html)
        with urllib.request.urlopen(self.base + "/ide/app.js", timeout=10) as response:
            js = response.read().decode("utf-8")
        for token in ('class: "ww-quick"', 'text: "模型中心"', 'text: "地形 3DGS"', 'text: "人物速记"'):
            self.assertIn(token, js)


class _HttpError(Exception):
    def __init__(self, status: int, body: str):
        super().__init__(f"HTTP {status}: {body}")
        self.status = status
        self.body = body


if __name__ == "__main__":
    unittest.main(verbosity=2)
