"""Prompt construction. All prompts are Chinese for consistent local-model prose."""

from __future__ import annotations

from typing import Any

from .config import Character, Project


def render_world_bible(project: Project) -> str:
    lines = [f"【作品】《{project.title}》"]
    if project.premise:
        lines.append(f"【一句话简介】{project.premise}")
    if project.era:
        lines.append(f"【时代】{project.era}")
    lines.append(f"【世界与舞台】{project.setting}")
    if project.tone:
        lines.append(f"【氛围与基调】{project.tone}")
    if project.locations:
        lines.append("【重要地点】" + "；".join(project.locations))
    if project.factions:
        lines.append("【主要势力】" + "；".join(project.factions))
    if project.rules:
        lines.append("【世界规则（不可违背）】\n" + "\n".join(f"- {rule}" for rule in project.rules))
    if project.themes:
        lines.append("【核心主题】" + "；".join(project.themes))
    if project.opening:
        lines.append(f"【开场处境】{project.opening}")
    return "\n".join(lines)


def render_style(project: Project) -> str:
    style = project.style
    avoid = style.get("avoid") or []
    lines = [
        "【文风要求】",
        f"- 叙事视角：{style.get('pov', '第三人称限知')}",
        f"- 笔法：{style.get('prose', '')}",
    ]
    if avoid:
        lines.append("- 避免：" + "；".join(str(item) for item in avoid))
    return "\n".join(lines)


def render_character_full(character: Character, description: str = "") -> str:
    rows: list[tuple[str, str]] = [
        ("姓名", character.name),
        ("身份", character.role),
        ("性别", character.gender),
        ("年龄", character.age),
        ("外貌", character.appearance),
        ("性格", character.personality),
        ("说话方式", character.voice),
        ("目标", character.goal),
        ("恐惧或弱点", character.fear),
        ("秘密（只有你自己知道）", character.secret),
        ("人际关系", character.relationships),
        ("已定稿的神态速写", description),
    ]
    lines = [f"【角色卡：{character.name}】"]
    lines.extend(f"{label}：{value}" for label, value in rows if value)
    return "\n".join(lines)


def render_character_public(character: Character, include_secret: bool = False) -> str:
    rows: list[tuple[str, str]] = [
        ("身份", character.role),
        ("性别", character.gender),
        ("年龄", character.age),
        ("外貌", character.appearance),
        ("性格", character.personality),
        ("说话方式", character.voice),
        ("目标", character.goal),
        ("秘密", character.secret),
        ("人际关系", character.relationships),
        ("聚光权重", f"{character.spotlight:g}"),
    ]
    lines = [f"- {character.name}"]
    lines.extend(f"  {label}：{value}" for label, value in rows if value and (include_secret or label not in ("秘密", "目标", "人际关系")))
    return "\n".join(lines)


def render_short_sketch(character: Character) -> str:
    who = character.role + (f"，{character.gender}" if character.gender else "")
    bits = [f"{character.name}（{who}）"]
    if character.appearance:
        bits.append("可见特征：" + character.appearance[:90])
    if character.voice:
        bits.append("口吻：" + character.voice[:60])
    return "- " + "；".join(bits)


def render_character_review(character: Character) -> str:
    """Compact reviewer-only character brief; relations come from shorthand context."""
    fields = [
        ("身份", character.role), ("性别", character.gender), ("年龄", character.age),
        ("性格", character.personality), ("说话", character.voice), ("目标", character.goal),
        ("恐惧", character.fear), ("秘密边界", character.secret),
    ]
    return f"[{character.name}] " + "｜".join(f"{label}:{value}" for label, value in fields if value)


