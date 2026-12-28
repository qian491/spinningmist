from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from llama_ccp.config import ConfigError, load_project, load_settings, read_json
from llama_ccp.engine import EngineError, NovelEngine, parse_options, reset_project
from llama_ccp.llm import LLMError, LlamaClient, clean_model_text, probe_server
from llama_ccp.rng import choose_branch, draw_event, pick_cast, roll_outcome, round_rng
from tools.mock_llama_server import create_server

EXAMPLE = ROOT / "examples" / "mist_harbor"
BLANK = ROOT / "templates" / "blank"


def _write_json(path: Path, payload) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


class FakeEmbedding:
    """Deterministic hashed character/bigram embedding for tests (no network)."""

    model_name = "fake-embed"

    def __init__(self, dim: int = 32):
        self.dim = dim
        self.last_metrics: dict = {}
        self.calls: list[list[str]] = []

    def embed(self, texts):
        self.calls.append(list(texts))
        vectors = []
        for text in texts:
            vector = [0.0] * self.dim
            pieces = list(text) + [text[i:i + 2] for i in range(max(0, len(text) - 1))]
            for piece in pieces:
                index = int.from_bytes(__import__("hashlib").md5(piece.encode("utf-8")).digest()[:2], "big") % self.dim
                vector[index] += 1.0
            norm = sum(value * value for value in vector) ** 0.5 or 1.0
            vectors.append([value / norm for value in vector])
        self.last_metrics = {"prompt_tokens": sum(len(text) for text in texts), "wall_ms": 1.0}
        return vectors


class FakeLLM:
    """Deterministic in-process LLM double that records every prompt."""

    def __init__(self, characters, fail_purposes=()):
        self.characters = list(characters)
        self.calls: list[dict] = []
        self.fail_purposes = set(fail_purposes)
        self.director_calls = 0
        self.actor_calls = 0
        self.narrator_calls = 0
        self.summary_calls = 0
        self.description_calls: list[str] = []

    def _out(self, text, on_token):
        if on_token is not None:
            for index in range(0, len(text), 4):
                on_token(text[index:index + 4])
        return text

    def chat(self, messages, *, purpose, temperature=None, max_tokens=None, on_token=None, **kwargs):
        self.calls.append(
            {"purpose": purpose, "messages": messages, "temperature": temperature, "max_tokens": max_tokens}
        )
        if purpose in self.fail_purposes:
            raise LLMError(f"fake failure in {purpose}")
        system, user = messages[0]["content"], messages[1]["content"]
        if purpose == "director":
            self.director_calls += 1
            line = re.search(r"^- 出镜角色（按入戏顺序）：(.+)$", user, re.M)
            cast_line = line.group(1) if line else ""
            selected = sorted(
                ((cast_line.find(character.name), character.name) for character in self.characters if character.name in cast_line),
                key=lambda pair: pair[0],
            )
            names = [name for _, name in selected] or ["某人"]
            options = []
            for index in range(3):
                who = names[index % len(names)]
                options.append(
                    f"第{self.director_calls}次规划的分支{index + 1}：{who}抓住眼前的线索主动出击，迫使另一个人当场表态。"
                )
            return self._out("\n".join(f"{index + 1}. {text}" for index, text in enumerate(options)), on_token)
        if purpose == "actor":
            self.actor_calls += 1
            name = re.search(r"【角色卡：([^】]+)】", user).group(1)
            return self._out(f"{name}垂下眼睛，指尖在桌面轻敲两下：“第{self.actor_calls}次排练，这件事我们得从头算。”", on_token)
        if purpose == "narrator":
            self.narrator_calls += 1
            return self._out((
                f"夜雾漫上石阶，灯火在潮气里摇晃。旁白记录{self.narrator_calls}："
                "她把袖口拢紧，转身望向钟楼的方向，那里没有钟声，却有一粒灯亮着。"
            ), on_token)
        if purpose == "summary":
            self.summary_calls += 1
            number = re.search(r"【新增章节】第 (\d+) 章", user).group(1)
            return self._out(f"浓缩前情第{self.summary_calls}版：截至第{number}章，线索指向钟楼。", on_token)
        if purpose == "relations":
            match = re.search(r"^- ([^|\n]+)\|([^：\n]+)：trust=", user, re.M)
            short = re.search(r"^([A-Z]{1,3})\|([A-Z]{1,3}) t-?\d+ a-?\d+ x-?\d+", user, re.M)
            if short:
                roster = dict(re.findall(r"([A-Z]{1,3})=([^\s；]+)", user.split("【关系评估速记", 1)[-1].split("输出仍须", 1)[0]))
                key = f"{roster.get(short.group(1), short.group(1))}|{roster.get(short.group(2), short.group(2))}"
            elif match:
                key = f"{match.group(1)}|{match.group(2)}"
            else:
                return self._out("{}", on_token)
            return self._out(
                json.dumps({key: {"trust": -2, "affinity": 1, "tension": 3, "reason": "测试关系变化"}}, ensure_ascii=False),
                on_token,
            )
        if purpose == "description":
            name = re.search(r"【角色卡：([^】]+)】", user).group(1)
            self.description_calls.append(name)
            return self._out(f"{name}的速写：衣角沾着夜雾，目光沉静而警觉。", on_token)
        if purpose == "reviewer":
            return self._out(json.dumps({"pass": True, "score": 95, "summary": "测试审查通过", "violations": []}, ensure_ascii=False), on_token)
        if purpose == "comic":
            name = self.characters[0].name if self.characters else "主角"
            if "改编编剧" in system:
                payload = {
                    "title": "测试漫剧", "logline": "钟楼异响引出秘密", "tone": "悬疑",
                    "characters": [{"name": name, "appearance": "黑发少女，旧式披风", "outfit": "深蓝长外套", "voice": "清冷克制", "personality": "谨慎"}],
                    "scenes": [{"id": "S01", "location": "钟楼", "time": "夜", "summary": "主角发现钟声异常",
                                "characters": [name], "beats": [{"id": "B01-01", "type": "action", "text": "主角抬头看向钟楼", "emotion": "警惕"},
                                                                  {"id": "B01-02", "type": "dialogue", "character": name, "text": "这钟声不对。", "emotion": "压低声音"}]}],
                }
            else:
                payload = {"title": "测试漫剧", "art_style": "日系动画电影感", "aspect_ratio": "9:16", "negative_prompt": "blurry, watermark",
                           "shots": [{"id": "SH001", "scene_id": "S01", "duration": 3, "shot_size": "中景", "camera": "缓慢推近",
                                      "characters": [name], "action": "主角抬头望向钟楼", "dialogue": "这钟声不对。", "speaker": name, "narration": "", "sfx": "钟声", "image_prompt": "Black-haired girl looking up at the clock tower, deep blue long coat, night, Japanese anime film style, cinematic composition"},
                                     {"id": "SH002", "scene_id": "S01", "duration": 2.5, "shot_size": "特写", "camera": "静止",
                                      "characters": [name], "action": "主角眼神变得警惕", "dialogue": "", "speaker": "", "narration": "钟楼里藏着秘密", "sfx": "风声", "image_prompt": "Close-up of a black-haired girl, deep blue long coat, wary expression, clock tower at night, Japanese anime film style"}]}
            return self._out(json.dumps(payload, ensure_ascii=False), on_token)
        raise AssertionError(f"unexpected purpose: {purpose}")


