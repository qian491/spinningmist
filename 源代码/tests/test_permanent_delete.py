"""Permanent project deletion (active and archived) tests."""
from __future__ import annotations

import json
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from llama_ccp.config import load_project
from llama_ccp.web import WorkbenchServer

ROOT = Path(__file__).resolve().parents[1]


class _HttpError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


class PermanentDeleteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.project = self.root / "projects" / "demo"
        shutil.copytree(ROOT / "examples" / "mist_harbor", self.project)
        (self.root / "examples").mkdir()
        (self.root / "templates").mkdir()
        from tests.test_llama_ccp import FakeEmbedding, FakeLLM

        self.server = WorkbenchServer(
            "127.0.0.1", 0, root=self.root,
            llm_factory=lambda project, settings: FakeLLM(load_project(project)[1]),
            embedding_factory=lambda project, settings: FakeEmbedding(),
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.title = load_project(self.project)[0].title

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
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise _HttpError(exc.code, json.loads(exc.read().decode("utf-8")).get("error", "")) from exc

    def test_active_delete_requires_exact_title_and_removes_folder_metadata_and_sandbox(self):
        self.assertTrue(self.project.is_dir())
        sandbox = self.server.sandbox_root / "demo"
        sandbox.mkdir(parents=True, exist_ok=True)
        (sandbox / "leftover.txt").write_text("temp", encoding="utf-8")
        # Missing / wrong confirmation leaves every file untouched.
        for bad in (None, "", "demo", self.title + "x"):
            with self.assertRaises(_HttpError) as ctx:
                self._json("/api/projects/demo/delete", "POST", {"confirm": bad})
            self.assertEqual(ctx.exception.status, 400)
            self.assertTrue((self.project / "world.json").is_file())
        # A locked/generating project cannot be permanently deleted.
        self.server.project_locks["demo"].acquire()
        try:
            with self.assertRaises(_HttpError) as ctx:
                self._json("/api/projects/demo/delete", "POST", {"confirm": self.title})
            self.assertEqual(ctx.exception.status, 400)
            self.assertTrue(self.project.is_dir())
        finally:
            self.server.project_locks["demo"].release()
        result = self._json("/api/projects/demo/delete", "POST", {"confirm": self.title})
        self.assertTrue(result["ok"]); self.assertTrue(result["permanent"]); self.assertEqual(result["deleted"], "demo")
        self.assertFalse(self.project.exists()); self.assertFalse(sandbox.exists())
        self.assertNotIn("demo", self.server.registry)
        self.assertEqual(result["library"]["projects"], [])
        meta = json.loads((self.root / "projects" / ".library_meta.json").read_text(encoding="utf-8"))
        self.assertNotIn("demo", meta["projects"])
        with self.assertRaises(_HttpError) as ctx:
            self._json("/api/projects/demo", "GET")
        self.assertEqual(ctx.exception.status, 404)

    def test_archived_delete_requires_exact_title_and_removes_archive_and_meta(self):
        self._json("/api/projects/demo/meta", "PUT", {"favorite": True, "tags": ["保留测试"]})
        archived = self._json("/api/projects/demo/archive", "POST", {})
        archive_id = archived["archive_id"]
        archived_path = self.root / "projects" / "_archive" / archive_id
        self.assertTrue(archived_path.is_dir())
        self.assertEqual(self.server.registry, {})
        with self.assertRaises(_HttpError) as ctx:
            self._json("/api/library/delete_archived", "POST", {"archive_id": archive_id, "confirm": "错标题"})
        self.assertEqual(ctx.exception.status, 400)
        self.assertTrue(archived_path.is_dir())
        result = self._json("/api/library/delete_archived", "POST", {"archive_id": archive_id, "confirm": self.title})
        self.assertTrue(result["ok"]); self.assertTrue(result["permanent"]); self.assertEqual(result["deleted"], archive_id)
        self.assertFalse(archived_path.exists())
        self.assertEqual(result["library"]["archived"], [])
        meta = json.loads((self.root / "projects" / ".library_meta.json").read_text(encoding="utf-8"))
        self.assertNotIn(archive_id, meta["projects"])
        for bad in ("../demo", "bad/name", "missing-archive"):
            with self.assertRaises(_HttpError) as ctx:
                self._json("/api/library/delete_archived", "POST", {"archive_id": bad, "confirm": self.title})
            self.assertEqual(ctx.exception.status, 400)

    def test_ui_serves_permanent_delete_controls_and_confirmation_flow(self):
        with urllib.request.urlopen(self.base + "/ide/app.js", timeout=10) as response:
            js = response.read().decode("utf-8")
        with urllib.request.urlopen(self.base + "/ide", timeout=10) as response:
            html = response.read().decode("utf-8")
        for token in ("openDeleteModal", "/api/library/delete_archived", "/delete", "永久删除", "delete-confirm-input", "不会进入归档区"):
            self.assertIn(token, js)
        self.assertIn('id="i-trash"', html)


if __name__ == "__main__":
    unittest.main()
