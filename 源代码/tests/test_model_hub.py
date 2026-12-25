"""Tests for cloud model providers / per-role routing, chapter editing and small-model downloads."""

from __future__ import annotations

import json
import re
import shutil
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from llama_ccp.config import ConfigError, load_project
from llama_ccp.engine import NovelEngine, count_chars
from llama_ccp.model_hub import PROVIDER_PRESETS, SMALL_MODEL_PRESETS, preset_catalog
from llama_ccp.relation_matrix import matrix_template, parse_relation_matrix
from llama_ccp.web import WorkbenchServer

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "mist_harbor"


class _OpenAIHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # noqa: A003
        pass

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length) or b"{}")
        messages = payload.get("messages") or []
        system = messages[0]["content"] if messages else ""
        user = messages[1]["content"] if len(messages) > 1 else ""
        self.server.requests.append({
            "path": self.path, "model": payload.get("model"), "system": system, "user": user,
            "auth": self.headers.get("Authorization"), "stream": payload.get("stream"),
        })
        if "独立演出审查员" in system:
            content = json.dumps({"pass": True, "score": 95, "summary": "测试审查通过", "violations": []}, ensure_ascii=False)
        elif "经验丰富的中文长篇小说导演" in system:
            cast_line = re.search(r"^- 出镜角色（按入戏顺序）：(.+)$", user, re.M)
            names = [part.split("（")[0] for part in (cast_line.group(1).split("、") if cast_line else []) if part]
            names = names or ["角色甲", "角色乙"]
            first, second = names[0], names[min(1, len(names) - 1)]
            content = (
                f"1. 云端导演走向：{first}独自调查钟楼，{second}在暗处观察并犹豫。\n"
                f"2. {first}选择与{second}交换线索，但隐瞒怀表细节。\n"
                f"3. 两人分头行动，{first}去钟楼，{second}去渡鸦社。"
            )
        elif "【角色卡：" in user:
            match = re.search(r"【角色卡：([^】]+)】", user)
            name = match.group(1) if match else "角色"
            content = f"云端演员{name}：我垂下眼睛，把怀表收进袖中，“这件事得从长计议。”"
        elif "叙事者" in system:
            content = "云端旁白：雾气压低钟楼，林雾沿着石阶向暗道走去，顾潮的影子停在灯下。她握紧怀表，没有回头。"
        else:
            content = "正常"
        if payload.get("stream"):
            body = b""
            pieces = [content[i:i + 12] for i in range(0, len(content), 12)]
            for piece in pieces:
                chunk = {"choices": [{"delta": {"content": piece}, "index": 0}]}
                body += ("data: " + json.dumps(chunk, ensure_ascii=False) + "\n\n").encode("utf-8")
            body += b"data: [DONE]\n\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        result = json.dumps({"choices": [{"message": {"role": "assistant", "content": content}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 10, "completion_tokens": 5}}, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(result)))
        self.end_headers()
        self.wfile.write(result)


_FAKE_GGUF = b"GGUF" + bytes(range(251)) * 3000  # ~753KB fake GGUF payload


class _FileHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # noqa: A003
        pass

    def _send(self, head_only=False):
        data = _FAKE_GGUF
        range_header = self.headers.get("Range")
        if range_header:
            match = re.match(r"bytes=(\d+)-(\d+)", range_header)
            start, end = (int(match.group(1)), min(len(data) - 1, int(match.group(2)))) if match else (0, len(data) - 1)
            chunk = data[start:end + 1]
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
        else:
            chunk = data
            self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(len(chunk)))
        self.end_headers()
        if not head_only:
            self.wfile.write(chunk)

    def do_HEAD(self):  # noqa: N802
        self._send(head_only=True)

    def do_GET(self):  # noqa: N802
        self._send()


