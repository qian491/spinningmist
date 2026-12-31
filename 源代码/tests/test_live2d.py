"""Card-driven Live2D Lite puppets: deterministic rig, auto materialisation, API."""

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

from llama_ccp import live2d
from llama_ccp.config import ensure_character_cards, list_character_card_paths, load_project
from llama_ccp.web import WorkbenchServer
from tests.test_llama_ccp import FakeEmbedding, FakeLLM

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "mist_harbor"


class Live2DStyleTests(unittest.TestCase):
    def test_card_fields_become_deterministic_traits(self):
        card = {
            "name": "测试角色",
            "role": "雾港调查员",
            "gender": "女",
            "age": "17岁",
            "appearance": "酒红色双马尾，琥珀色的眼睛；穿墨绿斗篷，戴银边眼镜，围着围巾，胸前别着星星饰物；脸颊有雀斑。",
            "personality": "爱笑、活泼，喜欢追问到底。",
            "voice": "语速轻快。",
        }
        style = live2d.style_from_card(card)
        self.assertEqual(style["hair_color_name"], "酒红")
        self.assertEqual(style["hair_style"], "twin_tails")
        self.assertEqual(style["eye_color_name"], "琥珀金")
        self.assertEqual(style["outfit_style"], "cape")
        self.assertEqual(style["outfit_color_name"], "翠绿")
        self.assertEqual(style["expression"], "smile")
        self.assertIn("眼镜", style["accessories"])
        self.assertIn("围巾", style["accessories"])
        self.assertIn("星芒", style["accessories"])
        self.assertIn("freckles", style["marks"])
        self.assertEqual(style, live2d.style_from_card(dict(card)), "same card must produce the same face/traits")
        svg = live2d.build_svg(card, style)
        self.assertTrue(svg.startswith("<svg "))
        self.assertIn('id="l2d-hair-back"', svg)
        self.assertIn('id="l2d-body"', svg)
        self.assertIn('id="l2d-head"', svg)
        self.assertIn('id="l2d-hair-front"', svg)
        self.assertIn('class="l2d-gaze"', svg)
        self.assertIn('data-mouth="wide"', svg)
        self.assertNotIn("<script", svg.lower())

    def test_untrusted_name_is_escaped_in_svg(self):
        card = {"name": '<script>alert("x")</script>', "appearance": "黑色长发", "role": "test", "gender": "", "age": "", "personality": "", "voice": ""}
        svg = live2d.build_svg(card)
        self.assertNotIn("<script>", svg)
        self.assertIn("&lt;script&gt;", svg)

    def test_ensure_materialises_before_first_chapter_and_rebuilds_only_changed_card(self):
        with tempfile.TemporaryDirectory() as td:
            project = Path(td) / "demo"
            shutil.copytree(EXAMPLE, project)
            ensure_character_cards(project)
            self.assertFalse((project / "state.json").exists(), "no chapter is needed for puppet generation")
            first = live2d.ensure_live2d_project(project)
            self.assertEqual(first["count"], 4)
            self.assertEqual(first["rebuilt"], 4)
            self.assertTrue((project / "live2d" / "林雾" / "character.svg").is_file())
            stored = json.loads((project / "live2d" / "林雾" / "model.json").read_text(encoding="utf-8"))
            self.assertEqual(stored["engine"], live2d.ENGINE)
            self.assertEqual(len(stored["layers"]), 4)
            self.assertEqual(stored["style"]["hair_style"], "bob")
            self.assertEqual(stored["style"]["hair_color_name"], "墨黑")
            self.assertEqual(stored["style"]["outfit_color_name"], "深蓝")
            self.assertIn("怀表", stored["style"]["accessories"])
            svg = (project / "live2d" / "林雾" / "character.svg").read_text(encoding="utf-8")
            self.assertIn("l2d-hair-back", svg)
            self.assertIn('data-mouth="wide"', svg)
            self.assertIn("l2d-iris-grad", svg)

            index_path = project / "live2d" / "index.json"
            before_mtime = index_path.stat().st_mtime_ns
            time.sleep(0.02)
            second = live2d.ensure_live2d_project(project)
            self.assertEqual(second["rebuilt"], 0)
            self.assertEqual(before_mtime, index_path.stat().st_mtime_ns, "unchanged cards must not rewrite the index on every page poll")

            card_path = list_character_card_paths(project)[0]
            card = json.loads(card_path.read_text(encoding="utf-8"))
            card["appearance"] = "银白色长发，穿墨绿长袍，佩戴月牙与星星饰物。"
            card_path.write_text(json.dumps(card, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            third = live2d.ensure_live2d_project(project)
            self.assertEqual(third["rebuilt"], 1)
            new_style = third["models"][0]["traits"]
            self.assertEqual(new_style["hair_style"], "long")
            self.assertEqual(new_style["hair_color"], "银白")
            self.assertEqual(new_style["outfit_style"], "robe")
            self.assertIn("月牙饰", new_style["accessories"])
            changed_svg = (project / "live2d" / "林雾" / "character.svg").read_text(encoding="utf-8")
            self.assertNotEqual(svg, changed_svg, "the rig must follow the edited card")

    def test_payload_rebuild_keeps_all_models_and_blocks_traversal(self):
        with tempfile.TemporaryDirectory() as td:
            project = Path(td) / "demo"
            shutil.copytree(EXAMPLE, project)
            ensure_character_cards(project)
            payload = live2d.live2d_payload(project)
            self.assertEqual(len(payload["models"]), 4)
            for item in payload["models"]:
                self.assertIn("<svg", item["svg"])
                self.assertEqual(item["model"]["name"], item["name"])
            rebuilt = live2d.live2d_payload(project, name=payload["models"][0]["name"], force=True)
            self.assertEqual(len(rebuilt["models"]), 4, "single-card rebuild must still return the full studio payload")
            self.assertEqual(rebuilt["rebuilt"], 1)
            self.assertIsNone(live2d.model_asset_path(project, "../characters"))
            self.assertIsNone(live2d.model_asset_path(project, "林雾", "../character.json"))
            self.assertEqual(live2d.model_asset_path(project, "林雾").name, "character.svg")


class Live2DWebTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        shutil.copytree(ROOT / "examples", self.root / "examples")
        shutil.copytree(ROOT / "templates", self.root / "templates")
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
        self.thread.join(4)
        self.tmp.cleanup()

    def _json(self, path, method="GET", body=None):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise AssertionError(f"HTTP {exc.code}: {exc.read().decode('utf-8', 'replace')}") from exc

    def test_new_project_gets_live2d_from_cards_and_api_exposes_full_rig(self):
        status, created = self._json("/api/library/create", "POST", {"name": "card_puppet", "title": "卡面纸偶", "template": "mist_harbor"})
        self.assertEqual(status, 200)
        project = self.root / "projects" / "card_puppet"
        self.assertTrue((project / "live2d" / "index.json").is_file(), "create_project must materialise puppets immediately")
        status, detail = self._json("/api/projects/card_puppet")
        self.assertEqual(detail["live2d"]["count"], 4)
        self.assertEqual(detail["live2d"]["engine"], live2d.ENGINE)
        status, payload = self._json("/api/projects/card_puppet/live2d")
        self.assertEqual(status, 200)
        self.assertEqual(payload["count"], 4)
        names = {item["name"] for item in payload["models"]}
        self.assertEqual(names, {"林雾", "沈砚", "顾潮", "白鹭"})
        lin = next(item for item in payload["models"] if item["name"] == "林雾")
        self.assertEqual(lin["traits"]["hair_color"], "墨黑")
        self.assertIn("l2d-eye-inner", lin["svg"])
        self.assertIn("l2d-mouth", lin["svg"])
        status, rebuilt = self._json("/api/projects/card_puppet/live2d/rebuild", "POST", {"name": "林雾"})
        self.assertEqual(status, 200)
        self.assertEqual(rebuilt["rebuilt"], 1)
        self.assertEqual(len(rebuilt["models"]), 4)

    def test_new_character_automatically_gets_its_own_puppet(self):
        self._json("/api/library/create", "POST", {"name": "new_cast", "title": "新角色纸偶", "template": "mist_harbor"})
        status, created = self._json("/api/projects/new_cast/characters", "POST", {
            "name": "迟夏", "role": "新任灯塔记录员", "gender": "女", "age": "19岁",
            "appearance": "银白色盘发，墨绿色的眼睛，穿着深蓝长袍，戴银边眼镜。",
            "personality": "冷静、倔强；喜欢独处。", "voice": "说话很轻。",
        })
        self.assertEqual(status, 200)
        live = self.root / "projects" / "new_cast" / "live2d" / "迟夏"
        self.assertTrue((live / "character.svg").is_file(), "create_character should produce the puppet before any generation")
        detail = created["detail"]
        self.assertEqual(detail["live2d"]["count"], 5)
        style = json.loads((live / "model.json").read_text(encoding="utf-8"))["style"]
        self.assertEqual(style["outfit_color_name"], "深蓝")
        self.assertIn("眼镜", style["accessories"])

    def test_static_assets_and_ide_page_include_new_studios(self):
        with urllib.request.urlopen(self.base + "/ide/", timeout=10) as resp:
            html = resp.read().decode("utf-8")
        for script in ("/ide/live2d-ui.js", "/ide/automation-ui.js"):
            self.assertIn(script, html)
            with urllib.request.urlopen(self.base + script, timeout=10) as asset:
                self.assertEqual(asset.status, 200)
                body = asset.read().decode("utf-8")
                self.assertIn("function ", body)
        self.assertIn('data-view="live2d"', html)
        self.assertIn('id="status-resource"', html)
        status, resources = self._json("/api/resources")
        self.assertEqual(status, 200)
        self.assertIn("resources", resources)
        self.assertIn("project_gates", resources)

    def test_hd_cubism_bundle_is_exposed_and_served(self):
        self._json("/api/library/create", "POST", {"name": "hd_cast", "title": "高保真测试", "template": "mist_harbor"})
        project = self.root / "projects" / "hd_cast"
        hd = project / "live2d_hd" / "linwu"
        hd.mkdir(parents=True)
        (hd / "linwu.model3.json").write_text(json.dumps({
            "Version": 3,
            "FileReferences": {"Moc": "linwu.moc3", "Motions": {"Idle": [], "Smile": [], "Talk": []}},
        }, ensure_ascii=False), encoding="utf-8")
        (hd / "linwu.moc3").write_bytes(b"MOC3" + b"\x00" * 28)
        (hd / "manifest.json").write_text(json.dumps({
            "schema": 1, "character": "林雾", "engine": "Live2D Cubism 5",
            "model_file": "linwu.model3.json", "moc_file": "linwu.moc3",
            "part_count": 24, "parameter_count": 31, "motion_count": 3,
            "physics": True, "auto_rig": "image2live2d native_moc_writer",
        }, ensure_ascii=False), encoding="utf-8")

        status, detail = self._json("/api/projects/hd_cast")
        self.assertEqual(detail["live2d"]["hd_count"], 1)
        self.assertEqual(detail["live2d"]["count"], 4)
        status, payload = self._json("/api/projects/hd_cast/live2d")
        self.assertEqual(payload["hd_count"], 1)
        lin = next(item for item in payload["models"] if item["name"] == "林雾")
        shen = next(item for item in payload["models"] if item["name"] == "沈砚")
        self.assertTrue(lin["hd"]["available"])
        self.assertEqual(lin["hd"]["part_count"], 24)
        self.assertEqual(lin["hd"]["parameter_count"], 31)
        self.assertEqual(lin["hd"]["motion_groups"], ["Idle", "Smile", "Talk"])
        self.assertFalse(shen["hd"]["available"])

        status, hd_payload = self._json("/api/projects/hd_cast/live2d-hd?name=" + urllib.parse.quote("林雾"))
        self.assertEqual(status, 200)
        self.assertEqual(hd_payload["count"], 1)
        model_url = hd_payload["models"][0]["model_url"]
        self.assertIn("/live2d-hd-file/linwu/linwu.model3.json", model_url)
        with urllib.request.urlopen(self.base + model_url, timeout=10) as response:
            self.assertEqual(response.headers.get_content_type(), "application/json")
            self.assertEqual(json.loads(response.read().decode("utf-8"))["Version"], 3)
        moc_url = model_url.rsplit("/", 1)[0] + "/linwu.moc3"
        with urllib.request.urlopen(self.base + moc_url, timeout=10) as response:
            self.assertEqual(response.headers.get_content_type(), "application/octet-stream")
            self.assertEqual(response.read(4), b"MOC3")
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(self.base + "/api/projects/hd_cast/live2d-hd-file/" + urllib.parse.quote("../settings.json", safe=""), timeout=10)
        self.assertEqual(caught.exception.code, 400)

        with urllib.request.urlopen(self.base + "/ide/live2d-ui.js", timeout=10) as response:
            self.assertIn("buildLive2dHdPane", response.read().decode("utf-8"))
        for asset in ("/hd/player.html", "/hd/player.js", "/hd/vendor/pixi.min.js", "/hd/vendor/cubism4.min.js", "/hd/vendor/live2dcubismcore.min.js"):
            with urllib.request.urlopen(self.base + asset, timeout=10) as response:
                self.assertEqual(response.status, 200)

    def test_live2d_hd_scan_skips_incomplete_bundles(self):
        project = self.root / "projects" / "scan_cast"
        hd = project / "live2d_hd" / "broken"
        hd.mkdir(parents=True)
        (hd / "manifest.json").write_text(json.dumps({
            "character": "坏模型", "model_file": "missing.model3.json", "moc_file": "missing.moc3",
        }), encoding="utf-8")
        self.assertEqual(live2d.list_live2d_hd(project), [])
        (hd / "manifest.json").write_text(json.dumps({
            "character": "穿越模型", "model_file": "../../settings.json", "moc_file": "x.moc3",
        }), encoding="utf-8")
        self.assertEqual(live2d.list_live2d_hd(project), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
