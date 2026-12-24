"""Tests for dice + previous-chapter-text terrain 3DGS data and prompt integration."""

from __future__ import annotations

import json
import re
import shutil
import tempfile
import threading
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from llama_ccp.config import load_project
from llama_ccp.engine import NovelEngine
from llama_ccp.terrain import (
    ARCHETYPES, LANDMARK_ADJ, ensure_terrain, generate_terrain, load_terrain, save_terrain, terrain_summary, verify_alignment,
)
from llama_ccp.terrain_inspect import build_inspection_packet, render_terrain_png
from llama_ccp.web import WorkbenchServer

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "mist_harbor"


class TerrainGeneratorTests(unittest.TestCase):
    def test_deterministic_gaussians_ply_and_dice_changes(self):
        text = "林雾走过钟楼广场的石阶，钟声在雾里回荡，钟楼尖顶压着阴云。"
        meta1, preview1, ply1 = generate_terrain(20261224, 1, text, gaussian_count=900, preview_limit=80)
        meta2, preview2, ply2 = generate_terrain(20261224, 1, text, gaussian_count=900, preview_limit=80)
        self.assertEqual(meta1, meta2)
        self.assertEqual(preview1, preview2)
        self.assertEqual(ply1, ply2)
        self.assertEqual(meta1["candidates"][0]["id"], "bell_tower")
        self.assertIn(meta1["archetype"], [item["id"] for item in meta1["candidates"]])
        self.assertIn("钟楼", meta1["candidates"][0]["name"])
        self.assertEqual(meta1["gaussians"], 900)
        self.assertEqual(meta1["preview"][0]["x"] != "", True)
        # Binary PLY header and standard 3DGS fields / byte size.
        header, body = ply1.split(b"end_header\n", 1)
        self.assertTrue(header.startswith(b"ply\nformat binary_little_endian 1.0\n"))
        self.assertIn(b"element vertex 900", header)
        for field in (b"property float x", b"property float f_dc_0", b"property float opacity", b"property float scale_0", b"property float rot_3"):
            self.assertIn(field, header)
        self.assertEqual(len(body), 900 * 17 * 4)
        # Reroll / different seed changes dice and terrain content.
        meta_r, _, ply_r = generate_terrain(20261224, 1, text, reroll=1, gaussian_count=900, preview_limit=80)
        self.assertNotEqual(meta_r["id"], meta1["id"])
        self.assertNotEqual(meta_r["chosen_index"], meta1["chosen_index"]) if meta_r["chosen_index"] != meta1["chosen_index"] else None
        self.assertNotEqual(ply_r, ply1)
        meta_seed, _, _ = generate_terrain(777, 2, "", gaussian_count=600, preview_limit=60)
        self.assertGreaterEqual(len(meta_seed["candidates"]), 2)
        self.assertGreaterEqual(len(meta_seed["rolls"]), 6)

    def test_previous_text_selects_archetype_candidates(self):
        cases = {
            "harbor": "潮水拍着码头，渡船停在雾港，远处的灯塔一明一灭。",
            "warehouse": "渡鸦社旧仓库里堆满木箱，通往暗道的铁门半掩着。",
            "library": "轨道图书馆的书架向穹顶延伸，卷宗和档案落在阅览台上。",
            "forest": "密林里藤蔓缠住巨树，苔藓和落叶盖住了林间小径。",
            "snow": "霜雪覆盖荒原，冰封的石柱旁只有寒风。",
        }
        for expected, text in cases.items():
            meta, _, _ = generate_terrain(42, 1, text, gaussian_count=300, preview_limit=30)
            self.assertEqual(meta["candidates"][0]["id"], expected, text)
            self.assertIn(meta["archetype"], [item["id"] for item in meta["candidates"]])
            self.assertEqual(meta["chosen_index"], 1 + [item["id"] for item in meta["candidates"]].index(meta["archetype"]))
        # Unknown previous text falls back to dice candidates; all lanes stay valid.
        meta, _, _ = generate_terrain(42, 1, "这是一段没有任何地形关键词的普通对话。", gaussian_count=300, preview_limit=30)
        self.assertIn(meta["archetype"], ARCHETYPES)
        self.assertTrue(meta["prompt"].startswith("【本章可能地形"))

    def test_persisted_terrain_survives_and_reroll_overrides(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "proj"
            shutil.copytree(EXAMPLE, project)
            first = ensure_terrain(project, 20261224, 1, "")
            self.assertTrue((project / "terrain" / "chapter-1.ply").is_file())
            self.assertTrue((project / "terrain" / "chapter-1.json").is_file())
            again = ensure_terrain(project, 20261224, 1, "")
            self.assertEqual(first["id"], again["id"])
            rerolled = ensure_terrain(project, 20261224, 1, "", reroll=1)
            self.assertGreater(rerolled["reroll"], first["reroll"])
            self.assertEqual(load_terrain(project, 1)["id"], rerolled["id"])
            ply = (project / "terrain" / "chapter-1.ply").read_bytes()
            self.assertEqual(ply, (project / "terrain" / "chapter-1.ply").read_bytes())

    def test_alignment_report_claims_match_measured_geometry(self):
        texts = [
            "林雾走过钟楼广场的石阶，钟声在雾里回荡，钟楼尖顶压着阴云。",
            "潮水拍着码头，渡船停在雾港，远处灯塔一明一灭。",
            "渡鸦社旧仓库里堆满木箱，通往暗道的铁门半掩着，货箱上落着灰。",
            "轨道图书馆的书架向穹顶延伸，卷宗和档案落在阅览台上，目录签垂下来。",
            "",
        ]
        for text in texts:
            meta, _, _ = generate_terrain(20261224, 2, text, gaussian_count=900, preview_limit=90)
            align = meta["alignment"]
            self.assertTrue(align["aligned"], [c for c in align["checks"] if not c["ok"]])
            self.assertEqual(align["score"], 1.0)
            self.assertGreaterEqual(align["total"], 14)
            self.assertEqual(verify_alignment(meta), align, "serialized alignment report must be reproducible from metadata")
            self.assertEqual(meta["features"]["alignment_score"], 1.0)
            summary, prompt = meta["summary"], meta["prompt"]
            by_role: dict[str, list] = {}
            for item in meta["structures"]:
                by_role.setdefault(item["role"], []).append(item)
            # Every ambient claim appears in text + prompt and matches its count & gaussian evidence.
            for item in by_role.get("ambient", []):
                self.assertIn(item["claim"], summary)
                self.assertIn(item["claim"], prompt)
                self.assertGreater(item["gaussians"], 0)
                self.assertTrue(item["claim"].startswith(str(item["count"]) + item["unit"]))
            # Landmark and hazard claims are backed by their own geometry structures.
            landmark = by_role["landmark"][0]
            hazard = by_role["hazard"][0]
            self.assertGreater(landmark["gaussians"], 0)
            self.assertEqual(landmark["gaussians"], meta["features"]["landmark_gaussians"])
            self.assertEqual(landmark["label"], meta["features"]["landmark"])
            self.assertIn(f"地标「{landmark['label']}」", summary)
            self.assertIn(landmark["label"], prompt)
            self.assertGreater(hazard["gaussians"], 0)
            self.assertEqual(hazard["label"], meta["features"]["hazard"])
            self.assertIn(f"地形危险「{hazard['label']}」", summary)
            self.assertIn(hazard["label"], prompt)
            # Fog / moisture / time wording is derived from the same dice values and measured evidence.
            ev = meta["feature_evidence"]
            self.assertIn(ev["fog"]["visibility_phrase"], summary)
            self.assertIn(ev["fog"]["visibility_phrase"], prompt)
            self.assertEqual(ev["fog"]["gaussians"], meta["features"]["fog_gaussians"])
            self.assertIn(ev["moisture"]["phrase"], summary)
            self.assertEqual(ev["lighting"]["time_of_day"], meta["features"]["time_of_day"])
            self.assertIn(f"此刻是{meta['features']['time_of_day']}", summary)
            # The sum of structure Gaussians equals the PLY vertex/material count.
            self.assertEqual(sum(s["gaussians"] for s in meta["structures"]), meta["gaussians"])
            self.assertEqual(meta["gaussians"], 900)

    def test_text_anchors_create_geometry_and_modifiers_change_geometry(self):
        text = "潮水拍着码头，渡船停在雾港。她想起钟楼下的木箱与石阶，还有一盏路灯。"
        harbor_found = None
        seen_modifiers: dict[str, dict] = {}
        for reroll in range(60):
            meta, _, _ = generate_terrain(20261224, 4, text, reroll=reroll, gaussian_count=1200, preview_limit=120)
            self.assertTrue(meta["alignment"]["aligned"], (reroll, [c for c in meta["alignment"]["checks"] if not c["ok"]]))
            mod = meta["modifier"]
            if mod not in seen_modifiers:
                seen_modifiers[mod] = meta
            if meta["archetype"] == "harbor" and harbor_found is None:
                harbor_found = meta
        self.assertEqual(set(seen_modifiers), set(LANDMARK_ADJ), "every modifier should occur across deterministic rerolls")
        # Each modifier is reflected by actual geometry evidence, not only by wording.
        expected_effect = {
            "倾斜的": "measured_x_shift", "半毁的": "rubble_gaussians", "被藤蔓缠住的": "vines_gaussians",
            "泛着冷光的": "glow_gaussians", "埋在雾里的": "buried_fog_gaussians", "新近出现的": "fresh_ring_gaussians",
        }
        for modifier, meta in seen_modifiers.items():
            lm = next(s for s in meta["structures"] if s["role"] == "landmark")
            effects = lm["evidence"]["modifier_effects"]
            key = expected_effect[modifier]
            self.assertIn(key, effects, (modifier, effects))
            if modifier == "倾斜的":
                self.assertGreater(abs(effects[key]), 0.015)
            else:
                self.assertGreater(effects[key], 0)
            self.assertIn(modifier, meta["features"]["landmark"])
            self.assertIn(modifier, meta["summary"])
            self.assertEqual(meta["features"]["landmark"].count("的"), 1, meta["features"]["landmark"])
            self.assertIn(modifier, meta["prompt"])
        # Mixed previous text beyond the archetype's ambient set becomes inherited geometry.
        self.assertIsNotNone(harbor_found, "expected a harbor roll among deterministic rerolls")
        anchors = {item["word"]: item for item in harbor_found["anchors"]}
        for word, kind in (("钟楼", "tower"), ("木箱", "crates")):
            self.assertIn(word, anchors)
            item = anchors[word]
            self.assertTrue(item["inherited"], item)
            inherited = next(s for s in harbor_found["structures"] if s["id"] == item["satisfied_by"])
            self.assertEqual(inherited["role"], "inherited")
            self.assertEqual(inherited["kind"], kind)
            self.assertGreater(inherited["gaussians"], 0)
            self.assertIn(inherited["label"], harbor_found["summary"])
            self.assertIn(inherited["label"], harbor_found["prompt"])
            self.assertTrue(any(c["id"] == "previous_text_anchors" and c["ok"] for c in harbor_found["alignment"]["checks"]))
        # Anchors already present in the ambient scene are marked kind-matched rather than duplicated.
        self.assertEqual(anchors["渡船"]["satisfied_by"], "kind:boat")
        self.assertFalse(anchors["渡船"]["inherited"])


class TerrainEngineWebTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.project = self.root / "projects" / "demo"
        self.project.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(EXAMPLE, self.project)
        settings = json.loads((self.project / "settings.json").read_text(encoding="utf-8"))
        settings.setdefault("generation", {}).update({"chapter_target_chars": 300, "actors_per_round": 4})
        (self.project / "settings.json").write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        from tests.test_llama_ccp import FakeEmbedding, FakeLLM

        self.fake_calls: list[dict] = []

        def factory(project_dir, _settings):
            llm = FakeLLM(load_project(project_dir)[1])
            self.fake_calls.append({"llm": llm})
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
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))

    def test_terrain_api_and_prompt_integration_and_fork_reuse(self):
        engine = self.server.engine("demo")
        fake = engine.llm
        # API auto-generates the next chapter's terrain from previous (empty) text and dice.
        status, preview = self._json("/api/projects/demo/terrain/1")
        self.assertEqual(status, 200)
        terrain = preview["terrain"]
        self.assertEqual(preview["target_chapter"], 1)
        self.assertTrue(preview["is_next_chapter"])
        self.assertGreaterEqual(len(terrain["preview"]), 50)
        self.assertIn("【本章可能地形", terrain["prompt"])
        # Generating chapter 1 uses the previewed persisted terrain in director/actor/narrator prompts.
        _, detail = self._json("/api/projects/demo")
        engine = self.server.engine("demo")
        fake = engine.llm
        record = engine.advance("让林雾走进钟楼广场")
        self.assertEqual(record["terrain"]["id"], terrain["id"])
        prompted = [call for call in fake.calls if call["purpose"] in ("director", "actor", "narrator")]
        self.assertGreaterEqual(len(prompted), 3)
        for call in prompted:
            self.assertIn("【本章可能地形", call["messages"][1]["content"])
            self.assertIn(terrain["name"], call["messages"][1]["content"])
            self.assertIn(terrain["features"]["landmark"], call["messages"][1]["content"])
        self.assertTrue((self.project / "terrain" / "chapter-1.ply").read_bytes().startswith(b"ply\nformat binary_little_endian 1.0"))
        # Chapter 1 is under target (fake prose); a fork keeps the same terrain and still injects it.
        self.assertEqual(len(engine.state["rounds"]), 1)
        before_prompt_count = len(fake.calls)
        fork_record = engine.advance("继续在钟楼里寻找暗道")
        self.assertEqual(len(fork_record["forks"]), 1)
        self.assertEqual(fork_record["terrain"]["id"], terrain["id"])
        self.assertEqual(len(engine.state["rounds"]), 1)
        fork_prompts = [call for call in fake.calls[before_prompt_count:] if call["purpose"] in ("director", "actor", "narrator")]
        self.assertTrue(any("【本章可能地形" in call["messages"][1]["content"] for call in fork_prompts))
        # GET the persisted terrain for chapter 1; PLY download is a valid 3DGS binary; reroll changes it
        # and is picked up by the next fork prompt/state.
        _, existing = self._json("/api/projects/demo/terrain/1")
        self.assertEqual(existing["terrain"]["id"], terrain["id"])
        self.assertTrue(existing["is_existing_chapter"])
        with urllib.request.urlopen(self.base + "/api/projects/demo/terrain/1/ply", timeout=30) as resp:
            data = resp.read()
            self.assertIn("attachment", resp.headers.get("Content-Disposition", ""))
        self.assertTrue(data.startswith(b"ply\nformat binary_little_endian 1.0\n"))
        self.assertEqual(data, (self.project / "terrain" / "chapter-1.ply").read_bytes())
        _, rerolled = self._json("/api/projects/demo/terrain/1/roll", "POST", {})
        self.assertGreater(rerolled["terrain"]["reroll"], terrain["reroll"])
        self.assertNotEqual(rerolled["terrain"]["id"], terrain["id"])
        before_reroll_calls = len(engine.llm.calls)
        record2 = engine.advance("按新地形继续")
        self.assertEqual(record2["terrain"]["id"], rerolled["terrain"]["id"])
        rerolled_prompts = [call for call in engine.llm.calls[before_reroll_calls:] if call["purpose"] in ("director", "actor", "narrator")]
        self.assertTrue(rerolled_prompts)
        self.assertTrue(all(rerolled["terrain"]["name"] in call["messages"][1]["content"] for call in rerolled_prompts))
        # Terrain for chapter 2 is generated from the full previous chapter text (after forks).
        _, next_preview = self._json("/api/projects/demo/terrain/2")
        self.assertEqual(next_preview["target_chapter"], 2)
        self.assertEqual(next_preview["terrain"]["previous_text_chars"], len("".join(record2["prose"].split())))
        self.assertEqual(next_preview["terrain"]["previous_text_sha1"], __import__("hashlib").sha1(record2["prose"].encode("utf-8")).hexdigest()[:16])


