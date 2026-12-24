"""Tests for v0.4.7: software starts without launching llama.cpp; local models load on demand."""

from __future__ import annotations

import json
import shutil
import socket
import tempfile
import threading
import time
import types
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from llama_ccp import web as web_mod
from llama_ccp.config import load_project
from llama_ccp.web import WorkbenchServer

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "mist_harbor"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _make_project(root: Path, name: str = "demo") -> Path:
    project = root / "projects" / name
    project.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(EXAMPLE, project)
    settings = json.loads((project / "settings.json").read_text(encoding="utf-8"))
    settings.setdefault("llm", {})["auto_start"] = True
    settings.setdefault("embedding", {}).update({"enabled": True, "auto_start": True})
    (project / "settings.json").write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return project


class _FakeProc:
    def __init__(self):
        self.pid = 4242
        self._alive = True

    def poll(self):
        return None if self._alive else 0


class _FakeManaged:
    def __init__(self, key, state):
        self.key = key
        self.state = state
        self.base_url = "http://127.0.0.1:18090/v1" if key == "llm" else "http://127.0.0.1:18092/v1"
        self.proc = _FakeProc()
        self.stop_calls = 0

    def stop(self):
        self.stop_calls += 1
        self.proc._alive = False
        self.state[self.key] = False


class LazyStartupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.project = _make_project(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def _wait_http(self, base: str, timeout: float = 12.0) -> None:
        start = time.time()
        while time.time() - start < timeout:
            try:
                with urllib.request.urlopen(base + "/api/library", timeout=1.5) as response:
                    if response.status == 200:
                        return
            except Exception:
                time.sleep(0.15)
        raise AssertionError("backend did not become ready")

    def _run_server(self, *, eager: bool):
        port = _free_port()
        state = {"llm": False, "embedding": False, "ensure_llm_calls": 0, "ensure_emb_calls": 0, "servers": []}
        seen_settings = []

        def fake_ensure_server(settings, *, project_dir, base_url_override=None, progress=None):
            state["ensure_llm_calls"] += 1
            seen_settings.append(settings)
            if base_url_override:
                return None
            if progress:
                progress("正在启动本机模型（fake）…")
            state["llm"] = True
            srv = _FakeManaged("llm", state)
            state["servers"].append(srv)
            return srv

        def fake_ensure_embedding(settings, *, project_dir, progress=None):
            state["ensure_emb_calls"] += 1
            if progress:
                progress("正在启动本机向量模型（fake）…")
            state["embedding"] = True
            srv = _FakeManaged("embedding", state)
            state["servers"].append(srv)
            return srv

        def fake_probe(url, api_key="", timeout=4.0):
            if "18092" in str(url):
                return state["embedding"], ""
            return state["llm"], ""

        args = types.SimpleNamespace(
            project=str(self.project), host="127.0.0.1", port=port, base_url=None,
            no_auto_start=False, no_open=True, auto_start=eager,
        )
        patcher = mock.patch.multiple(web_mod, ensure_server=fake_ensure_server, ensure_embedding_server=fake_ensure_embedding, probe_server=fake_probe)
        patcher.start()
        result: dict = {}

        def runner():
            try:
                result["code"] = web_mod.run_ui_server(args)
            except BaseException as exc:  # noqa: BLE001
                result["error"] = exc

        thread = threading.Thread(target=runner, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{port}"
        try:
            self._wait_http(base)
            return base, state, result, thread, patcher, seen_settings
        except Exception:
            patcher.stop()
            raise

    def _http(self, base, path, method="GET", body=None):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        request = urllib.request.Request(base + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def _shutdown(self, base, thread, patcher, result):
        try:
            self._http(base, "/api/shutdown", "POST", {})
        except Exception:
            pass
        thread.join(timeout=8)
        patcher.stop()
        self.assertFalse(thread.is_alive(), "run_ui_server should exit after /api/shutdown")

    def test_default_launch_does_not_start_local_models_then_manual_start_and_stop(self):
        base, state, result, thread, patcher, _seen = self._run_server(eager=False)
        try:
            # Startup must not touch llama.cpp at all.
            self.assertEqual(state["ensure_llm_calls"], 0)
            self.assertEqual(state["ensure_emb_calls"], 0)
            self.assertFalse(state["llm"])
            self.assertFalse(state["embedding"])
            status, payload = self._http(base, "/api/runtime/models?pid=demo")
            self.assertEqual(status, 200)
            self.assertTrue(payload["lazy"])
            self.assertTrue(payload["on_demand"])
            self.assertFalse(payload["starting"])
            self.assertFalse(payload["llm"]["ready"])
            self.assertFalse(payload["embedding"]["ready"])
            self.assertTrue(payload["llm"]["configured"])
            self.assertTrue(payload["embedding"]["configured"])
            self.assertEqual(payload["llm"]["model"], "llama31-8b")
            # Manual start works after launch; both local services are launched on demand.
            status, started = self._http(base, "/api/runtime/models/start", "POST", {"pid": "demo", "target": "all"})
            self.assertEqual(status, 200)
            # With an instant fake start the worker may already have finished before the response is built.
            self.assertTrue(started["starting"] or started["llm"]["ready"])
            deadline = time.time() + 8
            payload = started
            while time.time() < deadline:
                _, payload = self._http(base, "/api/runtime/models?pid=demo")
                if payload["llm"]["ready"] and payload["embedding"]["ready"] and not payload["starting"]:
                    break
                time.sleep(0.1)
            self.assertTrue(payload["llm"]["ready"], payload)
            self.assertTrue(payload["llm"]["managed"])
            self.assertTrue(payload["embedding"]["ready"])
            self.assertTrue(payload["embedding"]["managed"])
            self.assertEqual(state["ensure_llm_calls"], 1)
            self.assertEqual(state["ensure_emb_calls"], 1)
            # Stop releases only what this app started.
            status, stopped = self._http(base, "/api/runtime/models/stop", "POST", {"pid": "demo", "target": "all"})
            self.assertEqual(status, 200)
            self.assertFalse(stopped["llm"]["ready"])
            self.assertFalse(stopped["embedding"]["ready"])
            self.assertEqual(len(state["servers"]), 2)
            self.assertEqual([s.stop_calls for s in state["servers"]], [1, 1])
            # Next generation would lazily start again: one more on-demand ensure call.
            self._http(base, "/api/runtime/models/start", "POST", {"pid": "demo", "target": "llm"})
            deadline = time.time() + 8
            while time.time() < deadline:
                _, payload = self._http(base, "/api/runtime/models?pid=demo")
                if payload["llm"]["ready"] and not payload["starting"]:
                    break
                time.sleep(0.1)
            self.assertTrue(payload["llm"]["ready"])
            self.assertEqual(state["ensure_llm_calls"], 2)
            self.assertEqual(state["ensure_emb_calls"], 1, "embedding was not requested on the llm-only start")
        finally:
            self._shutdown(base, thread, patcher, result)

    def test_eager_opt_in_still_starts_models_at_boot(self):
        base, state, result, thread, patcher, _seen = self._run_server(eager=True)
        try:
            self.assertEqual(state["ensure_llm_calls"], 1)
            self.assertEqual(state["ensure_emb_calls"], 1)
            self.assertTrue(state["llm"])
            _, payload = self._http(base, "/api/runtime/models?pid=demo")
            self.assertTrue(payload["llm"]["ready"])
            self.assertTrue(payload["llm"]["managed"])
            self.assertTrue(payload["embedding"]["ready"])
        finally:
            self._shutdown(base, thread, patcher, result)

    def test_generation_helper_skips_when_clients_injected_and_reports_local_route(self):
        from tests.test_llama_ccp import FakeEmbedding, FakeLLM

        # Injected fake clients (tests/custom): helper must not try to start real processes.
        fake_server = WorkbenchServer(
            "127.0.0.1", 0, root=self.root,
            llm_factory=lambda project_dir, settings: FakeLLM(load_project(project_dir)[1]),
            embedding_factory=lambda project_dir, settings: FakeEmbedding(),
        )
        try:
            fake_server._ensure_models_for_generation("demo")
            payload = fake_server.runtime_models_payload("demo")
            self.assertTrue(payload["llm"]["injected"])
            self.assertTrue(payload["llm"]["ready"])
            self.assertTrue(payload["embedding"]["injected"])
        finally:
            fake_server.server_close()

        # Real server (no injected clients): patched local process managers; generation lazily loads both.
        server = WorkbenchServer("127.0.0.1", 0, root=self.root, default_project=str(self.project))
        state = {"llm": False, "embedding": False, "llm_calls": 0, "emb_calls": 0}

        def fake_ensure(settings, *, project_dir, base_url_override=None, progress=None):
            if not settings.get("llm", {}).get("auto_start"):
                return None
            if state["llm"]:
                return None
            state["llm_calls"] += 1
            state["llm"] = True
            if progress:
                progress("正在启动本机模型（fake）…")
            return _FakeManaged("llm", state)

        def fake_emb(settings, *, project_dir, progress=None):
            if not settings.get("embedding", {}).get("enabled") or not settings.get("embedding", {}).get("auto_start"):
                return None
            if state["embedding"]:
                return None
            state["emb_calls"] += 1
            state["embedding"] = True
            return _FakeManaged("embedding", state)

        def fake_probe(url, api_key="", timeout=4.0):
            return (state["embedding"] if "18092" in str(url) else state["llm"]), ""

        with mock.patch.multiple(web_mod, ensure_server=fake_ensure, ensure_embedding_server=fake_emb, probe_server=fake_probe):
            try:
                messages: list[str] = []
                server._ensure_models_for_generation("demo", progress=messages.append)
                self.assertEqual(state["llm_calls"], 1)
                self.assertEqual(state["emb_calls"], 1)
                self.assertIn("正在启动本机模型（fake）…", messages)
                self.assertTrue(server.runtime_models_payload("demo")["progress"][-1]["text"])
                # A second call is cheap: servers are ready, no second launch.
                server._ensure_models_for_generation("demo")
                self.assertEqual(state["llm_calls"], 1)
                self.assertEqual(state["emb_calls"], 1)
                # A running generation blocks stopping local models; clearing the job allows it.
                server.active_jobs["demo"] = object()  # type: ignore[assignment]
                with self.assertRaises(Exception) as ctx:
                    server.stop_local_models("demo")
                self.assertIn("正在生成", str(ctx.exception))
                server.active_jobs.pop("demo", None)
                server.stop_local_models("demo")
                self.assertFalse(state["llm"])
                self.assertFalse(state["embedding"])
                # Cloud-only routing does not start (or require) local generation models.
                cloud = {"routing": {"director": "deepseek", "actor": "deepseek", "narrator": "deepseek", "description": "deepseek", "summary": "deepseek", "relations": "deepseek", "actors": {}}}
                self.assertFalse(server._routing_uses_local_llm(cloud))
                self.assertTrue(server._routing_uses_local_llm({"routing": {"director": "primary"}}))
                # When local routing is configured but auto_start is off and no external server is up, the error is actionable.
                settings_path = self.project / "settings.json"
                raw = json.loads(settings_path.read_text(encoding="utf-8"))
                raw["llm"]["auto_start"] = False
                settings_path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
                with self.assertRaises(Exception) as err_ctx:
                    server._ensure_models_for_generation("demo")
                self.assertIn("本地生成模型未就绪", str(err_ctx.exception))
                self.assertIn("启动本地模型", str(err_ctx.exception))
            finally:
                server.server_close()

    def test_lazy_launch_assets_in_desktop_splash_cli_ui(self):
        main_js = (ROOT / "desktop" / "main.js").read_text(encoding="utf-8")
        self.assertIn('"--no-auto-start"', main_js)
        self.assertIn("正在启动 Spinning Mist", main_js)
        self.assertNotIn("正在启动本地模型服务", main_js)
        self.assertNotIn("本地模型已就绪，正在打开", main_js)
        splash = (ROOT / "desktop" / "splash.html").read_text(encoding="utf-8")
        self.assertIn("本地模型按需启动", splash)
        self.assertNotIn("加载 bge-m3 向量引擎", splash)
        cli = (ROOT / "llama_ccp" / "cli.py").read_text(encoding="utf-8")
        self.assertIn('"--auto-start"', cli)
        launcher = (ROOT / "tools" / "launch_workbench.py").read_text(encoding="utf-8")
        self.assertIn("no_auto_start=True", launcher)
        self.assertIn("应用启动时不加载本地模型", launcher)
        app_js = (ROOT / "llama_ccp" / "web" / "ide" / "app.js").read_text(encoding="utf-8")
        for token in ("buildRuntimeModelsCard", "startLocalModels", "stopLocalModels", "ensureRuntimeModels", "/api/runtime/models/start", "/api/runtime/models/stop", "/api/runtime/models?", "本地模型未启动", "启动本地模型", "停止本地模型", "按需"):
            self.assertIn(token, app_js)
        theme = (ROOT / "llama_ccp" / "web" / "ide" / "theme.css").read_text(encoding="utf-8")
        for selector in (".runtime-row", ".runtime-actions", ".runtime-log", ".side-runtime-row", ".model-runtime-card"):
            self.assertIn(selector, theme)


if __name__ == "__main__":
    unittest.main(verbosity=2)
