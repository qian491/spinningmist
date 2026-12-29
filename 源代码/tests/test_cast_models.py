"""Tests for v0.6.3: character creation + per-character actor models in the explorer."""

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
EXAMPLE = ROOT / "examples" / "mist_harbor"


class _HttpError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


class CastModelsHttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.project = self.root / "projects" / "demo"
        self.project.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(EXAMPLE, self.project)
        from tests.test_llama_ccp import FakeEmbedding, FakeLLM

        self.server = WorkbenchServer(
            "127.0.0.1", 0, root=self.root,
            llm_factory=lambda project_dir, settings: FakeLLM(load_project(project_dir)[1]),
            embedding_factory=lambda project_dir, settings: FakeEmbedding(),
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.tmp.cleanup()

    def _json(self, path: str, method: str = "GET", body=None):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        request = urllib.request.Request(self.base_url + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            payload = json.loads(exc.read().decode("utf-8"))
            raise _HttpError(exc.code, payload.get("error", "")) from exc

    def _add_cloud_provider(self):
        _, saved = self._json("/api/projects/demo/models", "PUT", {
            "providers": {
                "cloud_a": {
                    "label": "测试云端", "base_url": "http://127.0.0.1:18080/v1",
                    "model": "mock-chat", "mode": "chat", "api_key": "sk-test", "timeout_seconds": 30,
                }
            }
        })
        return saved

    def test_explorer_payload_and_create_character_with_actor_model(self):
        _, detail = self._json("/api/projects/demo")
        self.assertEqual(detail["models"]["providers"], [])
        self.assertEqual(detail["models"]["routing"]["actors"], {})
        self.assertFalse(detail["models"]["utility_configured"])
        self._add_cloud_provider()
        _, detail = self._json("/api/projects/demo")
        self.assertEqual(detail["models"]["providers"], [{"name": "cloud_a", "label": "测试云端", "model": "mock-chat", "mode": "chat"}])
        actor_default = detail["models"]["routing"]["actor"]

        # Create a character and bind its actor model in one request.
        status, created = self._json("/api/projects/demo/characters", "POST", {
            "name": "陆遥", "role": "港务厅气象观测员", "gender": "女", "age": "27岁",
            "personality": "安静、敏锐，习惯先看云再看人", "goal": "查明风暴预告是谁改的", "voice": "简短、爱用数据说话",
            "actor_model": "cloud_a",
        })
        self.assertEqual(status, 200)
        self.assertTrue(created["ok"])
        self.assertIn("已创建角色「陆遥」", created["message"])
        self.assertIn("测试云端 · mock-chat", created["message"])
        detail = created["detail"]
        cast = detail["characters"]
        self.assertEqual([item["name"] for item in cast], ["林雾", "沈砚", "顾潮", "白鹭", "陆遥"])
        new_character = cast[-1]
        self.assertEqual(new_character["role"], "港务厅气象观测员")
        self.assertEqual(new_character["gender"], "女")
        self.assertEqual(new_character["age"], "27岁")
        self.assertIn("安静、敏锐", new_character["personality"])
        self.assertEqual(new_character["goal"], "查明风暴预告是谁改的")
        self.assertEqual(new_character["voice"], "简短、爱用数据说话")
        self.assertEqual(new_character["spotlight"], 1.0)
        self.assertEqual(detail["models"]["routing"]["actors"], {"陆遥": "cloud_a"})
        # relations auto-expands to include every pair for the new character.
        self.assertEqual(len(detail["relations"]), 10)  # C(5,2)
        self.assertTrue(any(row.get("a") == "陆遥" or row.get("b") == "陆遥" for row in detail["relations"]))
        self.assertEqual(created["models"]["routing"]["actors"], {"陆遥": "cloud_a"})
        self.assertEqual([item["name"] for item in created["models"]["characters"]], ["林雾", "沈砚", "顾潮", "白鹭", "陆遥"])
        # disk state + engine route
        chars_disk = json.loads((self.project / "characters.json").read_text(encoding="utf-8"))
        self.assertEqual(chars_disk[-1]["name"], "陆遥")
        settings_disk = json.loads((self.project / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(settings_disk["routing"]["actors"], {"陆遥": "cloud_a"})
        engine = self.server.engine("demo")
        self.assertEqual(engine.route_for("actor", "陆遥"), "cloud_a")
        self.assertEqual(engine.route_for("actor", "林雾"), actor_default)
        self.assertIn("陆遥", [character.name for character in engine.characters])

        # Actor model left blank → follows default; the explorer still renders a selector for it.
        _, followed = self._json("/api/projects/demo/characters", "POST", {"name": "阿澜", "role": "渡鸦社信使"})
        self.assertIn("演员模型跟随默认", followed["message"])
        self.assertIn("资源管理器", followed["message"])
        self.assertEqual(followed["detail"]["models"]["routing"]["actors"], {"陆遥": "cloud_a"})
        self.assertEqual(len(followed["detail"]["characters"]), 6)
        self.assertEqual(self.server.engine("demo").route_for("actor", "阿澜"), actor_default)
        self.assertEqual(followed["character"]["personality"], "")
        self.assertEqual(followed["character"]["relationships"], {})

        # Validation: failures do not change characters or routing.
        before_chars = (self.project / "characters.json").read_text(encoding="utf-8")
        before_settings = (self.project / "settings.json").read_text(encoding="utf-8")
        for payload, needle in (
            ({"name": "陆遥", "role": "重复"}, "角色名已存在"),
            ({"name": "", "role": "x"}, "角色名不能为空"),
            ({"name": "无定位", "role": "   "}, "角色定位/身份不能为空"),
            ({"name": "x" * 25, "role": "长名"}, "不能超过 24"),
            ({"name": "坏[名", "role": "x"}, "不能包含"),
            ({"name": "新人", "role": "x", "actor_model": "nope"}, "未知演员模型路由"),
            ({"name": "新人", "role": "x", "personality": 123}, "必须是字符串"),
        ):
            with self.assertRaises(_HttpError) as ctx:
                self._json("/api/projects/demo/characters", "POST", payload)
            self.assertEqual(ctx.exception.status, 400, payload)
            self.assertIn(needle, str(ctx.exception), payload)
        self.assertEqual((self.project / "characters.json").read_text(encoding="utf-8"), before_chars)
        self.assertEqual((self.project / "settings.json").read_text(encoding="utf-8"), before_settings)

    def test_set_character_actor_model_and_clear(self):
        self._add_cloud_provider()
        _, before_detail = self._json("/api/projects/demo")
        routing_before = {key: value for key, value in before_detail["models"]["routing"].items() if key != "actors"}
        _, created = self._json("/api/projects/demo/characters", "POST", {"name": "陆遥", "role": "港务厅气象观测员"})
        self.assertEqual(created["detail"]["models"]["routing"]["actors"], {})

        # Pick the local primary model explicitly from the explorer selector.
        status, picked = self._json("/api/projects/demo/characters/actor-model", "POST", {"name": "陆遥", "route": "primary"})
        self.assertEqual(status, 200)
        self.assertEqual(picked["route"], "primary")
        self.assertEqual(picked["detail"]["models"]["routing"]["actors"], {"陆遥": "primary"})
        self.assertIn("本地 ·", picked["message"])
        self.assertIn("下一次生成生效", picked["message"])
        self.assertEqual(self.server.engine("demo").route_for("actor", "陆遥"), "primary")
        settings = json.loads((self.project / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(settings["routing"]["actors"], {"陆遥": "primary"})

        # Then pick the configured cloud API.
        _, picked_cloud = self._json("/api/projects/demo/characters/actor-model", "POST", {"name": "陆遥", "route": "cloud_a"})
        self.assertIn("测试云端 · mock-chat", picked_cloud["message"])
        self.assertEqual(picked_cloud["detail"]["models"]["routing"]["actors"], {"陆遥": "cloud_a"})
        self.assertEqual(self.server.engine("demo").route_for("actor", "陆遥"), "cloud_a")
        _, models = self._json("/api/projects/demo/models")
        self.assertEqual(models["routing"]["actors"], {"陆遥": "cloud_a"})
        self.assertIn("陆遥", [item["name"] for item in models["characters"]])
        # Saving stage routing in the Model Center (which no longer has an actor list) must keep routing.actors.
        stage_payload = {key: models["routing"].get(key, "primary") for key in ("director", "actor", "narrator", "description", "summary", "relations", "inspector")}
        stage_payload["director"] = "cloud_a"
        stage_payload["actors"] = dict(models["routing"]["actors"])
        self._json("/api/projects/demo/models", "PUT", {"routing": stage_payload})
        _, models_after_stage = self._json("/api/projects/demo/models")
        self.assertEqual(models_after_stage["routing"]["director"], "cloud_a")
        self.assertEqual(models_after_stage["routing"]["actors"], {"陆遥": "cloud_a"})
        self.assertEqual(self.server.engine("demo").route_for("actor", "陆遥"), "cloud_a")
        # Restore the stage route for the remaining assertions below.
        restore_payload = {key: models_after_stage["routing"].get(key, "primary") for key in ("director", "actor", "narrator", "description", "summary", "relations", "inspector")}
        restore_payload["director"] = routing_before.get("director", "primary")
        restore_payload["actors"] = dict(models_after_stage["routing"]["actors"])
        self._json("/api/projects/demo/models", "PUT", {"routing": restore_payload})

        # Clear → follows the default actor route; other routing purposes must stay intact.
        _, cleared = self._json("/api/projects/demo/characters/actor-model", "POST", {"name": "陆遥", "route": ""})
        self.assertEqual(cleared["route"], "")
        self.assertEqual(cleared["detail"]["models"]["routing"]["actors"], {})
        self.assertIn("跟随默认", cleared["message"])
        self.assertEqual(self.server.engine("demo").route_for("actor", "陆遥"), before_detail["models"]["routing"]["actor"])
        settings_after = json.loads((self.project / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(settings_after["routing"]["actors"], {})
        for key in ("director", "actor", "narrator", "description", "summary", "relations"):
            self.assertEqual(settings_after["routing"].get(key), routing_before.get(key), key)
        self.assertEqual(settings_after["providers"]["cloud_a"]["model"], "mock-chat")

        # Validation failures leave the routing untouched.
        _, set_again = self._json("/api/projects/demo/characters/actor-model", "POST", {"name": "陆遥", "route": "cloud_a"})
        self.assertEqual(set_again["detail"]["models"]["routing"]["actors"], {"陆遥": "cloud_a"})
        snap_settings = (self.project / "settings.json").read_text(encoding="utf-8")
        for payload, needle in (
            ({"name": "", "route": "primary"}, "缺少角色名"),
            ({"name": "不存在", "route": "primary"}, "角色不存在"),
            ({"name": "陆遥", "route": "no_such_route"}, "未知演员模型路由"),
        ):
            with self.assertRaises(_HttpError) as ctx:
                self._json("/api/projects/demo/characters/actor-model", "POST", payload)
            self.assertEqual(ctx.exception.status, 400, payload)
            self.assertIn(needle, str(ctx.exception), payload)
        self.assertEqual((self.project / "settings.json").read_text(encoding="utf-8"), snap_settings)

    def test_cast_models_ui_assets_and_version(self):
        app_js = (ROOT / "llama_ccp" / "web" / "ide" / "app.js").read_text(encoding="utf-8")
        for token in (
            "actorModelOptionList", "changeCharacterActorModel", "openCharacterModal",
            "cast-model-select", "cast-model-line", "cast-model-label", "跟随默认",
            "/characters/actor-model", "/characters", "actor_model", "新建角色", "随人物创建演员模型",
            "角色: 新建角色…", "的演员模型（下一次生成生效）", "资源管理器角色下方", "roleRows", "actorRouting",
        ):
            self.assertIn(token, app_js, token)
        self.assertIn("actions.appendChild(actionBtn(\"person\", \"新建角色\", openCharacterModal))", app_js)
        # Explorer rows embed the per-character model select; the model-center list was removed (v0.6.5)
        # while saving stage routes must keep the existing routing.actors map untouched.
        self.assertIn("const actorOptions = actorModelOptionList(detail)", app_js)
        for token in (
            "routing.actors = { ...((data.routing || {}).actors || {}) }",
            "角色演员模型已移到资源管理器「角色与素材」中每个角色下方",
            "保存本页不会改动已设置的角色演员模型",
            "角色演员模型在资源管理器角色下方设置",
        ):
            self.assertIn(token, app_js, token)
        for removed in ("actorsDraft", "model-actor-", "角色单独指定：", "角色演员模型（留空则跟随", "角色演员可逐个指定模型", "为每个环节与角色分别指定模型"):
            self.assertNotIn(removed, app_js, "Model Center actor list should be removed: " + removed)
        theme = (ROOT / "llama_ccp" / "web" / "ide" / "theme.css").read_text(encoding="utf-8")
        for token in (".cast-model-line", ".cast-model-select", ".cast-model-label", ".cast-item"):
            self.assertIn(token, theme, token)
        web_py = (ROOT / "llama_ccp" / "web.py").read_text(encoding="utf-8")
        for token in (
            "def create_character", "def set_character_actor_model", "def _actor_route_display",
            "def _allowed_actor_routes", 'rest == ["characters"]', 'rest == ["characters", "actor-model"]',
            '"utility_configured": engine.utility_llm is not None', '"providers": [',
        ):
            self.assertIn(token, web_py, token)
        package = json.loads((ROOT / "desktop" / "package.json").read_text(encoding="utf-8"))
        self.assertEqual(package["version"], "0.11.0")
        iss = (ROOT / "installer" / "llama-ccp.iss").read_text(encoding="utf-8-sig")
        self.assertIn('#define MyAppVersion "0.11.0"', iss)


if __name__ == "__main__":
    unittest.main(verbosity=2)
