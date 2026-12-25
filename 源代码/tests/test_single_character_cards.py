"""Tests for per-role characters/<角色名>/character.json storage."""
from __future__ import annotations

import json
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from llama_ccp.config import (
    ensure_character_cards,
    list_character_card_paths,
    load_character_card_payloads,
    load_project,
)
from llama_ccp.web import WorkbenchServer

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "mist_harbor"


class SingleCharacterCardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.project = self.root / "projects" / "demo"
        self.project.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(EXAMPLE, self.project)

    def tearDown(self):
        self.tmp.cleanup()

    def _json(self, path: str, method: str = "GET", body=None):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        request = urllib.request.Request(self.base_url + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise AssertionError(f"HTTP {exc.code}: {exc.read().decode('utf-8', 'replace')}") from exc

    def _start_server(self):
        from tests.test_llama_ccp import FakeEmbedding, FakeLLM

        self.server = WorkbenchServer(
            "127.0.0.1", 0, root=self.root,
            llm_factory=lambda project_dir, settings: FakeLLM(load_project(project_dir)[1]),
            embedding_factory=lambda project_dir, settings: FakeEmbedding(),
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def _stop_server(self):
        if getattr(self, "server", None) is None:
            return
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.server = None

    def test_migration_creates_one_character_json_per_role_and_preserves_order(self):
        original_world, original_chars = load_project(self.project)
        original = [item.name for item in original_chars]
        raw = ensure_character_cards(self.project)
        paths = list_character_card_paths(self.project)
        self.assertEqual(len(paths), 4)
        self.assertEqual(len(raw), 4)
        for path in paths:
            self.assertEqual(path.name, "character.json")
            self.assertEqual(path.parent.parent.name, "characters")
            payload = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(payload["name"], path.parent.name)
        self.assertEqual([p.parent.name for p in paths], original)
        index = json.loads((self.project / "characters" / "index.json").read_text(encoding="utf-8"))
        self.assertEqual(index["version"], 2)
        self.assertEqual(index["count"], 4)
        self.assertEqual([entry["name"] for entry in index["cards"]], original)
        self.assertEqual([p.parent.name for p in paths], [entry["dir"] for entry in index["cards"]])
        self.assertEqual(json.loads((self.project / "characters.json").read_text(encoding="utf-8")), raw)
        _, loaded = load_project(self.project)
        self.assertEqual([c.name for c in loaded], original)
        self.assertEqual(loaded[0].secret, original_chars[0].secret)

    def test_api_save_updates_individual_files_and_invalid_save_is_atomic(self):
        self._start_server()
        try:
            raw = load_character_card_payloads(self.project)
            paths = {p.parent.name: p for p in list_character_card_paths(self.project)}
            before = {name: path.read_bytes() for name, path in paths.items()}
            changed = json.loads(json.dumps(raw, ensure_ascii=False))
            changed[0]["role"] = "单卡测试巫女"
            changed[1]["personality"] = "只允许沈砚自己读取的性格"
            self._json("/api/projects/demo/file", "PUT", {"name": "characters.json", "content": json.dumps(changed, ensure_ascii=False, indent=2)})
            self.assertEqual(json.loads(paths["林雾"].read_text(encoding="utf-8"))["role"], "单卡测试巫女")
            self.assertEqual(json.loads(paths["沈砚"].read_text(encoding="utf-8"))["personality"], "只允许沈砚自己读取的性格")
            self.assertEqual(paths["林雾"].read_bytes() != before["林雾"], True)
            self.assertEqual(json.loads((self.project / "characters.json").read_text(encoding="utf-8")), changed)
            snap = {name: path.read_bytes() for name, path in paths.items()}
            agg_snap = (self.project / "characters.json").read_bytes()
            duplicate = json.loads(json.dumps(changed, ensure_ascii=False))
            duplicate[1]["name"] = duplicate[0]["name"]
            with self.assertRaises(AssertionError):
                self._json("/api/projects/demo/file", "PUT", {"name": "characters.json", "content": json.dumps(duplicate, ensure_ascii=False)})
            self.assertEqual({name: path.read_bytes() for name, path in paths.items()}, snap)
            self.assertEqual((self.project / "characters.json").read_bytes(), agg_snap)
            _, detail = self._json("/api/projects/demo")
            self.assertEqual(detail["characters"][0]["role"], "单卡测试巫女")
            self.assertEqual(detail["characters"][1]["personality"], "只允许沈砚自己读取的性格")
        finally:
            self._stop_server()

    def test_editing_one_single_card_reloads_only_that_role_from_disk(self):
        self._start_server()
        try:
            _, before = self._json("/api/projects/demo")
            self.assertEqual(before["characters"][1]["role"], "港务厅特派稽查官")
            path = self.project / "characters" / "沈砚" / "character.json"
            card = json.loads(path.read_text(encoding="utf-8"))
            card["secret"] = "只有沈砚的卡里才有的新秘密"
            card["role"] = "单卡重载测试角色"
            path.write_text(json.dumps(card, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            # Direct edit of one character.json must be picked up on the next API read.
            _, after = self._json("/api/projects/demo")
            by_name = {c["name"]: c for c in after["characters"]}
            self.assertEqual(by_name["沈砚"]["secret"], "只有沈砚的卡里才有的新秘密")
            self.assertEqual(by_name["沈砚"]["role"], "单卡重载测试角色")
            self.assertEqual(by_name["林雾"]["role"], before["characters"][0]["role"])
            self.assertNotEqual(by_name["林雾"]["secret"], "只有沈砚的卡里才有的新秘密")
            # The compatibility mirror is repaired from the canonical single cards.
            mirror = json.loads((self.project / "characters.json").read_text(encoding="utf-8"))
            self.assertEqual(mirror[1]["role"], "单卡重载测试角色")
        finally:
            self._stop_server()

    def test_create_character_creates_its_own_file(self):
        self._start_server()
        try:
            _, created = self._json("/api/projects/demo/characters", "POST", {"name": "陆遥", "role": "新的单卡角色"})
            self.assertTrue(created["ok"])
            path = self.project / "characters" / "陆遥" / "character.json"
            self.assertTrue(path.is_file())
            card = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(card["name"], "陆遥")
            self.assertEqual(card["role"], "新的单卡角色")
            self.assertEqual(len(list_character_card_paths(self.project)), 5)
            _, detail = self._json("/api/projects/demo")
            self.assertEqual(detail["characters"][-1]["name"], "陆遥")
        finally:
            self._stop_server()


if __name__ == "__main__":
    unittest.main()
