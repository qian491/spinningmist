"""Director-authored character appearance order (casting table) tests."""
from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from llama_ccp.config import load_project, read_json
from llama_ccp.engine import NovelEngine, parse_options
from llama_ccp.staging import appearance_markdown, parse_appearance_order, parse_cast_selection, project_appearance_orders
from tests.test_llama_ccp import FakeEmbedding, FakeLLM

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "mist_harbor"


class AppearanceParserTests(unittest.TestCase):
    def test_director_table_order_and_options_are_separated(self):
        raw = (
            "【人物出场顺序表】\n"
            "1. **沈砚**｜先声夺人：当众指出异常\n"
            "2. 林雾｜随后回应：先观察再试探\n"
            "3. 顾潮｜最后登场：带来外部消息\n"
            "4. 白鹭｜收束局面：提出条件\n"
            "【剧情走向】\n"
            "1. 沈砚先发制人，林雾被迫接招，白鹭趁机提出见证条件。\n"
            "2. 林雾暂避锋芒，顾潮带来线索，众人转往钟楼查证。\n"
            "3. 白鹭率先发难，顾潮左右为难，沈砚当场表态。\n"
        )
        found, remaining = parse_cast_selection(raw, ["林雾", "沈砚", "顾潮", "白鹭"], 4)
        self.assertEqual([row["name"] for row in found], ["沈砚", "林雾", "顾潮", "白鹭"])
        self.assertIn("先声夺人", found[0]["entrance"])
        options = parse_options(remaining, 3)
        self.assertEqual(len(options), 3)
        self.assertTrue(options[0].startswith("沈砚先发制人"))
        self.assertFalse(any("出场顺序表" in option for option in options))
        order, remaining2 = parse_appearance_order(raw, ["林雾", "沈砚", "顾潮", "白鹭"])
        self.assertEqual(order["source"], "director")
        self.assertEqual([r["name"] for r in order["entries"]], ["沈砚", "林雾", "顾潮", "白鹭"])
        self.assertEqual(len(parse_options(remaining2, 3)), 3)

    def test_director_table_chooses_subset_and_rejects_bad_selection(self):
        raw = "【人物出场顺序表】\n1. 白鹭｜先登场\n2. 林雾｜后登场\n【剧情走向】\n1. 白鹭先开口。\n2. 林雾回应。\n"
        found, remaining = parse_cast_selection(raw, ["林雾", "沈砚", "顾潮", "白鹭"], 2)
        self.assertEqual([r["name"] for r in found], ["白鹭", "林雾"])
        self.assertEqual(len(parse_options(remaining, 2)), 2)
        # Over the configured actor cap, empty table, duplicates and missing required roles all fall back.
        self.assertEqual(parse_cast_selection(raw, ["林雾", "沈砚", "顾潮", "白鹭"], 1)[0], [])
        self.assertEqual(parse_cast_selection("【人物出场顺序表】\n1. 陌生人｜闯入\n【剧情走向】\n1. 某人行动。", ["林雾", "沈砚"], 2)[0], [])
        self.assertEqual(parse_cast_selection(raw, ["林雾", "沈砚", "顾潮", "白鹭"], 2, required=["沈砚"])[0], [])
        # An old model response with no table is a clean fallback, with all option lines preserved.
        plain = "1. 林雾先开口。\n2. 沈砚回应。\n3. 白鹭到场。"
        found, remaining = parse_cast_selection(plain, ["林雾", "沈砚", "顾潮", "白鹭"], 2)
        self.assertEqual(found, [])
        self.assertEqual(parse_options(remaining, 3), ["林雾先开口。", "沈砚回应。", "白鹭到场。"])

    def test_markdown_and_legacy_project_table(self):
        rounds = [{"number": 1, "cast": ["林雾", "沈砚"], "chapter_title": "钟声"}]
        table = project_appearance_orders(rounds, {"林雾": "学徒", "沈砚": "稽查官"})
        self.assertEqual(table[0]["source"], "legacy")
        self.assertEqual([row["name"] for row in table[0]["entries"]], ["林雾", "沈砚"])
        md = appearance_markdown(table)
        self.assertIn("| 顺序 | 人物 | 身份 | 出场提示 |", md)
        self.assertIn("| 1 | 林雾 | 学徒 | — |", md)


