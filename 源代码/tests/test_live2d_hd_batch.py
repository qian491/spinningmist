"""Unit tests for the local high-fidelity Live2D batch planner (no network)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from llama_ccp import live2d_hd_batch as batch


def _mini_project(root: Path) -> Path:
    project = root / "project"
    project.mkdir(parents=True)
    (project / "characters.json").write_text(json.dumps([
        {"name": "测试甲"}, {"name": "测试乙"}, {"name": "无图丙"},
    ], ensure_ascii=False), encoding="utf-8")
    ep = project / "comic" / "episodes" / "ep-001"
    clean = ep / "images" / "clean"
    clean.mkdir(parents=True)
    (clean / "SH001-clean-1.png").write_bytes(b"not-decoded-in-planner")
    (clean / "SH002-clean-1.png").write_bytes(b"two-character-shot-must-be-ignored")
    (project / "comic" / "episodes" / "ep-001.json").write_text(json.dumps({
        "id": "ep-001",
        "storyboard": {"shots": [
            {"id": "SH001", "characters": ["测试甲"]},
            {"id": "SH002", "characters": ["测试甲", "测试乙"]},
        ]},
    }, ensure_ascii=False), encoding="utf-8")
    return project


class Live2dHdBatchPlannerTests(unittest.TestCase):
    def test_discover_sources_uses_single_character_clean_images(self):
        with tempfile.TemporaryDirectory() as td:
            project = _mini_project(Path(td))
            found = batch.discover_sources(project)
            self.assertEqual(list(found), ["测试甲"])
            self.assertEqual(found["测试甲"][0]["shot"], "SH001")
            self.assertTrue(found["测试甲"][0]["source"].endswith("SH001-clean-1.png"))
            self.assertEqual(batch.character_names(project), ["测试甲", "测试乙", "无图丙"])

    def test_source_map_overrides_auto_discovery(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            project = _mini_project(root)
            manual = project / "manual.png"
            manual.write_bytes(b"manual")
            mapping = root / "map.json"
            mapping.write_text(json.dumps({"测试乙": "manual.png"}, ensure_ascii=False), encoding="utf-8")
            chosen, _ = batch.resolve_sources(project, mapping)
            self.assertEqual(Path(chosen["测试甲"]).name, "SH001-clean-1.png")
            self.assertEqual(Path(chosen["测试乙"]).name, "manual.png")
            self.assertTrue(Path(chosen["测试乙"]).is_absolute())

    def test_known_ids_are_stable_and_unknown_ids_are_hash_based(self):
        self.assertEqual(batch.slug_for("圣白莲"), "byakuren")
        self.assertEqual(batch.slug_for("古明地觉"), "satori")
        first = batch.slug_for("新角色")
        self.assertTrue(first.startswith("char_"))
        self.assertEqual(first, batch.slug_for("新角色"))
        self.assertNotEqual(first, batch.slug_for("另一个新角色"))

    def test_dry_run_reports_missing_source_missing_layers_and_existing_skip(self):
        with tempfile.TemporaryDirectory() as td:
            project = _mini_project(Path(td))
            report = batch.run_batch(project_dir=project, dry_run=True)
            by_name = {item["name"]: item for item in report["tasks"]}
            self.assertEqual(by_name["测试甲"]["status"], "needs_layers")
            self.assertEqual(by_name["无图丙"]["status"], "needs_source")
            # A complete previous bundle is skipped instead of being regenerated.
            hd = project / "live2d_hd" / "satori"
            hd.mkdir(parents=True)
            (hd / "satori.model3.json").write_text("{}", encoding="utf-8")
            (hd / "satori.moc3").write_bytes(b"MOC3")
            (hd / "manifest.json").write_text(json.dumps({
                "character": "测试甲", "model_file": "satori.model3.json", "moc_file": "satori.moc3",
            }, ensure_ascii=False), encoding="utf-8")
            second = batch.run_batch(project_dir=project, only=["测试甲"], dry_run=True)
            self.assertEqual(second["tasks"][0]["status"], "skipped_existing")

    def test_batch_accepts_only_and_rejects_unknown(self):
        with tempfile.TemporaryDirectory() as td:
            project = _mini_project(Path(td))
            report = batch.run_batch(project_dir=project, only=["测试甲"], dry_run=True)
            self.assertEqual([x["name"] for x in report["tasks"]], ["测试甲"])
            with self.assertRaises(RuntimeError):
                batch.run_batch(project_dir=project, only=["不存在的人"], dry_run=True)


if __name__ == "__main__":
    unittest.main()
