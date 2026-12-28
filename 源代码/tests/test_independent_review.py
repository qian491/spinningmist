"""Independent reviewer model: retries, fail-closed commits and auto routing."""
from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from llama_ccp.config import load_project, load_settings
from llama_ccp.engine import EngineError, NovelEngine
from llama_ccp.llm import LlamaClient, _finish_reason
from llama_ccp.review import parse_review
from tests.test_llama_ccp import EXAMPLE, FakeEmbedding, FakeLLM


def _pass(score=96):
    return json.dumps({"pass": True, "score": score, "summary": "符合导演走向", "violations": []})


def _reject(quote="无视导演", code="direction_ignored"):
    return json.dumps({"pass": False, "score": 20, "summary": "演员没有执行导演走向并越权代演", "violations": [{
        "code": code, "severity": "major", "quote": quote,
        "reason": "演员明确无视导演的走向，还替其他角色宣布决定",
        "fix": "重写为只写本人对导演走向的具体反应",
    }]}, ensure_ascii=False)


class FakeReviewer:
    model_name = "judge-independent"

    def __init__(self):
        self.calls: list[dict] = []

    def chat(self, messages, *, purpose, **kwargs):
        assert purpose == "reviewer"
        self.calls.append({"purpose": purpose, "messages": messages})
        user = messages[1]["content"]
        if "无视导演" in user:
            return _reject()
        return _pass()


_TRUNCATED_REJECTION = (
    '{"pass": false, "score": 20, "summary": "草稿与导演走向相反，并替他人行动", '
    '"violations": [{"code": "direction_ignored", "severity": "major", "quote": "无视导演'
)


class SequencedReviewer:
    """A reviewer that replays a scripted list of replies and records token budgets."""

    model_name = "judge-independent"

    def __init__(self, replies: list[str]):
        self.replies = list(replies)
        self.calls: list[dict] = []
        self.last_metrics: dict = {}

    def chat(self, messages, *, purpose, max_tokens=None, temperature=None, **kwargs):
        assert purpose == "reviewer"
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        self.calls.append({"purpose": purpose, "messages": messages, "max_tokens": max_tokens})
        self.last_metrics = {"finish_reason": "length" if reply == _TRUNCATED_REJECTION else "stop"}
        return reply