def _copy_project(tmp: str) -> Path:
    target = Path(tmp) / "proj"
    shutil.copytree(EXAMPLE, target)
    return target


def _make_engine(project: Path, fail_purposes=(), progress=None, **kwargs):
    _, characters = load_project(project)
    fake = FakeLLM(characters, fail_purposes=fail_purposes)
    kwargs.setdefault("embedding_client", FakeEmbedding())
    engine = NovelEngine(project, llm=fake, progress=progress, **kwargs)
    return engine, fake


def _patch_generation(project: Path, **changes) -> None:
    settings = read_json(project / "settings.json")
    settings.setdefault("generation", {}).update(changes)
    _write_json(project / "settings.json", settings)


class ProjectValidationTests(unittest.TestCase):
    def test_example_and_blank_templates_load(self):
        story, characters = load_project(EXAMPLE)
        self.assertEqual(story.title, "Spinning Mist 01 · 雾港钟声")
        self.assertEqual(len(characters), 4)
        self.assertEqual(len({character.name for character in characters}), 4)
        self.assertEqual([category["name"] for category in story.deck], ["异兆", "关系", "阻碍", "线索"])
        self.assertEqual(sum(len(category["events"]) for category in story.deck), 24)
        covered = set()
        for outcome in story.outcomes:
            covered.update(range(outcome["min"], outcome["max"] + 1))
        self.assertEqual(covered, set(range(1, 7)))
        settings = load_settings(EXAMPLE)
        self.assertEqual(settings["llm"]["mode"], "chat")
        self.assertIn("narrator", settings["llm"]["max_tokens"])

        blank_story, blank_cast = load_project(BLANK)
        self.assertTrue(blank_story.title)
        self.assertGreaterEqual(len(blank_cast), 1)
        self.assertTrue(load_settings(BLANK)["generation"]["words_per_round"] > 0)

    def test_invalid_configs_raise_friendly_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = _copy_project(tmp)
            world = read_json(project / "world.json")
            world["rng"]["outcomes"] = [{"min": 1, "max": 3, "name": "甲", "description": "..."}]
            _write_json(project / "world.json", world)
            with self.assertRaises(ConfigError) as ctx:
                load_project(project)
            self.assertIn("覆盖", str(ctx.exception))

            project2 = Path(tmp) / "p2"
            shutil.copytree(EXAMPLE, project2)
            cast = read_json(project2 / "characters.json")
            cast[1]["name"] = cast[0]["name"]
            _write_json(project2 / "characters.json", cast)
            with self.assertRaises(ConfigError) as ctx:
                load_project(project2)
            self.assertIn("重复", str(ctx.exception))