def _messages(system: str, user: str) -> list[dict[str, str]]:
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def build_description_messages(
    project: Project, character: Character, generation: dict[str, Any]
) -> list[dict[str, str]]:
    system = (
        "你是一位擅长人物速写的中文小说家，文字精准、克制、有画面感、不落俗套。"
        "你只输出最终的角色描写，不解释、不列提纲、不写前言后语。"
    )
    user = "\n\n".join(
        [
            render_world_bible(project),
            render_style(project),
            render_character_full(character),
            "\n".join(
                [
                    f"【任务】请为角色「{character.name}」写一段约 {generation['description_chars']} 字的肖像与神态速写，供小说创作时参考。",
                    "【要求】",
                    "1. 只从角色卡已有的信息里挑选细节：外貌、穿着、体态、标志性习惯、说话时的神情。不得新增角色卡没有的道具、嗜好、往事、伤病或人际关系（例如卡上没有写，就不要写抽烟、纹身、旧恋人）。",
                    "2. 把性格和说话方式转成可见的神态与动作，不要直接解释心理；忠实于角色卡，不直接揭穿秘密，可以用一个细节暗示。",
                    "3. 只写这个人物此刻给人的印象，不写完整故事，不写其他人物，不要对白，不要分点、不要标题、不要复述字段名，不要提“设定”“角色卡”“秘密”这些词。",
                    "4. 严格使用角色卡标明的性别和人称代词，不要写错性别；不要编造角色卡以外的情节或身份。",
                    f"5. 控制在约 {generation['description_chars']} 个汉字，最多不超过 {int(generation['description_chars'] * 1.6)} 字。只输出这段描写本身，不要加引号，不要以角色名字作标题。",
                ]
            ),
        ]
    )
    return _messages(system, user)


