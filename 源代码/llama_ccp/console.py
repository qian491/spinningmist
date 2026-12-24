"""Command parsing/helpers for the in-app Spinning Mist console (v0.6.0).

The console lets the author modify project configuration files through small,
explicit commands (get/set on world / characters / relations / settings) and
run the normal novel generation pipeline.  No shell is exposed: only these
whitelisted operations are available.
"""

from __future__ import annotations

import json
import re
from typing import Any

CONSOLE_FILES = {
    "world": "world.json",
    "characters": "characters.json",
    "relations": "relations.json",
    "settings": "settings.json",
}
FILE_TO_KEY = {value: key for key, value in CONSOLE_FILES.items()}

HELP_LINES = [
    "Spinning Mist 控制台 · 修改设定 / 运行小说生成",
    "",
    "  help                         显示本帮助",
    "  quick / ls                   常用设定速览（别名、当前值、角色/关系一览）",
    "  ls <范围>                    列出现有字段/当前值：ls world · ls characters · ls characters[0]",
    "                                 ls relations · ls settings · ls settings.generation",
    "  status                       当前项目进度、章节、模型与生成状态",
    "  projects                     列出项目",
    "  open <项目目录>              切换当前项目，例如 open spinning_mist_01",
    "  get <路径>                   读取设定：get world.title · get settings · get characters[L]",
    "  set <路径> <值>              修改并校验保存设定（仅 world / characters / relations / settings）：",
    "                                 set world.title \"Spinning Mist 08 · 新章\"",
    "                                 set world.premise 一句新的简介",
    "                                 set settings.generation.chapter_target_chars 2500",
    "                                 set settings.features.memory false",
    "                                 set characters[0].role 主角 · set characters[L].role 主角",
    "  set character <缩写/名字> <字段> <值>   按角色改：set character L role 领航员（也接受全名 林雾）",
    "  set relation <A> <B> <字段> <值>   按关系对改：set relation L S tension 72（也接受全名）",
    "  get character <缩写/名字>    查看角色 · get relation <A> <B> 查看关系对",
    "  get target / set target 2500 等常用别名见 quick；Tab 会按当前项目动态补全路径",
    "  generate [导演指示]          运行小说生成（未满目标字时自动剧情分叉，否则开启新章）",
    "  run [导演指示]               generate 的别名",
    "  export [md|txt]              导出当前项目",
    "  clear / cls                  清空控制台",
    "",
    "值的写法：字符串可加双引号（含空格时建议加引号）；数字、true/false、null 以及 JSON 数组/对象会按 JSON 解析。",
    "控制台只能修改四个设定文件；不能修改 state.json、novel.md 等进度/正文文件（正文请用“编辑正文”）。",
    "修改会经过与“设定编辑器”相同的校验；正在运行的生成任务继续使用开始时的设定，下一次生成使用新设定。",
    "人名缩写表：每个作品的速记表（shorthand.json / settings.shorthand 规则）自动生成 L / S / G / B 等缩写。",
    "控制台人名默认用缩写：先 ls characters 看对照，如 set character L role 领航员、set relation L S tension 72；也接受全名。",
    "命令历史 ↑/↓，Tab 补全命令。",
]

COMMAND_NAMES = ["help", "status", "projects", "open", "get", "set", "generate", "run", "export", "clear", "cls"]

# 常用字段的短别名：set target 2500 === set settings.generation.chapter_target_chars 2500
QUICK_ALIASES: dict[str, str] = {
    "title": "world.title",
    "书名": "world.title",
    "premise": "world.premise",
    "简介": "world.premise",
    "tone": "world.tone",
    "基调": "world.tone",
    "era": "world.era",
    "时代": "world.era",
    "style": "world.style",
    "文风": "world.style",
    "target": "settings.generation.chapter_target_chars",
    "target_chars": "settings.generation.chapter_target_chars",
    "目标字数": "settings.generation.chapter_target_chars",
    "words": "settings.generation.words_per_round",
    "每轮字数": "settings.generation.words_per_round",
    "options": "settings.generation.options_count",
    "候选分支": "settings.generation.options_count",
    "actors": "settings.generation.actors_per_round",
    "出镜角色": "settings.generation.actors_per_round",
    "history": "settings.generation.history_chars",
    "历史字数": "settings.generation.history_chars",
    "temperature": "settings.llm.temperature",
    "temp": "settings.llm.temperature",
    "温度": "settings.llm.temperature",
    "memory": "settings.features.memory",
    "记忆": "settings.features.memory",
    "relations": "settings.features.relations",
    "关系评估": "settings.features.relations",
}

