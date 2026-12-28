"""Single shorthand-context engine for every narrative model call.

Prompt builders never assemble character/relationship tables themselves; they
ask this engine for a purpose-shaped, code-based view of the same ledger.
Full names remain mandatory in model *output*; shorthand is the input dialect.
"""
from __future__ import annotations

from typing import Any, Iterable

from . import shorthand as sm


class ShorthandEngine:
    def __init__(self, ledger: dict[str, Any]):
        self.ledger = ledger

    @property
    def roster(self) -> list[dict[str, Any]]:
        return self.ledger.get("roster") or []

    def code_for(self, name: str) -> str:
        return str((self.ledger.get("code_by_name") or {}).get(name) or "")

    def _roster_line(self, names: Iterable[str]) -> str:
        want = set(names)
        parts = [f"{item['code']}={item['name']}" for item in self.roster if item.get("name") in want]
        return "人物代号：" + "；".join(parts) if parts else ""

    def director(self, *, fork: bool = False, cast: Any = None, bindings: dict[str, Any] | None = None, events: list[dict[str, Any]] | None = None, terrain: dict[str, Any] | None = None) -> str:
        """Director view: fixed-cast fork gets only onstage data; casting gets strong-bond/rival digest."""
        cast = list(cast or [])
        if fork:
            return sm.compact_prompt_context(self.ledger, bindings, events, terrain, focus_names=[c.name for c in cast])
        return sm.casting_prompt_context(self.ledger, events, terrain, bindings_entry=bindings,
                                         anchor_names=[c.name for c in cast] if cast else None)

    def cast(self, cast: Any, bindings: dict[str, Any] | None = None, events: list[dict[str, Any]] | None = None, terrain: dict[str, Any] | None = None) -> str:
        """Actor / narrator / reviewer view: only onstage characters and onstage pairs."""
        return sm.compact_prompt_context(self.ledger, bindings, events, terrain, focus_names=[c.name for c in cast])

    def actor(self, character: Any, cast: Any, bindings: dict[str, Any] | None = None, events: list[dict[str, Any]] | None = None, terrain: dict[str, Any] | None = None) -> str:
        """Per-actor view: cast-induced scene graph + the actor's complete ego star.

        The ego star adds every edge incident to the acting character, including
        offstage relationships (O(n) edges, not the full O(n²) graph).  Narrator
        and reviewers of the final prose keep the plain cast-induced view.
        """
        return sm.compact_prompt_context(
            self.ledger, bindings, events, terrain,
            focus_names=[c.name for c in cast], ego_name=str(getattr(character, "name", character)),
        )

    def relation_scope(self, record: dict[str, Any], relations: list[dict[str, Any]], *, max_pairs: int | None = None) -> list[dict[str, Any]]:
        """Return only the pairs the current chapter can plausibly change.

        Relationship scoring used to receive every pair in the 20-character
        roster (190 rows / ~8.3k tokens for a two-actor chapter).  Only the cast
        and roster names that actually occur in the chapter prose can have had
        an on-page interaction; scoring every absent pair was pure token bloat
        and overflowed the local model's 8192 context window.
        """
        roster = [str(item.get("name") or "") for item in self.roster if item.get("name")]
        cast = [str(name) for name in (record.get("cast") or []) if str(name) in roster]
        cast_set = set(cast)
        prose = str(record.get("prose") or "")
        focus = cast_set | {name for name in roster if name and name in prose}
        ranked: list[tuple[int, int, dict[str, Any]]] = []
        for index, row in enumerate(relations):
            a, b = str(row.get("a") or ""), str(row.get("b") or "")
            if a not in focus or b not in focus or a == b:
                continue
            # Cast↔cast first, then cast↔mentioned, then mentioned↔mentioned.
            count = int(a in cast_set) + int(b in cast_set)
            rank = 0 if count == 2 else 1 if count == 1 else 2
            ranked.append((rank, index, row))
        ranked.sort(key=lambda item: (item[0], item[1]))
        if max_pairs is None:
            return [row for _rank, _index, row in ranked]
        return [row for _rank, _index, row in ranked[:max(1, int(max_pairs))]]

    def relations(self, record: dict[str, Any], relations: list[dict[str, Any]]) -> str:
        """Token-light relation analyst view scoped to pairs that can change.

        Hallucinated/unseen pairs are excluded; the output contract still uses
        the same full-name ``A|B`` keys and t/a/x delta schema.
        """
        cast = [str(x) for x in record.get("cast") or []]
        code = {str(item.get("name")): str(item.get("code")) for item in self.roster}
        scoped = self.relation_scope(record, relations)
        names: list[str] = []
        for row in scoped:
            for key in ("a", "b"):
                name = str(row.get(key) or "")
                if name and name not in names:
                    names.append(name)
        lines = ["【关系评估速记｜t=信任 a=好感 x=张力，范围-100~100】"]
        if names:
            lines.append(self._roster_line(names))
        for row in scoped:
            a, b = str(row.get("a") or ""), str(row.get("b") or "")
            note = str(row.get("note") or "").strip()
            lines.append(f"{code.get(a, a)}|{code.get(b, b)} t{int(row.get('trust', 0))} a{int(row.get('affinity', 0))} x{int(row.get('tension', 0))}" + (f"；备注：{note[:120]}" if note else ""))
        if not scoped:
            lines.append("本轮正文没有出现需要评估的在场配对；不要臆造配对，直接输出 {}。")
        lines.append(
            "出镜角色：" + "、".join(cast)
            + "。只评估上面列出的配对，不要为未列出的角色对输出。输出仍须使用上面的全名作为键（例如“人物甲|人物乙”），"
            "键值结构不变；只对正文里真正发生的互动给 delta；没有互动或没有明显变化就省略，全部无变化输出 {}。"
        )
        return "\n".join(lines)

    def summary(self, record: dict[str, Any]) -> str:
        """Tiny consistency codebook for summariser; it still receives prose for semantic compression."""
        cast = [str(x) for x in record.get("cast") or []]
        line = self._roster_line(cast)
        return "【速记核对｜摘要正文仍写全名】" + (line or "无出场角色代号")

    def description(self, character: Any) -> str:
        """Identity code anchor for the portrait/sketch model (keeps the full card for fidelity)."""
        name = str(getattr(character, "name", "") or "")
        return f"【速记身份锚点】{self.code_for(name)}={name}；仅内部识别用，描摹人物仍写全名。"