def build_director_messages(
    project: Project,
    characters: list[Character],
    cast: list[Character],
    history: str,
    category: str,
    event: str,
    outcome: dict[str, Any],
    user_note: str,
    generation: dict[str, Any],
    fork_context: dict[str, Any] | None = None,
    relation_directives: str = "",
    terrain_context: str = "",
    shorthand_context: str = "",
    allow_cast_selection: bool = False,
) -> list[dict[str, str]]:
    count = generation["options_count"]
    max_actors = max(1, int(generation.get("actors_per_round") or 2))
    system = (
        "你是一位经验丰富的中文长篇小说导演，擅长设计有张力、可落地、彼此不同的情节走向。"
        "你只做导演构思，不写正文，也不代替角色完成整章。"
        + (" 现在是同一章内的“剧情分叉续写”，不是新章节。" if fork_context else "")
    )
    cast_line = "、".join(f"{item.name}（{item.role}）" for item in cast)
    cast_names = "、".join(item.name for item in cast)
    cast_profiles = "\n".join(render_character_public(item, include_secret=True) for item in cast)
    if fork_context:
        number = fork_context["number"]
        current_chars = fork_context["current_chars"]
        target_chars = fork_context["target_chars"]
        task = (
            f"【任务与出镜名单——最优先的硬约束】\n"
            f"第 {number} 章目前只写了 {current_chars} 字，尚未达到 {target_chars} 字。"
            f"本次不是新章节，而是在第 {number} 章内做一次“剧情分叉续写”：请设计 {count} 个具体、彼此不同、能自然接续本章现有正文结尾的走向，"
            f"它们会作为同一章内的剧情分叉继续写进第 {number} 章，不是下一章。"
            f"本章只有这些角色可以出场、说话、行动和做出决定：{cast_names}。"
            "名单外的任何角色都不得在你的走向里出场、发言或采取行动；即使事件卡提到了他们，也只能把相关内容作为已经发生的背景、传闻或物证，交给在场的出镜角色去面对。不要写“某人突然出现”把名单外角色拉进现场。"
        )
    elif allow_cast_selection:
        task = (
            "【导演选角与出场顺序——最优先】\n"
            f"你是本章导演，先亲自决定本章出场人物：从下方【全部候选人物】中选 1 到 {max_actors} 位（不得重复、不得选候选外的角色）。"
            "如果事件卡点名了某个角色，必须选入。\n"
            "然后按实际登场先后输出【人物出场顺序表】；顺序就是本章演员入戏与说话的顺序，第一个先登场。"
            "再为下一章设计剧情走向：走向中的行动者只能是你在出场顺序表里选中的角色，绝不能使用未选中的人。"
            "【骰选参考】里的出镜角色只是兜底参考：只有你的出场顺序表缺失或不合法时，系统才会采用骰选名单。"
        )
    else:
        task = (
            f"【任务与出镜名单——最优先的硬约束】\n请为下一章设计 {count} 个具体、彼此不同的剧情走向，供作者用骰子抽取一个。"
            f"本章只有这些角色可以出场、说话、行动和做出决定：{cast_names}。"
            "名单外的任何角色都不得在你的走向里出场、发言或采取行动；即使事件卡提到了他们，也只能把相关内容作为已经发生的背景、传闻或物证，交给在场的出镜角色去面对。不要写“某人突然出现”把名单外角色拉进现场。"
        )
    if fork_context:
        requirements = [
            "【写作要求】",
            "1. 每个走向都必须紧接本章现有正文的最后局面，把事件卡和结局骰的后果继续推进下去；不得重复、复述或总结已经在正文里发生的动作、台词与信息，不要另起新章，不要写全章总结。",
            f"2. 每个走向的主要行动者只能是 {cast_names}；不要改变出镜名单，不要凭空加入其他角色。",
            f"3. 每个走向用 1 到 2 句话写清：谁采取什么具体行动、冲突或阻力落在哪里、留下什么后果或悬念；整行不超过 55 个汉字。",
            "4. 各走向之间要有明显差异：分别侧重正面交锋、暗中调查、关系试探、冒险行动、以退为进等不同策略，不要只换措辞。",
            f"5. 尊重世界规则和角色设定；不新增重要设定，不解决所有悬念，作者指示优先。只写第 {fork_context['number']} 章接下来的这一段，不要写后续章节提纲，不要替旁白写正文。",
            f"【输出格式】只输出 {count} 行带编号的走向，每行以“1. ”这样的格式开头，不要标题、不要解释、不要空话。",
        ]
    elif allow_cast_selection:
        requirements = [
            "【写作要求】",
            f"0. 先选角：只能从【全部候选人物】中选 1 到 {max_actors} 位，每人最多一次；事件卡点名的角色必须选入。不要照抄骰选参考，除非你确实想让这些角色出场。",
            "1. 紧接着输出【人物出场顺序表】，每行“序号. 角色名｜出场时机/作用（不超过20字）”。列出且只列出你选中的角色；先后顺序决定演员入戏顺序。",
            "2. 每个走向都必须把事件卡和结局骰的后果当作本章核心事件来展开，不能绕开、淡化或改成别的事件。",
            "3. 每个走向的主要行动者只能是你选中的角色；不得让未选中的人出场、发言、行动或做出决定。",
            f"4. 每个走向用 1 到 2 句话写清：谁采取什么具体行动、冲突或阻力落在哪里、留下什么后果或悬念；整行不超过 55 个汉字；共给 {count} 个编号走向，彼此策略不同。",
            "5. 尊重世界规则和角色设定；不新增重要设定，不解决所有悬念，作者指示优先。只写这一章，不写后续总结，不替旁白写正文。",
            "【输出格式】严格按以下顺序：先「【人物出场顺序表】」与表行，再「【剧情走向】」与编号走向。不要输出选角解释或空话。",
        ]
    else:
        requirements = [
            "【写作要求】",
            f"0. 你是本章导演，先根据事件卡、结局骰和出镜名单排出本章的「人物出场顺序表」。只能用这些出镜角色：{cast_names}；每人恰好列出一次，顺序就是演员入戏与登场的先后。每行写清顺序号、角色名、以及一句不超过20字的出场时机/作用。",
            "1. 每个走向都必须把事件卡和结局骰的后果当作本章核心事件来展开，不能绕开、淡化或改成别的事件。",
            f"2. 每个走向的主要行动者只能是 {cast_names}；不要改变出镜名单，不要凭空加入其他角色。",
            f"3. 每个走向用 1 到 2 句话写清：谁采取什么具体行动、冲突或阻力落在哪里、留下什么后果或悬念；整行不超过 55 个汉字。",
            "4. 各走向之间要有明显差异：分别侧重正面交锋、暗中调查、关系试探、冒险行动、以退为进等不同策略，不要只换措辞。",
            "5. 尊重世界规则和角色设定；不新增重要设定，不解决所有悬念，作者指示优先。只写这一章要发生的事，不要写后续总结，不要替旁白写正文。",
            "【输出格式】先输出标题行「【人物出场顺序表】」，下面每行“序号. 角色名｜出场时机/作用”；再另起一行输出「【剧情走向】」，下面只输出 "
            f"{count} 行带编号的走向，每行以“1. ”这样的格式开头。不要解释、不要空话。",
        ]
    candidates = ""
    if allow_cast_selection and not fork_context:
        candidates = "【全部候选人物（可从中选择本轮出场）】\n" + "\n".join(
            f"- {item.name}（{item.role}；聚光权重 {item.spotlight:g}）：{item.personality[:64]}"
            for item in characters
        )
    user_parts = [
        task,
        render_world_bible(project),
        render_style(project),
        ("【前情与本章现有正文】\n" if fork_context else "【前情与最近正文】\n") + history,
    ]
    if allow_cast_selection and not fork_context:
        user_parts.append("【本章已抽出的随机结果——事件与结局必须作为剧情核心】\n"
                          f"- 事件卡[{category}]：{event}\n"
                          f"- 结局骰：1d6={outcome['roll']} → {outcome['name']}：{outcome['description']}\n"
                          f"- 出镜角色（按入戏顺序）：{cast_line}\n"
                          "（上面这一行是骰选兜底参考，不是最终名单；若你给出有效的【人物出场顺序表】，以你的选角为准。）")
        user_parts.append(candidates)
    else:
        user_parts.append("\n".join([
            "【本章已抽出的随机结果——必须作为剧情核心，不得忽略或改写】",
            f"- 出镜角色（按入戏顺序）：{cast_line}",
            f"- 事件卡[{category}]：{event}",
            f"- 结局骰：1d6={outcome['roll']} → {outcome['name']}：{outcome['description']}",
        ]))
    user_parts.extend([
        f"【本轮出镜角色资料】\n{cast_profiles}",
        "【作者本轮额外指示】\n" + (user_note if user_note else "无。"),
        relation_directives,
        terrain_context,
        shorthand_context,
        "\n".join(requirements),
    ])
    user = "\n\n".join(user_parts)
    return _messages(system, user)