# 常用字段说明/范围提示（ls / quick 展示，以及校验报错前后帮助用户理解）
FIELD_HINTS: dict[str, str] = {
    "world.title": "书名（1–80 字）；修改会同步世界/速记/导出/项目库标题",
    "world.premise": "一句话简介 / 故事钩子",
    "world.tone": "整体基调与文风",
    "world.era": "时代与世界背景",
    "world.setting": "故事舞台 / 地点设定",
    "world.style": "叙事风格要求",
    "settings.generation.chapter_target_chars": "每章目标字数（50–50000）；未满时下次生成自动剧情分叉",
    "settings.generation.words_per_round": "每次生成的正文目标字数",
    "settings.generation.options_count": "每轮候选分支数",
    "settings.generation.actors_per_round": "每轮出镜角色数",
    "settings.generation.history_chars": "注入提示词的历史正文字数",
    "settings.features.memory": "长期记忆开关（true / false）；off 可关",
    "settings.features.relations": "关系数值评估开关（true / false）",
    "settings.llm.temperature": "生成温度（0–2；越高越发散）",
    "settings.llm.top_p": "核采样 top_p（0–1）",
    "settings.llm.max_tokens.director": "导演单次最大 token",
    "settings.llm.max_tokens.actor": "演员单次最大 token",
    "settings.llm.max_tokens.narrator": "旁白单次最大 token",
    "settings.embedding.enabled": "向量/嵌入模型开关（true / false）",
    "settings.embedding.pooling": "向量池化方式：cls / mean / last / rank / none",
    "settings.embedding.ctx_size": "向量模型上下文（128–131072）",
    "settings.shorthand.name_abbreviation_rule": "人名缩写表规则（与速记表同步；每个作品自动创建）",
    "settings.shorthand.name_abbreviation_source": "人名缩写表来源：shorthand.json（速记表）",
    "settings.shorthand.use_name_abbreviations_in_console": "控制台人名是否使用速记表缩写（true / false）",
}

CHARACTER_FIELD_HINTS: dict[str, str] = {
    "name": "角色名字",
    "role": "角色定位 / 身份",
    "gender": "性别",
    "age": "年龄",
    "appearance": "外貌描写",
    "personality": "性格",
    "voice": "说话风格",
    "goal": "目标 / 动机",
    "fear": "恐惧 / 弱点",
    "secret": "秘密",
    "relationships": "与其他人物的关系",
    "spotlight": "聚光/出场提示",
}

RELATION_FIELD_HINTS: dict[str, str] = {
    "trust": "信任值（0–100）",
    "affinity": "好感值（0–100）",
    "tension": "张力值（0–100）",
    "note": "关系备注",
}
PATH_COMPLETIONS = [
    "world.title", "world.premise", "world.tone", "world.era", "world.setting",
    "characters[0].name", "characters[0].role", "characters[0].personality",
    "settings.generation.chapter_target_chars", "settings.generation.words_per_round",
    "settings.generation.actors_per_round", "settings.generation.options_count",
    "settings.features.memory", "settings.features.relations", "settings.llm.model", "settings.llm.mode",
    "settings.embedding.model", "settings.embedding.model_path", "settings.embedding.ctx_size", "settings.embedding.pooling",
]


class ConsoleError(ValueError):
    """Invalid console syntax/operation; shown to the user as a console error."""


