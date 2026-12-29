"""Tests for v0.4.8: local GGUF auto-scan and Spinning Mist series naming / project rename."""

from __future__ import annotations

import json
import os
import shutil
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from llama_ccp import model_scan
from llama_ccp import web as web_mod
from llama_ccp.config import load_project
from llama_ccp.web import WorkbenchServer

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "mist_harbor"


def make_gguf(path: Path, *, arch: str, name: str, ctx: int = 4096, emb: int = 2048, file_type: int = 15) -> Path:
    """Write a minimal valid GGUF header with metadata only (no tensors / weights)."""
    kvs = [
        ("general.architecture", 8, arch),
        ("general.name", 8, name),
        (f"{arch}.context_length", 4, ctx),
        (f"{arch}.embedding_length", 4, emb),
        (f"{arch}.block_count", 4, 32),
        ("general.file_type", 4, file_type),
    ]
    out = bytearray(struct.pack("<4sIQQ", b"GGUF", 3, 0, len(kvs)))
    for key, value_type, value in kvs:
        key_bytes = key.encode("utf-8")
        out += struct.pack("<Q", len(key_bytes)) + key_bytes + struct.pack("<I", value_type)
        if value_type == 8:
            raw = str(value).encode("utf-8")
            out += struct.pack("<Q", len(raw)) + raw
        elif value_type == 4:
            out += struct.pack("<I", int(value))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(out))
    return path


class LocalModelScanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.project = self.root / "projects" / "demo"
        self.project.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(EXAMPLE, self.project)
        self.external = self.root / "external_models"
        self.extra = self.root / "extra_models"
        self.models_dir = self.root / "models"
        self.models_dir.mkdir()
        self.fake_home = self.root / "home"
        self.fake_home.mkdir()
        self.llama_path = make_gguf(self.external / "Llama-Test-7B-Instruct-Q4_K_M.gguf", arch="llama", name="Llama Test 7B", ctx=8192, emb=4096, file_type=15)
        self.bge_path = make_gguf(self.external / "bge-small-en-Q8_0.gguf", arch="bert", name="BGE Small EN", ctx=512, emb=384, file_type=7)
        self.mystery_path = make_gguf(self.models_dir / "Mystery-Chat-Q5_K_M.gguf", arch="qwen2", name="Mystery Chat", ctx=32768, emb=2048, file_type=17)
        self.deep_path = make_gguf(self.models_dir / "nested" / "Deep-14B-Q4_K_M.gguf", arch="llama", name="Deep 14B", ctx=4096, emb=5120)
        self.coder_path = make_gguf(self.extra / "Custom-Coder-3B-Q4_K_M.gguf", arch="llama", name="Custom Coder 3B", ctx=4096, emb=2048)
        (self.models_dir / "notes.txt").write_text("not a model", encoding="utf-8")
        self.alt_bge = make_gguf(self.models_dir / "bge-m3-alt-Q8_0.gguf", arch="bert", name="BGE M3 Alt", ctx=8192, emb=1024, file_type=7)
        settings_path = self.project / "settings.json"
        settings = json.loads(settings_path.read_text(encoding="utf-8"))
        settings.setdefault("llm", {})["model_path"] = str(self.llama_path)
        settings["llm"]["auto_start"] = True
        settings.setdefault("embedding", {}).update({"model_path": str(self.bge_path), "enabled": True, "auto_start": True})
        settings_path.write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        self.env = mock.patch.dict(os.environ, {"LLAMA_CCP_MODEL_DIRS": str(self.extra), "USERPROFILE": str(self.fake_home), "HOME": str(self.fake_home)})
        self.env.start()
        self.probe = mock.patch.object(web_mod, "probe_server", return_value=(False, ""))
        self.probe.start()
        self.server = WorkbenchServer("127.0.0.1", 0, root=self.root, default_project=str(self.project))

    def tearDown(self):
        self.server.server_close()
        self.probe.stop()
        self.env.stop()
        self.tmp.cleanup()

    def test_scan_discovers_models_metadata_roles_and_sources(self):
        payload = self.server.local_models_payload("demo")
        models = {m["filename"]: m for m in payload["models"]}
        self.assertEqual(set(models), {
            "Llama-Test-7B-Instruct-Q4_K_M.gguf", "bge-small-en-Q8_0.gguf", "Mystery-Chat-Q5_K_M.gguf",
            "Deep-14B-Q4_K_M.gguf", "Custom-Coder-3B-Q4_K_M.gguf", "bge-m3-alt-Q8_0.gguf",
        })
        self.assertNotIn("notes.txt", models)
        self.assertEqual(payload["counts"]["total"], 6)
        self.assertEqual(payload["counts"]["llm"], 4)
        self.assertEqual(payload["counts"]["embedding"], 2)
        # GGUF header metadata (read without loading weights).
        llama = models["Llama-Test-7B-Instruct-Q4_K_M.gguf"]
        self.assertEqual(llama["name"], "Llama Test 7B")
        self.assertEqual(llama["architecture"], "llama")
        self.assertEqual(llama["context_length"], 8192)
        self.assertEqual(llama["embedding_length"], 4096)
        self.assertEqual(llama["params"], "7B")
        self.assertEqual(llama["quant"], "Q4_K_M")
        self.assertEqual(llama["kind"], "chat")
        self.assertEqual(llama["roles"], ["llm"])
        self.assertEqual(llama["configured_for"], ["llm"])
        self.assertEqual(llama["source"], "已配置模型目录")
        bge = models["bge-small-en-Q8_0.gguf"]
        self.assertEqual(bge["kind"], "embedding")
        self.assertEqual(bge["roles"], ["embedding"])
        self.assertEqual(bge["configured_for"], ["embedding"])
        self.assertEqual(bge["context_length"], 512)
        self.assertEqual(bge["embedding_length"], 384)
        mystery = models["Mystery-Chat-Q5_K_M.gguf"]
        self.assertEqual(mystery["architecture"], "qwen2")
        self.assertEqual(mystery["context_length"], 32768)
        self.assertEqual(mystery["params"], "")
        self.assertEqual(mystery["quant"], "Q5_K_M")
        self.assertEqual(mystery["source"], "项目 models/ 目录")
        self.assertEqual(mystery["configured_for"], [])
        deep = models["Deep-14B-Q4_K_M.gguf"]
        self.assertEqual(deep["params"], "14B")
        self.assertEqual(deep["source"], "项目 models/ 目录", "nested model is found by recursive scan")
        self.assertEqual(models["Custom-Coder-3B-Q4_K_M.gguf"]["source"], "LLAMA_CCP_MODEL_DIRS")
        self.assertEqual(models["Custom-Coder-3B-Q4_K_M.gguf"]["params"], "3B")
        # configured models sort first within role order
        self.assertEqual(payload["models"][0]["filename"], "Llama-Test-7B-Instruct-Q4_K_M.gguf")
        self.assertEqual(payload["models"][1]["filename"], "bge-small-en-Q8_0.gguf")
        self.assertEqual(payload["configured"]["llm"], str(self.llama_path.resolve()))
        self.assertEqual(payload["configured"]["embedding"], str(self.bge_path.resolve()))
        self.assertTrue(any(str(self.external.resolve()) == root["path"] for root in payload["roots"]))

    def test_apply_scanned_model_for_llm_and_embedding_and_validation(self):
        # invalid path / wrong role are rejected before touching settings.
        outside = make_gguf(self.root / "outside" / "Not-Scanned.gguf", arch="llama", name="Not Scanned")
        with self.assertRaises(Exception) as ctx:
            self.server.apply_scanned_model("demo", {"path": str(outside), "role": "llm"})
        self.assertIn("不在本地模型扫描目录", str(ctx.exception))
        with self.assertRaises(Exception) as ctx:
            self.server.apply_scanned_model("demo", {"path": str(self.bge_path), "role": "llm"})
        self.assertIn("向量/嵌入模型不能作为本地生成模型", str(ctx.exception))
        with self.assertRaises(Exception) as ctx:
            self.server.apply_scanned_model("demo", {"path": str(self.mystery_path), "role": "embedding"})
        self.assertIn("不是向量/嵌入模型", str(ctx.exception))
        with self.assertRaises(Exception):
            self.server.apply_scanned_model("demo", {"path": str(self.mystery_path), "role": "bogus"})
        # apply a scanned chat model as the local generator.
        result = self.server.apply_scanned_model("demo", {"path": str(self.mystery_path), "role": "llm"})
        self.assertTrue(result["ok"])
        self.assertEqual(result["model"]["filename"], "Mystery-Chat-Q5_K_M.gguf")
        settings = json.loads((self.project / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(Path(settings["llm"]["model_path"]), self.mystery_path.resolve())
        self.assertEqual(settings["llm"]["model"], result["model"]["alias"])
        self.assertEqual(settings["llm"]["mode"], "chat")
        self.assertTrue(settings["llm"]["auto_start"])
        self.assertEqual(settings["llm"]["server"]["ctx_size"], 8192, "context is clamped to 8192 for local safety")
        self.assertTrue(result["runtime"]["llm"]["configured"])
        self.assertIn("Mystery-Chat-Q5_K_M.gguf", [m["filename"] for m in result["local_models"]["models"] if "llm" in m["configured_for"]])
        self.assertEqual(Path(settings["embedding"]["model_path"]), self.bge_path.resolve(), "embedding path untouched")
        # apply a scanned embedding model as the vector model.
        result2 = self.server.apply_scanned_model("demo", {"path": str(self.alt_bge), "role": "embedding"})
        self.assertTrue(result2["ok"])
        settings2 = json.loads((self.project / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(Path(settings2["embedding"]["model_path"]), self.alt_bge.resolve())
        self.assertEqual(settings2["embedding"]["model"], result2["model"]["alias"])
        self.assertTrue(settings2["embedding"]["enabled"])
        self.assertTrue(settings2["embedding"]["auto_start"])
        # changes are persisted, validated config loads, and the configured markers update.
        load_project(self.project)
        payload = self.server.local_models_payload("demo")
        configured_map = {m["filename"]: m["configured_for"] for m in payload["models"]}
        self.assertEqual(configured_map["Mystery-Chat-Q5_K_M.gguf"], ["llm"])
        self.assertEqual(configured_map["bge-m3-alt-Q8_0.gguf"], ["embedding"])
        self.assertEqual(configured_map["Llama-Test-7B-Instruct-Q4_K_M.gguf"], [])
        # cannot switch models during a running generation.
        self.server.active_jobs["demo"] = object()  # type: ignore[assignment]
        try:
            with self.assertRaises(Exception) as busy:
                self.server.apply_scanned_model("demo", {"path": str(self.coder_path), "role": "llm"})
            self.assertIn("正在生成", str(busy.exception))
            self.assertEqual(Path(json.loads((self.project / "settings.json").read_text(encoding="utf-8"))["llm"]["model_path"]), self.mystery_path.resolve())
        finally:
            self.server.active_jobs.pop("demo", None)

    def test_metadata_reader_handles_garbage_files(self):
        bad = self.models_dir / "Broken-Q4_K_M.gguf"
        bad.write_bytes(b"not a gguf at all")
        empty = self.models_dir / "Empty.gguf"
        empty.write_bytes(b"")
        payload = self.server.local_models_payload("demo")
        by_name = {m["filename"]: m for m in payload["models"]}
        self.assertIn("Broken-Q4_K_M.gguf", by_name)
        self.assertEqual(by_name["Broken-Q4_K_M.gguf"]["quant"], "Q4_K_M", "falls back to filename hints")
        self.assertIn("Empty.gguf", by_name)
        self.assertEqual(by_name["Empty.gguf"]["size_bytes"], 0)


class ProjectRenameTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.project = self.root / "projects" / "demo"
        self.project.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(EXAMPLE, self.project)
        from tests.test_llama_ccp import FakeEmbedding, FakeLLM

        self.server = WorkbenchServer(
            "127.0.0.1", 0, root=self.root,
            default_project=str(self.project),
            llm_factory=lambda project_dir, settings: FakeLLM(load_project(project_dir)[1]),
            embedding_factory=lambda project_dir, settings: FakeEmbedding(),
        )
        self.engine = self.server.engine("demo")
        self.record = self.engine.advance("重命名前的第一章")
        self.server.update_project_meta("demo", {"favorite": True, "tags": ["mist", "系列"]})

    def tearDown(self):
        self.server.server_close()
        self.tmp.cleanup()

    def test_rename_title_and_folder_preserves_chapters_meta_and_rewrites_titles(self):
        state_before = json.loads((self.project / "state.json").read_text(encoding="utf-8"))
        shorthand_before = json.loads((self.project / "shorthand.json").read_text(encoding="utf-8"))
        result = self.server.rename_project("demo", {"title": "Spinning Mist 07 · 潮汐回声", "name": "spinning_mist_07"})
        self.assertTrue(result["ok"])
        self.assertTrue(result["renamed"])
        self.assertEqual(result["id"], "spinning_mist_07")
        self.assertEqual(result["old_id"], "demo")
        self.assertFalse(self.project.exists())
        new_path = self.root / "projects" / "spinning_mist_07"
        self.assertTrue(new_path.is_dir())
        # chapters / state / memory / shorthand values all preserved.
        state_after = json.loads((new_path / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state_after, state_before)
        self.assertEqual(state_after["rounds"][0]["prose"], self.record["prose"])
        self.assertTrue((new_path / "memory_vectors.json").exists())
        self.assertTrue((new_path / "terrain" / "chapter-1.json").exists())
        shorthand_after = json.loads((new_path / "shorthand.json").read_text(encoding="utf-8"))
        self.assertEqual(shorthand_after["title"], "Spinning Mist 07 · 潮汐回声")
        self.assertEqual(shorthand_after["symmetric"], shorthand_before["symmetric"])
        self.assertEqual(shorthand_after["directed"], shorthand_before["directed"])
        # world title + generated novel heading reflect the new title.
        world = json.loads((new_path / "world.json").read_text(encoding="utf-8"))
        self.assertEqual(world["title"], "Spinning Mist 07 · 潮汐回声")
        novel = (new_path / "novel.md").read_text(encoding="utf-8")
        self.assertIn("# 《Spinning Mist 07 · 潮汐回声》", novel)
        self.assertIn(self.record["prose"][:12], novel)
        # library / detail / meta follow the new id; old id is gone.
        detail = self.server.project_detail("spinning_mist_07")
        self.assertEqual(detail["title"], "Spinning Mist 07 · 潮汐回声")
        self.assertEqual(self.server.registry.get("spinning_mist_07"), new_path.resolve())
        self.assertNotIn("demo", self.server.registry)
        self.assertEqual(self.server._default_project_path, new_path.resolve())
        library = self.server.library_payload()
        item = next(p for p in library["projects"] if p["id"] == "spinning_mist_07")
        self.assertEqual(item["title"], "Spinning Mist 07 · 潮汐回声")
        self.assertTrue(item["favorite"])
        self.assertEqual(item["tags"], ["mist", "系列"])
        meta = json.loads((self.root / "projects" / ".library_meta.json").read_text(encoding="utf-8"))
        self.assertIn("spinning_mist_07", meta["projects"])
        self.assertNotIn("demo", meta["projects"])
        with self.assertRaises(Exception):
            self.server.project_detail("demo")
        # title-only rename keeps the same folder and rewrites novel/shorthand again.
        result2 = self.server.rename_project("spinning_mist_07", {"title": "Spinning Mist 07 · 雾中回响", "name": "spinning_mist_07"})
        self.assertFalse(result2["renamed"])
        self.assertEqual(result2["id"], "spinning_mist_07")
        self.assertEqual(json.loads((new_path / "world.json").read_text(encoding="utf-8"))["title"], "Spinning Mist 07 · 雾中回响")
        self.assertIn("# 《Spinning Mist 07 · 雾中回响》", (new_path / "novel.md").read_text(encoding="utf-8"))
        # the renamed project still works for generation (engine cache rebuilt under the new id).
        second = self.server.engine("spinning_mist_07").advance("重命名后的续写")
        self.assertEqual(second["number"], 1, "target 2000 => next generation is an in-chapter fork")
        self.assertTrue(second.get("forks"))

    def test_rename_validation_collisions_and_busy_guard(self):
        self.server.clone_project({"source_id": "demo", "name": "other_project", "title": "另一个项目"})
        with self.assertRaises(Exception) as ctx:
            self.server.rename_project("other_project", {"name": "demo"})
        self.assertIn("已存在", str(ctx.exception))
        with self.assertRaises(Exception) as ctx:
            self.server.rename_project("demo", {"name": "bad/name"})
        self.assertIn("不能包含", str(ctx.exception))
        with self.assertRaises(Exception) as ctx:
            self.server.rename_project("demo", {"title": "   "})
        self.assertIn("标题不能为空", str(ctx.exception))
        with self.assertRaises(Exception) as ctx:
            self.server.rename_project("demo", {"title": "x" * 81})
        self.assertIn("80", str(ctx.exception))
        noop = self.server.rename_project("demo", {"title": "Spinning Mist 01 · 雾港钟声", "name": "demo"})
        self.assertFalse(noop["renamed"])
        self.assertIn("没有需要修改", noop["message"])
        self.assertTrue(self.project.is_dir())
        self.server.active_jobs["demo"] = object()  # type: ignore[assignment]
        try:
            with self.assertRaises(Exception) as busy:
                self.server.rename_project("demo", {"title": "忙时不可改", "name": "busy_name"})
            self.assertIn("正在生成", str(busy.exception))
            self.assertTrue(self.project.is_dir())
        finally:
            self.server.active_jobs.pop("demo", None)


class SpinningMistBrandingTests(unittest.TestCase):
    def test_brand_and_series_naming_assets(self):
        main_js = (ROOT / "desktop" / "main.js").read_text(encoding="utf-8")
        self.assertIn('const APP_TITLE = "Spinning Mist";', main_js)
        self.assertIn('"spinning_mist_01"', main_js)
        self.assertIn('"auto_vector_demo"', main_js, "fallback for old checkouts")
        package = json.loads((ROOT / "desktop" / "package.json").read_text(encoding="utf-8"))
        self.assertEqual(package["productName"], "Spinning Mist")
        self.assertEqual(package["version"], "0.11.0")
        splash = (ROOT / "desktop" / "splash.html").read_text(encoding="utf-8")
        self.assertIn("<h1>Spinning Mist</h1>", splash)
        self.assertIn('<div class="logo"><img src="assets/icon.svg" alt="Spinning Mist"></div>', splash)
        self.assertNotIn("创作台", splash)
        index = (ROOT / "llama_ccp" / "web" / "ide" / "index.html").read_text(encoding="utf-8")
        self.assertIn("<title>Spinning Mist</title>", index)
        self.assertIn('<div class="title-logo"><img src="/ide/icon.svg" alt="Spinning Mist"', index)
        self.assertIn('rel="icon" type="image/svg+xml" href="/ide/icon.svg"', index)
        self.assertIn("Spinning Mist", index)
        self.assertNotIn("Spinning Mist 创作台", index)
        app_js = (ROOT / "llama_ccp" / "web" / "ide" / "app.js").read_text(encoding="utf-8")
        for token in ("Spinning Mist", "nextSpinningMistDefaults", "spinning_mist_", "openRenameModal", "/rename", "Spinning Mist 系列命名建议", "重命名作品与目录", "buildLocalScanCard", "ensureLocalModels", "applyScannedModel", "/api/local-models?", "/api/models/scan/apply", "设为生成模型", "设为向量模型", "重新扫描本地模型"):
            self.assertIn(token, app_js, token)
        web_py = (ROOT / "llama_ccp" / "web.py").read_text(encoding="utf-8")
        for token in ("Spinning Mist 01 · 雾港钟声（悬疑示例）", "Spinning Mist · 空白新作", "/api/local-models", "/api/models/scan/apply", 'rest == ["rename"]', "def rename_project", "def local_models_payload", "def apply_scanned_model"):
            self.assertIn(token, web_py, token)
        example = json.loads((ROOT / "examples" / "mist_harbor" / "world.json").read_text(encoding="utf-8"))
        self.assertEqual(example["title"], "Spinning Mist 01 · 雾港钟声")
        blank = json.loads((ROOT / "templates" / "blank" / "world.json").read_text(encoding="utf-8"))
        self.assertEqual(blank["title"], "Spinning Mist · 新作")
        iss = (ROOT / "installer" / "llama-ccp.iss").read_text(encoding="utf-8-sig")
        self.assertIn('#define MyAppName "Spinning Mist"', iss)
        self.assertIn('#define MyAppPublisher "Spinning Mist"', iss)
        self.assertIn("OutputBaseFilename=SpinningMist-Setup-{#MyAppVersion}", iss)
        launcher = (ROOT / "tools" / "launch_workbench.py").read_text(encoding="utf-8")
        self.assertIn('"spinning_mist_01"', launcher)
        scanner = (ROOT / "llama_ccp" / "model_scan.py").read_text(encoding="utf-8")
        self.assertIn("def scan_roots", scanner)
        self.assertIn("def _read_gguf_meta", scanner)
        # New tech icon: one faceted five-point star, no letters "SM"/"LC", and no text nodes in the SVG.
        icon_svg = (ROOT / "desktop" / "assets" / "icon.svg").read_text(encoding="utf-8")
        web_svg = (ROOT / "llama_ccp" / "web" / "ide" / "icon.svg").read_text(encoding="utf-8")
        self.assertEqual(icon_svg, web_svg)
        self.assertIn('aria-label="Spinning Mist"', icon_svg)
        self.assertNotIn("<text", icon_svg)
        self.assertNotIn(">SM<", icon_svg)
        self.assertNotIn(">LC<", icon_svg)
        self.assertIn('id="star-mark"', icon_svg)
        self.assertEqual(icon_svg.count('id="star-mark"'), 1, "the mark should be a single star")
        self.assertIn('<linearGradient id="star"', icon_svg)
        self.assertIn('<div class="title-logo"><img', index)
        self.assertNotIn('<span>SM</span>', index)
        icon_png = ROOT / "desktop" / "assets" / "icon.png"
        icon_ico = ROOT / "desktop" / "assets" / "icon.ico"
        self.assertTrue(icon_png.is_file() and icon_png.stat().st_size > 50000)
        self.assertTrue(icon_ico.is_file() and icon_ico.stat().st_size > 20000)
        from PIL import Image
        with Image.open(icon_png) as image:
            self.assertEqual(image.size, (1024, 1024))
        with Image.open(icon_ico) as image:
            self.assertIn((256, 256), image.info.get("sizes", set()))
        icon_script = (ROOT / "desktop" / "make_icon.py").read_text(encoding="utf-8")
        self.assertNotIn("ImageFont", icon_script, "the new icon must not draw letters")
        self.assertNotIn('text = "', icon_script)
        self.assertIn("star_vertices", icon_script)
        self.assertIn("STAR_POINTS", icon_script)
        self.assertNotIn("arm_points", icon_script)
        self.assertIn("write_svg", icon_script)
        # Branding suffix "创作台" is gone from the desktop title/splash/installer name.
        self.assertNotIn("Spinning Mist 创作台", main_js)
        self.assertNotIn("Spinning Mist 创作台", splash)
        self.assertNotIn('MyAppName "Spinning Mist 创作台"', iss)


if __name__ == "__main__":
    unittest.main(verbosity=2)