def build_actor_messages(
    project: Project,
    character: Character,
    others: list[Character],
    cast: list[Character],
    history: str,
    category: str,
    event: str,
    outcome: dict[str, Any],
    direction: str,
    prior_dialogue: list[dict[str, str]],
    user_note: str,
    generation: dict[str, Any],
    memories: list[dict[str, Any]] | None = None,
    fork_context: dict[str, Any] | None = None,
    relation_directives: str = "",
    terrain_context: str = "",
    shorthand_context: str = "",
) -> list[dict[str, str]]:
    name = character.name
    cast_names = "、".join(item.name for item in cast)
    onstage = "\n".join(
        f"- {item.name}：{item.role}" for item in others if item.name in {c.name for c in cast} and item.name != name
    )
    system = (
        f"你是长篇小说《{project.title}》中的角色「{name}」。从现在起你只以这个角色的身份思考、说话和行动。"
        "你不是AI助手，不解释规则，不总结，不跳出角色。"
        f"你只输出「{name}」在本轮中的台词、动作、神态和心理，绝不替其他角色说话或做决定，"
        "不写旁白或章节标题，不提及“随机”“骰子”“选项”“扮演”“提示词”等词。"
    )
    if prior_dialogue:
        prior = "\n\n".join(f"【{line['character']}刚刚的行动与台词】\n{line['text']}" for line in prior_dialogue)
    elif fork_context:
        prior = "（这是剧情分叉续写的开头，还没有人行动。请接住本章现有正文的结尾继续，不要重复已经发生的动作或台词。）"
    else:
        prior = "（本轮还没有人行动。你是第一个回应这一局面的人。）"
    seat = next((index + 1 for index, item in enumerate(cast) if item.name == name), 1)
    parts = [
            f"【本轮同场角色（只有这些人和你一起在场）】\n" + (onstage or "（只有你一个人在场）"),
            render_world_bible(project),
            render_style(project),
            render_character_full(character),
            "【前情与最近正文】\n" + history,
    ]
    if memories:
        lines = "\n".join(
            f"- 第 {item['chapter']} 章旧事：{item['text']}" for item in memories if item.get("text")
        )
        if lines:
            parts.append(
                "【你记得的往事（长期记忆检索：这些是你亲身经历或亲眼见过的旧事，可在合适时自然想起或引用，不必全部说出）】\n"
                + lines
            )
    parts.extend(
        [
            "\n".join(
                [
                    "【本轮正在发生的剧情】",
                    f"- 事件卡[{category}]：{event}",
                    f"- 结局骰：1d6={outcome['roll']} → {outcome['name']}：{outcome['description']}",
                    f"- 导演定下的本轮走向（必须遵循）：{direction}",
                    "- 出镜角色与入戏顺序：" + "、".join(item.name for item in cast),
                    f"- 你是第 {seat} 位入戏的角色。",
                ]
            ),
            "【本轮此前已经发生的表演】\n" + prior,
            "【作者给这一轮的指示】\n" + (user_note if user_note else "无。"),
            relation_directives,
            terrain_context,
            shorthand_context,
            (
                f"【剧情分叉续写说明】第 {fork_context['number']} 章已写 {fork_context['current_chars']} 字，尚未达到 {fork_context['target_chars']} 字。"
                f"本轮不是新章节，而是同一章内的第 {fork_context['fork_index']} 次剧情分叉续写；请接着本章现有正文的结尾和上面导演定下的本轮走向继续表演，"
                "不要重复已经发生的动作、台词或信息，不要另起章节，不要做全章收束或总结，不要提到“分叉”“骰子”“字数”“目标”等幕后词。"
                if fork_context
                else ""
            ),
            "\n".join(
                [
                    f"【现在轮到你——{name}】",
                    f"请以第一人称只写「{name}」在这一轮里的言行，约 {generation['dialogue_per_actor']} 个汉字，最多不超过 {generation['dialogue_per_actor'] + 50} 字：",
                    "1. 紧扣事件卡、结局骰的后果和导演走向，做出专属于你这个人物的具体反应；你的秘密、目标、脾气和说话习惯要通过台词和动作自然露出。",
                    "2. 若前面已有别人行动，先接住对方的话或动作，再推进你自己的意图；不要复述对方已经演过的内容。",
                    "3. 只写你自己的台词、动作、神态和感受。不要替别人说话，不要描写别人的外貌、内心或大段动作，也不要替别人宣布重大决定。",
                    f"4. 本轮现场只有这些角色：{cast_names}。不要让任何名单外的人突然出现、插话或替你解围；事件卡中提到的其他人只当作背景。",
                    "5. 台词用引号标出，动作、神态自然穿插。不要用角色卡的整段外貌描写开篇，不要写自我介绍，不要加姓名标签或标题。写两到四句话就停笔，不要重复同一个动作或同一句话。",
                ]
            ),
        ]
    )
    parts = [part for part in parts if part]
    user = "\n\n".join(parts)
    return _messages(system, user)


