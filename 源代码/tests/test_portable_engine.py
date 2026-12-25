"""Fresh-machine portability: bundled llama.cpp engine and portable defaults."""
from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from llama_ccp.config import DEFAULT_SETTINGS
from llama_ccp.llm import LLMError
from llama_ccp.server import bundled_engine_path, ensure_server, resolve_engine_path

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "engine" / "cpu" / "llama-server.exe"


class PortableEngineTests(unittest.TestCase):
    def test_engine_is_bundled_with_required_runtime_libraries(self):
        self.assertTrue(ENGINE.is_file(), "the shipped engine must exist for fresh installs")
        found = bundled_engine_path()
        self.assertIsNotNone(found)
        self.assertEqual(found.resolve(), ENGINE.resolve())
        for name in ("llama-server-impl.dll", "llama-common.dll", "llama.dll", "ggml-cpu.dll"):
            self.assertTrue((ENGINE.parent / name).is_file(), name)

    def test_defaults_and_templates_are_portable_and_downloads_are_prewired(self):
        blank = json.loads((ROOT / "templates" / "blank" / "settings.json").read_text(encoding="utf-8"))
        for settings in (DEFAULT_SETTINGS, blank):
            llm = settings["llm"]
            emb = settings["embedding"]
            self.assertEqual(llm["engine_path"], "../../engine/cpu/llama-server.exe")
            self.assertEqual(emb["engine_path"], "../../engine/cpu/llama-server.exe")
            self.assertNotIn("DeepSeek", llm["engine_path"])
        # New projects come from blank template: portable small-model defaults.
        self.assertEqual(blank["llm"]["model_path"], "../../models/qwen2.5-0.5b-instruct-q4_k_m.gguf")
        self.assertEqual(blank["embedding"]["model_path"], "../../models/bge-small-zh-v1.5-q8_0.gguf")
        self.assertEqual(blank["llm"]["server"]["ctx_size"], 4096)
        self.assertEqual(blank["embedding"]["ctx_size"], 512)
        # Legacy projects missing ctx fields keep their previous 8K context defaults.
        self.assertEqual(DEFAULT_SETTINGS["llm"]["server"]["ctx_size"], 8192)
        self.assertEqual(DEFAULT_SETTINGS["embedding"]["ctx_size"], 8192)
        # The template model paths correspond to the first downloadable presets.
        from llama_ccp.model_hub import SMALL_MODEL_PRESETS
        by_id = {item["id"]: item for item in SMALL_MODEL_PRESETS}
        self.assertTrue(blank["llm"]["model_path"].endswith(by_id["qwen25-05b"]["filename"]))
        self.assertTrue(blank["embedding"]["model_path"].endswith(by_id["bge-small-zh-q8"]["filename"]))

    def test_new_project_relative_engine_points_to_bundled_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            backend_root = Path(tmp)
            project = backend_root / "projects" / "new_project"
            project.mkdir(parents=True)
            target = (project / DEFAULT_SETTINGS["llm"]["engine_path"]).resolve()
            # Simulate the installed layout: <root>/engine/cpu beside <root>/projects/<pid>.
            self.assertEqual(target, (backend_root / "engine" / "cpu" / "llama-server.exe").resolve())

    def test_missing_old_engine_path_falls_back_to_bundled_engine(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "projects" / "copied_project"
            project.mkdir(parents=True)
            found = resolve_engine_path(r"Z:\OtherComputer\DeepSeek\engine\cpu\llama-server.exe", project)
            self.assertEqual(found.resolve(), ENGINE.resolve())
            custom = Path(tmp) / "my-llama-server.exe"
            custom.write_bytes(b"custom")
            chosen = resolve_engine_path(str(custom), project)
            self.assertEqual(chosen.resolve(), custom.resolve())

    def test_missing_model_error_guides_user_to_model_center_or_api(self):
        settings = copy.deepcopy(DEFAULT_SETTINGS)
        settings["llm"]["base_url"] = "http://127.0.0.1:1/v1"
        settings["llm"]["model_path"] = r"Z:\missing\generation-model.gguf"
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(LLMError) as ctx:
                ensure_server(settings, project_dir=tmp)
            message = str(ctx.exception)
            self.assertIn("还没有本地 GGUF 生成模型", message)
            self.assertIn("模型中心", message)
            self.assertIn("云端 API", message)
            self.assertNotIn("请在 settings.json", message)

    def test_missing_engine_message_is_actionable(self):
        settings = copy.deepcopy(DEFAULT_SETTINGS)
        settings["llm"]["base_url"] = "http://127.0.0.1:1/v1"
        with tempfile.TemporaryDirectory() as tmp, patch("llama_ccp.server.bundled_engine_path", return_value=None):
            with self.assertRaises(LLMError) as ctx:
                ensure_server(settings, project_dir=tmp)
            self.assertIn("没有找到可用的 llama.cpp 推理引擎", str(ctx.exception))
            self.assertIn("重新安装", str(ctx.exception))

    def test_scan_apply_repairs_old_engine_path_source_contract(self):
        js = (ROOT / "llama_ccp" / "web.py").read_text(encoding="utf-8")
        self.assertIn('engine = resolve_engine_path(str(llm_cfg.get("engine_path") or ""), project)', js)
        self.assertIn('engine = resolve_engine_path(str(emb_cfg.get("engine_path") or ""), project)', js)


if __name__ == "__main__":
    unittest.main()