def split_command(line: str) -> tuple[str, str]:
    raw = str(line or "").strip()
    if not raw:
        return "", ""
    match = re.match(r"^(\S+)(?:\s+(.*))?$", raw, re.S)
    if not match:
        return raw, ""
    return match.group(1), (match.group(2) or "").strip()


def strip_quotes(value: str) -> str:
    value = str(value or "").strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        if value[0] == "'":
            return value[1:-1]
        try:
            parsed = json.loads(value)
            if isinstance(parsed, str):
                return parsed
        except Exception:
            pass
        return value[1:-1]
    return value


def parse_value(raw: str) -> Any:
    value = str(raw or "").strip()
    if value == "":
        raise ConsoleError("缺少要设置的值；例如 set world.premise \"新的简介\"")
    if value.startswith("'"):
        if not value.endswith("'") or len(value) < 2:
            raise ConsoleError("单引号字符串没有闭合")
        return value[1:-1].replace("\\'", "'")
    if value.startswith('"'):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError as exc:
            raise ConsoleError("双引号字符串格式错误：" + str(exc)) from exc
        if not isinstance(parsed, str):
            raise ConsoleError("双引号值应该是字符串")
        return parsed
    if value[:1] in ("[", "{"):
        try:
            return json.loads(value)
        except json.JSONDecodeError as exc:
            raise ConsoleError(f"JSON 值格式错误：{exc.msg}") from exc
    lowered = value.lower()
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    if lowered == "null":
        return None
    if re.fullmatch(r"-?\d+", value):
        return int(value)
    if re.fullmatch(r"-?(?:\d+\.\d*|\d*\.\d+)(?:[eE][+-]?\d+)?", value):
        return float(value)
    return value


def _target_match(target: str) -> tuple[str, list[Any]]:
    text = str(target or "").strip()
    if not text:
        raise ConsoleError("缺少文件/字段路径；例如 get world.title 或 set settings.generation.chapter_target_chars 2500")
    if " " in text or "\t" in text:
        raise ConsoleError("路径中不能有空格；用法：set <路径> <值>")
    match = re.match(r"^([A-Za-z_][A-Za-z0-9_]*?)(?:\.json)?(?=$|[.\[])", text)
    if not match:
        raise ConsoleError("路径格式不对；例如 world.title / characters[0].name / settings.generation.chapter_target_chars")
    file_key = match.group(1).lower()
    if file_key not in CONSOLE_FILES:
        allowed = "、".join(CONSOLE_FILES)
        raise ConsoleError(f"控制台只允许访问设定文件（{allowed}）；不能修改 state.json、章节正文等")
    rest = text[match.end():]
    if rest.startswith("."):
        rest = rest[1:]
    tokens: list[Any] = []
    while rest:
        if rest.startswith("["):
            index_match = re.match(r"^\[([^\[\]]+)\]", rest)
            if not index_match:
                raise ConsoleError("方括号格式不对；应为 [0]、[林雾]、[林雾|沈砚] …")
            raw_token = index_match.group(1).strip().strip('"\'')
            if not raw_token:
                raise ConsoleError("方括号内不能为空；应为 [0]、[林雾]、[林雾|沈砚] …")
            tokens.append(int(raw_token) if raw_token.isdigit() else raw_token)
            rest = rest[index_match.end():]
        else:
            key_match = re.match(r"^([^.\[\]]+)", rest)
            if not key_match:
                raise ConsoleError("路径格式不对；请检查点号与方括号")
            key = key_match.group(1)
            tokens.append(int(key) if key.isdigit() else key)
            rest = rest[key_match.end():]
        if rest.startswith("."):
            rest = rest[1:]
        elif rest.startswith("[") or rest == "":
            pass
        else:
            raise ConsoleError("路径格式不对；请检查点号与方括号")
    return CONSOLE_FILES[file_key], tokens


def parse_target(target: str) -> tuple[str, list[Any]]:
    """Return (filename, path tokens) for get/set."""
    return _target_match(target)