def build_narrator_messages(
    project: Project,
    characters: list[Character],
    history: str,
    category: str,
    event: str,
    outcome: dict[str, Any],
    direction: str,
    cast: list[Character],
    dialogue: list[dict[str, str]],
    user_note: str,
    generation: dict[str, Any],
    fork_context: dict[str, Any] | None = None,
    relation_directives: str = "",
    terrain_context: str = "",
    shorthand_context: str = "",
) -> list[dict[str, str]]:
    style = project.style
    avoid = "；".join(str(item) for item in (style.get("avoid") or []))
    system = (
        f"你是长篇小说《{project.title}》的叙事者。你的文字{style.get('prose', '克制、具体、有画面感')}。"
        "你只负责把本章的随机事件、导演走向和角色排练写成正式的章节正文，"
        "不解释过程，不评论人物，不总结写作方法，不提骰子、随机、选项、AI、提示词等任何幕后词汇。"
    )
    sketches = "\n".join(render_short_sketch(item) for item in cast)
    performance = "\n\n".join(f"【{line['character']}的表演素材】\n{line['text']}" for line in dialogue)
    words = fork_context["target_words"] if fork_context else generation["words_per_round"]
    cast_names = "、".join(item.name for item in cast)
    bridge = (
        "严格衔接本章现有正文的结尾和人物已经知道的信息，不得与前文矛盾"
        if fork_context
        else "严格衔接上一章结尾和人物已经知道的信息，不得与前文矛盾"
    )
    fork_note = ""
    if fork_context:
        fork_note = (
            f"【剧情分叉续写说明】第 {fork_context['number']} 章目前已写 {fork_context['current_chars']} 字，尚未达到 {fork_context['target_chars']} 字。"
            f"本次是同一章内的第 {fork_context['fork_index']} 次剧情分叉续写，只续写这次分叉新增的正文，"
            "必须紧接本章现有正文的结尾继续推进，不要重复、复述或总结已有正文，不要另起新章节，不要写“第几章”标题。"
            "结尾先不要收束全章，给之后的续写留下空间；只有当剩余字数已经很少时才自然收束。"
        )
    user = "\n\n".join(
        [
            render_world_bible(project),
            render_style(project),
            "【在场人物（仅作设定参考，不要照抄句子）】\n" + sketches,
            "【前情与最近正文】\n" + history,
            "\n".join(
                [
                    "【本章随机结果与导演走向——不可更改】",
                    f"- 事件卡[{category}]：{event}",
                    f"- 结局骰：1d6={outcome['roll']} → {outcome['name']}：{outcome['description']}",
                    f"- 本轮走向：{direction}",
                    "- 出镜角色：" + "、".join(item.name for item in cast),
                ]
            ),
            f"【出镜名单——最优先的硬约束】本章只有 {cast_names} 可以在正文里直接出场、说话、行动。"
            "名单外角色最多只能作为被提及的背景、传闻、物证或已经发生过的事，绝不能安排他们突然出现在现场、发言或直接影响现场。",
            "【角色们的即兴表演（供你提炼、润色、落笔，不必逐字照抄）】\n" + performance,
            "【作者给这一轮的指示】\n" + (user_note if user_note else "无。"),
            fork_note,
            relation_directives,
            terrain_context,
            shorthand_context,
            "\n".join(
                [
                    f"【任务】请把以上素材写成正式章节正文。",
                    "【写作要求】",
                    "1. 直接输出正文，不要标题、不要“第几章”、不要任何解释、不要字数统计、不要用 Markdown。",
                    f"2. 严格遵守{style.get('pov', '第三人称限知')}视角；{bridge}。"
                    "角色表演素材用的是第一人称“我”，你必须全部改写成第三人称，用角色名字或适当的代词指代；叙述者绝不能自称“我”。",
                    "3. 以具体的场景动作或一句对话直接开篇。不要用“某人穿着什么衣服、长相如何”的整段外貌介绍开篇，不要照抄在场人物设定或表演素材里的整段原句。",
                    "4. 必须让事件卡在正文中清楚地发生，并让结局骰的后果被读者看见；若角色表演与随机结果或导演走向冲突，以随机结果和导演走向为准，调整表演细节。",
                    "5. 只让出镜名单里的角色出场和说话，不要让名单外的人突然出现。把关键台词自然融入对话，保留角色口吻，但可以压缩删去重复的句子；可润色词句，不改变关键台词的意思，不替角色做超出导演走向的重大决定。",
                    "6. 同一个动作、同一句话、同一信息至多写一次；删掉“继续寻找蛛丝马迹”这类空泛重复的句子，每段都要有新的动作、信息或情绪变化。至少用一两处具体的动作、神态或声音细节落到在场角色身上，让角色可感。",
                    "7. 不直接揭示尚未被发现的秘密，不引入超过一个新设定。结尾要落在一个具体的动作、画面或一句台词上，不要用“他下定决心”“他走向新阶段”这类总结句收尾。",
                    f"8. 语言：现代中文，避免：{avoid or '陈词滥调'}。",
                    f"【篇幅】约 {words} 个汉字，最多不超过 {int(words * 1.25)} 字；写满后自然收束，宁短勿长。",
                    "现在直接开始写正文：",
                ]
            ),
        ]
    )
    return _messages(system, user)