def _start_server(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.requests = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


class ProviderRoutingEngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.project = self.root / "projects" / "demo"
        self.project.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(EXAMPLE, self.project)
        self.openai, self.base = _start_server(_OpenAIHandler)

    def tearDown(self):
        self.openai.shutdown()
        self.openai.server_close()
        self.tmp.cleanup()

    def _patch(self, **generation):
        settings = json.loads((self.project / "settings.json").read_text(encoding="utf-8"))
        settings.setdefault("generation", {}).update(generation)
        (self.project / "settings.json").write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def test_presets_include_deepseek_and_openai_compatible(self):
        catalog = {item["id"]: item for item in preset_catalog()}
        self.assertIn("deepseek", catalog)
        self.assertIn("openai_compatible", catalog)
        self.assertEqual(PROVIDER_PRESETS["deepseek"]["base_url"], "https://api.deepseek.com/v1")
        self.assertIn("deepseek-chat", PROVIDER_PRESETS["deepseek"]["models"])
        self.assertIn("deepseek-reasoner", PROVIDER_PRESETS["deepseek"]["models"])
        self.assertEqual(PROVIDER_PRESETS["deepseek"]["api_key_env"], "DEEPSEEK_API_KEY")

    def test_per_purpose_and_per_character_model_routing(self):
        from tests.test_llama_ccp import FakeEmbedding, FakeLLM

        self._patch(chapter_target_chars=50, actors_per_round=4)
        settings = json.loads((self.project / "settings.json").read_text(encoding="utf-8"))
        settings["providers"] = {
            "deepseek_mock": {
                "label": "DeepSeek 测试网关", "base_url": self.base + "/v1", "model": "deepseek-chat",
                "mode": "chat", "api_key": "sk-test-cloud", "timeout_seconds": 30,
            }
        }
        settings["routing"] = {
            "director": "deepseek_mock", "actor": "primary", "narrator": "deepseek_mock",
            "description": "primary", "summary": "primary", "relations": "primary",
            "actors": {"林雾": "deepseek_mock"},
        }
        (self.project / "settings.json").write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        _, characters = load_project(self.project)
        fake = FakeLLM(characters)
        engine = NovelEngine(self.project, llm=fake, embedding_client=FakeEmbedding())
        self.assertEqual(engine.route_for("director"), "deepseek_mock")
        self.assertEqual(engine.route_for("actor", "林雾"), "deepseek_mock")
        self.assertEqual(engine.route_for("actor", "顾潮"), "primary")
        record = engine.advance("让林雾去查钟楼")
        self.assertEqual(len(engine.state["rounds"]), 1)
        # Mock cloud received: director, 林雾 actor, narrator (at least); all with model + bearer key.
        requests = self.openai.requests
        self.assertGreaterEqual(len(requests), 3)
        self.assertTrue(all(req["model"] == "deepseek-chat" for req in requests))
        self.assertTrue(all(req["auth"] == "Bearer sk-test-cloud" for req in requests))
        self.assertTrue(any("经验丰富的中文长篇小说导演" in req["system"] for req in requests))
        self.assertTrue(any("【角色卡：林雾】" in req["user"] for req in requests))
        self.assertTrue(any("叙事者" in req["system"] for req in requests))
        # The other actor still ran on the local primary FakeLLM, not the cloud gateway.
        dialogue = {line["character"]: line["text"] for line in record["dialogue"]}
        self.assertIn("云端演员林雾", dialogue["林雾"])
        self.assertIn("排练", dialogue["顾潮"])
        self.assertTrue(record["prose"].startswith("云端旁白"))
        models_by_purpose = {}
        for entry in engine.state["timings"]:
            models_by_purpose.setdefault(entry.get("purpose"), set()).add(str(entry.get("model")))
        self.assertIn("deepseek-chat", models_by_purpose["director"])
        self.assertIn("deepseek-chat", models_by_purpose["narrator"])
        self.assertIn("deepseek-chat", models_by_purpose["actor"])

    def test_missing_provider_fails_with_clear_message(self):
        from tests.test_llama_ccp import FakeEmbedding, FakeLLM

        settings = json.loads((self.project / "settings.json").read_text(encoding="utf-8"))
        settings["routing"] = {"director": "ghost_api", "actor": "primary", "narrator": "primary", "description": "primary", "summary": "primary", "relations": "primary"}
        (self.project / "settings.json").write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        _, characters = load_project(self.project)
        with self.assertRaises(ConfigError) as ctx:
            NovelEngine(self.project, llm=FakeLLM(characters), embedding_client=FakeEmbedding())
        self.assertIn("routing.director", str(ctx.exception))

    def test_manual_relation_changes_guide_prompts_and_force_apply_deltas(self):
        from tests.test_llama_ccp import FakeEmbedding, FakeLLM

        self._patch(chapter_target_chars=50, actors_per_round=4)
        _, characters = load_project(self.project)
        fake = FakeLLM(characters)
        engine = NovelEngine(self.project, llm=fake, embedding_client=FakeEmbedding())
        initial = {f"{row['a']}|{row['b']}": dict(row) for row in engine.state["relations"]}
        key = next((pair for pair in initial if pair in ("林雾|沈砚", "沈砚|林雾")), None)
        self.assertIsNotNone(key)
        canonical = f"{initial[key]['a']}|{initial[key]['b']}"
        manual = {canonical: {"trust": 20, "affinity": -7, "tension": 9}}
        record = engine.advance("让两人的关系发生一些变化", relation_overrides=manual)
        self.assertEqual(record["manual_relation_changes"], manual)
        # Prompts for director, actors and narrator all contain the author's relation directive.
        prompted = [call for call in fake.calls if call["purpose"] in ("director", "actor", "narrator")]
        self.assertGreaterEqual(len(prompted), 3)
        for call in prompted:
            user_text = call["messages"][1]["content"]
            self.assertIn("作者指定的人物关系变化", user_text)
            self.assertIn(initial[key]["a"], user_text)
            self.assertIn("信任 +20", user_text)
            self.assertIn("好感/亲近 -7", user_text)
            self.assertIn("张力/对抗 +9", user_text)
        history = [item for item in engine.state["relation_history"] if item.get("source") == "manual"]
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["deltas"], {"trust": 20, "affinity": -7, "tension": 9})
        self.assertTrue(history[0]["manual"])
        self.assertIn("手动指定", history[0]["reason"])
        self.assertEqual(history[0]["round"], 1)
        row = next(item for item in engine.state["relations"] if f"{item['a']}|{item['b']}" == canonical)
        expected = {dim: initial[key][dim] for dim in ("trust", "affinity", "tension")}
        for item in engine.state["relation_history"]:
            if item["key"] == canonical:
                for dim, delta in item["deltas"].items():
                    expected[dim] = max(-100, min(100, expected[dim] + delta))
        for dim in ("trust", "affinity", "tension"):
            self.assertEqual(row[dim], expected[dim])
        self.assertEqual(engine.last_step_action["manual_relation_changes"], manual)
        # Unknown pairs / dimensions / out-of-range deltas are rejected before any commit.
        for bad in (
            {"不存在|关系": {"trust": 5}},
            {canonical: {"unknown": 5}},
            {canonical: {"trust": 101}},
            {canonical: {"trust": 1.5}},
        ):
            before = len(engine.state["rounds"])
            with self.assertRaises(Exception):
                engine.advance(relation_overrides=bad)
            self.assertEqual(len(engine.state["rounds"]), before)

    def test_relation_matrix_parser_square_long_json_and_errors(self):
        names = ["林雾", "沈砚", "顾潮", "白鹭"]
        template = matrix_template(names)
        parsed = parse_relation_matrix(template, names)
        self.assertEqual(parsed.get("林雾|沈砚"), {"trust": 10, "tension": 5})
        self.assertEqual(parsed.get("林雾|顾潮"), {"trust": 10, "tension": 5})
        self.assertIn("沈砚|白鹭", parsed)
        # Labeled triple cells and single-dimension hint.
        labeled = "角色,林雾,沈砚,顾潮\n林雾,0,信任+8 好感-3 张力+4,\n沈砚,,0,0\n顾潮,,,0"
        parsed2 = parse_relation_matrix(labeled, names)
        self.assertEqual(parsed2["林雾|沈砚"], {"trust": 8, "affinity": -3, "tension": 4})
        single = "# 维度：张力\n角色,林雾,沈砚\n林雾,0,12\n沈砚,0,0"
        self.assertEqual(parse_relation_matrix(single, names), {"林雾|沈砚": {"tension": 12}})
        # Only the upper triangle is read once; lower triangle duplicates are ignored.
        both = "角色,林雾,沈砚\n林雾,0,+5/+0/-2\n沈砚,+5/+0/-2,0"
        self.assertEqual(parse_relation_matrix(both, names), {"林雾|沈砚": {"trust": 5, "tension": -2}})
        # Long CSV with and without header; JSON object/matrix forms.
        long_csv = "from,to,trust,affinity,tension\n林雾,沈砚,20,-7,9\n顾潮,白鹭,-4,2,0"
        parsed3 = parse_relation_matrix(long_csv, names)
        self.assertEqual(parsed3["林雾|沈砚"], {"trust": 20, "affinity": -7, "tension": 9})
        self.assertEqual(parsed3["顾潮|白鹭"], {"trust": -4, "affinity": 2})
        json_matrix = json.dumps({"characters": ["林雾", "沈砚"], "matrix": [["0", "+6/-2/+3"], ["", "0"]]})
        self.assertEqual(parse_relation_matrix(json_matrix, names), {"林雾|沈砚": {"trust": 6, "affinity": -2, "tension": 3}})
        for bad in ("角色,林雾,沈砚\n林雾,0,乱写\n沈砚,,0", "角色,林雾,神秘人\n林雾,0,1\n神秘人,,0", "无法解析的文本"):
            with self.assertRaises(ValueError):
                parse_relation_matrix(bad, names)


class ModelHubWebTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.project = self.root / "projects" / "demo"
        self.project.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(EXAMPLE, self.project)
        self.openai, self.base = _start_server(_OpenAIHandler)
        self.files, self.files_base = _start_server(_FileHandler)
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
        for server in (self.openai, self.files):
            server.shutdown()
            server.server_close()
        self.tmp.cleanup()

    def _json(self, path, method="GET", body=None):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        request = urllib.request.Request(self.base_url + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            payload = json.loads(exc.read().decode("utf-8"))
            raise _HttpError(exc.code, payload.get("error", "")) from exc

    def _generate(self):
        _, started = self._json("/api/projects/demo/generate", "POST", {"note": "测试多模型", "overrides": {}})
        events = []
        with urllib.request.urlopen(self.base_url + started["events_url"], timeout=30) as response:
            for raw in response:
                line = raw.decode("utf-8").strip()
                if line.startswith("data:"):
                    events.append(json.loads(line[5:].strip()))
        self.assertEqual(events[-1]["type"], "done")
        return events

    def test_models_api_routing_test_connection_and_generation(self):
        settings = json.loads((self.project / "settings.json").read_text(encoding="utf-8"))
        settings.setdefault("generation", {})["actors_per_round"] = 4
        (self.project / "settings.json").write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        self.server.invalidate_engine("demo")
        _, models = self._json("/api/projects/demo/models")
        self.assertEqual(models["providers"], [])
        self.assertIn("deepseek", {item["id"] for item in models["provider_presets"]})
        self.assertEqual(models["routing"]["director"], "primary")
        self.assertEqual([item["name"] for item in models["characters"]], ["林雾", "沈砚", "顾潮", "白鹭"])

        status, saved = self._json("/api/projects/demo/models", "PUT", {
            "providers": {
                "deepseek_mock": {
                    "label": "DeepSeek 测试网关", "base_url": self.base + "/v1", "model": "deepseek-chat",
                    "mode": "chat", "api_key": "sk-test-cloud", "api_key_env": "DEEPSEEK_API_KEY",
                    "timeout_seconds": 30,
                }
            }
        })
        self.assertEqual(status, 200)
        provider = saved["models"]["providers"][0]
        self.assertEqual(provider["name"], "deepseek_mock")
        self.assertTrue(provider["has_api_key"])
        self.assertTrue(provider["key_stored_locally"])
        self.assertNotIn("api_key", provider, "GET must never return the raw API key")
        self.assertNotIn("sk-test-cloud", json.dumps(saved, ensure_ascii=False))
        raw_settings = json.loads((self.project / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(raw_settings["providers"]["deepseek_mock"]["api_key"], "sk-test-cloud")

        status, tested = self._json("/api/projects/demo/models/test", "POST", {"provider": "deepseek_mock"})
        self.assertEqual(status, 200)
        self.assertTrue(tested["ok"])
        self.assertEqual(tested["model"], "deepseek-chat")
        self.assertIn("正常", tested["reply"])
        last = self.openai.requests[-1]
        self.assertEqual(last["auth"], "Bearer sk-test-cloud")
        self.assertEqual(last["model"], "deepseek-chat")

        status, routed = self._json("/api/projects/demo/models", "PUT", {
            "routing": {
                "director": "deepseek_mock", "actor": "primary", "narrator": "deepseek_mock",
                "description": "primary", "summary": "primary", "relations": "primary",
                "actors": {"林雾": "deepseek_mock"},
            }
        })
        self.assertEqual(routed["models"]["routing"]["director"], "deepseek_mock")
        self.assertEqual(routed["models"]["routing"]["actors"], {"林雾": "deepseek_mock"})

        events = self._generate()
        self.assertIn("done", [event["type"] for event in events])
        _, detail = self._json("/api/projects/demo")
        record = detail["rounds"][0]
        dialogue = {line["character"]: line["text"] for line in record["dialogue"]}
        self.assertIn("云端演员林雾", dialogue["林雾"])
        self.assertIn("排练", dialogue["顾潮"])
        self.assertTrue(record["prose"].startswith("云端旁白"))
        self.assertTrue(any("经验丰富的中文长篇小说导演" in req["system"] for req in self.openai.requests))
        self.assertTrue(any("【角色卡：林雾】" in req["user"] for req in self.openai.requests))

        # Validation: unknown routing target and bad URL are rejected.
        with self.assertRaises(_HttpError) as ctx:
            self._json("/api/projects/demo/models", "PUT", {"routing": {"director": "not_configured"}})
        self.assertEqual(ctx.exception.status, 400)
        with self.assertRaises(_HttpError) as ctx2:
            self._json("/api/projects/demo/models", "PUT", {"providers": {"bad": {"base_url": "ftp://x", "model": "m"}}})
        self.assertEqual(ctx2.exception.status, 400)

        # Deleting the provider keeps routing valid by falling back to primary.
        status, deleted = self._json("/api/projects/demo/models", "PUT", {
            "providers": {}, "routing": {"director": "primary", "narrator": "primary", "actor": "primary", "actors": {}, "description": "primary", "summary": "primary", "relations": "primary"},
        })
        self.assertEqual(deleted["models"]["providers"], [])
        self.assertNotIn("api_key", json.loads((self.project / "settings.json").read_text(encoding="utf-8")).get("providers", {}).get("deepseek_mock", {}))

    def test_edit_chapter_in_app_updates_prose_counts_exports_and_memory(self):
        self._generate()
        before = self._json("/api/projects/demo")[1]["rounds"][0]
        new_text = "手改后的第一章。\n\n雾港的灯火在雨里摇晃，林雾把怀表收进袖口，低声说：“这件事还没有结束。”\n\n她转身走进钟楼的阴影，身后只留下一串潮湿的脚印。"
        status, saved = self._json("/api/projects/demo/chapters/1", "PUT", {"prose": new_text})
        self.assertEqual(status, 200)
        self.assertTrue(saved["changed"])
        record = saved["detail"]["rounds"][0]
        self.assertEqual(record["prose"], new_text)
        self.assertTrue(record.get("manual_edit"))
        self.assertEqual(saved["chars"], count_chars(new_text))
        self.assertGreaterEqual(record["word_count"], saved["chars"])
        self.assertIn("手改后的第一章", (self.project / "novel.md").read_text(encoding="utf-8"))
        self.assertIn("手改后的第一章", (self.project / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["library"]["projects"][0]["words"], saved["chars"])
        # Editing re-embeds the chapter so the new wording is searchable in memory.
        _, memory = self._json("/api/projects/demo/memory")
        self.assertTrue(any("手改后的第一章" in chunk["text"] for chunk in memory["chunks"]))
        self.assertEqual(memory["stats"]["chapters"], [1])
        # Empty prose is rejected and leaves the old text intact.
        with self.assertRaises(_HttpError) as ctx:
            self._json("/api/projects/demo/chapters/1", "PUT", {"prose": "   \n  "})
        self.assertEqual(ctx.exception.status, 400)
        self.assertEqual(self._json("/api/projects/demo")[1]["rounds"][0]["prose"], new_text)
        with self.assertRaises(_HttpError) as missing:
            self._json("/api/projects/demo/chapters/99", "PUT", {"prose": "x"})
        self.assertEqual(missing.exception.status, 400)

    def test_download_manager_end_to_end_with_local_gguf_endpoint(self):
        preset = {
            "id": "tiny_test_gguf", "name": "Tiny Test GGUF", "alias": "tiny-test", "description": "test",
            "filename": "tiny-test.gguf", "size_bytes": len(_FAKE_GGUF), "license": "test", "source": "local-test",
            "url": self.files_base + "/tiny-test.gguf", "ctx_size": 2048, "recommended_for": "test",
        }
        SMALL_MODEL_PRESETS.append(preset)
        try:
            _, snapshot = self._json("/api/models/downloads")
            self.assertIn("tiny_test_gguf", {item["id"] for item in snapshot["presets"]})
            self.assertIn("qwen25-05b", {item["id"] for item in snapshot["presets"]})
            with self.assertRaises(_HttpError) as bad:
                self._json("/api/models/downloads/start", "POST", {"preset_id": "no_such_model"})
            self.assertEqual(bad.exception.status, 400)
            status, started = self._json("/api/models/downloads/start", "POST", {"preset_id": "tiny_test_gguf"})
            self.assertEqual(status, 200)
            job_id = started["job_id"]
            final = None
            for _ in range(100):
                _, snapshot = self._json("/api/models/downloads")
                job = next((item for item in snapshot["jobs"] if item["job_id"] == job_id), None)
                if job and job["status"] in ("completed", "error", "cancelled"):
                    final = job
                    break
                time.sleep(0.1)
            self.assertIsNotNone(final)
            self.assertEqual(final["status"], "completed", final.get("error"))
            target = self.root / "models" / "tiny-test.gguf"
            self.assertTrue(target.exists())
            self.assertEqual(target.read_bytes(), _FAKE_GGUF)
            _, snapshot = self._json("/api/models/downloads")
            local = next(item for item in snapshot["local_models"] if item["preset_id"] == "tiny_test_gguf")
            self.assertTrue(local["downloaded"])
            # Apply it to the current project as the local model (restart required by design).
            status, applied = self._json("/api/projects/demo/models/use-local", "POST", {"preset_id": "tiny_test_gguf"})
            self.assertEqual(status, 200)
            self.assertTrue(applied["requires_restart"])
            settings = json.loads((self.project / "settings.json").read_text(encoding="utf-8"))
            self.assertEqual(settings["llm"]["model"], "tiny-test")
            self.assertEqual(Path(settings["llm"]["model_path"]), target.resolve())
            self.assertEqual(settings["llm"]["server"]["ctx_size"], 2048)
        finally:
            SMALL_MODEL_PRESETS.remove(preset)

    def test_manual_relation_matrix_import_and_generate(self):
        _, models = self._json("/api/projects/demo/models")
        self.assertIn("角色,", models["relation_matrix_template"])
        self.assertIn("林雾", models["relation_matrix_template"])
        # Import a square matrix through the dedicated parse endpoint.
        text = (
            "角色,林雾,沈砚,顾潮,白鹭\n"
            "林雾,0,+20/-7/+9,,+3/0/0\n"
            "沈砚,,0,,,\n"
            "顾潮,,,0,\n"
            "白鹭,,, ,0"
        )
        status, parsed = self._json("/api/projects/demo/relations/parse-matrix", "POST", {"text": text})
        self.assertEqual(status, 200)
        self.assertEqual(parsed["count"], 2)
        overrides = parsed["overrides"]
        # Canonical pair keys depend on relations.json order; both names are present.
        pair_keys = " ".join(overrides.keys())
        self.assertIn("林雾", pair_keys)
        self.assertIn("沈砚", pair_keys)
        spark = next(dims for key, dims in overrides.items() if "林雾" in key and "沈砚" in key)
        self.assertEqual(spark, {"trust": 20, "affinity": -7, "tension": 9})

        _, started = self._json("/api/projects/demo/generate", "POST", {
            "note": "按矩阵体现关系变化", "overrides": {}, "relation_overrides": overrides,
        })
        self.assertEqual(started["number"], 1)
        events = []
        with urllib.request.urlopen(self.base_url + started["events_url"], timeout=30) as response:
            for raw in response:
                line = raw.decode("utf-8").strip()
                if line.startswith("data:"):
                    events.append(json.loads(line[5:].strip()))
        self.assertEqual(events[-1]["type"], "done")
        self.assertEqual(events[0]["relation_overrides"], overrides)
        _, detail = self._json("/api/projects/demo")
        record = detail["rounds"][0]
        self.assertEqual(record["manual_relation_changes"], overrides)
        manual_entries = [item for item in detail["relation_history"] if item.get("source") == "manual"]
        self.assertEqual(len(manual_entries), 2)
        for entry in manual_entries:
            self.assertTrue(entry["manual"])
            self.assertIn("手动指定", entry["reason"])
        manual_pair = next(item for item in manual_entries if "林雾" in item["key"] and "沈砚" in item["key"])
        self.assertEqual(manual_pair["deltas"], {"trust": 20, "affinity": -7, "tension": 9})
        self.assertEqual(detail["rounds"][0]["prose"].find("__never__"), -1)

        # Generate accepts relation_matrix directly (long CSV form) and invalid matrix returns 400.
        long_csv = "from,to,trust,affinity,tension\n顾潮,白鹭,8,0,4"
        # Complete chapter 1 first so this creates chapter 2 via force-step? The 2000-char target makes
        # this a fork, which is fine: relation guidance applies to whichever action runs.
        _, started2 = self._json("/api/projects/demo/generate", "POST", {"note": "", "overrides": {}, "relation_matrix": long_csv})
        events2 = []
        with urllib.request.urlopen(self.base_url + started2["events_url"], timeout=30) as response:
            for raw in response:
                line = raw.decode("utf-8").strip()
                if line.startswith("data:"):
                    events2.append(json.loads(line[5:].strip()))
        self.assertEqual(events2[-1]["type"], "done")
        self.assertTrue(events2[-1]["action"]["manual_relation_changes"])
        _, detail2 = self._json("/api/projects/demo")
        self.assertEqual(detail2["rounds"][0]["forks"][-1]["manual_relation_changes"], events2[-1]["action"]["manual_relation_changes"])
        self.assertTrue(any(item.get("source") == "manual" and item.get("fork_index") == 1 for item in detail2["relation_history"]))
        with self.assertRaises(_HttpError) as bad:
            self._json("/api/projects/demo/relations/parse-matrix", "POST", {"text": "这不是矩阵"})
        self.assertEqual(bad.exception.status, 400)
        with self.assertRaises(_HttpError) as bad2:
            self._json("/api/projects/demo/generate", "POST", {"note": "", "overrides": {}, "relation_overrides": {"不存在|关系": {"trust": 1}}})
        self.assertEqual(bad2.exception.status, 400)


    def test_embedding_model_download_and_apply(self):
        _, snapshot = self._json("/api/models/downloads")
        presets = {item["id"]: item for item in snapshot["presets"]}
        for preset_id in ("bge-small-zh-q8", "nomic-embed-v15-q4", "bge-m3-q8", "qwen3-embed-06b-q8"):
            self.assertIn(preset_id, presets)
            item = presets[preset_id]
            self.assertEqual(item["role"], "embedding")
            self.assertGreater(item["size_bytes"], 20 * 1024 * 1024)
            self.assertTrue(item["url"].startswith("https://hf-mirror.com/"))
            self.assertIn(item["pooling"], ("cls", "mean", "last"))
            self.assertGreater(item["embedding_dim"], 0)
        self.assertEqual(presets["qwen25-05b"].get("role", "llm"), "llm")

        preset = {
            "id": "tiny_embed_gguf", "role": "embedding", "name": "Tiny Embed GGUF", "alias": "tiny-embed",
            "description": "test embedding", "filename": "tiny-embed.gguf", "size_bytes": len(_FAKE_GGUF),
            "license": "test", "source": "local-test", "url": self.files_base + "/tiny-embed.gguf",
            "ctx_size": 512, "pooling": "cls", "embedding_dim": 32, "recommended_for": "embedding test",
        }
        before_settings = json.loads((self.project / "settings.json").read_text(encoding="utf-8"))
        llm_before = dict(before_settings["llm"])
        SMALL_MODEL_PRESETS.append(preset)
        try:
            status, started = self._json("/api/models/downloads/start", "POST", {"preset_id": "tiny_embed_gguf"})
            self.assertEqual(status, 200)
            job_id = started["job_id"]
            final = None
            for _ in range(100):
                _, snapshot = self._json("/api/models/downloads")
                job = next((item for item in snapshot["jobs"] if item["job_id"] == job_id), None)
                if job and job["status"] in ("completed", "error", "cancelled"):
                    final = job
                    break
                time.sleep(0.1)
            self.assertIsNotNone(final)
            self.assertEqual(final["status"], "completed", final.get("error"))
            self.assertEqual(final["role"], "embedding")
            target = self.root / "models" / "tiny-embed.gguf"
            self.assertTrue(target.exists())
            self.assertEqual(target.read_bytes(), _FAKE_GGUF)
            _, snapshot = self._json("/api/models/downloads")
            local = next(item for item in snapshot["local_models"] if item["preset_id"] == "tiny_embed_gguf")
            self.assertTrue(local["downloaded"])
            self.assertEqual(local["role"], "embedding")
            self.assertEqual(local["pooling"], "cls")
            self.assertEqual(local["embedding_dim"], 32)

            status, applied = self._json("/api/projects/demo/models/use-local", "POST", {"preset_id": "tiny_embed_gguf"})
            self.assertEqual(status, 200)
            self.assertTrue(applied["requires_restart"])
            self.assertEqual(applied["role"], "embedding")
            self.assertIn("向量/嵌入模型", applied["message"])
            settings = json.loads((self.project / "settings.json").read_text(encoding="utf-8"))
            self.assertEqual(settings["embedding"]["model"], "tiny-embed")
            self.assertEqual(Path(settings["embedding"]["model_path"]), target.resolve())
            self.assertTrue(settings["embedding"]["enabled"])
            self.assertTrue(settings["embedding"]["auto_start"])
            self.assertEqual(settings["embedding"]["ctx_size"], 512)
            self.assertEqual(settings["embedding"]["pooling"], "cls")
            self.assertEqual(settings["llm"], llm_before, "applying an embedding model must not touch llm settings")
            _, models = self._json("/api/projects/demo/models")
            self.assertEqual(models["embedding"]["model"], "tiny-embed")
            self.assertEqual(models["embedding"]["ctx_size"], 512)
            self.assertEqual(models["embedding"]["pooling"], "cls")
            self.assertTrue(models["embedding"]["enabled"])
            self.assertEqual(models["primary"]["model"], llm_before["model"])
            _, runtime = self._json("/api/runtime/models?pid=demo")
            self.assertEqual(runtime["embedding"]["role"], "embedding")
            self.assertEqual(runtime["embedding"]["model"], "tiny-embed")
            self.assertEqual(runtime["embedding"]["ctx_size"], 512)
            self.assertEqual(runtime["embedding"]["pooling"], "cls")
            self.assertEqual(runtime["llm"]["model"], llm_before["model"])

            # Unknown preset is rejected without touching settings.
            with self.assertRaises(_HttpError) as bad:
                self._json("/api/projects/demo/models/use-local", "POST", {"preset_id": "no_such_embedding"})
            self.assertEqual(bad.exception.status, 400)
        finally:
            SMALL_MODEL_PRESETS.remove(preset)
    def test_switching_embedding_model_reindexes_old_vectors(self):
        events = self._generate()
        self.assertEqual(events[-1]["type"], "done")
        engine = self.server.engine("demo")
        self.assertGreater(len(engine.state["rounds"]), 0)
        stats = engine.memory.stats()
        self.assertGreater(stats["chunks"], 0)
        self.assertEqual(stats["models"], ["fake-embed"])
        old_chunks = stats["chunks"]
        old_rounds = len(engine.state["rounds"])

        # Simulate switching to another embedding model (same test client, new model name).
        engine.embedding_client.model_name = "fake-embed-v2"
        pending = engine.memory.pending_rounds(engine.state["rounds"], model="fake-embed-v2")
        self.assertEqual(len(pending), old_rounds, "chapters indexed by the old embedding model must be pending again")
        result = engine.memory_index()
        self.assertGreaterEqual(result["indexed_rounds"], old_rounds)
        self.assertEqual(result["models"], ["fake-embed-v2"])
        self.assertGreater(result["chunks"], 0)
        self.assertEqual(len(result["chapters"]), old_rounds)
        # Re-running with the same model is idempotent (no pending rounds).
        self.assertEqual(engine.memory.pending_rounds(engine.state["rounds"], model="fake-embed-v2"), [])
        self.assertEqual(engine.memory_index()["indexed_rounds"], 0)
        self.assertGreaterEqual(old_chunks, len(engine.state["rounds"]))
class _HttpError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


if __name__ == "__main__":
    unittest.main(verbosity=2)