class IndependentReviewTests(unittest.TestCase):
    def _project(self, tmp: str):
        project = Path(tmp) / "proj"
        shutil.copytree(EXAMPLE, project)
        settings = json.loads((project / "settings.json").read_text(encoding="utf-8"))
        settings.setdefault("routing", {})["reviewer"] = "utility"
        settings.setdefault("generation", {})["review_retries"] = 1
        settings.setdefault("features", {})["independent_review"] = True
        (project / "settings.json").write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return project

    def test_actor_rejection_forces_rewrite_then_passes_and_is_recorded(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = self._project(tmp)
            _, chars = load_project(project)
            actor = FakeLLM(chars)
            original = actor.chat
            state = {"bad_done": False}

            def chat(messages, *, purpose, **kwargs):
                if purpose == "actor" and not state["bad_done"]:
                    state["bad_done"] = True
                    actor.calls.append({"purpose": purpose, "messages": messages})
                    actor.actor_calls += 1
                    return "我完全无视导演的指示，擅自替沈砚开口宣布他认罪。"
                return original(messages, purpose=purpose, **kwargs)

            actor.chat = chat
            reviewer = FakeReviewer()
            engine = NovelEngine(project, llm=actor, utility_llm=reviewer, embedding_client=FakeEmbedding())
            record = engine.step()
            audit = record["independent_review"]
            self.assertEqual(audit["status"], "passed")
            self.assertEqual(audit["reviewed"], 3)  # two actors + final prose
            first = audit["items"][0]
            self.assertEqual(first["stage"], "actor")
            self.assertEqual(first["status"], "passed")
            self.assertEqual(first["attempts"], 2)
            self.assertEqual(len(first["reviews"]), 2)
            self.assertFalse(first["reviews"][0]["approved"])
            self.assertTrue(first["reviews"][1]["approved"])
            self.assertTrue(first["reviews"][0]["violations"][0]["quote"])
            self.assertEqual(first["independent"], True)
            self.assertEqual(first["reviewer_model"], "judge-independent")
            self.assertNotIn("无视导演", record["dialogue"][0]["text"])
            self.assertIn("次排练", record["dialogue"][0]["text"])
            self.assertIn(record["direction"], reviewer.calls[0]["messages"][1]["content"])
            self.assertIn("【待审查草稿】", reviewer.calls[0]["messages"][1]["content"])
            # A rejected draft is followed by an actor prompt carrying the reviewer's feedback.
            actor_prompts = [c["messages"][1]["content"] for c in actor.calls if c["purpose"] == "actor"]
            self.assertTrue(any("独立审查未通过" in p for p in actor_prompts))
            self.assertTrue(any("替其他角色宣布决定" in p for p in actor_prompts))
            self.assertTrue(any(t.get("purpose") == "reviewer" for t in engine.state["timings"]))
            self.assertEqual(audit["items"][-1]["stage"], "narrator")
            self.assertEqual(audit["items"][-1]["status"], "passed")

    def test_narrator_rejection_forces_rewrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = self._project(tmp)
            _, chars = load_project(project)
            actor = FakeLLM(chars)
            reviewer = FakeReviewer()
            original = actor.chat
            state = {"bad_narrator": False}

            def chat(messages, *, purpose, **kwargs):
                if purpose == "narrator" and not state["bad_narrator"]:
                    state["bad_narrator"] = True
                    return "我无视导演的走向，擅自宣布所有人当场认罪。"
                return original(messages, purpose=purpose, **kwargs)

            actor.chat = chat
            engine = NovelEngine(project, llm=actor, utility_llm=reviewer, embedding_client=FakeEmbedding())
            record = engine.step()
            last = record["independent_review"]["items"][-1]
            self.assertEqual(last["stage"], "narrator")
            self.assertEqual(last["attempts"], 2)
            self.assertEqual(len(last["reviews"]), 2)
            self.assertFalse(last["reviews"][0]["approved"])
            self.assertTrue(last["reviews"][1]["approved"])
            self.assertNotIn("无视导演", record["prose"])
            self.assertIn("旁白记录", record["prose"])

    def test_persistent_actor_violation_aborts_without_commit_and_uses_feedback(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = self._project(tmp)
            _, chars = load_project(project)
            actor = FakeLLM(chars)
            original = actor.chat

            def chat(messages, *, purpose, **kwargs):
                if purpose == "actor":
                    actor.calls.append({"purpose": purpose, "messages": messages})
                    actor.actor_calls += 1
                    return "我完全无视导演的指示，擅自替沈砚开口宣布他认罪。"
                return original(messages, purpose=purpose, **kwargs)

            actor.chat = chat
            reviewer = FakeReviewer()
            engine = NovelEngine(project, llm=actor, utility_llm=reviewer, embedding_client=FakeEmbedding())
            with self.assertRaises(EngineError) as ctx:
                engine.step()
            message = str(ctx.exception)
            self.assertIn("未通过独立审查", message)
            self.assertIn("没有保存", message)
            self.assertEqual(len(reviewer.calls), 2)
            self.assertEqual(engine.state["rounds"], [])
            actor_prompts = [c["messages"][1]["content"] for c in actor.calls if c["purpose"] == "actor"]
            self.assertEqual(len(actor_prompts), 2)
            self.assertIn("独立审查未通过", actor_prompts[1])
            self.assertIn("重写", actor_prompts[1])
            self.assertFalse((project / "state.json").exists())

    def test_auto_route_skips_without_second_model_and_selects_distinct_when_available(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "proj"
            shutil.copytree(EXAMPLE, project)
            _, chars = load_project(project)
            fake = FakeLLM(chars)
            engine = NovelEngine(project, llm=fake, embedding_client=FakeEmbedding())
            self.assertEqual(engine._reviewer_route_for("林雾"), (None, False))
            self.assertEqual(engine.settings["routing"].get("reviewer"), "auto")
            record = engine.step()
            self.assertEqual(record["independent_review"]["status"], "skipped")
            self.assertEqual(record["independent_review"]["reviewed"], 0)
            self.assertTrue(all(item.get("reason") == "no_independent_model" for item in record["independent_review"]["items"]))
            # Add a cloud provider: auto picks a different route for each actor.
            settings = json.loads((project / "settings.json").read_text(encoding="utf-8"))
            settings.setdefault("providers", {})["cloud"] = {"base_url": "https://example.invalid/v1", "model": "remote", "mode": "chat", "api_key": "sk-test-only"}
            (project / "settings.json").write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            engine2 = NovelEngine(project, llm=FakeLLM(chars), embedding_client=FakeEmbedding())
            self.assertEqual(engine2._reviewer_route_for("林雾"), ("cloud", True))
            actor_routes = engine2.settings["routing"].setdefault("actors", {})
            actor_routes["林雾"] = "cloud"
            self.assertEqual(engine2._reviewer_route_for("林雾"), ("primary", True))
            # Explicit same-route config is honoured but flagged as non-independent.
            settings["routing"]["reviewer"] = "primary"
            (project / "settings.json").write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            engine3 = NovelEngine(project, llm=FakeLLM(chars), embedding_client=FakeEmbedding())
            self.assertEqual(engine3._reviewer_route_for("林雾"), ("primary", False))

    def test_parse_review_normalises_major_violation_contradicting_pass(self):
        data = parse_review('```json\n{"pass": true, "score": 90, "violations": [{"code": "outsider_entered", "severity": "major", "quote": "白鹭推门", "reason": "名单外入场", "fix": "删去"}]}\n```')
        self.assertFalse(data["approved"])
        self.assertEqual(data["violations"][0]["code"], "outsider_entered")
        self.assertEqual(data["violations"][0]["severity"], "major")
        good = parse_review("解释\n" + _pass(88))
        self.assertTrue(good["approved"])
        self.assertEqual(good["score"], 88)
        # Trailing commentary may itself contain braces; only the first JSON value counts.
        good_with_note = parse_review(_pass(80) + '\n备注：示例 JSON {"example": true}')
        self.assertTrue(good_with_note["approved"])
        with self.assertRaises(ValueError):
            parse_review("我觉得还行")

    def test_truncated_review_is_retried_with_a_larger_budget_and_recovers(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = self._project(tmp)
            settings = json.loads((project / "settings.json").read_text(encoding="utf-8"))
            settings["llm"].setdefault("max_tokens", {})["reviewer"] = 120  # legacy tiny budget
            (project / "settings.json").write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            _, chars = load_project(project)
            actor = FakeLLM(chars)
            reviewer = SequencedReviewer([_TRUNCATED_REJECTION, _reject(), _pass(), _pass(), _pass(), _pass()])
            engine = NovelEngine(project, llm=actor, utility_llm=reviewer, embedding_client=FakeEmbedding())
            record = engine.step()
            self.assertEqual(record["independent_review"]["status"], "passed")
            budgets = [call["max_tokens"] for call in reviewer.calls]
            # Even an explicit legacy budget is floored to a JSON-safe budget, and a
            # truncated reply is retried with double the budget.
            self.assertGreaterEqual(budgets[0], 1600)
            self.assertEqual(budgets[1], budgets[0] * 2)
            self.assertTrue(any("格式修复" in call["messages"][1]["content"] for call in reviewer.calls))
            self.assertTrue(any(t.get("purpose") == "reviewer" and t.get("finish_reason") == "length" for t in engine.state["timings"]))
            self.assertTrue(any(t.get("purpose") == "reviewer" and t.get("max_tokens") == budgets[1] for t in engine.state["timings"]))
            self.assertIn("无视导演", reviewer.calls[1]["messages"][1]["content"])

    def test_persistent_invalid_review_fails_closed_with_clear_token_diagnostics(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = self._project(tmp)
            _, chars = load_project(project)
            reviewer = SequencedReviewer([_TRUNCATED_REJECTION])
            engine = NovelEngine(project, llm=FakeLLM(chars), utility_llm=reviewer, embedding_client=FakeEmbedding())
            with self.assertRaises(EngineError) as ctx:
                engine.step()
            message = str(ctx.exception)
            self.assertIn("连续 3 次没有返回可解析的 JSON", message)
            self.assertIn("本轮尚未保存", message)
            self.assertIn("max_tokens", message)
            self.assertEqual(engine.state["rounds"], [])
            self.assertEqual(len(reviewer.calls), 3)
            self.assertEqual([call["max_tokens"] for call in reviewer.calls], [1600, 3200, 4096])

    def test_llm_finish_reason_extraction(self):
        self.assertEqual(_finish_reason({"choices": [{"finish_reason": "length"}]}), "length")
        self.assertEqual(_finish_reason({"stop_type": "limit"}), "length")
        self.assertEqual(_finish_reason({"stop_type": "eos"}), "stop")
        self.assertEqual(_finish_reason({}), "")

    def test_llm_client_exposes_length_finish_reason_in_metrics(self):
        client = LlamaClient(load_settings(EXAMPLE))
        client._post_with_retries = lambda *args, **kwargs: {
            "choices": [{"message": {"content": '{"pass": false'}, "finish_reason": "length"}],
            "usage": {"prompt_tokens": 500, "completion_tokens": 480},
        }
        text = client.chat([{"role": "user", "content": "审查"}], purpose="reviewer", max_tokens=480)
        self.assertEqual(text, '{"pass": false')
        self.assertEqual(client.last_metrics["finish_reason"], "length")
        self.assertEqual(client.last_metrics["completion_tokens"], 480)


if __name__ == "__main__":
    unittest.main()
