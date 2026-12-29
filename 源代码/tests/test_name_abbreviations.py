"""Tests for v0.6.4: per-project 人名缩写表 rule + abbreviations in the console."""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from llama_ccp import console as console_mod
from llama_ccp import shorthand as shorthand_mod
from llama_ccp.config import (
    DEFAULT_SETTINGS,
    SHORTHAND_NAME_ABBREVIATION_RULE,
    SHORTHAND_NAME_ABBREVIATION_SOURCE,
    ConfigError,
    load_project,
    load_settings,
)
from llama_ccp.web import WorkbenchServer

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "mist_harbor"
SERVER_FILES = ("shorthand.json", "relations_short.md")


class AbbreviationMigrationTests(unittest.TestCase):
    def setUp(self):
        from tests.test_llama_ccp import FakeEmbedding, FakeLLM

        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        shutil.copytree(ROOT / "templates", self.root / "templates")
        shutil.copytree(ROOT / "examples", self.root / "examples")
        # Simulate an older project: no shorthand table yet and no settings.shorthand rule.
        old_dir = self.root / "projects" / "old_demo"
        old_dir.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(EXAMPLE, old_dir, ignore=shutil.ignore_patterns(*SERVER_FILES))
        settings_path = old_dir / "settings.json"
        raw = json.loads(settings_path.read_text(encoding="utf-8"))
        raw.pop("shorthand", None)
        settings_path.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        self.server = WorkbenchServer(
            "127.0.0.1", 0, root=self.root,
            llm_factory=lambda project_dir, settings: FakeLLM(load_project(project_dir)[1]),
            embedding_factory=lambda project_dir, settings: FakeEmbedding(),
        )

    def tearDown(self):
        self.server.server_close()
        self.tmp.cleanup()

    def test_every_project_gets_abbreviation_table_and_settings_rule_on_startup(self):
        old_dir = self.root / "projects" / "old_demo"
        # Startup migration created both the shorthand table and the settings rule.
        settings_disk = json.loads((old_dir / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(settings_disk["shorthand"], DEFAULT_SETTINGS["shorthand"])
        self.assertEqual(settings_disk["shorthand"]["name_abbreviation_rule"], SHORTHAND_NAME_ABBREVIATION_RULE)
        self.assertEqual(settings_disk["shorthand"]["name_abbreviation_source"], SHORTHAND_NAME_ABBREVIATION_SOURCE)
        self.assertTrue(settings_disk["shorthand"]["use_name_abbreviations_in_console"])
        ledger_path = old_dir / "shorthand.json"
        self.assertTrue(ledger_path.is_file())
        ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
        abbreviations = ledger["name_abbreviations"]
        self.assertEqual(abbreviations["rule"], SHORTHAND_NAME_ABBREVIATION_RULE)
        self.assertEqual(abbreviations["source"], "shorthand.json")
        self.assertEqual(abbreviations["by_code"], {"L": "林雾", "S": "沈砚", "G": "顾潮", "B": "白鹭"})
        self.assertEqual(abbreviations["by_name"], {"林雾": "L", "沈砚": "S", "顾潮": "G", "白鹭": "B"})
        self.assertEqual([(item["code"], item["name"]) for item in abbreviations["table"]], [("L", "林雾"), ("S", "沈砚"), ("G", "顾潮"), ("B", "白鹭")])

        detail = self.server.project_detail("old_demo")
        self.assertEqual(detail["name_abbreviations"]["by_name"]["林雾"], "L")
        self.assertTrue(detail["name_abbreviations"]["console_uses_abbreviations"])
        self.assertEqual(detail["name_abbreviations"]["rule"], SHORTHAND_NAME_ABBREVIATION_RULE)
        payload = self.server.shorthand_payload("old_demo")
        self.assertEqual(payload["name_abbreviations"]["by_code"]["S"], "沈砚")
        self.assertTrue(payload["console_uses_abbreviations"])
        # UI labels + console discovery agree on the codes.
        ls_chars = "\n".join(self.server.console_exec("old_demo", "ls characters")["output"])
        self.assertIn("人名缩写表：L = 林雾 · S = 沈砚 · G = 顾潮 · B = 白鹭", ls_chars)
        self.assertIn("L 林雾 · 钟表行会学徒，故事的主线人物", ls_chars)
        self.assertIn("→ set character L <字段> <值>", ls_chars)
        self.assertIn("characters[L]（林雾） =", "\n".join(self.server.console_exec("old_demo", "get character L")["output"]))
        self.assertIn("当前项目人名缩写表：L=林雾、S=沈砚、G=顾潮、B=白鹭", "\n".join(self.server.console_exec("old_demo", "help")["output"]))

        # Every newly created project also gets its own table + rule.
        created = self.server.create_project({"name": "new_demo", "title": "新作品 · 缩写测试", "template": "mist_harbor"})
        new_dir = self.root / "projects" / "new_demo"
        self.assertTrue((new_dir / "shorthand.json").is_file())
        new_settings = json.loads((new_dir / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(new_settings["shorthand"], DEFAULT_SETTINGS["shorthand"])
        new_ledger = json.loads((new_dir / "shorthand.json").read_text(encoding="utf-8"))
        self.assertEqual(new_ledger["name_abbreviations"]["by_name"], {"林雾": "L", "沈砚": "S", "顾潮": "G", "白鹭": "B"})
        self.assertIn("characters[L].role", self.server.console_schema("new_demo")["paths"])

        # New character → shorthand syncs immediately, auto relation pairs are persisted and console uses the new code.
        result = self.server.create_character("new_demo", {"name": "陆遥", "role": "气象观测员"})
        self.assertTrue(result["ok"])
        new_payload = self.server.shorthand_payload("new_demo")
        self.assertEqual([(item["code"], item["name"]) for item in new_payload["roster"]], [("L", "林雾"), ("S", "沈砚"), ("G", "顾潮"), ("B", "白鹭"), ("M", "陆遥")])
        self.assertEqual(new_payload["name_abbreviations"]["by_name"]["陆遥"], "M")
        self.assertIn("M = 陆遥", "\n".join(self.server.console_exec("new_demo", "ls characters")["output"]))
        relations_disk = json.loads((new_dir / "relations.json").read_text(encoding="utf-8"))
        self.assertIn({"a": "林雾", "b": "陆遥", "trust": 0, "affinity": 0, "tension": 0, "note": ""}, relations_disk["pairs"])
        self.assertEqual(len(relations_disk["pairs"]), 10)
        quick = "\n".join(self.server.console_exec("new_demo", "quick")["output"])
        self.assertIn("角色：L 林雾[0]、S 沈砚[1]、G 顾潮[2]、B 白鹭[3]、M 陆遥[4]", quick)
        self.assertIn("set relation L M tension 72", "\n".join(self.server.console_exec("new_demo", "ls relations")["output"]))
        pair_get = "\n".join(self.server.console_exec("new_demo", "get relation L M")["output"])
        self.assertIn("relations.pairs[L|M]（林雾↔陆遥） =", pair_get)
        self.assertIn('"tension": 0', pair_get)
        saved = self.server.console_exec("new_demo", "set relation L M tension 72")
        self.assertTrue(saved["ok"], saved)
        self.assertIn("已保存 relations.pairs[L|M].tension（林雾↔陆遥） = 72", "\n".join(saved["output"]))
        schema = self.server.console_schema("new_demo")
        self.assertIn("characters[M].role", schema["paths"])
        self.assertIn("relations.pairs[L|M].tension", schema["paths"])
        self.assertIn("relations.pairs[L|M]", schema["containers"])
        self.assertNotIn("relations.pairs[L|M].tension", [])


class ConsoleAbbreviationTests(unittest.TestCase):
    def setUp(self):
        from tests.test_llama_ccp import FakeEmbedding, FakeLLM

        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        project = self.root / "projects" / "demo"
        project.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(EXAMPLE, project)
        self.project = project
        self.server = WorkbenchServer(
            "127.0.0.1", 0, root=self.root,
            llm_factory=lambda project_dir, settings: FakeLLM(load_project(project_dir)[1]),
            embedding_factory=lambda project_dir, settings: FakeEmbedding(),
        )
        self.pid = "demo"

    def tearDown(self):
        self.server.server_close()
        self.tmp.cleanup()

    def _out(self, command: str) -> str:
        return "\n".join(self.server.console_exec(self.pid, command)["output"])

    def test_console_uses_shorthand_names_by_default(self):
        quick = self._out("quick")
        self.assertIn("角色：L 林雾[0]、S 沈砚[1]、G 顾潮[2]、B 白鹭[3]", quick)
        self.assertIn("set character L role 领航员", quick)
        self.assertIn("关系：L↔S[0]、L↔G[1]、L↔B[2]、S↔G[3]、S↔B[4]、G↔B[5]", quick)
        self.assertIn("set relation L S tension 72", quick)
        self.assertIn("ls characters[L]", quick)

        ls_chars = self._out("ls characters")
        for token in ("人名缩写表：L = 林雾", "L 林雾 ·", "S 沈砚 ·", "→ set character L <字段> <值>", "人名缩写规则见速记表"):
            self.assertIn(token, ls_chars)
        self.assertNotIn("[0] 林雾", ls_chars)

        for command in ("ls characters[L]", "ls characters[林雾]", "ls characters.L", "ls character L", "ls character 林雾"):
            out = self._out(command)
            self.assertIn("人名缩写：L = 林雾", out, command)
            self.assertIn("name = 林雾", out, command)
            self.assertIn("role = 钟表行会学徒，故事的主线人物", out, command)
            self.assertIn("用法：set character L <字段> <值>", out, command)
            self.assertIn("set characters[L].<字段> <值>", out, command)

        for command in ("get character L", "get character 林雾", "get characters[L]", "get characters[林雾]"):
            self.assertTrue(self._out(command).startswith("characters[L]（林雾） = {"), command)
        for command in ("get characters[L].role", "get characters[林雾].role", "get characters.L.role", "get characters.林雾.role"):
            self.assertEqual(self._out(command), "characters[L].role（林雾） = 钟表行会学徒，故事的主线人物", command)
        # Numeric paths remain valid even though completion favours abbreviations.
        self.assertEqual(self._out("get characters[0].role"), "characters[0].role = 钟表行会学徒，故事的主线人物")

        saved = self.server.console_exec(self.pid, "set character L role 领航员")
        self.assertTrue(saved["ok"], saved)
        saved_text = "\n".join(saved["output"])
        self.assertIn('已保存 characters[L].role（林雾） = "领航员" → characters.json（原 "钟表行会学徒，故事的主线人物"）', saved_text)
        self.assertIn("人名缩写表已随角色同步", saved_text)
        chars = json.loads((self.project / "characters.json").read_text(encoding="utf-8"))
        self.assertEqual(chars[0]["role"], "领航员")
        self.assertEqual(self._out("get characters[L].role"), "characters[L].role（林雾） = 领航员")
        # Role edits keep the shorthand roster in sync while preserving L.
        self.assertEqual(self.server.shorthand_payload(self.pid)["roster"][0]["role"], "领航员")

        ls_rel = self._out("ls relations")
        self.assertIn("L↔S 林雾↔沈砚 · 信任 -15 / 好感 25 / 张力 65", ls_rel)
        self.assertIn("→ set relation L S tension 72", ls_rel)
        self.assertIn("用法：set relation L S <字段> <值>", ls_rel)
        for command in ("ls relations[L|S]", "ls relations[林雾|沈砚]", "ls relations.pairs[L|S]", "ls relation L S"):
            out = self._out(command)
            self.assertIn("人名缩写：L ↔ S = 林雾 ↔ 沈砚", out, command)
            self.assertIn("trust = -15", out, command)
            self.assertIn("用法：set relation L S <字段> <值>", out, command)
            self.assertIn("set relations.pairs[L|S].<字段> <值>", out, command)

        saved_rel = self.server.console_exec(self.pid, "set relation L S tension 72")
        self.assertTrue(saved_rel["ok"], saved_rel)
        self.assertIn("已保存 relations.pairs[L|S].tension（林雾↔沈砚） = 72", "\n".join(saved_rel["output"]))
        self.assertIn("（原 65）", "\n".join(saved_rel["output"]))
        rel_disk = json.loads((self.project / "relations.json").read_text(encoding="utf-8"))
        self.assertEqual(rel_disk["pairs"][0]["tension"], 72)
        state_rel = next(row for row in self.server.engine(self.pid).state["relations"] if row["a"] == "林雾" and row["b"] == "沈砚")
        self.assertEqual(state_rel["tension"], 72)
        # Reversed pair order is canonicalised to roster order (L|S).
        for command in ("get relation S L", "get relation 沈砚 林雾", "get relations.pairs[L|S]", "get relations[L|S]"):
            out = self._out(command)
            self.assertTrue(out.startswith("relations.pairs[L|S]（林雾↔沈砚） = {"), command)
            self.assertIn('"tension": 72', out, command)
        saved_rev = self.server.console_exec(self.pid, "set relation 沈砚 林雾 note 旧港的秘密")
        self.assertTrue(saved_rev["ok"], saved_rev)
        self.assertIn("已保存 relations.pairs[L|S].note（林雾↔沈砚）", "\n".join(saved_rev["output"]))
        self.assertIn('"note": "旧港的秘密"', self._out("get relation L S"))

        # Helpful failures list shorthand + full name.
        for command, needle in (
            ("get character 不存在", "找不到「不存在」"),
            ("get character 不存在", "可用：L 林雾、S 沈砚、G 顾潮、B 白鹭"),
            ("get characters[不存在].role", "可用：[L 林雾]"),
            ("set character 不存在 role X", "可用：L 林雾"),
            ("set relation L 不存在 tension 1", "找不到「L|不存在」"),
            ("set relation L 不存在 tension 1", "可用：L 林雾"),
            ("ls characters[不存在]", "可用：[L 林雾]"),
            ("ls relations[L|不存在]", "找不到「L|不存在」"),
            ("set character L", "可写速记表缩写"),
            ("set character L role", "可写速记表缩写"),
            ("set relation L S", "A/B 可写速记表缩写"),
        ):
            result = self.server.console_exec(self.pid, command)
            self.assertFalse(result["ok"], command)
            self.assertIn(needle, "\n".join(result["output"]), command)

        schema = self.server.console_schema(self.pid)
        for token in (
            "characters[L].name", "characters[L].role", "characters.L.name", "characters.L.role",
            "relations.pairs[L|S].tension", "relations.pairs.L|S.tension",
            "settings.shorthand.name_abbreviation_rule", "settings.shorthand.use_name_abbreviations_in_console",
        ):
            self.assertIn(token, schema["paths"], token)
        for token in ("characters[L]", "characters.L", "relations.pairs[L|S]", "relations.pairs.L|S", "settings.shorthand"):
            self.assertIn(token, schema["containers"], token)
        self.assertFalse(any(item.startswith("characters[0]") for item in schema["paths"]))
        self.assertFalse(any(item.startswith("relations.pairs[0]") for item in schema["paths"]))
        self.assertTrue(schema["name_abbreviations"]["enabled"])
        self.assertEqual(schema["name_abbreviations"]["by_code"], {"L": "林雾", "S": "沈砚", "G": "顾潮", "B": "白鹭"})
        self.assertEqual(schema["name_abbreviations"]["rule"], SHORTHAND_NAME_ABBREVIATION_RULE)
        self.assertIn("settings.shorthand.use_name_abbreviations_in_console", schema["hints"])
        self.assertIn("每章目标字数", schema["hints"]["settings.generation.chapter_target_chars"])

    def test_toggle_console_abbreviations_off_and_on(self):
        off = self.server.console_exec(self.pid, "set settings.shorthand.use_name_abbreviations_in_console false")
        self.assertTrue(off["ok"], off)
        self.assertIn("已保存 settings.shorthand.use_name_abbreviations_in_console = false", "\n".join(off["output"]))
        settings = json.loads((self.project / "settings.json").read_text(encoding="utf-8"))
        self.assertFalse(settings["shorthand"]["use_name_abbreviations_in_console"])
        self.assertFalse(self.server.project_detail(self.pid)["name_abbreviations"]["console_uses_abbreviations"])
        self.assertFalse(self.server.shorthand_payload(self.pid)["console_uses_abbreviations"])
        quick = self._out("quick")
        self.assertIn("角色：林雾[0]、沈砚[1]、顾潮[2]、白鹭[3]", quick)
        self.assertIn("set character 林雾 role 领航员", quick)
        self.assertIn("关系：林雾↔沈砚[0]", quick)
        ls_chars = self._out("ls characters")
        self.assertIn("[0] 林雾 · 钟表行会学徒", ls_chars)
        self.assertIn("set character 林雾 <字段> <值>", ls_chars)
        # Codes are still accepted on input; output/display uses full names while off.
        self.assertTrue(self._out("get character L").startswith("characters[林雾] = {"))
        self.assertEqual(self._out("get characters[L].role"), "characters[林雾].role = 钟表行会学徒，故事的主线人物")
        schema_off = self.server.console_schema(self.pid)
        self.assertIn("characters[0].role", schema_off["paths"])
        self.assertIn("characters[林雾].role", schema_off["paths"])
        self.assertNotIn("characters[L].role", schema_off["paths"])
        self.assertFalse(schema_off["name_abbreviations"]["enabled"])
        self.assertIn("当前项目控制台人名使用全名", self._out("help"))
        # Still writes with canonical full-name target.
        saved_off = self.server.console_exec(self.pid, "set character L role 领航员")
        self.assertTrue(saved_off["ok"], saved_off)
        self.assertIn('已保存 characters[林雾].role = "领航员"', "\n".join(saved_off["output"]))

        on = self.server.console_exec(self.pid, "set settings.shorthand.use_name_abbreviations_in_console true")
        self.assertTrue(on["ok"], on)
        self.assertIn("角色：L 林雾[0]", self._out("quick"))
        self.assertEqual(self._out("get characters[L].role"), "characters[L].role（林雾） = 领航员")
        schema_on = self.server.console_schema(self.pid)
        self.assertIn("characters[L].role", schema_on["paths"])
        self.assertIn("relations.pairs[L|S].tension", schema_on["paths"])
        # Settings view / console expose the rule in settings.json; invalid toggle value is rejected.
        self.assertIn("规则", self._out("ls settings.shorthand"))
        self.assertIn("每章目标字数", self._out("ls settings.generation"))
        self.assertIn(SHORTHAND_NAME_ABBREVIATION_RULE, self._out("get settings.shorthand.name_abbreviation_rule"))
        bad = self.server.console_exec(self.pid, "set settings.shorthand.use_name_abbreviations_in_console maybe")
        self.assertFalse(bad["ok"])
        self.assertIn("use_name_abbreviations_in_console", "\n".join(bad["output"]))
        self.assertTrue(json.loads((self.project / "settings.json").read_text(encoding="utf-8"))["shorthand"]["use_name_abbreviations_in_console"])


class AbbreviationRuleAndAssetTests(unittest.TestCase):
    def test_settings_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "demo"
            shutil.copytree(EXAMPLE, project)
            settings_path = project / "settings.json"
            base = json.loads(settings_path.read_text(encoding="utf-8"))
            base["shorthand"] = dict(DEFAULT_SETTINGS["shorthand"])
            settings_path.write_text(json.dumps(base, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            self.assertEqual(load_settings(project)["shorthand"], DEFAULT_SETTINGS["shorthand"])
            # Missing shorthand merges the default rule (backward compatible old projects).
            legacy = dict(base)
            legacy.pop("shorthand")
            settings_path.write_text(json.dumps(legacy, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            self.assertEqual(load_settings(project)["shorthand"], DEFAULT_SETTINGS["shorthand"])
            for field, value, needle in (
                ("name_abbreviation_rule", "", "name_abbreviation_rule"),
                ("name_abbreviation_rule", 123, "name_abbreviation_rule"),
                ("name_abbreviation_source", "other.json", "name_abbreviation_source"),
                ("use_name_abbreviations_in_console", "yes", "use_name_abbreviations_in_console"),
            ):
                bad = dict(base)
                bad["shorthand"] = {**DEFAULT_SETTINGS["shorthand"], field: value}
                settings_path.write_text(json.dumps(bad, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                with self.assertRaises(ConfigError, msg=field) as ctx:
                    load_settings(project)
                self.assertIn(needle, str(ctx.exception))
            bad = dict(base)
            bad["shorthand"] = []
            settings_path.write_text(json.dumps(bad, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            with self.assertRaises(ConfigError):
                load_settings(project)

    def test_ui_assets_and_docs(self):
        app_js = (ROOT / "llama_ccp" / "web" / "ide" / "app.js").read_text(encoding="utf-8")
        for token in (
            "人名缩写表规则", "name_abbreviations", "console_uses_abbreviations",
            "sh-abbrev-rule", "sh-abbrev-console", "use_name_abbreviations_in_console",
            "速记表 shorthand.json · 每个作品自动创建 · 新建角色自动同步",
            "控制台人名：使用简写", "控制台人名：使用全名",
            "角色/关系人名用速记表缩写（先 ls characters），如 set character L role 领航员",
        ):
            self.assertIn(token, app_js, token)
        theme = (ROOT / "llama_ccp" / "web" / "ide" / "theme.css").read_text(encoding="utf-8")
        for token in (".sh-abbrev-rule", ".sh-abbrev-console"):
            self.assertIn(token, theme, token)
        web_py = (ROOT / "llama_ccp" / "web.py").read_text(encoding="utf-8")
        for token in (
            "def _abbreviation_rule_defaults", "def _write_name_abbreviation_rule", "def _migrate_project_abbreviations",
            "def _ensure_name_abbreviation_table", "def _console_name_context", "def _console_normalize_tokens",
            "name_abbreviations", "console_uses_abbreviations", "self._migrate_project_abbreviations(registry[pid])",
            "人名缩写表已随角色同步",
        ):
            self.assertIn(token, web_py, token)
        shorthand_py = (ROOT / "llama_ccp" / "shorthand.py").read_text(encoding="utf-8")
        for token in ("def name_abbreviation_block", "name_abbreviations", "SHORTHAND_NAME_ABBREVIATION_RULE"):
            self.assertIn(token, shorthand_py, token)
        config_py = (ROOT / "llama_ccp" / "config.py").read_text(encoding="utf-8")
        for token in ("SHORTHAND_NAME_ABBREVIATION_RULE", '"use_name_abbreviations_in_console": True', "name_abbreviation_source"):
            self.assertIn(token, config_py, token)
        console_py = (ROOT / "llama_ccp" / "console.py").read_text(encoding="utf-8")
        for token in ("人名缩写表", "set character L role 领航员", "set relation L S tension 72", "display: Any = None"):
            self.assertIn(token, console_py, token)
        self.assertEqual(shorthand_mod.name_abbreviation_block([{"code": "L", "name": "林雾", "role": "主角", "initial": "L"}])["by_name"], {"林雾": "L"})
        package = json.loads((ROOT / "desktop" / "package.json").read_text(encoding="utf-8"))
        self.assertEqual(package["version"], "0.11.0")
        iss = (ROOT / "installer" / "llama-ccp.iss").read_text(encoding="utf-8-sig")
        self.assertIn('#define MyAppVersion "0.11.0"', iss)


if __name__ == "__main__":
    unittest.main(verbosity=2)
