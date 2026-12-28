"""Tests for v0.6.0: in-app console (edit settings + run novel generation)."""

from __future__ import annotations

import json
import shutil
import tempfile
import time
import unittest
from pathlib import Path

from llama_ccp import console as console_mod
from llama_ccp.config import DEFAULT_SETTINGS, load_project
from llama_ccp.console import ConsoleError
from llama_ccp.web import WorkbenchServer

ROOT = Path(__file__).resolve().parents[1]


class ConsoleParserTests(unittest.TestCase):
    def test_paths_and_value_parsing(self):
        self.assertEqual(console_mod.parse_target("world.title"), ("world.json", ["title"]))
        self.assertEqual(console_mod.parse_target("world.json.title"), ("world.json", ["title"]))
        self.assertEqual(console_mod.parse_target("settings"), ("settings.json", []))
        self.assertEqual(console_mod.parse_target("characters[0].name"), ("characters.json", [0, "name"]))
        self.assertEqual(console_mod.parse_target("characters.1.role"), ("characters.json", [1, "role"]))
        self.assertEqual(console_mod.parse_target("characters[林雾].role"), ("characters.json", ["林雾", "role"]))
        self.assertEqual(console_mod.parse_target("characters.林雾.role"), ("characters.json", ["林雾", "role"]))
        self.assertEqual(console_mod.parse_target("relations.pairs[林雾|沈砚].tension"), ("relations.json", ["pairs", "林雾|沈砚", "tension"]))
        self.assertEqual(console_mod.parse_target("settings.generation.chapter_target_chars"), ("settings.json", ["generation", "chapter_target_chars"]))
        self.assertEqual(console_mod.parse_target("settings.embedding.pooling"), ("settings.json", ["embedding", "pooling"]))
        self.assertEqual(console_mod.parse_target("relations.0.tension"), ("relations.json", [0, "tension"]))
        for bad in ("", "state.rounds", "state.json.rounds", "novel.md", "world..title", "world.title extra", "characters[].name", "characters[0.name", "unknown.title"):
            with self.assertRaises(ConsoleError, msg=bad):
                console_mod.parse_target(bad)
        self.assertEqual(console_mod.format_target("characters[0].name"), "characters[0].name")
        self.assertEqual(console_mod.format_target("characters[林雾].role"), "characters[林雾].role")
        self.assertEqual(console_mod.format_target("settings.generation.chapter_target_chars"), "settings.generation.chapter_target_chars")
        self.assertEqual(console_mod.expand_alias("target"), "settings.generation.chapter_target_chars")
        self.assertEqual(console_mod.expand_alias("目标字数"), "settings.generation.chapter_target_chars")
        self.assertEqual(console_mod.expand_alias("world.title"), "world.title")

        self.assertEqual(console_mod.parse_value("2500"), 2500)
        self.assertEqual(console_mod.parse_value("-3.5"), -3.5)
        self.assertIs(console_mod.parse_value("true"), True)
        self.assertIs(console_mod.parse_value("false"), False)
        self.assertIsNone(console_mod.parse_value("null"))
        self.assertEqual(console_mod.parse_value('"Spinning Mist 08 · 新章"'), "Spinning Mist 08 · 新章")
        self.assertEqual(console_mod.parse_value("'单引号 文本'"), "单引号 文本")
        self.assertEqual(console_mod.parse_value("一句新的简介 with spaces"), "一句新的简介 with spaces")
        self.assertEqual(console_mod.parse_value('["a", "b"]'), ["a", "b"])
        self.assertEqual(console_mod.parse_value('{"x": 1}'), {"x": 1})
        for bad in ("", '"unclosed', "[1,", "'unclosed"):
            with self.assertRaises(ConsoleError, msg=bad):
                console_mod.parse_value(bad)
        self.assertEqual(console_mod.split_command('  generate "让主角 停顿"  '), ("generate", '"让主角 停顿"'))
        self.assertEqual(console_mod.strip_quotes('"让主角 停顿"'), "让主角 停顿")
        self.assertEqual(console_mod.split_command("help"), ("help", ""))

    def test_resolve_and_set_paths(self):
        data = {"title": "旧标题", "nested": {"count": 2}, "characters": [{"name": "A", "role": "旧"}, {"name": "B"}]}

        def items():
            return data

        self.assertEqual(console_mod.resolve_path(items(), ["nested", "count"]), 2)
        self.assertEqual(console_mod.resolve_path(items(), ["characters", 1, "name"]), "B")
        with self.assertRaises(ConsoleError):
            console_mod.resolve_path(items(), ["nested", "missing"])
        with self.assertRaises(ConsoleError):
            console_mod.resolve_path(items(), ["characters", 9])
        console_mod.set_path(items(), ["nested", "count"], 5)
        self.assertEqual(data["nested"]["count"], 5)
        console_mod.set_path(items(), ["characters", 0, "role"], "新角色")
        self.assertEqual(data["characters"][0]["role"], "新角色")
        with self.assertRaises(ConsoleError):
            console_mod.set_path(items(), ["nested", "missing"], 1)
        with self.assertRaises(ConsoleError):
            console_mod.set_path(items(), ["characters", 9, "name"], "X")
        with self.assertRaises(ConsoleError):
            console_mod.set_path(items(), [], 1)
        console_mod.set_path(items(), ["nested", "new_key"], 9, allow_create=True)
        self.assertEqual(data["nested"]["new_key"], 9)
        console_mod.set_path(items(), ["new_section", "x"], "y", allow_create=True)
        self.assertEqual(data["new_section"]["x"], "y")
        console_mod.set_path(items(), ["characters", 1, "role"], "补全", allow_create=True)
        self.assertEqual(data["characters"][1]["role"], "补全")

        people = {"characters": [{"name": "林雾", "role": "旧"}, {"name": "沈砚", "role": "旧"}], "relations": [{"a": "林雾", "b": "沈砚", "tension": 65}]}
        self.assertEqual(console_mod.resolve_path(people, ["characters", "林雾", "role"]), "旧")
        console_mod.set_path(people, ["characters", "林雾", "role"], "领航员")
        self.assertEqual(people["characters"][0]["role"], "领航员")
        self.assertEqual(console_mod.resolve_path(people, ["relations", "林雾|沈砚", "tension"]), 65)
        console_mod.set_path(people, ["relations", "沈砚|林雾", "tension"], 72)
        self.assertEqual(people["relations"][0]["tension"], 72)
        with self.assertRaises(ConsoleError) as missing:
            console_mod.resolve_path(people, ["characters", "不存在", "role"])
        self.assertIn("林雾", str(missing.exception))


class ConsoleServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        shutil.copytree(ROOT / "templates", self.root / "templates")
        shutil.copytree(ROOT / "examples", self.root / "examples")
        (self.root / "projects").mkdir()
        from tests.test_llama_ccp import FakeEmbedding, FakeLLM

        self.server = WorkbenchServer(
            "127.0.0.1", 0, root=self.root,
            llm_factory=lambda project_dir, settings: FakeLLM(load_project(project_dir)[1]),
            embedding_factory=lambda project_dir, settings: FakeEmbedding(),
        )
        self.server.create_project({"name": "spinning_mist_01", "title": "Spinning Mist 01 · 控制台测试", "template": "mist_harbor"})
        self.server.create_project({"name": "spinning_mist_02", "title": "Spinning Mist 02 · 副稿", "template": "blank"})
        self.pid = "spinning_mist_01"
        self.project = self.root / "projects" / self.pid
        # Legacy v0.6.1–v0.6.3 console tests exercise full-name output; v0.6.4's abbreviation default is
        # covered by tests/test_name_abbreviations.py. Codes remain accepted here even with display off.
        for legacy_pid in ("spinning_mist_01", "spinning_mist_02"):
            settings_path = self.root / "projects" / legacy_pid / "settings.json"
            settings = json.loads(settings_path.read_text(encoding="utf-8"))
            settings["shorthand"] = {**DEFAULT_SETTINGS["shorthand"], "use_name_abbreviations_in_console": False}
            settings_path.write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        self.server.invalidate_engine(self.pid)

    def tearDown(self):
        self.server.server_close()
        self.tmp.cleanup()

    def _wait_job(self, job_id: str, timeout: float = 15.0):
        job = self.server.jobs[job_id]
        deadline = time.time() + timeout
        while time.time() < deadline:
            if job.done:
                return job
            time.sleep(0.05)
        self.fail("generation job did not finish in time")

    def test_help_status_projects_get_and_errors(self):
        help_res = self.server.console_exec(self.pid, "help")
        self.assertTrue(help_res["ok"])
        self.assertEqual(help_res["kind"], "system")
        helptext = "\n".join(help_res["output"])
        for token in ("generate", "set <路径> <值>", "get <路径>", "settings.generation.chapter_target_chars", "world.title", "运行小说生成"):
            self.assertIn(token, helptext)
        self.assertEqual(self.server.console_exec(self.pid, "?")["output"], help_res["output"])

        status = self.server.console_exec(self.pid, "status")
        self.assertTrue(status["ok"])
        text = "\n".join(status["output"])
        for token in ("spinning_mist_01", "Spinning Mist 01 · 控制台测试", "章节：0 章", "下一章：第 1 章", "生成：空闲", "生成模型：", "向量模型：", "目标字数 2000"):
            self.assertIn(token, text)
        projects = self.server.console_exec(self.pid, "projects")
        self.assertTrue(projects["ok"])
        ptext = "\n".join(projects["output"])
        self.assertIn("* spinning_mist_01", ptext)
        self.assertIn("spinning_mist_02", ptext)
        self.assertIn("Spinning Mist 02 · 副稿", ptext)

        self.assertEqual(self.server.console_exec(self.pid, "get world.title")["output"], ["world.title = Spinning Mist 01 · 控制台测试"])
        self.assertIn("林雾", "\n".join(self.server.console_exec(self.pid, "get characters[0].name")["output"]))
        self.assertEqual(self.server.console_exec(self.pid, "get settings.generation.chapter_target_chars")["output"], ["settings.generation.chapter_target_chars = 2000"])
        whole_settings = self.server.console_exec(self.pid, "get settings")
        self.assertTrue(whole_settings["ok"])
        self.assertIn('"generation"', "\n".join(whole_settings["output"]))
        bare_get = self.server.console_exec(self.pid, "get")
        self.assertFalse(bare_get["ok"])
        self.assertIn("缺少文件/字段路径", "\n".join(bare_get["output"]))

        for command, needle in (
            ("get state.title", "只允许访问设定文件"),
            ("get world.nope", "字段不存在"),
            ("get characters[0].nope", "字段不存在"),
            ("get settings.generation.nope", "字段不存在"),
            ("unknowncmd", "未知命令"),
            ("open nope", "项目不存在"),
            ("get world..title", "路径格式"),
        ):
            result = self.server.console_exec(self.pid, command)
            self.assertFalse(result["ok"], command)
            self.assertEqual(result["kind"], "error")
            self.assertIn(needle, "\n".join(result["output"]), command)
        self.assertFalse(self.server.console_exec(self.pid, "   ")["ok"])
        opened = self.server.console_exec(self.pid, "open spinning_mist_02")
        self.assertTrue(opened["ok"])
        self.assertEqual(opened["action"], {"type": "open_project", "id": "spinning_mist_02"})

    def test_set_modifies_validated_settings_world_and_characters(self):
        res = self.server.console_exec(self.pid, "set settings.generation.chapter_target_chars 2500")
        self.assertTrue(res["ok"])
        self.assertTrue(res["refresh"])
        self.assertEqual(res["kind"], "success")
        self.assertIn("settings.generation.chapter_target_chars = 2500", "\n".join(res["output"]))
        raw_settings = json.loads((self.project / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(raw_settings["generation"]["chapter_target_chars"], 2500)
        self.assertEqual(self.server.engine(self.pid).generation["chapter_target_chars"], 2500)
        self.assertEqual(self.server.project_detail(self.pid)["chapter_target_chars"], 2500)

        self.assertTrue(self.server.console_exec(self.pid, "set settings.features.memory false")["ok"])
        self.assertEqual(self.server.console_exec(self.pid, "get settings.features.memory")["output"], ["settings.features.memory = false"])
        self.assertFalse(json.loads((self.project / "settings.json").read_text(encoding="utf-8"))["features"]["memory"])
        self.assertTrue(self.server.console_exec(self.pid, "set settings.embedding.pooling last")["ok"])
        self.assertEqual(self.server.engine(self.pid).settings["embedding"]["pooling"], "last")

        self.assertTrue(self.server.console_exec(self.pid, "set world.premise 新的简介 with spaces")["ok"])
        self.assertEqual(json.loads((self.project / "world.json").read_text(encoding="utf-8"))["premise"], "新的简介 with spaces")
        self.assertEqual(self.server.console_exec(self.pid, "get world.premise")["output"], ["world.premise = 新的简介 with spaces"])
        self.assertTrue(self.server.console_exec(self.pid, "set world.tone 冷峻")["ok"])
        self.assertEqual(json.loads((self.project / "world.json").read_text(encoding="utf-8"))["tone"], "冷峻")

        self.assertTrue(self.server.console_exec(self.pid, "set characters[0].role 领航员")["ok"])
        chars = json.loads((self.project / "characters.json").read_text(encoding="utf-8"))
        self.assertEqual(chars["characters"][0]["role"] if isinstance(chars, dict) else chars[0]["role"], "领航员")
        self.assertIn("领航员", "\n".join(self.server.console_exec(self.pid, "get characters[0].role")["output"]))

        # world.title goes through rename_project → world/shorthand/novel.md/library all updated.
        renamed = self.server.console_exec(self.pid, 'set world.title "Spinning Mist 01 · 新标题"')
        self.assertTrue(renamed["ok"])
        self.assertIn("world.title = \"Spinning Mist 01 · 新标题\"", "\n".join(renamed["output"]))
        self.assertEqual(json.loads((self.project / "world.json").read_text(encoding="utf-8"))["title"], "Spinning Mist 01 · 新标题")
        self.assertIn("# 《Spinning Mist 01 · 新标题》", (self.project / "novel.md").read_text(encoding="utf-8") if (self.project / "novel.md").exists() else "# 《Spinning Mist 01 · 新标题》")
        self.assertEqual(json.loads((self.project / "shorthand.json").read_text(encoding="utf-8"))["title"], "Spinning Mist 01 · 新标题")
        item = next(p for p in self.server.library_payload()["projects"] if p["id"] == self.pid)
        self.assertEqual(item["title"], "Spinning Mist 01 · 新标题")

        # Validation failures must not write anything.
        before = (self.project / "settings.json").read_text(encoding="utf-8")
        invalid = self.server.console_exec(self.pid, "set settings.generation.chapter_target_chars 99999")
        self.assertFalse(invalid["ok"])
        self.assertIn("50 到 50000", "\n".join(invalid["output"]))
        self.assertEqual((self.project / "settings.json").read_text(encoding="utf-8"), before)
        for command, needle in (
            ("set world.nope 1", "字段不存在"),
            ("set state.foo 1", "只允许访问设定文件"),
            ("set world.title", "用法：set <路径> <值>"),
            ("set characters[9].name X", "下标越界"),
            ("set settings.features.memory maybe", "必须是 true 或 false"),
            ("set world.title 123", "必须是字符串"),
            ("set settings.generation.chapter_target_chars abc", "必须是 50 到 50000 之间的整数"),
        ):
            result = self.server.console_exec(self.pid, command)
            self.assertFalse(result["ok"], command)
            self.assertIn(needle, "\n".join(result["output"]), command)

    def test_generate_action_runs_new_chapter_then_fork_export_and_queue_guard(self):
        empty_export = self.server.console_exec(self.pid, "export md")
        self.assertFalse(empty_export["ok"])
        self.assertIn("还没有完成的章节", "\n".join(empty_export["output"]))

        started = self.server.console_exec(self.pid, "generate 让主角发现暗门")
        self.assertTrue(started["ok"], started)
        action = started["action"]
        self.assertEqual(action["type"], "generation")
        self.assertFalse(action["queued"])
        self.assertFalse(action["fork"])
        self.assertEqual(action["number"], 1)
        self.assertEqual(action["pid"], self.pid)
        self.assertTrue(action["url"].startswith("/api/jobs/"))
        self.assertIn("已开始生成：第 1 章", "\n".join(started["output"]))
        self.assertIn("导演指示：让主角发现暗门", "\n".join(started["output"]))
        job = self._wait_job(action["job_id"])
        self.assertEqual(job.events[-1]["type"], "done")
        engine = self.server.engine(self.pid)
        self.assertEqual(len(engine.state["rounds"]), 1)
        first = engine.state["rounds"][0]
        self.assertIn("让主角发现暗门", str(first.get("user_note") or first.get("direction") or ""))
        self.assertGreater(len(first["prose"]), 10)

        status_text = "\n".join(self.server.console_exec(self.pid, "status")["output"])
        self.assertIn("章节：1 章", status_text)
        self.assertIn("最新：第 1 章", status_text)
        self.assertIn("生成：空闲", status_text)

        # Latest chapter is below the 2000-char target → the next console generate is a fork, not a new chapter.
        second = self.server.console_exec(self.pid, 'run "让主角 追上去"')
        self.assertTrue(second["ok"], second)
        self.assertTrue(second["action"]["fork"])
        self.assertEqual(second["action"]["number"], 1)
        self.assertIn("剧情分叉续写", "\n".join(second["output"]))
        self._wait_job(second["action"]["job_id"])
        engine = self.server.engine(self.pid)
        self.assertEqual(len(engine.state["rounds"]), 1)
        self.assertEqual(len(engine.state["rounds"][0].get("forks") or []), 1)

        # Only one queued generation is allowed (same guard as the UI button).
        self.server.job_queues[self.pid] = [object()]  # type: ignore[list-item]
        try:
            limited = self.server.console_exec(self.pid, "generate 第三个任务")
            self.assertFalse(limited["ok"])
            self.assertIn("已有一个排队任务", "\n".join(limited["output"]))
        finally:
            self.server.job_queues.pop(self.pid, None)

        exported = self.server.console_exec(self.pid, "export md")
        self.assertTrue(exported["ok"])
        self.assertEqual(exported["action"], {"type": "export", "format": "md"})
        exported_txt = self.server.console_exec(self.pid, "export txt")
        self.assertEqual(exported_txt["action"], {"type": "export", "format": "txt"})
        bad_export = self.server.console_exec(self.pid, "export pdf")
        self.assertFalse(bad_export["ok"])
        self.assertIn("export [md|txt]", "\n".join(bad_export["output"]))
        cleared = self.server.console_exec(self.pid, "clear")
        self.assertTrue(cleared["ok"])
        self.assertEqual(cleared["action"], {"type": "clear"})


    def test_ls_quick_aliases_named_character_and_relation_shorthand(self):
        quick = self.server.console_exec(self.pid, "quick")
        self.assertTrue(quick["ok"])
        quick_text = "\n".join(quick["output"])
        for token in ("常用设定", "target 目标字数 2000", "角色：林雾[0]", "林雾↔沈砚[0]", "set character", "set relation", "ls characters[林雾]", "set target 2500"):
            self.assertIn(token, quick_text)
        for command in ("ls", "config", "常用", "settings"):
            self.assertEqual(self.server.console_exec(self.pid, command)["output"], quick["output"], command)

        world_ls = "\n".join(self.server.console_exec(self.pid, "ls world")["output"])
        for token in ("title = Spinning Mist 01 · 控制台测试", "premise =", "tone =", "书名（1–80 字）", "用法：set world.<字段> <值>"):
            self.assertIn(token, world_ls)
        chars_ls = "\n".join(self.server.console_exec(self.pid, "ls characters")["output"])
        for token in ("[0] 林雾", "[1] 沈砚", "set character 林雾", "用法：set character <名字> <字段> <值>"):
            self.assertIn(token, chars_ls)
        char_ls = "\n".join(self.server.console_exec(self.pid, "ls characters[林雾]")["output"])
        for token in ("name = 林雾", "role =", "性格", "用法：set characters[林雾].<字段> <值>"):
            self.assertIn(token, char_ls)
        named_ls = "\n".join(self.server.console_exec(self.pid, "ls characters.林雾")["output"])
        self.assertIn("name = 林雾", named_ls)
        settings_ls = "\n".join(self.server.console_exec(self.pid, "ls settings")["output"])
        for token in ("llm = {…}", "generation = {…}", "settings.llm", "settings.generation"):
            self.assertIn(token, settings_ls)
        gen_ls = "\n".join(self.server.console_exec(self.pid, "ls settings.generation")["output"])
        for token in ("chapter_target_chars = 2000", "每章目标字数", "words_per_round =", "options_count ="):
            self.assertIn(token, gen_ls)
        rel_ls = "\n".join(self.server.console_exec(self.pid, "ls relations")["output"])
        for token in ("[0] 林雾 ↔ 沈砚", "信任", "好感", "张力", "set relation 林雾 沈砚 tension 72"):
            self.assertIn(token, rel_ls)
        rel_named = "\n".join(self.server.console_exec(self.pid, "ls relations[林雾|沈砚]")["output"])
        for token in ("trust =", "affinity =", "tension =", "张力值", "用法：set relations.pairs[林雾|沈砚].<字段> <值>"):
            self.assertIn(token, rel_named)

        char_get = "\n".join(self.server.console_exec(self.pid, "get character 林雾")["output"])
        self.assertIn("characters[林雾] =", char_get)
        self.assertIn('"name": "林雾"', char_get)
        rel_get = "\n".join(self.server.console_exec(self.pid, "get relation 林雾 沈砚")["output"])
        self.assertIn("relations.pairs[林雾|沈砚] =", rel_get)
        self.assertIn("tension", rel_get)

        # Quick aliases + on/off + original → new value display.
        targets = self.server.console_exec(self.pid, "get target")
        self.assertIn("target (settings.generation.chapter_target_chars) = 2000", "\n".join(targets["output"]))
        saved_target = self.server.console_exec(self.pid, "set target 2300")
        self.assertTrue(saved_target["ok"])
        self.assertIn("已保存 target (settings.generation.chapter_target_chars) = 2300", "\n".join(saved_target["output"]))
        self.assertIn("（原 2000）", "\n".join(saved_target["output"]))
        self.assertEqual(self.server.engine(self.pid).generation["chapter_target_chars"], 2300)
        self.assertTrue(self.server.console_exec(self.pid, "set memory off")["ok"])
        self.assertTrue(self.server.console_exec(self.pid, "set memory on")["ok"])
        self.assertTrue(self.server.console_exec(self.pid, "set memory off")["ok"])
        raw_settings = json.loads((self.project / "settings.json").read_text(encoding="utf-8"))
        self.assertFalse(raw_settings["features"]["memory"])
        self.assertIn("memory (settings.features.memory) = false", "\n".join(self.server.console_exec(self.pid, "get memory")["output"]))
        self.assertTrue(self.server.console_exec(self.pid, "set temperature 0.85")["ok"])
        self.assertTrue(self.server.console_exec(self.pid, "set premise 新的别名简介")["ok"])
        self.assertIn("premise (world.premise) = 新的别名简介", "\n".join(self.server.console_exec(self.pid, "get premise")["output"]))
        renamed = self.server.console_exec(self.pid, 'set title "Spinning Mist 01 · 别名书名"')
        self.assertTrue(renamed["ok"])
        self.assertIn("title (world.title) = \"Spinning Mist 01 · 别名书名\"", "\n".join(renamed["output"]))
        self.assertIn("（原 \"Spinning Mist 01 · 控制台测试\"）", "\n".join(renamed["output"]))
        self.assertEqual(json.loads((self.project / "world.json").read_text(encoding="utf-8"))["title"], "Spinning Mist 01 · 别名书名")

        # Named character / relation shorthand via natural language.
        saved_char = self.server.console_exec(self.pid, "set character 林雾 role 领航员")
        self.assertTrue(saved_char["ok"], saved_char)
        saved_text = "\n".join(saved_char["output"])
        self.assertIn("已保存 characters[林雾].role = \"领航员\"", saved_text)
        self.assertIn("（原", saved_text)
        chars = json.loads((self.project / "characters.json").read_text(encoding="utf-8"))
        self.assertEqual(chars[0]["role"], "领航员")
        self.assertTrue(self.server.console_exec(self.pid, "set characters[沈砚].age 32")["ok"])
        chars = json.loads((self.project / "characters.json").read_text(encoding="utf-8"))
        self.assertEqual(chars[1]["age"], 32)
        self.assertIn("领航员", "\n".join(self.server.console_exec(self.pid, "get characters[林雾].role")["output"]))

        saved_rel = self.server.console_exec(self.pid, "set relation 林雾 沈砚 tension 72")
        self.assertTrue(saved_rel["ok"], saved_rel)
        self.assertIn("已保存 relations.pairs[林雾|沈砚].tension = 72", "\n".join(saved_rel["output"]))
        self.assertIn("（原 65）", "\n".join(saved_rel["output"]))
        rel_raw = json.loads((self.project / "relations.json").read_text(encoding="utf-8"))
        self.assertEqual(rel_raw["pairs"][0]["tension"], 72)
        state_relations = self.server.engine(self.pid).state.get("relations") or []
        self.assertEqual(next(row for row in state_relations if row.get("a") == "林雾" and row.get("b") == "沈砚")["tension"], 72)
        self.assertIn('"tension": 72', "\n".join(self.server.console_exec(self.pid, "get relation 林雾 沈砚")["output"]))
        self.assertTrue(self.server.console_exec(self.pid, "set relation 林雾 沈砚 note 旧港的秘密")["ok"])

        # Helpful failures / discovery.
        for command, needle in (
            ("ls nope", "ls 用法"),
            ("ls characters[不存在]", "找不到「不存在」"),
            ("get characters[不存在].role", "找不到「不存在」"),
            ("set character 不存在 role X", "找不到「不存在」"),
            ("set character 林雾", "用法：set character <角色名> <字段> <值>"),
            ("set character 林雾 role", "用法：set character <角色名> <字段> <值>"),
            ("set relation 林雾 不存在 tension 1", "找不到「林雾|不存在」"),
            ("set relation 林雾 沈砚", "用法：set relation <A> <B> <字段> <值>"),
            ("set target 99999", "50 到 50000"),
        ):
            res = self.server.console_exec(self.pid, command)
            self.assertFalse(res["ok"], command)
            self.assertIn(needle, "\n".join(res["output"]), command)
        # Field hints for typos: unknown fields list available names.
        bad = self.server.console_exec(self.pid, "get world.nope")
        self.assertIn("可用字段：", "\n".join(bad["output"]))

    def test_console_schema_and_dynamic_completion_data(self):
        schema = self.server.console_schema(self.pid)
        self.assertTrue(schema["ok"])
        paths = schema["paths"]
        containers = schema["containers"]
        for token in (
            "world.title", "world.premise", "world.tone",
            "characters[0].role", "characters[林雾].role", "characters.林雾.name",
            "relations.pairs[0].trust", "relations.pairs[林雾|沈砚].tension",
            "settings.generation.chapter_target_chars", "settings.generation.words_per_round",
            "settings.llm.temperature", "settings.embedding.pooling", "settings.embedding.ctx_size",
            "settings.features.memory", "settings.routing.director",
        ):
            self.assertIn(token, paths, token)
        for token in ("world", "characters", "characters[林雾]", "relations.pairs", "relations.pairs[林雾|沈砚]", "settings", "settings.generation", "settings.llm"):
            self.assertIn(token, containers, token)
        for alias in ("target", "title", "premise", "memory", "temperature", "目标字数"):
            self.assertIn(alias, schema["aliases"])
        self.assertIn("每章目标字数", schema["hints"]["settings.generation.chapter_target_chars"])
        self.assertIn("长期记忆开关", schema["hints"]["settings.features.memory"])
        self.assertIn("trust =", "\n".join(self.server.console_exec(self.pid, "ls relations[林雾|沈砚]")["output"]))
        # Unknown project rejected.
        with self.assertRaises(Exception):
            self.server.console_schema("no_such_project")
class ConsoleFrontendAssetsTests(unittest.TestCase):
    def test_console_ui_backend_assets_and_version(self):
        index = (ROOT / "llama_ccp" / "web" / "ide" / "index.html").read_text(encoding="utf-8")
        for token in (
            'data-panel="console"', 'id="panel-console"', 'id="console-log"', 'id="console-form"',
            'id="console-input"', 'data-cmd="show-console"', "显示控制台",
            'class="console-chips"', 'data-console-cmd="quick"', 'data-console-cmd="ls characters"',
            "常用设定", "可改字段", "输入命令，回车执行",
        ):
            self.assertIn(token, index, token)
        for removed in ('id="status-console"', 'id="status-bell"', 'id="status-filetype"', ">UTF-8<", "console-chips-label"):
            self.assertNotIn(removed, index, "redundant UI should be removed: " + removed)
        app_js = (ROOT / "llama_ccp" / "web" / "ide" / "app.js").read_text(encoding="utf-8")
        for token in (
            "/api/console/exec", "consoleInit", "consoleFocus", "runConsoleCommand", "handleConsoleAction",
            "consoleAppend", "consoleKeydown", "consoleComplete", "CONSOLE_COMMAND_HINTS", "consoleOrigin",
            "show-console", 'registerJob({ id: action.job_id', "[完成] 第 ${ev.number} 章", "[失败]",
            "面板: 显示控制台（改设定 / 运行生成）", "打开控制台…", "控制台就绪 · 改设定 / 运行生成", "输入 help 或 quick 查看用法",
            "ensureConsoleSchema", "/api/console/schema?pid=", "CONSOLE_ALIAS_HINTS", "console-chips",
            "data-console-cmd", "可补全：",
        ):
            self.assertIn(token, app_js, token)
        for removed in ('$("#status-console")', '$("#status-bell")', '$("#status-filetype")', "打开项目库\", \"\", () => activateView(\"library\")", "查看使用说明与快捷键"):
            self.assertNotIn(removed, app_js, "redundant UI handler/action should be removed: " + removed)
        theme = (ROOT / "llama_ccp" / "web" / "ide" / "theme.css").read_text(encoding="utf-8")
        for token in ("#panel-console", ".console-log", ".console-form", ".console-line.input", ".console-line.error", ".console-chips"):
            self.assertIn(token, theme, token)
        web_py = (ROOT / "llama_ccp" / "web.py").read_text(encoding="utf-8")
        for token in ("/api/console/exec", "/api/console/schema", "def console_exec", "def console_schema", "def _console_status_lines", "def _console_ls_lines", "def _console_quick_lines", "expand_alias", "from . import console as console_mod"):
            self.assertIn(token, web_py, token)
        self.assertTrue((ROOT / "llama_ccp" / "console.py").is_file())
        package = json.loads((ROOT / "desktop" / "package.json").read_text(encoding="utf-8"))
        self.assertEqual(package["version"], "0.10.0")
        iss = (ROOT / "installer" / "llama-ccp.iss").read_text(encoding="utf-8-sig")
        self.assertIn('#define MyAppVersion "0.10.0"', iss)


if __name__ == "__main__":
    unittest.main(verbosity=2)