class DirectorCastingTests(unittest.TestCase):
    def test_director_table_selects_and_orders_actor_turns(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "proj"
            shutil.copytree(EXAMPLE, project)
            _, characters = load_project(project)
            fake = FakeLLM(characters)
            original = fake.chat

            def chat(messages, *, purpose, **kwargs):
                if purpose != "director":
                    return original(messages, purpose=purpose, **kwargs)
                fake.calls.append({"purpose": "director", "messages": messages, "temperature": kwargs.get("temperature"), "max_tokens": kwargs.get("max_tokens")})
                return (
                    "【人物出场顺序表】\n"
                    "1. 白鹭｜先声夺人：敲响司钟提醒众人\n"
                    "2. 林雾｜随后回应：追问钟声的来历\n"
                    "【剧情走向】\n"
                    "1. 白鹭敲响司钟，林雾追问钟声的来历，并把线索指向旧码头。\n"
                    "2. 林雾先承认自己在钟楼听见异响，白鹭要求当场核对记录。\n"
                    "3. 白鹭提出交换线索，林雾试探她为何知道钟声会提前响起。\n"
                )

            fake.chat = chat
            engine = NovelEngine(project, llm=fake, embedding_client=FakeEmbedding())
            prompt_messages = []
            record = engine.step()
            self.assertEqual(record["cast"], ["白鹭", "林雾"])
            self.assertEqual(record["appearance_order"]["source"], "director")
            self.assertEqual([e["name"] for e in record["appearance_order"]["entries"]], ["白鹭", "林雾"])
            self.assertEqual([line["character"] for line in record["dialogue"]], ["白鹭", "林雾"])
            self.assertEqual([row["name"] for row in record["appearance_order"]["entries"]], [line["character"] for line in record["dialogue"]])
            self.assertNotIn("cast", [log.get("kind") for log in record["rolls"]])
            self.assertIn("cast_order", [log.get("kind") for log in record["rolls"]])
            director_prompt = fake.calls[0]["messages"][1]["content"]
            self.assertIn("【全部候选人物", director_prompt)
            for c in characters:
                self.assertIn(f"- {c.name}（", director_prompt)
            self.assertIn("【人物出场顺序表】", director_prompt)
            self.assertIn("导演选角", director_prompt)
            self.assertEqual([c.name for c in engine.characters], [c.name for c in characters])
            self.assertEqual(len(fake.calls), 5)  # director + 2 actors + narrator + relations

    def test_invalid_director_table_falls_back_to_dice_cast(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "proj"
            shutil.copytree(EXAMPLE, project)
            _, characters = load_project(project)
            fake = FakeLLM(characters)
            original = fake.chat
            calls = {"n": 0}

            def chat(messages, *, purpose, **kwargs):
                if purpose != "director":
                    return original(messages, purpose=purpose, **kwargs)
                calls["n"] += 1
                # No valid table -> engine must use the deterministic dice-selected fallback cast.
                return original(messages, purpose=purpose, **kwargs)

            fake.chat = chat
            engine = NovelEngine(project, llm=fake, embedding_client=FakeEmbedding())
            record = engine.step()
            self.assertEqual(record["appearance_order"]["source"], "fallback")
            self.assertEqual([r["name"] for r in record["appearance_order"]["entries"]], record["cast"])
            self.assertEqual(len(record["cast"]), 2)
            self.assertEqual(sum(1 for log in record["rolls"] if log.get("kind") == "cast"), 2)
            self.assertEqual(calls["n"], 1)


if __name__ == "__main__":
    unittest.main()