class ParserTests(unittest.TestCase):
    def test_parse_options_numbered_bullets_json_and_wrapping(self):
        numbered = "好的，以下是三个走向：\n1. **甲** 正面交锋\n2. 乙 暗中调查\n3. 丙 以退为进\n以上。"
        self.assertEqual(
            parse_options(numbered, 3),
            ["甲 正面交锋", "乙 暗中调查", "丙 以退为进"],
        )
        self.assertEqual(parse_options(numbered, 2), ["甲 正面交锋", "乙 暗中调查"])
        bullets = "- 甲方案\n- 乙方案\n* 丙方案"
        self.assertEqual(parse_options(bullets, 5), ["甲方案", "乙方案", "丙方案"])
        json_text = '```json\n["甲方案", "乙方案"]\n```'
        self.assertEqual(parse_options(json_text, 4), ["甲方案", "乙方案"])
        wrapped = "1. 第一行写行动，\n第二行接着写后果，\n2. 另一个走向。"
        self.assertEqual(parse_options(wrapped, 4), ["第一行写行动， 第二行接着写后果，", "另一个走向。"])
        self.assertEqual(parse_options("没有编号的一段话", 3), [])
        self.assertEqual(parse_options("", 3), [])


class RngTests(unittest.TestCase):
    def test_rng_is_reproducible_and_every_roll_is_logged(self):
        story, characters = load_project(EXAMPLE)
        first_rng = round_rng(20261224, 1)
        second_rng = round_rng(20261224, 1)
        category, event, rolls_a = draw_event(first_rng, story.deck)
        outcome_a, outcome_log_a = roll_outcome(first_rng, story.outcomes)
        cast_a, cast_logs_a = pick_cast(first_rng, characters, 2)
        branch_a = choose_branch(first_rng, ["a", "b", "c"])

        category_b, event_b, rolls_b = draw_event(second_rng, story.deck)
        outcome_b, outcome_log_b = roll_outcome(second_rng, story.outcomes)
        cast_b, cast_logs_b = pick_cast(second_rng, characters, 2)
        branch_b = choose_branch(second_rng, ["a", "b", "c"])

        self.assertEqual((category, event, outcome_a, [c.name for c in cast_a], branch_a), (category_b, event_b, outcome_b, [c.name for c in cast_b], branch_b))
        self.assertEqual(rolls_a + [outcome_log_a] + cast_logs_a + [branch_a[2]], rolls_b + [outcome_log_b] + cast_logs_b + [branch_b[2]])
        self.assertEqual([log["kind"] for log in rolls_a], ["event_category", "event_card"])
        self.assertIn(event, [card for cat in story.deck for card in cat["events"]])
        self.assertTrue(1 <= outcome_a["roll"] <= 6)
        self.assertEqual(len(cast_a), 2)
        self.assertEqual(len({c.name for c in cast_a}), 2)
        self.assertNotIn(cast_a[0].name, cast_logs_a[1]["candidates"])
        self.assertEqual(outcome_log_a["notation"], "1d6")
        self.assertTrue(1 <= branch_a[0] <= 3)
        self.assertEqual(branch_a[2]["roll"], branch_a[0])
        # Cast seat count is capped by the number of characters.
        cast_all, _ = pick_cast(round_rng(7, 1), characters, 10)
        self.assertEqual(len(cast_all), len(characters))
        self.assertEqual(len({c.name for c in cast_all}), len(characters))
        forced_cast, forced_logs = pick_cast(round_rng(1, 1), characters, 2, required=["林雾"])
        self.assertEqual(forced_cast[0].name, "林雾")
        self.assertEqual(len(forced_cast), 2)
        self.assertTrue(forced_logs[0]["forced"])
        self.assertNotIn("林雾", forced_logs[1]["candidates"])
        # Different chapters get independent streams.
        self.assertNotEqual(round_rng(20261224, 1).random(), round_rng(20261224, 2).random())