def build_reviewer_messages(
    project: Project,
    cast: list[Character],
    *,
    stage: str,
    direction: str,
    category: str,
    event: str,
    outcome: dict[str, Any],
    draft: str,
    character: Character | None = None,
    prior_dialogue: list[dict[str, str]] | None = None,
    shorthand_context: str = "",
) -> list[dict[str, str]]:
    """Prompt for the independent reviewer model (actor performance or final prose)."""
    cast_names = "、".join(item.name for item in cast)
    system = (
        "你是 Spinning Mist 的独立演出审查员。你不属于导演、演员或旁白，不续写故事，只对给定草稿做严格验收。"
        "你必须只输出一个合法 JSON 对象，不要 Markdown 代码块，不要输出推理过程或额外文字。"
        "判定依据只有本轮导演走向、事件卡、结局骰、同场名单、角色设定以及已发生的同场表演。"
        "允许合理的个人化发挥、留白和只完成走向中属于自己的一部分，不能把「没有逐字复述」当成违规。"
    )
    rules = (
        "严格检查：\n"
        "1. direction：草稿是否正面执行导演本轮走向的核心行动、目标或冲突；明显无视、反向执行、擅自改成另一件事或直接收束全章，判重大违规。\n"
        "2. outcome：是否否定、绕开或擅自抹去事件卡与结局骰指定的后果。\n"
        "3. boundary：是否让未入场的名单外角色直接出现、发言、行动或直接影响现场。\n"
        "4. role：演员是否替其他角色说话、行动、宣布重大决定、写别人的内心；是否写旁白/标题、出戏、自称模型或提到骰子/选项/提示词/选项编号等幕后词。\n"
        "5. character：是否明显违背该角色自己的性格、说话方式、秘密边界或世界规则。符合角色的试探、讽刺、情绪反应不因语气强硬而判错。\n"
        "6. continuity：是否与紧邻的前文或同场其他演员刚发生的动作、台词矛盾，或把别人的秘密当作已知信息。\n"
        "轻微措辞、篇幅略长、可继续打磨但不能实质破坏导演走向的问题记为 minor，不阻止通过。\n"
    )
    if stage == "actor":
        own = render_character_review(character) if character is not None else ""
        previous = "\n\n".join(
            f"【{line.get('character')}刚刚的表演】\n{line.get('text')}" for line in (prior_dialogue or [])
        ) or "（这是本轮第一位入戏者，之前没有同场表演。）"
        task = (
            f"【审查对象】演员「{character.name if character is not None else ''}」本轮的表演草稿。\n"
            "审查标准：只要该演员以本人身份积极回应导演走向、没有严重越界即可通过。不要把整条导演走向要求成必须由这一位演员单独完成。\n"
        )
        materials = "\n\n".join([
            task,
            "【导演本轮定下的走向（最高依据）】\n" + direction,
            f"【事件卡】[{category}] {event}\n【结局骰】1d6={outcome.get('roll')} → {outcome.get('name')}：{outcome.get('description')}",
            "【出镜名单与入戏顺序】\n" + " → ".join(item.name for item in cast),
            shorthand_context or "（本轮没有额外速记上下文）",
            "【该演员的审查卡（关系速记见上）】\n" + own,
            "【此前同场已发生的表演】\n" + previous,
            "【待审查草稿】\n" + draft,
        ])
    else:
        performances = "\n\n".join(f"【{line.get('character')}】\n{line.get('text')}" for line in (prior_dialogue or []))
        task = (
            "【审查对象】旁白最终正文草稿（不是单个演员的台词）。\n"
            "审查标准：事件、结局与导演走向必须作为正文实际发生；如果演员素材与导演走向或事件、结局冲突，旁白应服从它们并在正文中修正。"
            "检查最终文本是否让名单外角色直接出场、是否明确违背导演核心走向、是否出现幕后词或章节标题、是否把明显违规表演当作事实保留。"
            "正常润色、压缩、合并台词不算违规。\n"
        )
        materials = "\n\n".join([
            task,
            "【导演本轮定下的走向（最高依据）】\n" + direction,
            f"【事件卡】[{category}] {event}\n【结局骰】1d6={outcome.get('roll')} → {outcome.get('name')}：{outcome.get('description')}",
            "【出镜名单与入戏顺序】\n" + " → ".join(item.name for item in cast),
            shorthand_context or "（本轮没有额外速记上下文）",
            "【本轮演员表演（供核对，不要求全部照抄）】\n" + performances,
            "【待审查旁白草稿】\n" + draft,
        ])
    schema = (
        "【输出格式】只输出如下结构的 JSON 对象（不要代码块标记）：\n"
        '{"pass": true, "score": 95, "summary": "一句话结论", "violations": []}\n'
        "不通过时：\n"
        '{"pass": false, "score": 40, "summary": "一句话结论", "violations": ['
        '{"code": "direction_ignored|direction_contradicted|event_outcome_violated|other_character_controlled|outsider_entered|role_break|setting_violated|continuity_violated|other",'
        ' "severity": "major|minor", "quote": "草稿原句（最多50字）", "reason": "为什么违规", "fix": "具体怎么改"}]}\n'
        "pass 必须是 JSON 布尔值；有 major 违规必须 pass=false。没有发现问题则 pass=true、violations=[]。score 为 0–100 整数。"
    )
    return _messages(system, materials + "\n\n" + rules + "\n" + schema)


