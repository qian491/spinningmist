"""Shorthand efficiency: compact prompt dialect and @CODE author-note expansion."""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from llama_ccp import shorthand as sm
from llama_ccp.config import load_project
from llama_ccp.engine import NovelEngine
from tests.test_llama_ccp import EXAMPLE, FakeEmbedding, FakeLLM


class ShorthandEfficiencyTests(unittest.TestCase):
    def test_compact_context_keeps_all_relation_facts_but_is_shorter(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "proj"
            shutil.copytree(EXAMPLE, project)
            ledger = sm.ensure_shorthand(project)
            sm.set_pending_events(ledger, sm.parse_event_lines("L -D(15)-> S", ledger), "manual")
            old = sm.prompt_context(ledger, None, ledger["pending_events"])
            new = sm.compact_prompt_context(ledger, None, ledger["pending_events"])
            self.assertLess(len(new), len(old))
            for token in ("人物速记表", "L=林雾", "关系码", "P=同行", "H=敌对", "C=冷淡", "L↔S P", "L→S T", "D=伤害累计", "L -D(15)-> S", "不要输出字母代号"):
                self.assertIn(token, new)
            # Values are same as the verbose ledger for every pair and direction.
            for key, values in ledger["symmetric"].items():
                a, b = key.split("|")
                self.assertIn(f"{a}↔{b} P{values['P']} H{values['H']} C{values['C']}", new)
            for values in ledger["directed"].values():
                self.assertIn(f"{values['from']}→{values['to']} T{values['T']}", new)

    def test_author_mentions_expand_to_full_names_and_unknown_tokens_survive(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "proj"
            shutil.copytree(EXAMPLE, project)
            ledger = sm.ensure_shorthand(project)
            first = ledger["roster"][0]
            text = f"让 @{first['code']} 去查 @ZZ，@{first['code'].lower()} 注意低调"
            expanded = sm.expand_mentions(text, ledger)
            self.assertIn(first["name"], expanded)
            self.assertNotIn("@" + first["code"], expanded)
            self.assertIn("@ZZ", expanded)
            self.assertIn("低调", expanded)

    def test_engine_expands_note_before_director_and_actors(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "proj"
            shutil.copytree(EXAMPLE, project)
            _, chars = load_project(project)
            ledger = sm.ensure_shorthand(project)
            item = ledger["roster"][0]
            fake = FakeLLM(chars)
            engine = NovelEngine(project, llm=fake, embedding_client=FakeEmbedding())
            note = f"让 @{item['code']} 先开口，保持紧张。"
            record = engine.step(note)
            self.assertIn(item["name"], record["user_note"])
            self.assertNotIn("@" + item["code"], record["user_note"])
            for purpose in ("director", "actor", "narrator"):
                prompt = next(c["messages"][1]["content"] for c in fake.calls if c["purpose"] == purpose)
                self.assertIn(item["name"], prompt)
                self.assertIn("关系码：P=同行", prompt)


if __name__ == "__main__":
    unittest.main()