class EngineTests(unittest.TestCase):
    def test_step_pipeline_role_isolation_persistence_and_summary_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = _copy_project(tmp)
            events: list[str] = []
            engine, fake = _make_engine(project, progress=events.append)

            # descriptions first
            generated = engine.describe_characters()
            self.assertEqual(set(generated), {c.name for c in engine.characters})
            self.assertEqual(fake.description_calls, [c.name for c in engine.characters])
            self.assertTrue((project / "characters.md").read_text(encoding="utf-8").count("速写") == 4)
            engine.describe_characters()  # skip
            self.assertEqual(len(fake.description_calls), 4)
            engine.describe_characters(force=True, only="林雾")
            self.assertEqual(fake.description_calls[-1], "林雾")
            self.assertEqual(len(fake.description_calls), 5)

            fake.calls.clear()
            record = engine.step("让林雾先开口追问沈砚")
            purposes = [call["purpose"] for call in fake.calls]
            self.assertEqual(purposes, ["director", "actor", "actor", "narrator", "relations"])
            self.assertEqual(record["number"], 1)
            self.assertEqual(record["user_note"], "让林雾先开口追问沈砚")
            self.assertEqual(len(record["options"]), 3)
            self.assertEqual(record["chosen_index"], record["rolls"][-1]["roll"])
            self.assertEqual(record["direction"], record["options"][record["chosen_index"] - 1])
            self.assertEqual([line["character"] for line in record["dialogue"]], record["cast"])
            self.assertEqual(len(record["cast"]), 2)
            self.assertIn("event_card", [log["kind"] for log in record["rolls"]])
            self.assertIn("outcome", [log["kind"] for log in record["rolls"]])
            self.assertEqual(sum(1 for log in record["rolls"] if log["kind"] == "cast"), 2)
            self.assertEqual(record["rolls"][-1]["kind"], "branch")

            director_call = fake.calls[0]
            director_prompt = director_call["messages"][1]["content"]
            self.assertIn(record["event"]["text"], director_prompt)
            self.assertIn(record["outcome"]["name"], director_prompt)
            self.assertIn(record["outcome"]["description"], director_prompt)
            self.assertIn(record["event"]["category"], director_prompt)
            self.assertIn("让林雾先开口追问沈砚", director_prompt)
            for name in record["cast"]:
                self.assertIn(f"- {name}", director_prompt.split("【本轮出镜角色资料】")[-1])

            # Actors only see their own private fields.
            actor_calls = [call for call in fake.calls if call["purpose"] == "actor"]
            cast_characters = [next(c for c in engine.characters if c.name == name) for name in record["cast"]]
            for index, (call, character) in enumerate(zip(actor_calls, cast_characters)):
                actor_prompt = call["messages"][1]["content"]
                self.assertIn(f"【角色卡：{character.name}】", actor_prompt)
                self.assertIn(character.secret, actor_prompt)
                self.assertIn(character.goal, actor_prompt)
                self.assertIn(record["direction"], actor_prompt)
                self.assertIn(record["event"]["text"], actor_prompt)
                for other in engine.characters:
                    if other.name != character.name:
                        self.assertNotIn(other.secret, actor_prompt, f"{other.name}'s secret leaked to {character.name}")
                        self.assertNotIn(other.goal, actor_prompt)
                if index > 0:
                    self.assertIn(record["dialogue"][0]["text"], actor_prompt)
                else:
                    self.assertNotIn("本轮此前已经发生的表演】\n【", actor_prompt)

            narrator_prompt = next(call for call in fake.calls if call["purpose"] == "narrator")["messages"][1]["content"]
            self.assertIn(record["event"]["text"], narrator_prompt)
            self.assertIn(record["direction"], narrator_prompt)
            self.assertIn(record["outcome"]["description"], narrator_prompt)
            for line in record["dialogue"]:
                self.assertIn(line["text"], narrator_prompt)
            self.assertIn("让林雾先开口追问沈砚", narrator_prompt)
            self.assertIn("【在场人物（仅作设定参考，不要照抄句子）】", narrator_prompt)
            self.assertNotIn("衣角沾着夜雾", narrator_prompt)
            self.assertNotIn("衣角沾着夜雾", actor_calls[0]["messages"][1]["content"])
            self.assertTrue(any("导演正在设计" in message for message in events))
            self.assertTrue(any("旁白正在写成正文" in message for message in events))

            # Persistence: state.json, novel.md, trace.jsonl
            saved = read_json(project / "state.json")
            self.assertEqual(saved["rounds"], [record])
            self.assertEqual(saved["seed"], 20261224)
            self.assertEqual(saved["descriptions"].keys(), {c.name for c in engine.characters})
            novel = (project / "novel.md").read_text(encoding="utf-8")
            self.assertIn("# 《Spinning Mist 01 · 雾港钟声》", novel)
            self.assertIn("## 第 1 章", novel)
            self.assertIn(record["prose"], novel)
            trace_lines = (project / "trace.jsonl").read_text(encoding="utf-8").strip().splitlines()
            self.assertEqual(len(trace_lines), 1)
            self.assertEqual(json.loads(trace_lines[0]), record)
            summary = engine.roll_summary(record)
            self.assertIn("结局骰", summary)
            self.assertIn(record["cast"][0], summary)
            status = engine.status_text()
            self.assertIn("已完成 1 章", status)
            self.assertIn("下一章为第 2 章", status)

            # Reload resumes the same state.
            resumed, resumed_fake = _make_engine(project)
            self.assertEqual(resumed.state["rounds"][0]["prose"], record["prose"])
            self.assertEqual(resumed.state["descriptions"], engine.state["descriptions"])
            second = resumed.step()
            self.assertEqual(second["number"], 2)
            self.assertIn(record["prose"], resumed_fake.calls[0]["messages"][1]["content"])
            self.assertIn(record["prose"], (project / "novel.md").read_text(encoding="utf-8"))
            self.assertEqual(len((project / "trace.jsonl").read_text(encoding="utf-8").strip().splitlines()), 2)
            with self.assertRaises(ConfigError):
                NovelEngine(project, llm=FakeLLM(resumed.characters), seed=1)
            with self.assertRaises(ConfigError):
                NovelEngine(project, llm=FakeLLM(resumed.characters), seed=2)

    def test_failed_round_commits_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = _copy_project(tmp)
            engine, _ = _make_engine(project)
            state_before = project / "state.json"
            original = FakeLLM(engine.characters)
            engine.llm = type("Broken", (), {"chat": lambda self, messages, **kwargs: (_ for _ in ()).throw(LLMError("boom"))})()
            with self.assertRaises(LLMError):
                engine.step()
            self.assertFalse(state_before.exists())
            self.assertFalse((project / "novel.md").exists())
            self.assertFalse((project / "trace.jsonl").exists())
            # A healthy model can retry cleanly from round 1.
            engine.llm = original
            record = engine.step()
            self.assertEqual(record["number"], 1)
            self.assertEqual(record["rolls"], _make_engine(project)[0].state["rounds"][0]["rolls"])

    def test_invalid_director_output_aborts_without_commit(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = _copy_project(tmp)
            engine, fake = _make_engine(project)

            def bad_chat(messages, **kwargs):
                if kwargs["purpose"] == "director":
                    fake.calls.append({"purpose": "director", "messages": messages})
                    return "我不知道该怎么写。"
                return fake.chat(messages, **kwargs)

            engine.llm = type("BadDirector", (), {"chat": staticmethod(bad_chat)})()
            with self.assertRaises(EngineError) as ctx:
                engine.step()
            self.assertIn("剧情走向", str(ctx.exception))
            self.assertEqual(engine.state["rounds"], [])
            self.assertFalse((project / "state.json").exists())

    def test_director_outsider_options_are_rejected_and_rewritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = _copy_project(tmp)
            engine, fake = _make_engine(project)
            state = {"calls": 0}

            def chat(messages, *, purpose, temperature=None, max_tokens=None):
                user = messages[1]["content"]
                if purpose != "director":
                    return fake.chat(messages, purpose=purpose, temperature=temperature, max_tokens=max_tokens)
                fake.calls.append({"purpose": "director", "messages": messages})
                state["calls"] += 1
                cast_line = re.search(r"^- 出镜角色（按入戏顺序）：(.+)$", user, re.M).group(1)
                event = re.search(r"事件卡\[[^\]]+\]：(.+)$", user, re.M).group(1)
                outsiders = [c.name for c in engine.characters if c.name not in cast_line and c.name not in event]
                if state["calls"] == 1:
                    self.assertTrue(outsiders)
                    return "\n".join(
                        f"{i}. {outsiders[0]}突然出现在现场，当众说出全部真相并推动所有人行动。"
                        for i in range(1, 4)
                    )
                user_cast = [c.name for c in engine.characters if c.name in cast_line]
                return "\n".join(
                    f"{i}. {user_cast[(i - 1) % len(user_cast)]}抓住眼前的物证追问对方，气氛骤然紧绷。"
                    for i in range(1, 4)
                )

            engine.llm = type("OutsiderDirector", (), {"chat": staticmethod(chat)})()
            messages_seen: list[str] = []
            engine._progress = messages_seen.append
            record = engine.step()
            self.assertEqual(state["calls"], 2)
            self.assertEqual(len(record["options"]), 3)
            outsider_names = [c.name for c in engine.characters if c.name not in record["cast"] and c.name not in record["event"]["text"]]
            for option in record["options"]:
                for name in outsider_names:
                    self.assertNotIn(name, option)
            director_calls = [call for call in fake.calls if call["purpose"] == "director"]
            self.assertEqual(len(director_calls), 2)
            self.assertIn("重要修正", director_calls[1]["messages"][1]["content"])
            self.assertTrue(any("合规格走向不足" in message for message in messages_seen))
            # Every character explicitly named by the event card is guaranteed an on-stage seat.
            for character in engine.characters:
                if character.name in record["event"]["text"]:
                    self.assertIn(character.name, record["cast"])
            forced_logs = [log for log in record["rolls"] if log["kind"] == "cast" and log.get("forced")]
            self.assertEqual(len(forced_logs), len([n for n in record["cast"] if n in record["event"]["text"]]))


class MemoryTests(unittest.TestCase):
    def test_summary_folds_oldest_chapters_once_window_is_exceeded(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = _copy_project(tmp)
            _patch_generation(project, recent_rounds=2)
            engine, fake = _make_engine(project)
            r1 = engine.step()
            r2 = engine.step()
            self.assertEqual(fake.summary_calls, 0)
            self.assertEqual(engine.state["summary"], "")
            self.assertEqual(engine.state["summary_upto_round"], 0)
            self.assertEqual([c["purpose"] for c in fake.calls].count("narrator"), 2)
            r3 = engine.step()
            self.assertEqual(fake.summary_calls, 1)
            self.assertEqual(engine.state["summary"], "浓缩前情第1版：截至第1章，线索指向钟楼。")
            self.assertEqual(engine.state["summary_upto_round"], 1)
            self.assertEqual(len(engine.state["rounds"]), 3)
            # Reload state after summary update is also correct.
            reloaded = read_json(project / "state.json")
            self.assertEqual(reloaded["summary_upto_round"], 1)
            self.assertEqual(len(reloaded["rounds"]), 3)

            fake.calls.clear()
            r4 = engine.step()
            self.assertEqual(fake.summary_calls, 2)
            self.assertEqual(engine.state["summary"], "浓缩前情第2版：截至第2章，线索指向钟楼。")
            self.assertEqual(engine.state["summary_upto_round"], 2)
            director_prompt = fake.calls[0]["messages"][1]["content"]
            self.assertIn("浓缩前情第1版：截至第1章", director_prompt)
            self.assertIn(r2["prose"], director_prompt)
            self.assertIn(r3["prose"], director_prompt)
            self.assertNotIn(r1["prose"], director_prompt)
            # The next round uses the freshly updated summary.
            fake.calls.clear()
            engine.step()
            next_director_prompt = fake.calls[0]["messages"][1]["content"]
            self.assertIn("浓缩前情第2版：截至第2章", next_director_prompt)
            self.assertIn(r3["prose"], next_director_prompt)
            self.assertIn(r4["prose"], next_director_prompt)
            self.assertNotIn(r2["prose"], next_director_prompt)

    def test_summary_failure_is_non_fatal_and_history_stays_bounded(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = _copy_project(tmp)
            _patch_generation(project, recent_rounds=1, history_chars=300)
            messages: list[str] = []
            engine, fake = _make_engine(project, fail_purposes={"summary"}, progress=messages.append)
            r1 = engine.step()
            r2 = engine.step()
            self.assertEqual(len(engine.state["rounds"]), 2)
            self.assertEqual(engine.state["summary"], "")
            self.assertEqual(engine.state["summary_upto_round"], 0)
            self.assertTrue(any("前情提要压缩暂时失败" in message for message in messages))
            # Despite two failed summary attempts, rounds are intact and a third round still works.
            fake.fail_purposes.clear()
            r3 = engine.step()
            self.assertEqual(len(engine.state["rounds"]), 3)
            self.assertGreater(engine.state["summary_upto_round"], 0)
            director_prompt = fake.calls[-1]["messages"][1]["content"] if fake.calls[-1]["purpose"] == "summary" else ""
            # Check the prompt of the last director call for bounded history.
            director_calls = [call for call in fake.calls if call["purpose"] == "director"]
            prompt = director_calls[-1]["messages"][1]["content"]
            history_block = prompt.split("【前情与最近正文】\n", 1)[1].split("\n\n【", 1)[0]
            self.assertLessEqual(len(history_block), 300)
            self.assertIn(r1["prose"][:20], prompt)
            self.assertIn(r2["prose"][:20], prompt)
            self.assertTrue(director_prompt == "" or isinstance(director_prompt, str))


class ExportResetTests(unittest.TestCase):
    def test_export_md_txt_and_reset_archives_instead_of_deleting(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = _copy_project(tmp)
            engine, _ = _make_engine(project)
            with self.assertRaises(EngineError):
                engine.export_novel()
            engine.describe_characters()
            record = engine.step()
            md_text = engine.render_novel("md")
            txt_text = engine.render_novel("txt")
            self.assertIn("# 《Spinning Mist 01 · 雾港钟声》", md_text)
            self.assertIn("## 第 1 章", md_text)
            self.assertIn("第 1 章", txt_text)
            self.assertNotIn("##", txt_text)
            self.assertIn(record["prose"], txt_text)
            custom = Path(tmp) / "out" / "book.txt"
            exported = engine.export_novel(out_path=custom)
            self.assertEqual(exported.resolve(), custom.resolve())
            self.assertEqual(custom.read_text(encoding="utf-8"), txt_text)
            exported_txt = engine.export_novel(fmt="txt")
            self.assertEqual(exported_txt, project / "novel.txt")
            with self.assertRaises(EngineError):
                engine.export_novel(fmt="pdf")

            archive = reset_project(project)
            self.assertIsNotNone(archive)
            self.assertTrue(archive.is_dir())
            self.assertEqual(archive.parent, project / "archive")
            self.assertTrue((archive / "state.json").is_file())
            self.assertTrue((archive / "novel.md").is_file())
            self.assertTrue((archive / "novel.txt").is_file())
            self.assertTrue((archive / "characters.md").is_file())
            self.assertTrue((archive / "trace.jsonl").is_file())
            for name in ("state.json", "novel.md", "novel.txt", "characters.md", "trace.jsonl"):
                self.assertFalse((project / name).exists(), name)
            self.assertTrue((project / "world.json").is_file())
            self.assertTrue((project / "characters.json").is_file())
            self.assertTrue((project / "settings.json").is_file())
            self.assertIsNone(reset_project(project))
            fresh, _ = _make_engine(project)
            self.assertEqual(fresh.step()["number"], 1)
            archive2 = reset_project(project)
            self.assertNotEqual(archive, archive2)
            self.assertIn(project / "archive", archive2.parents)


class HttpClientTests(unittest.TestCase):
    def test_llama_client_chat_completion_cleanup_and_health(self):
        server = create_server("127.0.0.1", 0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_address[1]}/v1"
        try:
            settings = load_settings(EXAMPLE)
            settings["llm"]["max_retries"] = 0
            client = LlamaClient(settings, base_url=base + "/")
            ready, detail = probe_server(base, timeout=2)
            self.assertTrue(ready, detail)

            director_messages = [
                {"role": "system", "content": "你是一位经验丰富的中文长篇小说导演，只做导演构思。"},
                {
                    "role": "user",
                    "content": "【本轮出镜角色资料】\n- 林雾\n  身份：学徒\n- 沈砚\n  身份：稽查官\n\n【本轮随机结果】\n事件卡[异兆]：钟声提前响起。\n结局骰：1d6=5 → 局势升温：冲突公开化。\n请设计 3 个剧情走向。",
                },
            ]
            text = client.chat(director_messages, purpose="director")
            self.assertIn("1.", text)
            self.assertIn("林雾", text)
            self.assertEqual(len(parse_options(text, 3)), 3)

            completion_settings = json.loads(json.dumps(settings))
            completion_settings["llm"]["mode"] = "completion"
            completion_client = LlamaClient(completion_settings, base_url=base)
            description = completion_client.chat(
                [
                    {"role": "system", "content": "你是一位擅长人物速写的中文小说家。"},
                    {"role": "user", "content": "【角色卡：林雾】\n外貌：黑发及耳，深蓝工装外套。\n说话方式：简短冷静。\n请写角色描写。"},
                ],
                purpose="description",
            )
            self.assertIn("黄铜怀表", description)
            self.assertNotIn("林雾", description)
            self.assertNotIn("<|im_start|>", description)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)

    def test_clean_model_text_removes_reasoning_fences_and_keeps_prose(self):
        raw = "<think>先想一想……</think>\n```markdown\n## 第1章\n\n雾从海上来。\n```"
        cleaned = clean_model_text(raw)
        self.assertEqual(cleaned, "## 第1章\n\n雾从海上来。")
        self.assertEqual(clean_model_text("<think>没有闭合的思考"), "")
        self.assertEqual(clean_model_text("她把问句抛回去：“你心里已经有答案了，不是吗？”"), "她把问句抛回去：“你心里已经有答案了，不是吗？”")
        self.assertEqual(clean_model_text([{"type": "text", "text": "甲乙"}, {"type": "text", "text": "丙"}]), "甲乙丙")
        self.assertEqual(clean_model_text(None), "")

    def test_probe_returns_false_for_unreachable_server(self):
        ready, detail = probe_server("http://127.0.0.1:9/v1", timeout=0.8)
        self.assertFalse(ready)
        self.assertTrue(detail)


class CliEndToEndTests(unittest.TestCase):
    def _run(self, args, cwd=None):
        env = dict(os.environ)
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        return subprocess.run(
            [sys.executable, str(ROOT / "novel.py"), *args],
            cwd=str(cwd or ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=120,
        )

    def test_new_check_validate_and_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self._run(["new", "my_story", "--from", "examples/mist_harbor"], cwd=tmp)
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            project = Path(tmp) / "projects" / "my_story"
            self.assertTrue((project / "world.json").is_file())
            self.assertTrue((project / "characters.json").is_file())
            self.assertTrue((project / "settings.json").is_file())
            for runtime in ("state.json", "novel.md", "characters.md", "trace.jsonl"):
                self.assertFalse((project / runtime).exists())
            again = self._run(["new", "my_story", "--from", "examples/mist_harbor"], cwd=tmp)
            self.assertNotEqual(again.returncode, 0)
            self.assertIn("已存在", again.stderr + again.stdout)
            bad = self._run(["new", "../escape"], cwd=tmp)
            self.assertNotEqual(bad.returncode, 0)
            blank = self._run(["new", "blank_story"], cwd=tmp)
            self.assertEqual(blank.returncode, 0, blank.stderr + blank.stdout)
            check = self._run(["check", "--project", str(Path(tmp) / "projects" / "blank_story")])
            self.assertEqual(check.returncode, 0, check.stderr + check.stdout)
            self.assertIn("校验通过", check.stdout)
            bad_project = self._run(["check", "--project", str(Path(tmp) / "missing")])
            self.assertNotEqual(bad_project.returncode, 0)
            self.assertIn("不存在", bad_project.stderr + bad_project.stdout)

    def test_describe_run_export_reset_with_offline_mock(self):
        server = create_server("127.0.0.1", 0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_address[1]}/v1"
        try:
            with tempfile.TemporaryDirectory() as tmp:
                new_result = self._run(["new", "demo", "--from", "examples/mist_harbor"], cwd=tmp)
                self.assertEqual(new_result.returncode, 0, new_result.stderr + new_result.stdout)
                project = Path(tmp) / "projects" / "demo"
                # Offline CLI test: point the embedding client at the mock server; no local server is started.
                project_settings = read_json(project / "settings.json")
                project_settings["embedding"].update({"enabled": True, "auto_start": False, "base_url": base})
                # This test asserts that --rounds 2 creates two chapters; keep the
                # chapter target below the short mock prose so each advance starts a chapter.
                project_settings.setdefault("generation", {})["chapter_target_chars"] = 50
                _write_json(project / "settings.json", project_settings)
                check = self._run(["check", "--project", str(project), "--base-url", base])
                self.assertEqual(check.returncode, 0, check.stderr + check.stdout)
                self.assertIn("校验通过", check.stdout)
                self.assertIn("可达", check.stdout)

                describe = self._run(["describe", "--project", str(project), "--base-url", base])
                self.assertEqual(describe.returncode, 0, describe.stderr + describe.stdout)
                characters_md = (project / "characters.md").read_text(encoding="utf-8")
                self.assertEqual(characters_md.count("\n## "), 4)
                for name in ("林雾", "沈砚", "顾潮", "白鹭"):
                    self.assertIn(f"## {name}", characters_md)

                run = self._run(["run", "--project", str(project), "--base-url", base, "--rounds", "2"])
                self.assertEqual(run.returncode, 0, run.stderr + run.stdout)
                self.assertIn("第 1 章", run.stdout)
                self.assertIn("第 2 章", run.stdout)
                self.assertIn("[RNG]", run.stdout)
                self.assertIn("模拟演示正文", run.stdout)
                state = read_json(project / "state.json")
                self.assertEqual(len(state["rounds"]), 2)
                self.assertEqual(state["rounds"][0]["event"]["category"], state["rounds"][0]["rolls"][0]["result"])
                self.assertEqual(state["descriptions"].keys(), {"林雾", "沈砚", "顾潮", "白鹭"})
                self.assertTrue((project / "memory_vectors.json").exists())
                memory_vectors = read_json(project / "memory_vectors.json")
                self.assertGreaterEqual(len(memory_vectors["chunks"]), 2)
                self.assertTrue(all(item["model"] == "bge-m3" for item in memory_vectors["chunks"]))
                self.assertTrue(any(item["round"] == 1 for item in state["relation_history"]))
                self.assertGreaterEqual(len(state["timings"]), 4)
                novel_md = (project / "novel.md").read_text(encoding="utf-8")
                self.assertIn("## 第 1 章", novel_md)
                self.assertIn("## 第 2 章", novel_md)
                self.assertIn(state["rounds"][0]["prose"], novel_md)
                trace = (project / "trace.jsonl").read_text(encoding="utf-8").strip().splitlines()
                self.assertEqual(len(trace), 2)
                self.assertEqual(json.loads(trace[0]), state["rounds"][0])

                out_file = Path(tmp) / "out" / "demo.txt"
                export = self._run(["export", "--project", str(project), "--format", "txt", "--out", str(out_file)])
                self.assertEqual(export.returncode, 0, export.stderr + export.stdout)
                exported = out_file.read_text(encoding="utf-8")
                self.assertIn("《Spinning Mist 01 · 雾港钟声》", exported)
                self.assertIn("第 2 章", exported)
                self.assertNotIn("##", exported)

                status = self._run(["status", "--project", str(project)])
                self.assertEqual(status.returncode, 0, status.stderr + status.stdout)
                self.assertIn("已完成 2 章", status.stdout)

                report = self._run(["report", "--project", str(project)])
                self.assertEqual(report.returncode, 0, report.stderr + report.stdout)
                self.assertIn("旁白成文", report.stdout)
                self.assertIn("向量嵌入（写入）", report.stdout)
                self.assertIn("按章节的实际墙钟耗时", report.stdout)
                mem_index = self._run(["memory", "--project", str(project), "--index"])
                self.assertEqual(mem_index.returncode, 0, mem_index.stderr + mem_index.stdout)
                self.assertIn("长期记忆索引", mem_index.stdout)
                mem_search = self._run(["memory", "--project", str(project), "--query", "夜雾石阶钟楼", "--top-k", "3"])
                self.assertEqual(mem_search.returncode, 0, mem_search.stderr + mem_search.stdout)
                self.assertIn("语义检索", mem_search.stdout)
                self.assertIn("相似度", mem_search.stdout)

                # Re-running without --rounds in a non-interactive pipe should exit gracefully at EOF.
                env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
                eof_run = subprocess.run(
                    [sys.executable, str(ROOT / "novel.py"), "run", "--project", str(project), "--base-url", base],
                    input="",
                    cwd=str(ROOT),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    env=env,
                    timeout=60,
                )
                self.assertEqual(eof_run.returncode, 0, eof_run.stderr + eof_run.stdout)
                self.assertIn("进度已保存", eof_run.stdout)

                reset = self._run(["reset", "--project", str(project), "--yes"])
                self.assertEqual(reset.returncode, 0, reset.stderr + reset.stdout)
                self.assertFalse((project / "state.json").exists())
                archive_dirs = [p for p in (project / "archive").iterdir() if p.is_dir()]
                self.assertEqual(len(archive_dirs), 1)
                self.assertTrue((archive_dirs[0] / "state.json").is_file())
                self.assertTrue((archive_dirs[0] / "novel.md").is_file())
                self.assertTrue((archive_dirs[0] / "memory_vectors.json").is_file())
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