def build_summary_messages(
    project: Project,
    old_summary: str,
    round_record: dict[str, Any],
    generation: dict[str, Any],
) -> list[dict[str, str]]:
    system = (
        "你是一部小说的前情记录员，只做客观、紧凑的剧情摘要。"
        "你只输出摘要正文，不评论，不写正文，不加标题、列表或解释。"
    )
    user = "\n\n".join(
        [
            f"作品：《{project.title}》",
            "【已有前情提要】\n" + (old_summary.strip() or "（无）"),
            "\n".join(
                [
                    f"【新增章节】第 {round_record['number']} 章",
                    f"事件卡：{round_record['event']['text']}",
                    f"结局：{round_record['outcome']['name']}——{round_record['outcome']['description']}",
                    "正文：",
                    round_record["prose"],
                ]
            ),
            "\n".join(
                [
                    f"【任务】把已有前情提要与新增章节合并，压缩成一段不超过 {generation['summary_max_chars']} 个汉字的前情提要。",
                    "【要求】按时间顺序；只保留主线进展、人物目标与关系变化、秘密与线索、关键物品和未解决的冲突；"
                    "人物名和事实必须来自原文；用简洁的陈述句，不评论、不抒情。只输出摘要正文。",
                ]
            ),
        ]
    )
    return _messages(system, user)


