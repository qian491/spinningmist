"""Shorthand efficiency: compact prompt dialect and @CODE author-note expansion."""
from __future__ import annotations

import shutil
import tempfile
import unittest
import random
from pathlib import Path

from llama_ccp import shorthand as sm
from llama_ccp import prompts as pm
from llama_ccp.config import load_project
from llama_ccp.engine import NovelEngine
from llama_ccp.shorthand_engine import ShorthandEngine
from tests.test_llama_ccp import EXAMPLE, FakeEmbedding, FakeLLM


class ShorthandEfficiencyTests(unittest.TestCase):
    def _synthetic_ledger(self, n=20, seed=7):
        rng = random.Random(seed)
        names = [f"角色{i:02d}" for i in range(n)]
        codes = sm.assign_codes(names, {})
        roster = [{"code": codes[name], "name": name, "role": "", "initial": ""} for name in names]
        symmetric: dict[str, dict[str, int]] = {}
        directed: dict[str, dict] = {}
        relations: list[dict] = []
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                symmetric[f"{codes[a]}|{codes[b]}"] = {dim: rng.randint(0, 100) for dim in ("P", "H", "C")}
                relations.append({
                    "a": a, "b": b, "trust": rng.randint(-100, 100), "affinity": rng.randint(-100, 100),
                    "tension": rng.randint(0, 100), "note": "随机关系备注" * 4,
                })
        for a in names:
            for b in names:
                if a == b:
                    continue
                directed[f"{codes[a]}>{codes[b]}"] = {
                    "from": codes[a], "to": codes[b], "T": rng.randint(0, 100),
                    "D": rng.choice([0, 0, 0, rng.randint(1, 30)]),
                    "R": rng.choice([0, 0, 0, rng.randint(1, 30)]), "K": 0, "killed": False,
                }
        return names, codes, roster, symmetric, directed, relations

    def test_relation_scope_matches_induced_subgraph_across_random_rosters(self):
        rng = random.Random(20261227)
        for n, trials in ((4, 10), (12, 8), (25, 4)):
            names, _codes, roster, symmetric, directed, relations = self._synthetic_ledger(n, seed=n)
            view = ShorthandEngine({"roster": roster, "symmetric": symmetric, "directed": directed})
            for _ in range(trials):
                cast = rng.sample(names, rng.randint(1, min(5, n)))
                mentioned = rng.sample(names, rng.randint(0, n))
                prose = "。".join(f"{name}在远处说话。" for name in mentioned)
                record = {"cast": cast, "prose": prose}
                focus = set(cast) | set(mentioned)
                expected = {
                    frozenset((row["a"], row["b"])) for row in relations
                    if row["a"] in focus and row["b"] in focus
                }
                scoped = view.relation_scope(record, relations)
                got = {frozenset((row["a"], row["b"])) for row in scoped}
                self.assertEqual(got, expected)
                # No cap by default: the exact evidence-induced subgraph is returned.
                self.assertEqual(len(scoped), len(expected))
                priorities = [int(row["a"] in set(cast)) + int(row["b"] in set(cast)) for row in scoped]
                self.assertEqual(priorities, sorted(priorities, reverse=True))

    def test_casting_digest_is_exactly_the_topk_edge_cover_on_random_graphs(self):
        for n in (10, 20):
            names, codes, roster, symmetric, _directed, _relations = self._synthetic_ledger(n, seed=n + 90)
            ledger = {"roster": roster, "symmetric": symmetric, "directed": {}}
            by_code = {item["code"]: item["name"] for item in roster}
            for per_character in (2, 4):
                top_k = max(1, per_character // 2)
                context = sm.casting_prompt_context(ledger, per_character=per_character)
                for dim, prefix in (("P", "亲P｜"), ("H", "敌H｜")):
                    expected: set[str] = set()
                    for item in roster:
                        code = item["code"]
                        mates: list[tuple[str, int]] = []
                        for key, values in symmetric.items():
                            a, b = key.split("|")
                            if code in (a, b):
                                other = b if a == code else a
                                mates.append((other, int(values.get(dim, 0))))
                        ranked = sorted(mates, key=lambda pair: (pair[1], pair[0]), reverse=True)
                        for other, score in ranked[:top_k]:
                            if score <= 0:
                                continue
                            pair = tuple(sorted((code, other)))
                            expected.add(f"{pair[0]}{pair[1]}{score}")
                    line = next(line for line in context.splitlines() if line.startswith(prefix))
                    self.assertEqual(set(line[len(prefix):].split()), expected)
                for item in roster:
                    self.assertIn(f"{item['code']}={item['name']}", context)

    def test_actor_context_is_exactly_the_induced_subgraph_of_the_cast(self):
        names, codes, roster, symmetric, directed, _relations = self._synthetic_ledger(12, seed=31)
        ledger = {"roster": roster, "symmetric": symmetric, "directed": directed}
        cast = names[2:5]  # k=3 -> C(3,2)=3 symmetric edges, 3*2=6 directed arcs
        ctx = sm.compact_prompt_context(ledger, None, [], None, focus_names=cast)
        cast_codes = {codes[name] for name in cast}
        for key, values in symmetric.items():
            a, b = key.split("|")
            line = f"{a}↔{b} P{values['P']} H{values['H']} C{values['C']}"
            self.assertEqual(line in ctx, a in cast_codes and b in cast_codes)
        for values in directed.values():
            line = f"{values['from']}→{values['to']} T{values['T']}"
            expected = values["from"] in cast_codes and values["to"] in cast_codes
            self.assertEqual(line in ctx, expected)
        sym_line = next(line for line in ctx.splitlines() if line.startswith("对称｜"))
        dir_line = next(line for line in ctx.splitlines() if line.startswith("有向｜"))
        self.assertEqual(sym_line.count("↔"), 3)
        self.assertEqual(dir_line.count("→"), 6)
        for item in roster:
            self.assertEqual(f"{item['code']}={item['name']}" in ctx, item["name"] in cast)

    def test_actor_view_is_cast_graph_plus_the_actors_own_ego_star(self):
        names, codes, roster, symmetric, directed, _relations = self._synthetic_ledger(12, seed=41)
        ledger = {"roster": roster, "symmetric": symmetric, "directed": directed}
        cast = names[1:4]  # k=3, n=12
        actor = cast[0]
        actor_code = codes[actor]
        cast_codes = {codes[name] for name in cast}
        ctx = sm.compact_prompt_context(ledger, None, [], None, focus_names=cast, ego_name=actor)
        self.assertIn(f"你的角色：{actor}", ctx)
        # Scene graph on the cast union + every edge incident to the acting character.
        for key, values in symmetric.items():
            a, b = key.split("|")
            line = f"{a}↔{b} P{values['P']} H{values['H']} C{values['C']}"
            expected = (a in cast_codes and b in cast_codes) or actor_code in (a, b)
            self.assertEqual(line in ctx, expected)
        for values in directed.values():
            a, b = values["from"], values["to"]
            line = f"{a}→{b} T{values['T']}"
            expected = (a in cast_codes and b in cast_codes) or actor_code in (a, b)
            self.assertEqual(line in ctx, expected)
        sym_line = next(line for line in ctx.splitlines() if line.startswith("对称｜"))
        dir_line = next(line for line in ctx.splitlines() if line.startswith("有向｜"))
        self.assertEqual(sym_line.count("↔"), 3 + (12 - 3))
        self.assertEqual(dir_line.count("→"), 6 + 2 * (12 - 3))
        # The other actor's private relationships with offstage people stay hidden.
        outsider = codes[names[7]]
        other_actor = codes[cast[1]]
        sym_key = next(key for key in symmetric if set(key.split("|")) == {outsider, other_actor})
        a, b = sym_key.split("|")
        self.assertNotIn(f"{a}↔{b} ", ctx)
        self.assertNotIn(f"{other_actor}→{outsider} ", ctx)
        # Two actors get two different ego views.
        ctx2 = sm.compact_prompt_context(ledger, None, [], None, focus_names=cast, ego_name=cast[1])
        self.assertNotEqual(ctx, ctx2)
        self.assertIn(f"你的角色：{cast[1]}", ctx2)

    def test_pending_event_endpoint_closure_not_operator_letters(self):
        roster = [
            {"code": "L", "name": "林雾"}, {"code": "S", "name": "沈砚"},
            {"code": "D", "name": "白鹭"}, {"code": "R", "name": "顾潮"},
        ]
        pending = [{
            "kind": "directed", "line": "L -D(15)-> S", "code": "D",
            "from": "L", "to": "S", "value": 15,
        }]
        ledger = {"roster": roster, "symmetric": {}, "directed": {}, "pending_events": pending}
        ctx = sm.compact_prompt_context(ledger, None, pending, None, focus_names=["林雾", "沈砚"])
        self.assertIn("L=林雾", ctx)
        self.assertIn("S=沈砚", ctx)
        # D is both the damage operator and a real roster code (白鹭).  The
        # operator must not pull the unrelated character into the cast graph.
        self.assertNotIn("D=白鹭", ctx)
        self.assertNotIn("R=顾潮", ctx)
        # An actual event endpoint outside the cast is included on purpose.
        pending[0].update({"to": "D", "line": "L -T(70)-> D"})
        ctx2 = sm.compact_prompt_context(ledger, None, pending, None, focus_names=["林雾", "沈砚"])
        self.assertIn("D=白鹭", ctx2)
        self.assertNotIn("R=顾潮", ctx2)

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

    def test_actor_context_is_cast_scoped_and_reviewer_reuses_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "proj"
            shutil.copytree(EXAMPLE, project)
            ledger = sm.ensure_shorthand(project)
            names = [item["name"] for item in ledger["roster"]]
            focused = sm.compact_prompt_context(ledger, None, None, None, focus_names=names[:2])
            full = sm.compact_prompt_context(ledger, None, None, None)
            self.assertLess(len(focused), len(full))
            self.assertIn(f"{ledger['roster'][0]['code']}={names[0]}", focused)
            self.assertIn(f"{ledger['roster'][1]['code']}={names[1]}", focused)
            self.assertNotIn(names[2], focused)
            # Reviewer prompt receives the same scoped shorthand and no verbose relationship notes.
            project_obj, chars = load_project(project)
            actor = chars[0]
            messages = pm.build_reviewer_messages(
                project_obj, chars[:2], stage="actor", direction="林雾先查钟楼", category="异兆",
                event="钟声提前", outcome={"roll": 3, "name": "变数", "description": "出现异常"},
                draft="我走向钟楼", character=actor, prior_dialogue=[], shorthand_context=focused,
            )
            user = messages[1]["content"]
            self.assertIn(focused, user)
            self.assertIn(pm.render_character_review(actor), user)
            self.assertNotIn("【角色卡：", user)
            self.assertNotIn("人际关系：", user)

    def test_relation_analyst_view_is_scoped_to_onstage_pairs(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "proj"
            shutil.copytree(EXAMPLE, project)
            _, chars = load_project(project)
            engine = NovelEngine(project, llm=FakeLLM(chars), embedding_client=FakeEmbedding())
            names = [item["name"] for item in engine.shorthand["roster"]]
            view = ShorthandEngine(engine.shorthand)
            record = {
                "cast": names[:2],
                "prose": f"{names[0]}与{names[1]}在钟楼前对视，谁也没有先开口。",
            }
            scoped = view.relation_scope(record, engine.state["relations"])
            self.assertEqual(len(scoped), 1)
            self.assertEqual({scoped[0]["a"], scoped[0]["b"]}, set(names[:2]))
            context = view.relations(record, engine.state["relations"])
            self.assertIn("关系评估速记", context)
            self.assertIn(names[0], context)
            self.assertIn(names[1], context)
            self.assertIn("输出仍须使用上面的全名作为键", context)
            self.assertNotIn(names[2], context)
            self.assertNotIn(names[3], context)
            self.assertLess(len(context), 800)
            # A name actually mentioned in this chapter's prose joins the candidate set,
            # but unrelated pairs involving absent characters stay out.
            record["prose"] += f"远处{names[2]}正朝这边看。"
            pairs = {frozenset((row["a"], row["b"])) for row in view.relation_scope(record, engine.state["relations"])}
            self.assertIn(frozenset((names[0], names[2])), pairs)
            self.assertNotIn(frozenset((names[1], names[3])), pairs)
            self.assertEqual(len(pairs), 3)

    def test_casting_digest_keeps_roster_and_top_bond_but_drops_bulk_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "proj"
            shutil.copytree(EXAMPLE, project)
            ledger = sm.ensure_shorthand(project)
            context = sm.casting_prompt_context(ledger)
            self.assertIn("人物速记表", context)
            self.assertIn("人物代号：", context)
            self.assertIn("关系码：P=同行", context)
            for item in ledger["roster"]:
                self.assertIn(f"{item['code']}={item['name']}", context)
            # The old casting view emitted dozens of symmetric/directed relation rows.
            self.assertNotIn("↔", context)
            self.assertNotIn("有向｜", context)
            self.assertLess(len(context), len(sm.compact_prompt_context(ledger)))
            self.assertLess(len(context), 900)

    def test_twenty_character_relation_view_costs_a_fraction_of_the_old_190_rows(self):
        names = [f"角色{i:02d}" for i in range(20)]
        codes = sm.assign_codes(names, {})
        roster = [{"code": codes[name], "name": name, "role": "", "initial": ""} for name in names]
        symmetric: dict[str, dict[str, int]] = {}
        relations: list[dict] = []
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                symmetric[f"{codes[a]}|{codes[b]}"] = {"P": (i + 1) * 3, "H": (i + 2) * 2, "C": 40}
                relations.append({"a": a, "b": b, "trust": (i + 1) * 3, "affinity": (i + 1) * 2, "tension": 40, "note": "初始关系备注" * 8})
        ledger = {"roster": roster, "symmetric": symmetric, "directed": {}}
        view = ShorthandEngine(ledger)
        record = {"cast": names[:2], "prose": f"{names[0]}和{names[1]}在钟楼前对视。"}
        scoped = view.relation_scope(record, relations)
        self.assertEqual(len(scoped), 1)
        context = view.relations(record, relations)
        self.assertLess(len(context), 800)
        # The legacy view serialized all 190 pairs + notes for every two-actor chapter.
        legacy = "【关系评估速记｜t=信任 a=好感 x=张力，范围-100~100】\n" + "；".join(
            f"{item['code']}={item['name']}" for item in roster
        ) + "\n" + "\n".join(
            f"{codes[row['a']]}|{codes[row['b']]} t{row['trust']} a{row['affinity']} x{row['tension']}；备注：{row['note']}"
            for row in relations
        )
        self.assertGreater(len(legacy), 10000)
        self.assertLess(len(context) * 20, len(legacy))


if __name__ == "__main__":
    unittest.main()
