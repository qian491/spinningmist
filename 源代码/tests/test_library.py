from __future__ import annotations

import json
import shutil
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from urllib.parse import quote
from pathlib import Path

from llama_ccp.config import load_project, read_json
from llama_ccp.web import WorkbenchServer

ROOT = Path(__file__).resolve().parents[1]


class LibraryApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.project = self.root / "projects" / "demo"
        shutil.copytree(ROOT / "examples", self.root / "examples")
        shutil.copytree(ROOT / "templates", self.root / "templates")
        self.project.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(ROOT / "examples" / "mist_harbor", self.project)
        from tests.test_llama_ccp import FakeEmbedding, FakeLLM

        self.server = WorkbenchServer(
            "127.0.0.1", 0, root=self.root,
            llm_factory=lambda project, settings: FakeLLM(load_project(project)[1]),
            embedding_factory=lambda project, settings: FakeEmbedding(),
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
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            payload = json.loads(exc.read().decode("utf-8"))
            raise LibraryHttpError(exc.code, payload.get("error", "")) from exc

    def _wait_generation(self, pid):
        for _ in range(300):
            _, detail = self._json(f"/api/projects/{pid}")
            if not detail["running"] and detail["rounds"]:
                return detail
            time.sleep(0.03)
        self.fail("generation did not finish")

    def test_static_library_ui_and_initial_payload(self):
        with urllib.request.urlopen(self.base + "/", timeout=10) as response:
            html = response.read().decode("utf-8")
        for token in ('id="tab-library"', 'id="open-create-modal"', 'id="library-search"', 'id="modal-backdrop"', 'data-tab="library"'):
            self.assertIn(token, html)
        with urllib.request.urlopen(self.base + "/static/app.js", timeout=10) as response:
            js = response.read().decode("utf-8")
        for token in ("loadLibrary", "renderLibrary", "openCreateModal", "openCloneModal", "openArchiveModal", "openRestoreModal", "openTagsModal", "toggleFavorite"):
            self.assertIn(token, js)
        with urllib.request.urlopen(self.base + "/static/style.css", timeout=10) as response:
            css = response.read().decode("utf-8")
        self.assertIn(".library-grid", css)
        self.assertIn("TECH THEME", css)
        _, lib = self._json("/api/library")
        self.assertEqual([p["id"] for p in lib["projects"]], ["demo"])
        self.assertEqual(lib["archived"], [])
        self.assertEqual(lib["stats"]["projects"], 1)
        self.assertEqual(lib["stats"]["chapters"], 0)
        self.assertEqual(lib["stats"]["favorites"], 0)
        demo = lib["projects"][0]
        self.assertEqual(demo["characters"], 4)
        self.assertEqual(demo["character_names"], ["林雾", "沈砚", "顾潮", "白鹭"])
        self.assertEqual(demo["status"], "empty")
        self.assertEqual(demo["relations_count"], 6)
        self.assertEqual(demo["events_cards"], 24)
        self.assertEqual(demo["favorite"], False)
        self.assertEqual(demo["tags"], [])
        self.assertTrue(demo["accent"].startswith("#"))
        self.assertIn("created_at", demo)
        self.assertIn("updated_at", demo)
        self.assertEqual({t["id"] for t in lib["templates"]}, {"mist_harbor", "blank"})
        self.assertIn("primary_model", lib["system"])

    def test_metadata_favorite_and_tags_validation(self):
        status, response = self._json("/api/projects/demo/meta", "PUT", {"favorite": True, "tags": ["悬疑", " 港城 ", "悬疑", "#群像"]})
        self.assertEqual(status, 200)
        self.assertEqual(response["meta"], {"favorite": True, "tags": ["悬疑", "港城", "群像"]})
        self.assertEqual(response["library"]["stats"]["favorites"], 1)
        _, lib = self._json("/api/library")
        item = lib["projects"][0]
        self.assertTrue(item["favorite"])
        self.assertEqual(item["tags"], ["悬疑", "港城", "群像"])
        # Persistence across server restart (reload metadata file).
        meta = read_json(self.root / "projects" / ".library_meta.json")
        self.assertEqual(meta["projects"]["demo"]["tags"], ["悬疑", "港城", "群像"])
        # Toggle favorite off while keeping tags.
        _, response = self._json("/api/projects/demo/meta", "PUT", {"favorite": False})
        self.assertFalse(response["meta"]["favorite"])
        self.assertEqual(response["meta"]["tags"], ["悬疑", "港城", "群像"])
        with self.assertRaises(LibraryHttpError) as ctx:
            self._json("/api/projects/demo/meta", "PUT", {"favorite": "yes"})
        self.assertEqual(ctx.exception.status, 400)
        with self.assertRaises(LibraryHttpError) as ctx:
            self._json("/api/projects/demo/meta", "PUT", {"tags": [f"t{i}" for i in range(9)]})
        self.assertEqual(ctx.exception.status, 400)
        with self.assertRaises(LibraryHttpError) as ctx:
            self._json("/api/projects/demo/meta", "PUT", {"tags": ["x" * 17]})
        self.assertEqual(ctx.exception.status, 400)
        with self.assertRaises(LibraryHttpError) as ctx:
            self._json("/api/projects/nope/meta", "PUT", {"favorite": True})
        self.assertEqual(ctx.exception.status, 400)

    def test_create_project_validation_and_generation_stats(self):
        status, created = self._json("/api/library/create", "POST", {
            "name": "星海新卷", "title": "星海遗卷", "template": "mist_harbor",
            "premise": "一座漂浮在星海中的图书馆。", "tags": ["科幻", "冒险"], "seed": 42,
        })
        self.assertEqual(status, 200)
        self.assertEqual(created["id"], "星海新卷")
        summary = created["summary"]
        self.assertEqual(summary["title"], "星海遗卷")
        self.assertEqual(summary["rounds"], 0)
        self.assertEqual(summary["characters"], 4)
        self.assertEqual(summary["favorite"], False)
        self.assertEqual(summary["tags"], ["科幻", "冒险"])
        self.assertEqual(summary["seed"], 42)
        dest = self.root / "projects" / "星海新卷"
        self.assertTrue((dest / "world.json").is_file())
        self.assertFalse((dest / "state.json").exists())
        world = read_json(dest / "world.json")
        self.assertEqual(world["title"], "星海遗卷")
        self.assertEqual(world["premise"], "一座漂浮在星海中的图书馆。")
        self.assertEqual(world["rng"]["seed"], 42)
        lib = created["library"]
        self.assertEqual(lib["stats"]["projects"], 2)
        self.assertEqual(lib["stats"]["archived"], 0)
        self.assertIn("星海新卷", [p["id"] for p in lib["projects"]])

        # Duplicate names (case-insensitive), path tricks, reserved names, bad fields.
        for payload in [
            {"name": "星海新卷", "title": "重复", "template": "blank"},
            {"name": "../evil", "title": "越界", "template": "blank"},
            {"name": "_archive", "title": "保留", "template": "blank"},
            {"name": ".hidden", "title": "点开头", "template": "blank"},
            {"name": "CON", "title": "保留名", "template": "blank"},
            {"name": "ok_name", "title": "", "template": "blank"},
            {"name": "ok_name2", "title": "坏模板", "template": "unknown"},
            {"name": "ok_name3", "title": "坏种子", "template": "blank", "seed": "abc"},
            {"name": "ok_name4", "title": "坏标签", "template": "blank", "tags": [f"t{i}" for i in range(9)]},
        ]:
            with self.assertRaises(LibraryHttpError) as ctx:
                self._json("/api/library/create", "POST", payload)
            self.assertEqual(ctx.exception.status, 400, payload)
        self.assertFalse((self.root / "projects" / "ok_name").exists())
        self.assertFalse((self.root / "evil").exists())

        # Generate one chapter in the newly created project (auto memory/relations work there too).
        _, started = self._json(f"/api/projects/{quote('星海新卷')}/generate", "POST", {"note": "测试新建项目", "overrides": {"outcome": 3}})
        detail = self._wait_generation(quote("星海新卷"))
        self.assertEqual(len(detail["rounds"]), 1)
        self.assertEqual(detail["rounds"][0]["outcome"]["roll"], 3)
        self.assertEqual(detail["memory"]["stats"]["chapters"], [1])
        self.assertTrue(detail["memory"]["stats"]["chunks"] > 0)
        self.assertGreater(len(detail["relation_history"]), 0)
        _, lib = self._json("/api/library")
        item = next(p for p in lib["projects"] if p["id"] == "星海新卷")
        self.assertEqual(item["status"], "writing")
        self.assertEqual(item["rounds"], 1)
        self.assertGreater(item["words"], 0)
        self.assertGreater(item["memory_chunks"], 0)
        self.assertEqual(lib["stats"]["chapters"], 1)
        self.assertGreater(lib["stats"]["words"], 0)
        self.assertGreater(lib["stats"]["memory_chunks"], 0)

        # Clone copies only creative files into a fresh project.
        status, cloned = self._json("/api/library/clone", "POST", {
            "source_id": "星海新卷", "name": "星海副本", "title": "星海遗卷 · 副本", "tags": ["克隆测试"],
        })
        self.assertEqual(status, 200)
        clone_dir = self.root / "projects" / "星海副本"
        self.assertEqual(cloned["summary"]["title"], "星海遗卷 · 副本")
        self.assertEqual(cloned["summary"]["rounds"], 0)
        self.assertEqual(cloned["summary"]["tags"], ["克隆测试"])
        self.assertEqual(read_json(clone_dir / "world.json")["title"], "星海遗卷 · 副本")
        self.assertEqual(read_json(clone_dir / "world.json")["premise"], "一座漂浮在星海中的图书馆。")
        for absent in ("state.json", "novel.md", "memory_vectors.json", "trace.jsonl"):
            self.assertFalse((clone_dir / absent).exists(), absent)
        self.assertTrue((self.root / "projects" / "星海新卷" / "state.json").is_file())
        for payload in [
            {"source_id": "不存在", "name": "x_clone", "title": "X"},
            {"source_id": "demo", "name": "星海副本", "title": "重复目录"},
            {"source_id": "demo", "name": "bad/name", "title": "坏目录"},
            {"source_id": "demo", "name": "good_clone_name", "title": ""},
        ]:
            with self.assertRaises(LibraryHttpError) as ctx:
                self._json("/api/library/clone", "POST", payload)
            self.assertEqual(ctx.exception.status, 400, payload)
        self.assertFalse((self.root / "projects" / "bad").exists())

    def test_archive_restore_preserves_data_meta_and_rejects_busy(self):
        # Prepare favorite + tags on demo, then archive it.
        self._json("/api/projects/demo/meta", "PUT", {"favorite": True, "tags": ["珍藏"]})
        # A locked project cannot be archived.
        lock = self.server.project_locks["demo"]
        lock.acquire()
        try:
            with self.assertRaises(LibraryHttpError) as ctx:
                self._json("/api/projects/demo/archive", "POST", {})
            self.assertEqual(ctx.exception.status, 400)
            self.assertIn("正在生成", ctx.exception.message)
            self.assertTrue(self.project.is_dir())
        finally:
            lock.release()

        status, archived = self._json("/api/projects/demo/archive", "POST", {})
        self.assertEqual(status, 200)
        archive_id = archived["archive_id"]
        self.assertTrue(archive_id.startswith("demo-"))
        self.assertFalse(self.project.exists())
        archived_dir = self.root / "projects" / "_archive" / archive_id
        self.assertTrue(archived_dir.is_dir())
        self.assertTrue((archived_dir / "world.json").is_file())
        self.assertTrue((archived_dir / ".archive_source.json").is_file())
        lib = archived["library"]
        self.assertEqual(lib["projects"], [])
        self.assertEqual(lib["stats"]["projects"], 0)
        self.assertEqual(lib["stats"]["archived"], 1)
        self.assertEqual(len(lib["archived"]), 1)
        entry = lib["archived"][0]
        self.assertEqual(entry["archive_id"], archive_id)
        self.assertEqual(entry["original_id"], "demo")
        self.assertEqual(entry["title"], "Spinning Mist 01 · 雾港钟声")
        self.assertEqual(entry["characters"], 4)
        self.assertTrue(entry["favorite"])
        self.assertEqual(entry["tags"], ["珍藏"])
        self.assertEqual(entry["status"], "archived")
        with self.assertRaises(LibraryHttpError) as ctx:
            self._json("/api/projects/demo")
        self.assertEqual(ctx.exception.status, 404)
        # Re-creating a project with the archived original name is rejected to avoid confusion.
        with self.assertRaises(LibraryHttpError) as ctx:
            self._json("/api/library/create", "POST", {"name": "demo", "title": "新雾港", "template": "blank"})
        self.assertEqual(ctx.exception.status, 400)

        # Bad archive identifiers are rejected.
        for archive_name in ("../demo", "missing-archive", ""):
            with self.assertRaises(LibraryHttpError) as ctx:
                self._json("/api/library/restore", "POST", {"archive_id": archive_name})
            self.assertEqual(ctx.exception.status, 400, archive_name)

        status, restored = self._json("/api/library/restore", "POST", {"archive_id": archive_id})
        self.assertEqual(status, 200)
        self.assertEqual(restored["id"], "demo")
        self.assertTrue(self.project.is_dir())
        self.assertFalse((self.project / ".archive_source.json").exists())
        self.assertFalse(archived_dir.exists())
        lib = restored["library"]
        self.assertEqual(lib["archived"], [])
        item = next(p for p in lib["projects"] if p["id"] == "demo")
        self.assertTrue(item["favorite"])
        self.assertEqual(item["tags"], ["珍藏"])
        self.assertEqual(item["characters"], 4)
        self.assertEqual(item["rounds"], 0)
        # State and library metadata remain usable after restore.
        _, detail = self._json("/api/projects/demo")
        self.assertEqual(detail["title"], "Spinning Mist 01 · 雾港钟声")
        self.assertEqual(detail["relations"][0]["tension"], 65)
        meta = read_json(self.root / "projects" / ".library_meta.json")
        self.assertIn("demo", meta["projects"])
        self.assertNotIn(archive_id, meta["projects"])

    def test_edit_world_title_is_reflected_in_library(self):
        _, file = self._json("/api/projects/demo/file?name=world.json")
        world = json.loads(file["content"])
        world["title"] = "Spinning Mist 01 · 雾港钟声 · 修订版"
        _, saved = self._json("/api/projects/demo/file", "PUT", {"name": "world.json", "content": json.dumps(world, ensure_ascii=False, indent=2)})
        self.assertEqual(saved["detail"]["title"], "Spinning Mist 01 · 雾港钟声 · 修订版")
        _, lib = self._json("/api/library")
        self.assertEqual(lib["projects"][0]["title"], "Spinning Mist 01 · 雾港钟声 · 修订版")
        _, projects = self._json("/api/projects")
        self.assertEqual(projects["projects"][0]["title"], "Spinning Mist 01 · 雾港钟声 · 修订版")

    def test_desktop_ide_assets_and_readonly_preview(self):
        with urllib.request.urlopen(self.base + "/ide", timeout=10) as response:
            html = response.read().decode("utf-8")
            self.assertEqual(response.headers.get("Cache-Control"), "no-store")
        for token in ('id="activitybar"', 'id="menubar"', 'id="tabs"', 'id="editors"', 'id="panel"', 'id="statusbar"', 'id="command-palette"', 'data-view="explorer"', 'data-view="library"', 'data-view="write"', "/ide/app.js", 'data-cmd="copy"', 'data-cmd="paste"', 'data-cmd="cut"', 'data-cmd="select-all"', 'id="i-copy"', 'id="i-clipboard"'):
            self.assertIn(token, html)
        with urllib.request.urlopen(self.base + "/ide/app.js", timeout=10) as response:
            js = response.read().decode("utf-8")
        for token in ("buildFilePane", "buildRelationsPane", "buildMemoryPane", "buildTimingPane", "triggerGenerate", "handleJobEvent", "openCommandPalette", "buildLibraryView", "openArchiveModal", "copyWithToast", "pasteIntoTextarea", "commandCopy", "commandCut", "commandPaste", "commandSelectAll", "复制正文", "复制全文", "复制模型审查报告", "按模型结论重新对齐并复核"):
            self.assertIn(token, js)
        with urllib.request.urlopen(self.base + "/ide/style.css", timeout=10) as response:
            css = response.read().decode("utf-8")
        for token in ("#activitybar", "#statusbar", ".palette-box", ".code-editor", "#panel"):
            self.assertIn(token, css)
        # Generated markdown files can be previewed in the IDE but are not writable through the file API.
        _, preview = self._json("/api/projects/demo/file?name=characters.md")
        self.assertIn("content", preview)
        self.assertIn("missing", preview)
        with self.assertRaises(LibraryHttpError) as ctx:
            self._json("/api/projects/demo/file", "PUT", {"name": "characters.md", "content": "x"})
        self.assertEqual(ctx.exception.status, 400)
        # Unknown IDE paths stay behind the static whitelist.
        with self.assertRaises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(self.base + "/ide/../web.py", timeout=10)
        self.assertEqual(err.exception.code, 404)

    def test_desktop_clipboard_and_text_editing_wiring(self):
        main_js = (ROOT / "desktop" / "main.js").read_text(encoding="utf-8")
        for token in ('clipboard', 'context-menu', 'before-input-event', 'clipboard:read', 'clipboard:write', 'role: "paste"', 'role: "copy"', 'role: "cut"', 'role: "selectAll"', 'autoHideMenuBar', 'setMenuBarVisibility(false)'):
            self.assertIn(token, main_js)
        preload = (ROOT / "desktop" / "preload.js").read_text(encoding="utf-8")
        for token in ("clipboard", "readText", "writeText", "clipboard:read", "clipboard:write"):
            self.assertIn(token, preload)
        # The chapter editor is a real textarea with paste/copy controls; file editor toolbar has copy/paste too.
        js = (ROOT / "llama_ccp" / "web" / "ide" / "app.js").read_text(encoding="utf-8")
        self.assertIn("class: \"chapter-edit-area\"", js)
        self.assertIn("pasteIntoTextarea($(\"#chapter-edit-area\")", js)
        self.assertIn("copyWithToast(record.prose", js)
        self.assertIn("copyBtn", js)
        self.assertIn("pasteBtn", js)
        self.assertIn("commandPaste", js)


class LibraryHttpError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


if __name__ == "__main__":
    unittest.main(verbosity=2)