def build_relations_messages(
    project: Project,
    characters: list[Character],
    relations: list[dict[str, Any]],
    record: dict[str, Any],
    max_delta: int,
) -> list[dict[str, str]]:
    system = (
        "你是严谨的人物关系分析师，只根据正文中实际发生过的互动做判断。"
        "你只输出一个合法的 JSON 对象，不要 Markdown 代码块，不要解释。"
    )
    relation_lines = "\n".join(
        f"- {row['a']}|{row['b']}：trust={row['trust']}, affinity={row['affinity']}, tension={row['tension']}"
        + (f"；备注：{row['note']}" if row.get("note") else "")
        for row in relations
    )
    user = "\n\n".join(
        [
            f"作品：《{project.title}》",
            "人物：" + "、".join(f"{c.name}（{c.role}）" for c in characters),
            "【当前人物关系数值】三项范围都是 -100 到 100：trust=信任，affinity=好感/亲近，tension=张力/对抗。\n" + relation_lines,
            "\n".join(
                [
                    f"【第 {record['number']} 章】",
                    f"出镜角色：{'、'.join(record.get('cast', []))}",
                    f"事件卡：{record['event']['text']}",
                    f"结局：{record['outcome']['name']}——{record['outcome']['description']}",
                    "正文：",
                    record["prose"],
                ]
            ),
            "\n".join(
                [
                    f"【任务】根据正文中实际发生的互动，为每一对人物给出关系变化量 delta（整数，范围 -{max_delta} 到 +{max_delta}）。",
                    "没有互动或没有明显变化的角色对可以省略；不要臆测正文以外的发展，也不要因为人物独白就大幅改变数值。",
                    "只输出一个 JSON 对象，键必须是上面出现的角色对（例如 \"林雾|沈砚\"），值包含 trust、affinity、tension、reason；没有变化就输出 {}。",
                    '示例：{"林雾|沈砚":{"trust":-3,"affinity":0,"tension":6,"reason":"沈砚回避关键问题，林雾更加戒备"}}',
                ]
            ),
        ]
    )
    return _messages(system, user)