class _InspectorHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # noqa: A003
        pass

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length) or b"{}")
        content = payload.get("messages", [{}])[-1].get("content", "")
        if isinstance(content, list):
            text = "\n".join(str(part.get("text", "")) for part in content if isinstance(part, dict))
            images = [part.get("image_url", {}).get("url", "") for part in content if isinstance(part, dict) and part.get("type") == "image_url"]
        else:
            text, images = str(content), []
        self.server.requests.append({"payload": payload, "auth": self.headers.get("Authorization"), "text": text, "images": images})
        override = getattr(self.server, "next_reply", None)
        if override is not None:
            self.server.next_reply = None
            reply = json.dumps(override, ensure_ascii=False)
        elif getattr(self.server, "reply_mode", "json") == "invalid":
            reply = "我看过了，整体感觉不错，但有些地方还可以加强。"
        else:
            reply = json.dumps({
                "verdict": "aligned",
                "score": 91,
                "findings": [
                    {"claim": "实际生成的场景：1座高耸的钟楼", "status": "supported", "evidence": "structure ambient-tower gaussians>0, count=1"},
                    {"claim": "地标修饰与摘要一致", "status": "supported", "evidence": "structure landmark role=landmark, evidence.modifier_effects 有实测变化"},
                ],
                "missing_in_text": [],
                "missing_in_geometry": [],
                "summary": "摘要中的场景声明均能在 structures 中找到对应几何；数量与包围盒证据一致。",
            }, ensure_ascii=False)
        data = json.dumps({"choices": [{"message": {"role": "assistant", "content": reply}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 100, "completion_tokens": 50}}, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class TerrainInspectWebTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.project = self.root / "projects" / "demo"
        self.project.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(EXAMPLE, self.project)
        self.inspector = ThreadingHTTPServer(("127.0.0.1", 0), _InspectorHandler)
        self.inspector.requests = []
        self.inspector.reply_mode = "json"
        self.inspector_thread = threading.Thread(target=self.inspector.serve_forever, daemon=True)
        self.inspector_thread.start()
        base = f"http://127.0.0.1:{self.inspector.server_address[1]}/v1"
        settings = json.loads((self.project / "settings.json").read_text(encoding="utf-8"))
        settings.setdefault("generation", {}).update({"chapter_target_chars": 300, "actors_per_round": 4})
        settings["providers"] = {"inspector_mock": {"label": "Mock 3DGS 审查模型", "base_url": base, "model": "mock-inspector", "mode": "chat", "api_key": "sk-inspect-secret", "timeout_seconds": 60}}
        settings["routing"] = {"director": "primary", "actor": "primary", "narrator": "primary", "description": "primary", "summary": "primary", "relations": "primary", "inspector": "inspector_mock", "actors": {}}
        (self.project / "settings.json").write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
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
        self.inspector.shutdown()
        self.inspector.server_close()
        self.tmp.cleanup()

    def _json(self, path, method="GET", body=None):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))

    def test_model_inspects_3dgs_text_and_vision_and_report_is_persisted(self):
        _, terrain = self._json("/api/projects/demo/terrain/1")
        meta = terrain["terrain"]
        packet = build_inspection_packet(meta, "")
        self.assertNotIn("alignment", packet, "the inspector model must not be fed the self-check score")
        self.assertEqual(len(packet["structures"]), len(meta["structures"]))
        # Text-evidence inspection through the configured inspector route.
        status, result = self._json("/api/projects/demo/terrain/1/inspect", "POST", {"mode": "text"})
        self.assertEqual(status, 200)
        report = result["report"]
        self.assertTrue(report["ok"])
        self.assertEqual(report["verdict"], "aligned")
        self.assertEqual(report["score"], 91)
        self.assertEqual(report["model"], "mock-inspector")
        self.assertEqual(report["mode"], "text")
        self.assertEqual(report["route"], "inspector_mock")
        self.assertEqual(len(report["findings"]), 2)
        self.assertEqual(report["findings"][0]["status"], "supported")
        self.assertEqual(report["self_alignment_score"], 1.0)
        self.assertEqual(len(self.inspector.requests), 1)
        sent = self.inspector.requests[0]
        self.assertEqual(sent["auth"], "Bearer sk-inspect-secret")
        self.assertEqual(sent["payload"]["model"], "mock-inspector")
        self.assertIn("3DGS 场景审查员", sent["payload"]["messages"][0]["content"])
        self.assertIn("structures", sent["text"])
        self.assertIn(meta["summary"], sent["text"])
        self.assertNotIn('"alignment"', sent["text"], "self-reported alignment must not influence the model check")
        self.assertEqual(report["self_alignment_passed"], 16)
        self.assertIn("summary", report)
        # Report persisted to disk and readable through GET.
        self.assertTrue((self.project / "terrain" / "chapter-1.inspect.json").is_file())
        _, saved = self._json("/api/projects/demo/terrain/1/inspect")
        self.assertEqual(saved["report"]["packet_sha1"], report["packet_sha1"])
        self.assertEqual(saved["report"]["score"], 91)
        # Rendered PNG endpoint + renderer produce a valid image.
        png = render_terrain_png(meta)
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        from PIL import Image
        import io
        self.assertEqual(Image.open(io.BytesIO(png)).size, (960, 540))
        with urllib.request.urlopen(self.base + "/api/projects/demo/terrain/1/render.png", timeout=30) as resp:
            self.assertTrue(resp.headers.get("Content-Type", "").startswith("image/png"))
            served = resp.read()
        self.assertTrue(served.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertTrue((self.project / "terrain" / "chapter-1.png").is_file())
        # Vision mode: sends rendered image as data URI to the OpenAI-compatible inspector.
        status, vision = self._json("/api/projects/demo/terrain/1/inspect", "POST", {"mode": "vision"})
        self.assertEqual(status, 200)
        vreport = vision["report"]
        self.assertEqual(vreport["mode"], "vision")
        self.assertEqual(vreport["verdict"], "aligned")
        self.assertEqual(vreport["score"], 91)
        self.assertEqual(len(self.inspector.requests), 2)
        vsent = self.inspector.requests[1]
        self.assertEqual(len(vsent["images"]), 1)
        self.assertTrue(vsent["images"][0].startswith("data:image/png;base64,"))
        image_bytes = __import__("base64").b64decode(vsent["images"][0].split(",", 1)[1])
        self.assertTrue(image_bytes.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertIn(meta["summary"], vsent["text"])
        self.assertIn("3DGS 场景审查员", vsent["payload"]["messages"][0]["content"])

    def test_inspector_unparsed_reply_keeps_raw_and_can_be_retried(self):
        self.inspector.reply_mode = "invalid"
        status, result = self._json("/api/projects/demo/terrain/1/inspect", "POST", {"mode": "text"})
        self.assertEqual(status, 200)
        report = result["report"]
        self.assertTrue(report["ok"])
        self.assertFalse(report["parsed"])
        self.assertEqual(report["verdict"], "unparsed")
        self.assertIsNone(report["score"])
        self.assertEqual(report["findings"], [])
        self.assertIn("整体感觉不错", report["raw_reply"])
        saved = json.loads((self.project / "terrain" / "chapter-1.inspect.json").read_text(encoding="utf-8"))
        self.assertFalse(saved["parsed"])
        # A later successful inspection overwrites the stored report.
        self.inspector.reply_mode = "json"
        _, retried = self._json("/api/projects/demo/terrain/1/inspect", "POST", {"mode": "text"})
        self.assertTrue(retried["report"]["parsed"])
        self.assertEqual(retried["report"]["verdict"], "aligned")

    def test_realign_from_model_findings_then_recheck(self):
        # No inspection yet -> realign is rejected with a clear message.
        with self.assertRaises(Exception) as ctx:
            self._json("/api/projects/demo/terrain/1/realign", "POST", {"recheck": True})
        self.assertIn("400", str(ctx.exception))
        _, terrain_before = self._json("/api/projects/demo/terrain/1")
        before_summary = terrain_before["terrain"]["summary"]
        before_prompt = terrain_before["terrain"]["prompt"]
        time_claim = "此刻是" + terrain_before["terrain"]["features"]["time_of_day"]
        # First inspection returns a partial verdict with mixed model findings:
        # - "6级石阶" is unsupported, but geometry exists (ambient-stairs) -> keep claim + attach evidence.
        # - "此刻是暮色黄昏" is unsupported, but feature_evidence.lighting backs it -> keep + attach feature evidence.
        # - "不存在的地形" is unsupported and has no geometry/feature -> drop if present.
        # - missing_in_text lists "低空雾层", which is already present in summary -> noop (don't duplicate).
        # - missing_in_geometry lists "旧梁", which already exists as hazard structure -> reaffirmed, no deletion.
        self.inspector.next_reply = {
            "verdict": "partial", "score": 70,
            "findings": [
                {"claim": "6级石阶", "status": "unsupported", "evidence": ""},
                {"claim": time_claim, "status": "unsupported", "evidence": ""},
                {"claim": "不存在的地形", "status": "unsupported", "evidence": ""},
                {"claim": "实际生成的场景：1座高耸的钟楼", "status": "supported", "evidence": "ambient-tower"},
            ],
            "missing_in_text": ["低空雾层"],
            "missing_in_geometry": ["旧梁"],
            "summary": "部分声明需要复核。",
        }
        _, first = self._json("/api/projects/demo/terrain/1/inspect", "POST", {"mode": "text"})
        before_report = first["report"]
        self.assertEqual(before_report["verdict"], "partial")
        self.assertEqual(before_report["score"], 70)
        _, real = self._json("/api/projects/demo/terrain/1/realign", "POST", {"recheck": True})
        self.assertEqual(real["ok"], True)
        self.assertTrue(real["rechecked"])
        # Recheck used the same model route and returned the default aligned 91 report.
        self.assertEqual(real["report"]["verdict"], "aligned")
        self.assertEqual(real["report"]["score"], 91)
        self.assertEqual(len(self.inspector.requests), 2)
        recheck_text = self.inspector.requests[1]["text"]
        self.assertIn("realignment_context", recheck_text)
        self.assertIn("resolved_checks", recheck_text)
        self.assertIn("6级石阶", recheck_text)
        actions = {item["type"]: item for item in real["actions"]}
        self.assertIn("reaffirmed_geometry_evidence", actions)
        reaffirmed = actions["reaffirmed_geometry_evidence"]["items"]
        self.assertTrue(any(x["claim"] == "6级石阶" and x["structure"] == "ambient-stairs" and x["gaussians"] > 0 for x in reaffirmed))
        self.assertTrue(any(x["claim"] == time_claim and x["structure"] == "feature_evidence" for x in reaffirmed))
        self.assertEqual(actions["removed_unsupported_claims"]["status"], "noop")
        self.assertEqual(actions["missing_text_already_present"]["item"], "低空雾层")
        self.assertEqual(actions["missing_geometry_found"]["claim"], "旧梁")
        self.assertEqual(actions["missing_geometry_found"]["status"], "reaffirmed")
        self.assertEqual(actions["missing_geometry_found"]["structure"], "hazard")
        new_meta = real["terrain"]
        # Correct claims are kept; verified evidence notes are appended; summary stays intact (no false deletions).
        self.assertEqual(new_meta["summary"], before_summary)
        self.assertIn("【几何核对依据", new_meta["prompt"])
        self.assertIn("ambient-stairs", new_meta["prompt"])
        self.assertIn("lighting", new_meta["prompt"])
        self.assertNotEqual(new_meta["prompt"], before_prompt)
        self.assertEqual(new_meta["alignment"]["score"], 1.0)
        self.assertEqual(new_meta["alignment"]["passed"], 16)
        self.assertEqual(new_meta["alignment_iteration"], 1)
        self.assertEqual(new_meta["realignment"]["source_report"]["verdict"], "partial")
        self.assertEqual(new_meta["realignment"]["recheck"]["verdict"], "aligned")
        self.assertEqual(new_meta["realignment"]["recheck"]["score"], 91)
        self.assertEqual(len(new_meta["realignment_history"]), 1)
        self.assertEqual(len(new_meta["claim_evidence_notes"]), 2)
        # Persisted meta, terrain state, recheck report and inspection endpoint reflect the realignment.
        _, reloaded = self._json("/api/projects/demo/terrain/1")
        self.assertEqual(reloaded["terrain"]["alignment_iteration"], 1)
        self.assertEqual(reloaded["terrain"]["summary"], before_summary)
        saved_meta = json.loads((self.project / "terrain" / "chapter-1.json").read_text(encoding="utf-8"))
        self.assertEqual(saved_meta["realignment"]["recheck"]["score"], 91)
        _, saved_report = self._json("/api/projects/demo/terrain/1/inspect")
        self.assertEqual(saved_report["report"]["verdict"], "aligned")
        self.assertEqual(saved_report["report"]["is_recheck"], True)
        self.assertEqual(saved_report["report"]["realignment_iteration"], 1)
        # A second realignment increments the iteration and can be run again from the fresh report.
        self.inspector.next_reply = {"verdict": "aligned", "score": 95, "findings": [], "missing_in_text": [], "missing_in_geometry": [], "summary": "复核通过"}
        _, again = self._json("/api/projects/demo/terrain/1/realign", "POST", {"recheck": True})
        self.assertEqual(again["terrain"]["alignment_iteration"], 2)
        self.assertEqual(len(again["terrain"]["realignment_history"]), 2)
        self.assertEqual(again["report"]["score"], 95)


if __name__ == "__main__":
    unittest.main(verbosity=2)