def expand_alias(target: str) -> str:
    """Expand a quick alias such as ``target`` / ``目标字数`` to a full path."""
    return QUICK_ALIASES.get(str(target or "").strip().lower(), str(target or "").strip())


def format_target(target: str) -> str:
    _target_match(target)
    return str(target or "").strip()


def resolve_path(data: Any, tokens: list[Any], *, display: Any = None) -> Any:
    current = data
    walked: list[str] = []
    for token in tokens:
        if isinstance(token, int):
            if not isinstance(current, list) or token < 0 or token >= len(current):
                raise ConsoleError("下标越界：" + ".".join(walked or ["root"]) + f"[{token}]")
            current = current[token]
            walked.append(f"[{token}]")
        elif isinstance(current, list):
            index = _list_index(current, token, display=display)
            current = current[index]
            walked.append(f"[{token}]")
        else:
            if not isinstance(current, dict) or token not in current:
                names = "、".join(list(current)[:20]) if isinstance(current, dict) else ""
                hint = f"；可用字段：{names}" if names else ""
                raise ConsoleError("字段不存在：" + ".".join(walked + [str(token)]) + hint)
            current = current[token]
            walked.append(str(token))
    return current


def _list_index(items: list[Any], token: Any, *, display: Any = None) -> int:
    """Resolve a list element by numeric index, character name, or 'A|B' relation pair."""
    if isinstance(token, int):
        if token < 0 or token >= len(items):
            raise ConsoleError(f"下标越界：[{token}]（共 {len(items)} 项）")
        return token
    text = str(token).strip()
    names: list[str] = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        if name:
            label = display(item) if callable(display) else None
            names.append(label or f"[{name}]")
            if name == text:
                return index
        a, b = str(item.get("a") or ""), str(item.get("b") or "")
        if a and b:
            label = display(item) if callable(display) else None
            names.append(label or f"[{a}|{b}]")
            if "|" in text:
                parts = [part.strip() for part in text.split("|", 1)]
                if {parts[0], parts[1]} == {a, b}:
                    return index
            if text in (f"{a}|{b}", f"{b}|{a}"):
                return index
    available = "、".join(names[:16]) if names else "（无命名项）"
    raise ConsoleError(f"找不到「{text}」；可用：{available}")


def set_path(data: Any, tokens: list[Any], value: Any, *, allow_create: bool = False, display: Any = None) -> None:
    if not tokens:
        raise ConsoleError("set 需要具体字段路径，例如 set world.title \"新书名\"")
    current = data
    for index, token in enumerate(tokens[:-1]):
        next_token = tokens[index + 1]
        if isinstance(token, int):
            if not isinstance(current, list) or token < 0 or token >= len(current):
                raise ConsoleError("下标越界，无法设置")
            current = current[token]
        elif isinstance(current, list):
            current = current[_list_index(current, token, display=display)]
        else:
            if not isinstance(current, dict):
                raise ConsoleError("路径上一级不是对象，无法设置")
            if token not in current:
                if not allow_create:
                    raise ConsoleError(f"字段不存在：{token}（暂不支持在控制台新增字段；可编辑对应 JSON 文件）")
                current[token] = [] if isinstance(next_token, int) else {}
            current = current[token]
    last = tokens[-1]
    if isinstance(last, int):
        if not isinstance(current, list) or last < 0 or last >= len(current):
            raise ConsoleError("下标越界，无法设置")
        current[last] = value
    elif isinstance(current, list):
        current[_list_index(current, last, display=display)] = value
    else:
        if not isinstance(current, dict):
            raise ConsoleError("路径上一级不是对象，无法设置")
        if last not in current:
            if not allow_create:
                raise ConsoleError(f"字段不存在：{last}（暂不支持在控制台新增字段；可编辑对应 JSON 文件）")
        current[last] = value


def format_value(value: Any) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


def format_set_value(value: Any) -> str:
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    return json.dumps(value, ensure_ascii=False)
