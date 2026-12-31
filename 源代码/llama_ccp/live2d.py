"""Card-driven procedural 2.5D character puppets ("Live2D Lite").

Spinning Mist uses this module to materialise a layered vector character for
every character card *before* the first chapter exists.  The result is an
in-app Live2D-style rig: layered hair / body / face / accessories, a JSON motion
contract for the Canvas/DOM player, and a complete SVG fallback.

This is intentionally self-contained (no Cubism runtime, model download or
network service).  Visual traits are inferred deterministically from the card's
own fields, so editing a hair colour, outfit or iconic prop in ``character.json``
regenerates the same named character rather than inventing a random new face.
"""
from __future__ import annotations

import hashlib
import html
import json
import os
import re
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import CHARACTER_CARD_FILENAME, list_character_card_paths, load_character_card_payloads, read_json

ENGINE = "spinning-mist-live2d-lite-v1"
LIVE2D_DIR = "live2d"
LIVE2D_HD_DIR = "live2d_hd"
INDEX_FILE = "index.json"
MODEL_FILE = "model.json"
SVG_FILE = "character.svg"
HD_MANIFEST_FILE = "manifest.json"
EXPRESSIONS = ["neutral", "smile", "stern", "sad", "surprised", "think"]
EXPRESSION_LABELS = {
    "neutral": "自然", "smile": "微笑", "stern": "严肃",
    "sad": "难过", "surprised": "惊讶", "think": "思考",
}

# Longest words first: "深蓝" must win over "蓝", "银灰" over "银".
_COLOR_WORDS: list[tuple[str, str, str]] = [
    ("薰衣草", "#9272c4", "薰衣草紫"), ("酒红", "#8d3b4d", "酒红"), ("暗红", "#7e3342", "暗红"),
    ("绯红", "#bf4b5a", "绯红"), ("赤红", "#b5444e", "赤红"), ("银白", "#e4e9f2", "银白"),
    ("银灰", "#aeb8c8", "银灰"), ("墨黑", "#202638", "墨黑"), ("乌黑", "#24283a", "乌黑"),
    ("雪白", "#f0f2f6", "雪白"), ("亚麻", "#d5bd88", "亚麻"), ("栗色", "#74503a", "栗色"),
    ("咖啡", "#6b4c3d", "咖啡棕"), ("琥珀", "#c99342", "琥珀金"), ("深蓝", "#315a86", "深蓝"),
    ("藏蓝", "#2b466d", "藏蓝"), ("靛蓝", "#405b8f", "靛蓝"), ("青蓝", "#3d8193", "青蓝"),
    ("橙金", "#d59a4b", "橙金"), ("浅金", "#e1c27a", "浅金"), ("深灰", "#5c6574", "深灰"),
    ("浅灰", "#a3a9b3", "浅灰"), ("黑", "#252b3d", "墨黑"), ("白", "#e9edf4", "雪白"),
    ("银", "#b8c1d0", "银色"), ("金", "#d0a04a", "金色"), ("黄", "#d5a64a", "暖黄"),
    ("红", "#b84a58", "赤红"), ("橙", "#d4834d", "橙色"), ("橘", "#d68d51", "橘色"),
    ("粉", "#e7a6b5", "樱粉"), ("桃", "#e19a9b", "桃红"), ("紫", "#8767b8", "紫罗兰"),
    ("蓝", "#3e6b9c", "蓝色"), ("青", "#478c8b", "青色"), ("绿", "#528b6f", "翠绿"),
    ("翠", "#4c9a73", "翠绿"), ("碧", "#4f8d83", "碧色"), ("棕", "#76533f", "棕色"),
    ("茶", "#795944", "茶色"), ("褐", "#725140", "褐色"), ("栗", "#7a523d", "栗色"),
    ("灰", "#7b8493", "灰色"), ("呢子", "#8a6853", "呢子棕"), ("墨", "#263044", "墨色"),
]
_COLOR_BY_WORD = {word: (hex_value, name) for word, hex_value, name in _COLOR_WORDS}

_CLOTH_HINTS = ("长袍", "长裙", "连衣裙", "外套", "工装", "制服", "斗篷", "披风", "斗篷的", "长衫", "夹克", "长裤", "披肩", "西装", "衬衫", "铠甲", "盔甲", "衣", "袍", "裙")
_ACCESSION_PATTERNS: list[tuple[str, str]] = [
    ("眼镜", "眼镜"), ("怀表", "怀表"), ("铃铛", "铃"), ("银铃", "铃"), ("铜铃", "铃"), ("铃", "铃"),
    ("铜哨", "哨"), ("哨子", "哨"), ("哨", "哨"), ("齿轮", "齿轮"), ("羽毛", "羽毛"), ("翅膀", "羽毛"),
    ("围巾", "围巾"), ("贝雷帽", "帽"), ("礼帽", "帽"), ("草帽", "帽"), ("兜帽", "帽"), ("帽子", "帽"),
    ("面具", "面具"), ("耳坠", "耳坠"), ("耳环", "耳坠"), ("十字", "十字"), ("星芒", "星芒"), ("星星", "星芒"),
    ("月牙", "月牙"), ("月亮", "月牙"), ("猫耳", "猫耳"), ("狐耳", "狐耳"), ("兔耳", "兔耳"),
    ("书本", "书"), ("书", "书"), ("长弓", "弓"), ("弓", "弓"), ("长剑", "剑"), ("剑", "剑"),
    ("短刀", "刀"), ("刀", "刀"), ("法杖", "法杖"), ("杖", "法杖"), ("扫帚", "扫帚"),
    ("花", "花"), ("耳机", "耳机"), ("头纱", "头纱"), ("项链", "项链"), ("项圈", "项圈"),
    ("披肩", "围巾"),
]

_ACCESSORY_LABELS = {
    "眼镜": "银边眼镜", "怀表": "黄铜怀表", "铃": "银铃", "哨": "铜哨", "齿轮": "齿轮徽记",
    "羽毛": "鸦羽", "围巾": "围领", "帽": "软帽", "耳坠": "垂坠耳饰", "十字": "十字饰",
    "星芒": "星芒饰", "月牙": "月牙饰", "书": "随身书", "弓": "长弓", "剑": "长剑", "刀": "短刀",
    "法杖": "手杖", "扫帚": "扫帚", "花": "花饰", "面具": "半面面具", "耳机": "头戴耳机",
    "头纱": "薄纱", "项链": "吊坠", "项圈": "项圈", "猫耳": "猫耳", "狐耳": "狐耳", "兔耳": "兔耳",
}

_HAIR_STYLE_LABELS = {
    "long": "披肩长发", "bob": "耳下短发", "short": "利落短发", "ponytail": "高马尾",
    "twin_tails": "双马尾", "bun": "盘发", "wavy": "蓬松卷发",
}
_OUTFIT_STYLE_LABELS = {
    "coat": "工装外套", "uniform": "挺括制服", "robe": "曳地长袍", "cape": "短斗篷",
    "dress": "层叠长裙", "armor": "轻甲", "blouse": "束袖衬衣",
}
_SKIN_TONES = ["#f7ddcd", "#f1d0bd", "#f8e2d2", "#eec6b0", "#e0b49a", "#cf9f85", "#b98468", "#9d6d57"]
_SKIN_NAMES = ["瓷白", "暖象牙", "浅蜜", "蜜桃", "麦色", "蜜棕", "棕褐", "深褐"]
_EYE_FALLBACK = [("#4f7fa8", "湖蓝"), ("#688e79", "苍绿"), ("#bd8b45", "琥珀"), ("#836ca8", "星紫"), ("#8a6752", "榛棕"), ("#788494", "雾灰")]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _atomic_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def _rgb(color: str) -> tuple[int, int, int]:
    value = color.strip().lstrip("#")
    if len(value) == 3:
        value = "".join(ch * 2 for ch in value)
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def _hex(rgb: tuple[int, int, int]) -> str:
    return "#" + "".join(f"{max(0, min(255, int(round(v)))):02x}" for v in rgb)


def _mix(color: str, target: str, amount: float) -> str:
    a, b = _rgb(color), _rgb(target)
    return _hex(tuple(a[i] * (1 - amount) + b[i] * amount for i in range(3)))  # type: ignore[arg-type]


def _lighten(color: str, amount: float = 0.22) -> str:
    return _mix(color, "#ffffff", amount)


def _darken(color: str, amount: float = 0.24) -> str:
    return _mix(color, "#10131d", amount)


def _seed_index(text: str, modulo: int) -> int:
    return int(hashlib.sha256(text.encode("utf-8")).hexdigest()[:8], 16) % max(1, modulo)


def _extract_hair_color(text: str, name: str) -> tuple[str, str]:
    for word, value, label in _COLOR_WORDS:
        start = 0
        while True:
            index = text.find(word, start)
            if index < 0:
                break
            # Require the colour to directly describe the hair.  A loose
            # sentence-wide search would mistake "洗得发白的深蓝外套" for
            # blue hair because the idiom "发白" itself contains 发.
            following = text[index + len(word):index + len(word) + 10]
            if re.match(r"^(?:色)?(?:的)?[\u4e00-\u9fff]{0,5}(?:发|马尾|辫|髻)", following):
                return value, label
            start = index + len(word)
    palette = [("#2a3046", "墨黑"), ("#7b5945", "栗棕"), ("#a9b5c9", "银灰"), ("#b07f42", "暖金"), ("#3f5e87", "靛青"), ("#80485c", "梅红")]
    return palette[_seed_index(name, len(palette))]


def _extract_eye_color(text: str, name: str) -> tuple[str, str]:
    cleaned = text.replace("眼镜", "").replace("镜片", "")
    pattern = r"(" + "|".join(re.escape(word) for word, _, _ in _COLOR_WORDS) + r")(?:色)?(?:的)?(?:眼|眸|瞳)"
    match = re.search(pattern, cleaned)
    if match:
        for word, value, label in _COLOR_WORDS:
            if match.group(1) == word:
                return value, label
    return _EYE_FALLBACK[_seed_index(name + "|eyes", len(_EYE_FALLBACK))]


def _extract_outfit_color(text: str, name: str) -> tuple[str, str]:
    clauses = [part.strip() for part in re.split(r"[，。；,.;\n]", text) if part.strip()]
    for clause in clauses:
        positions = [clause.find(hint) for hint in _CLOTH_HINTS if hint in clause]
        if not positions:
            continue
        cloth_at = min(positions)
        candidates: list[tuple[int, int, str, str]] = []
        for word, value, label in _COLOR_WORDS:
            start = 0
            while True:
                idx = clause.find(word, start)
                if idx < 0:
                    break
                # prefer colour words after "穿/着/裹" and closest to the garment noun
                distance = abs(cloth_at - (idx + len(word)))
                if idx < cloth_at + 12:
                    candidates.append((distance, -len(word), value, label))
                start = idx + len(word)
        if candidates:
            candidates.sort()
            return candidates[0][2], candidates[0][3]
    palette = [("#37577a", "雾蓝"), ("#6f5146", "暖棕"), ("#6b4561", "梅紫"), ("#406c68", "松青"), ("#8b6844", "赭金")]
    return palette[_seed_index(name + "|outfit", len(palette))]


def _extract_hair_style(text: str, gender: str, name: str) -> str:
    if any(word in text for word in ("双马尾", "双辫", "两条辫", "双尾")):
        return "twin_tails"
    if "马尾" in text:
        return "ponytail"
    if any(word in text for word in ("盘在脑后", "盘发", "发髻", "丸子头", "挽起", "高髻", "盘起")):
        return "bun"
    if any(word in text for word in ("卷发", "波浪发")):
        return "wavy"
    if any(word in text for word in ("长发", "披肩发", "齐腰发")):
        return "long"
    if any(word in text for word in ("耳下", "短发", "齐耳", "波波头", "齐肩")):
        return "bob"
    return "long" if any(token in gender for token in ("女", "雌", "娘")) else "short"


def _extract_outfit_style(text: str, gender: str, name: str) -> str:
    if any(word in text for word in ("铠甲", "盔甲", "轻甲", "战甲")):
        return "armor"
    if any(word in text for word in ("长袍", "道袍", "法袍", "素白长袍", "神官袍")):
        return "robe"
    if any(word in text for word in ("斗篷", "披风")):
        return "cape"
    if any(word in text for word in ("制服", "西装", "衬衫")):
        return "uniform"
    if any(word in text for word in ("连衣裙", "长裙", "裙")):
        return "dress"
    if any(word in text for word in ("外套", "工装", "夹克", "大衣", "风衣")):
        return "coat"
    return "robe" if any(token in gender for token in ("女", "雌", "娘")) else "coat"


def _extract_accessories(text: str) -> list[str]:
    found: list[str] = []
    for word, tag in _ACCESSION_PATTERNS:
        if word in text and tag not in found:
            found.append(tag)
        if len(found) >= 5:
            break
    # Drop a generic "花" when it only belongs to a colour/pattern phrase.
    return found[:5]


def _extract_expression(personality: str, voice: str, appearance: str) -> str:
    text = (personality or "") + " " + (voice or "") + " " + (appearance or "")
    if any(word in text for word in ("爱笑", "开朗", "爽朗", "活泼", "笑眯眯", "乐天")):
        return "smile"
    if any(word in text for word in ("谨慎", "一丝不苟", "控制欲", "严厉", "冷峻", "不苟言笑")):
        return "stern"
    if any(word in text for word in ("悲伤", "忧郁", "多愁", "孤独", "落寞")):
        return "sad"
    if any(word in text for word in ("好奇", "惊讶", "惊奇", "活泼好动")):
        return "surprised"
    if any(word in text for word in ("冷静", "沉默", "倔强", "从容", "慢条斯理")):
        return "neutral"
    return "neutral"


def _age_group(age_text: str) -> str:
    match = re.search(r"\d{1,3}", age_text or "")
    if match:
        age = int(match.group(0))
        if age < 14:
            return "child"
        if age < 20:
            return "youth"
        if age >= 60:
            return "senior"
    if any(word in (age_text or "") for word in ("幼", "孩童", "少年", "少女")):
        return "youth"
    if any(word in (age_text or "") for word in ("老", "年迈")):
        return "senior"
    return "adult"


def style_from_card(card: dict[str, Any]) -> dict[str, Any]:
    """Infer stable, editable visual parameters from one character card."""
    name = str(card.get("name") or "无名角色").strip()
    role = str(card.get("role") or "").strip()
    gender = str(card.get("gender") or "").strip()
    age = str(card.get("age") or "").strip()
    appearance = str(card.get("appearance") or "").strip()
    personality = str(card.get("personality") or "").strip()
    voice = str(card.get("voice") or "").strip()
    visual_text = " ".join(part for part in (appearance, role, voice) if part)
    hair_color, hair_color_name = _extract_hair_color(appearance, name)
    eye_color, eye_color_name = _extract_eye_color(appearance, name)
    outfit_color, outfit_color_name = _extract_outfit_color(appearance, name)
    hair_style = _extract_hair_style(appearance, gender, name)
    outfit_style = _extract_outfit_style(appearance, gender, name)
    accessories = _extract_accessories(appearance + " " + voice)
    skin_index = _seed_index(name + "|skin", len(_SKIN_TONES))
    frame = "masculine" if any(t in gender for t in ("男", "雄", "郎")) else ("feminine" if any(t in gender for t in ("女", "雌", "娘")) else "neutral")
    expression = _extract_expression(personality, voice, appearance)
    metal = "#d6b45f" if any(a in accessories for a in ("怀表", "铃", "哨", "齿轮", "十字", "星芒", "月牙")) else "#b8c2d2"
    accent = "#d5b36a" if hair_color == outfit_color or _seed_index(name + "|accent", 2) else "#b8c4d6"
    marks = []
    if "雀斑" in appearance:
        marks.append("freckles")
    if "疤" in appearance or "伤" in appearance:
        marks.append("scar")
    return {
        "name": name,
        "role": role,
        "gender": gender,
        "age": age,
        "age_group": _age_group(age),
        "frame": frame,
        "hair_style": hair_style,
        "hair_color": hair_color,
        "hair_color_name": hair_color_name,
        "eye_color": eye_color,
        "eye_color_name": eye_color_name,
        "outfit_style": outfit_style,
        "outfit_color": outfit_color,
        "outfit_color_name": outfit_color_name,
        "accessories": accessories,
        "accessory_labels": [_ACCESSORY_LABELS.get(tag, tag) for tag in accessories],
        "skin": _SKIN_TONES[skin_index],
        "skin_name": _SKIN_NAMES[skin_index],
        "metal": metal,
        "accent": accent,
        "expression": expression,
        "marks": marks,
        "source_excerpt": {
            "appearance": appearance,
            "personality": personality,
            "voice": voice,
        },
    }


def _fingerprint(card: dict[str, Any]) -> str:
    keys = ("name", "role", "gender", "age", "appearance", "personality", "voice")
    payload = {key: str(card.get(key) or "").strip() for key in keys}
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:24]


def _hair_back(style: str, hair: str, hair_dark: str) -> str:
    # Each silhouette is drawn behind the body and moves with the head sway.
    if style == "bob":
        return (
            f'<path d="M206 237 C168 304 179 424 202 479 C231 506 368 506 400 477 C424 421 431 303 394 237 C354 177 243 176 206 237 Z" fill="url(#l2d-hair-grad)"/>'
            f'<path d="M203 401 C208 438 216 461 234 483 C222 448 220 425 219 398 Z" fill="{hair_dark}" opacity=".55"/>'
            f'<path d="M397 401 C391 438 383 461 365 483 C378 448 380 425 381 398 Z" fill="{hair_dark}" opacity=".55"/>'
        )
    if style == "short":
        return (
            f'<path d="M213 240 C187 296 189 367 211 404 C246 429 354 430 389 410 C411 370 413 294 389 240 C350 180 247 180 213 240 Z" fill="url(#l2d-hair-grad)"/>'
            f'<path d="M210 364 Q223 391 245 410 L234 427 Q209 404 200 376 Z" fill="{hair_dark}" opacity=".65"/>'
            f'<path d="M390 359 Q379 391 355 410 L366 427 Q392 403 401 372 Z" fill="{hair_dark}" opacity=".65"/>'
        )
    if style == "bun":
        return (
            f'<circle cx="300" cy="154" r="62" fill="url(#l2d-hair-grad)"/>'
            f'<path d="M213 250 C175 294 186 397 214 427 C250 452 354 451 386 427 C414 385 425 295 388 250 C350 205 250 205 213 250 Z" fill="url(#l2d-hair-grad)"/>'
            f'<path d="M251 151 C276 108 330 108 352 154 C328 133 278 130 251 151 Z" fill="{_lighten(hair, 0.26)}" opacity=".55"/>'
            f'<path d="M219 360 Q232 398 261 423 L245 429 Q220 405 211 370 Z" fill="{hair_dark}" opacity=".55"/>'
        )
    if style == "ponytail":
        return (
            f'<path d="M405 236 C474 268 507 381 476 497 C461 553 432 603 392 621 C420 557 423 510 416 455 C407 387 391 323 370 280 Z" fill="url(#l2d-hair-grad)"/>'
            f'<path d="M451 361 C480 413 480 479 447 546 C448 485 443 428 422 383 Z" fill="{hair_dark}" opacity=".38"/>'
            f'<path d="M214 238 C179 305 184 409 212 445 C251 468 356 468 390 442 C421 397 421 302 387 238 C345 182 250 182 214 238 Z" fill="url(#l2d-hair-grad)"/>'
        )
    if style == "twin_tails":
        return (
            f'<path d="M206 263 C154 286 120 372 138 467 C150 534 177 581 211 602 C194 555 195 501 202 450 C211 381 229 326 248 285 Z" fill="url(#l2d-hair-grad)"/>'
            f'<path d="M394 263 C446 286 480 372 462 467 C450 534 423 581 389 602 C406 555 405 501 398 450 C389 381 371 326 352 285 Z" fill="url(#l2d-hair-grad)"/>'
            f'<path d="M164 398 C148 449 150 494 169 535 C164 484 174 438 185 403 Z" fill="{hair_dark}" opacity=".42"/>'
            f'<path d="M436 398 C452 449 450 494 431 535 C436 484 426 438 415 403 Z" fill="{hair_dark}" opacity=".42"/>'
            f'<path d="M215 239 C185 299 188 397 213 443 C248 467 354 467 389 441 C421 393 423 297 385 236 C344 181 249 181 215 239 Z" fill="url(#l2d-hair-grad)"/>'
        )
    if style == "wavy":
        return (
            f'<path d="M207 235 C169 295 179 378 170 434 C160 490 183 539 208 579 C230 608 258 620 270 646 C292 609 315 633 333 646 C358 613 393 605 417 563 C441 519 435 473 425 427 C415 371 433 296 393 235 C351 177 242 176 207 235 Z" fill="url(#l2d-hair-grad)"/>'
            f'<path d="M180 418 C166 476 191 527 219 559 C205 512 203 471 205 423 Z" fill="{hair_dark}" opacity=".42"/>'
            f'<path d="M421 413 C434 466 407 519 388 551 C402 499 397 460 394 411 Z" fill="{hair_dark}" opacity=".42"/>'
            f'<path d="M220 281 C208 356 234 434 259 477 C236 400 243 342 250 289 Z" fill="{_lighten(hair, 0.22)}" opacity=".25"/>'
        )
    # long (also fallback)
    return (
        f'<path d="M207 235 C165 308 169 482 183 555 C194 613 224 638 267 652 C292 660 321 657 346 644 C391 621 417 582 421 529 C430 448 427 314 394 235 C353 177 243 176 207 235 Z" fill="url(#l2d-hair-grad)"/>'
        f'<path d="M181 436 C167 510 188 575 230 610 C208 558 198 506 200 449 Z" fill="{hair_dark}" opacity=".46"/>'
        f'<path d="M419 432 C433 504 415 566 375 607 C397 558 404 504 400 445 Z" fill="{hair_dark}" opacity=".46"/>'
        f'<path d="M224 274 C209 352 221 448 250 521 C241 431 244 352 255 287 Z" fill="{_lighten(hair, 0.24)}" opacity=".3"/>'
    )


def _hair_front(style: str, hair: str, hair_light: str, hair_dark: str) -> str:
    common_top = (
        f'<path d="M209 293 C202 221 237 160 300 151 C365 160 400 221 390 293 '
        f'C382 263 367 238 346 217 C338 245 326 272 307 293 C309 253 294 224 277 207 '
        f'C266 244 240 275 209 293 Z" fill="url(#l2d-hair-grad)"/>'
        f'<path d="M235 198 C262 170 308 161 343 181 C311 172 270 179 247 202 Z" fill="{hair_light}" opacity=".52"/>'
        f'<path d="M252 209 Q246 246 225 273 Q242 235 266 216 Z" fill="{hair_dark}" opacity=".34"/>'
    )
    if style == "bun":
        bangs = (
            f'<path d="M300 154 C252 157 211 211 208 292 C235 266 261 234 299 200 C338 234 365 265 392 292 C393 215 352 157 300 154 Z" fill="url(#l2d-hair-grad)"/>'
            f'<path d="M301 170 C273 186 244 224 225 273 C258 239 279 213 301 190 C322 218 347 248 379 280 C356 224 327 187 301 170 Z" fill="{_lighten(hair, 0.17)}" opacity=".56"/>'
            f'<path d="M218 225 Q224 281 211 352 Q238 302 239 244 Z" fill="url(#l2d-hair-grad)"/>'
            f'<path d="M382 225 Q376 281 389 352 Q362 302 361 244 Z" fill="url(#l2d-hair-grad)"/>'
            f'<path d="M239 152 Q300 92 361 152 Q333 131 300 132 Q268 132 239 152 Z" fill="{hair_dark}" opacity=".32"/>'
        )
    elif style == "bob":
        bangs = common_top + (
            f'<path d="M208 264 C207 342 205 397 222 435 C240 454 256 449 267 417 C248 396 239 338 241 276 Z" fill="url(#l2d-hair-grad)"/>'
            f'<path d="M390 263 C392 342 394 397 377 435 C360 454 344 448 333 416 C352 395 361 337 359 275 Z" fill="url(#l2d-hair-grad)"/>'
        )
    elif style == "short":
        bangs = common_top + (
            f'<path d="M210 273 Q207 335 216 385 Q231 407 246 405 Q238 345 244 281 Z" fill="url(#l2d-hair-grad)"/>'
            f'<path d="M389 267 Q393 330 379 387 Q365 406 356 400 Q367 343 359 278 Z" fill="url(#l2d-hair-grad)"/>'
            f'<path d="M270 200 Q292 227 291 263 Q302 234 306 208 Q300 228 308 246 Q327 222 333 199 Z" fill="{hair_dark}" opacity=".24"/>'
        )
    elif style == "ponytail":
        bangs = (
            f'<path d="M209 292 C202 221 237 160 300 151 C366 160 402 219 391 289 C373 251 345 226 317 210 C326 243 316 271 295 292 C279 260 252 247 233 230 C236 250 224 275 209 292 Z" fill="url(#l2d-hair-grad)"/>'
            f'<path d="M247 194 Q293 171 346 192 Q300 184 263 206 Z" fill="{hair_light}" opacity=".54"/>'
            f'<path d="M386 223 Q407 279 385 352 Q371 305 364 250 Z" fill="url(#l2d-hair-grad)"/>'
            f'<circle cx="391" cy="223" r="13" fill="{hair_dark}"/><path d="M390 223 Q424 211 448 236 Q417 226 392 230 Z" fill="{hair_light}"/>'
        )
    elif style == "twin_tails":
        bangs = common_top + (
            f'<path d="M208 280 Q200 346 219 420 Q236 432 246 401 Q236 347 241 283 Z" fill="url(#l2d-hair-grad)"/>'
            f'<path d="M391 279 Q400 345 382 420 Q365 432 354 400 Q364 346 359 283 Z" fill="url(#l2d-hair-grad)"/>'
            f'<g class="l2d-ribbon"><path d="M201 251 Q168 235 166 265 Q179 285 204 267 Z" fill="#e18a9c"/><path d="M201 251 Q229 235 232 262 Q220 283 201 266 Z" fill="#e18a9c"/><circle cx="201" cy="262" r="7" fill="{hair_light}"/></g>'
            f'<g class="l2d-ribbon"><path d="M398 251 Q431 235 434 265 Q421 285 397 267 Z" fill="#e18a9c"/><path d="M398 251 Q371 235 368 262 Q380 283 398 266 Z" fill="#e18a9c"/><circle cx="398" cy="262" r="7" fill="{hair_light}"/></g>'
        )
    elif style == "wavy":
        bangs = common_top + (
            f'<path d="M209 271 C196 341 215 393 193 467 C227 435 236 381 243 281 Z" fill="url(#l2d-hair-grad)"/>'
            f'<path d="M391 271 C404 341 385 393 407 467 C373 435 364 381 357 281 Z" fill="url(#l2d-hair-grad)"/>'
            f'<path d="M246 185 Q278 220 271 261 Q287 224 272 187 Z" fill="{hair_dark}" opacity=".26"/>'
        )
    else:
        bangs = common_top + (
            f'<path d="M210 272 C200 356 218 458 204 534 C242 477 246 396 248 282 Z" fill="url(#l2d-hair-grad)"/>'
            f'<path d="M390 272 C401 356 383 458 397 534 C360 477 355 396 353 282 Z" fill="url(#l2d-hair-grad)"/>'
            f'<path d="M250 184 Q278 226 266 275 Q291 227 276 180 Z" fill="{hair_dark}" opacity=".22"/>'
        )
    # A soft sidelock gives every silhouette a readable anime-like silhouette.
    sidelock = f'<path d="M215 275 Q202 321 209 370 Q221 338 231 286 Z" fill="{hair_light}" opacity=".45"/>'
    return bangs + sidelock


def _body_path(frame: str) -> str:
    if frame == "feminine":
        return "M232 468 C186 478 166 518 173 584 C179 641 186 692 178 800 L422 800 C414 692 421 641 427 584 C434 518 414 478 368 468 L328 455 L272 455 Z"
    if frame == "masculine":
        return "M234 468 C177 478 151 519 155 589 L145 800 L455 800 L445 589 C449 519 423 478 366 468 L329 453 L271 453 Z"
    return "M232 468 C183 478 162 520 168 588 C174 645 180 699 174 800 L426 800 C420 699 426 645 432 588 C438 520 417 478 368 468 L328 455 L272 455 Z"


def _body_svg(style: dict[str, Any]) -> str:
    outfit = style["outfit_color"]
    outfit_light = _lighten(outfit, 0.24)
    outfit_dark = _darken(outfit, 0.34)
    accent = style["accent"]
    metal = style["metal"]
    skin = style["skin"]
    body = _body_path(style["frame"])
    pieces: list[str] = []
    # neck first, then the clothing silhouette
    pieces.append(f'<path d="M266 397 L266 475 Q300 504 334 475 L334 397 Z" fill="{_mix(skin, "#8a4b45", 0.25)}"/>')
    pieces.append(f'<path d="M276 448 Q300 471 324 448 L342 459 L258 459 Z" fill="{_darken(skin, 0.16)}"/>')
    pieces.append(f'<path d="{body}" fill="url(#l2d-outfit-grad)" stroke="{outfit_dark}" stroke-width="3"/>')
    pieces.append(f'<path d="M191 487 C220 482 251 480 272 472 C268 500 252 535 238 571 C215 544 195 518 191 487 Z" fill="{outfit_light}" opacity=".42"/>')
    if style["outfit_style"] == "uniform":
        pieces += [
            f'<path d="M257 461 L300 479 L343 461 L333 516 L300 493 L267 516 Z" fill="{outfit_dark}"/>',
            f'<path d="M283 458 L300 470 L317 458 L311 530 L300 552 L289 530 Z" fill="{_lighten(outfit, 0.52)}"/>',
            f'<path d="M300 471 L309 501 L300 531 L291 501 Z" fill="{accent}"/>',
            f'<path d="M253 463 Q270 460 280 484 L260 504 L228 484 Z" fill="{outfit_light}" opacity=".72"/>',
            f'<path d="M347 463 Q330 460 320 484 L340 504 L372 484 Z" fill="{outfit_light}" opacity=".72"/>',
            f'<path d="M300 552 L300 798" stroke="{outfit_dark}" stroke-width="3" opacity=".65"/>',
        ]
        for cy in (577, 625, 673, 721, 769):
            for cx in (280, 320):
                pieces.append(f'<circle cx="{cx}" cy="{cy}" r="5" fill="{metal}" stroke="{outfit_dark}" stroke-width="1.5"/>')
    elif style["outfit_style"] == "coat":
        pieces += [
            f'<path d="M253 461 L300 522 L272 575 L238 491 L248 463 Z" fill="{outfit_light}"/>',
            f'<path d="M347 461 L300 522 L328 575 L362 491 L352 463 Z" fill="{outfit_light}"/>',
            f'<path d="M300 522 L300 799" stroke="{outfit_dark}" stroke-width="4" opacity=".8"/>',
            f'<path d="M264 468 L300 524 L290 542 L252 484 Z" fill="{outfit_dark}" opacity=".5"/>',
            f'<path d="M336 468 L300 524 L310 542 L348 484 Z" fill="{outfit_dark}" opacity=".5"/>',
            f'<rect x="186" y="677" width="228" height="22" rx="6" fill="{outfit_dark}" opacity=".8"/>',
            f'<rect x="286" y="673" width="28" height="30" rx="5" fill="{metal}"/>',
        ]
        for cy in (611, 647, 730, 770):
            pieces.append(f'<circle cx="300" cy="{cy}" r="4.5" fill="{metal}" stroke="{outfit_dark}" stroke-width="1.2"/>')
        pieces += [
            f'<path d="M194 579 L239 579 L233 605 L200 605 Z" fill="{outfit_light}" opacity=".4"/>',
            f'<path d="M193 580 L239 580" stroke="{accent}" stroke-width="3" opacity=".7"/>',
        ]
    elif style["outfit_style"] == "robe":
        pieces += [
            f'<path d="M248 463 L300 534 L352 463 L374 479 L322 584 L300 612 L278 584 L226 479 Z" fill="{_lighten(outfit, 0.35)}" opacity=".8"/>',
            f'<path d="M249 464 L300 534 L280 592 L226 480 Z" fill="{outfit_light}"/>',
            f'<path d="M351 464 L300 534 L320 592 L374 480 Z" fill="{outfit_light}"/>',
            f'<path d="M300 534 L300 799" stroke="{outfit_dark}" stroke-width="4" opacity=".7"/>',
            f'<path d="M184 653 Q300 680 416 653 L420 700 Q300 731 180 700 Z" fill="{outfit_dark}" opacity=".7"/>',
            f'<path d="M188 666 Q300 693 412 666" fill="none" stroke="{metal}" stroke-width="4"/>',
            f'<path d="M300 690 L320 726 L300 778 L280 726 Z" fill="{accent}" opacity=".9"/>',
            f'<path d="M188 576 Q193 705 180 800" fill="none" stroke="{outfit_light}" stroke-width="8" opacity=".4"/>',
            f'<path d="M412 576 Q407 705 420 800" fill="none" stroke="{outfit_light}" stroke-width="8" opacity=".4"/>',
        ]
    elif style["outfit_style"] == "cape":
        pieces += [
            f'<path d="M238 465 L300 518 L362 465 L396 480 L430 625 L404 605 L414 800 L186 800 L196 605 L170 625 L204 480 Z" fill="{outfit_dark}" opacity=".28"/>',
            f'<path d="M253 463 L300 502 L347 463 L335 515 L300 548 L265 515 Z" fill="{outfit_dark}"/>',
            f'<path d="M300 505 L300 798" stroke="{outfit_dark}" stroke-width="4" opacity=".7"/>',
            f'<path d="M226 480 Q187 553 186 680 L214 659 Q218 549 250 491 Z" fill="{outfit_light}" opacity=".34"/>',
            f'<path d="M374 480 Q413 553 414 680 L386 659 Q382 549 350 491 Z" fill="{outfit_light}" opacity=".34"/>',
            f'<circle cx="300" cy="505" r="13" fill="{metal}" stroke="{outfit_dark}" stroke-width="2.5"/>',
            f'<path d="M290 505 L310 505 M300 495 L300 515" stroke="{outfit_dark}" stroke-width="2"/>',
            f'<path d="M192 657 Q300 681 408 657" fill="none" stroke="{accent}" stroke-width="5" opacity=".75"/>',
        ]
    elif style["outfit_style"] == "dress":
        pieces += [
            f'<path d="M255 462 Q300 492 345 462 L367 483 Q300 517 233 483 Z" fill="{_lighten(outfit, 0.42)}"/>',
            f'<path d="M300 482 C278 482 260 491 256 509 C267 521 281 524 300 523 C319 524 333 521 344 509 C340 491 322 482 300 482 Z" fill="{_lighten(skin, 0.06)}"/>',
            f'<path d="M300 523 L300 799" stroke="{outfit_dark}" stroke-width="3" opacity=".65"/>',
            f'<path d="M274 476 Q278 532 253 574 M326 476 Q322 532 347 574" fill="none" stroke="{accent}" stroke-width="4" opacity=".8"/>',
            f'<path d="M300 568 Q273 548 256 575 Q278 588 300 568 Q322 588 344 575 Q327 548 300 568 Z" fill="#e08a9a"/>',
            f'<circle cx="300" cy="568" r="7" fill="{metal}"/>',
            f'<path d="M207 621 Q300 647 393 621 L406 795 L194 795 Z" fill="{outfit_light}" opacity=".28"/>',
            f'<path d="M182 746 Q300 769 418 746 L422 800 L178 800 Z" fill="{_lighten(outfit, 0.3)}" opacity=".55"/>',
        ]
    elif style["outfit_style"] == "armor":
        pieces += [
            f'<path d="M240 470 L300 505 L360 470 L382 493 L337 580 L300 568 L263 580 L218 493 Z" fill="{outfit_light}" stroke="{metal}" stroke-width="2"/>',
            f'<path d="M300 516 L327 580 L300 707 L273 580 Z" fill="{_lighten(outfit, 0.4)}" stroke="{metal}" stroke-width="2"/>',
            f'<path d="M180 488 Q161 548 170 608 L214 578 L225 500 Z" fill="{outfit_light}" stroke="{metal}" stroke-width="2"/>',
            f'<path d="M420 488 Q439 548 430 608 L386 578 L375 500 Z" fill="{outfit_light}" stroke="{metal}" stroke-width="2"/>',
            f'<path d="M190 656 Q300 681 410 656" fill="none" stroke="{metal}" stroke-width="9"/>',
            f'<circle cx="300" cy="668" r="17" fill="{outfit_dark}" stroke="{metal}" stroke-width="4"/>',
            f'<path d="M300 651 L300 685 M283 668 L317 668" stroke="{metal}" stroke-width="3"/>',
        ]
    else:  # blouse
        pieces += [
            f'<path d="M258 463 L300 501 L342 463 L329 522 L300 540 L271 522 Z" fill="{outfit_light}"/>',
            f'<path d="M300 501 L300 799" stroke="{outfit_dark}" stroke-width="3" opacity=".7"/>',
            f'<path d="M182 654 Q300 680 418 654" fill="none" stroke="{outfit_dark}" stroke-width="10" opacity=".75"/>',
            f'<rect x="288" y="650" width="24" height="24" rx="5" fill="{metal}"/>',
        ]
    # Soft overlapping shoulder seams / small rim glow.
    pieces.append(f'<path d="M225 474 C190 481 171 509 169 554" fill="none" stroke="{_lighten(outfit, 0.38)}" stroke-width="3" opacity=".48"/>')
    pieces.append(f'<path d="M375 474 C410 481 429 509 431 554" fill="none" stroke="{_lighten(outfit, 0.38)}" stroke-width="3" opacity=".48"/>')
    return "".join(pieces)


def _accessory_body_svg(accessories: list[str], metal: str, accent: str, hair: str) -> str:
    items: list[str] = []
    if "怀表" in accessories:
        items += [
            f'<path d="M282 566 C318 592 375 594 418 640" fill="none" stroke="{metal}" stroke-width="4" stroke-linecap="round"/>',
            f'<path d="M282 566 C318 592 375 594 418 640" fill="none" stroke="#fff6cc" stroke-width="1.2" opacity=".8" stroke-dasharray="3 7"/>',
            f'<circle cx="426" cy="666" r="31" fill="{metal}" stroke="{_darken(metal, 0.36)}" stroke-width="5"/>',
            f'<circle cx="426" cy="666" r="22" fill="#f5e9c8" stroke="{_darken(metal, 0.3)}" stroke-width="2"/>',
            f'<path d="M426 650 L426 666 L439 674 M426 636 L426 640" fill="none" stroke="#38312a" stroke-width="3" stroke-linecap="round"/>',
            f'<circle cx="426" cy="626" r="6" fill="none" stroke="{metal}" stroke-width="4"/>',
        ]
    if "齿轮" in accessories:
        items += [
            f'<g opacity=".95"><circle cx="360" cy="593" r="22" fill="none" stroke="{metal}" stroke-width="8" stroke-dasharray="7 5"/>'
            f'<circle cx="360" cy="593" r="15" fill="{_darken(metal, 0.35)}" stroke="{_lighten(metal, 0.3)}" stroke-width="2"/></g>'
        ]
    if "铃" in accessories:
        items += [
            f'<path d="M360 638 Q393 672 392 705" fill="none" stroke="{metal}" stroke-width="2.5"/>',
            f'<path d="M381 708 Q392 689 403 708 L406 727 L378 727 Z" fill="{metal}" stroke="{_darken(metal, 0.3)}" stroke-width="2"/>',
            f'<circle cx="392" cy="731" r="5" fill="{_darken(metal, 0.3)}"/>',
        ]
    if "哨" in accessories:
        items += [
            f'<path d="M276 472 Q297 590 312 622 Q340 653 358 603" fill="none" stroke="{_darken(metal, 0.15)}" stroke-width="3"/>',
            f'<circle cx="348" cy="594" r="15" fill="{metal}" stroke="{_darken(metal, 0.32)}" stroke-width="2.5"/>',
            f'<path d="M354 588 L375 598 L355 600 Z" fill="{metal}" stroke="{_darken(metal, 0.32)}" stroke-width="2"/>',
            f'<circle cx="347" cy="594" r="3" fill="{_darken(metal, 0.45)}"/>',
        ]
    if "围巾" in accessories:
        items += [
            f'<path d="M235 462 Q300 514 365 462 Q350 531 300 553 Q250 531 235 462 Z" fill="{accent}" opacity=".95"/>',
            f'<path d="M275 511 Q270 606 235 670 L270 660 Q291 588 297 537 Z" fill="{accent}"/>',
            f'<path d="M266 585 L281 590 M257 621 L278 626" stroke="{_lighten(accent, 0.35)}" stroke-width="3" opacity=".8"/>',
        ]
    if "十字" in accessories:
        items += [f'<path d="M300 569 L300 618 M282 588 L318 588" stroke="{metal}" stroke-width="6" stroke-linecap="round"/>']
    if "星芒" in accessories:
        items += [f'<path d="M300 551 L308 583 L339 590 L308 598 L300 632 L292 598 L261 590 L292 583 Z" fill="{metal}" opacity=".9"/>']
    if "月牙" in accessories:
        items += [f'<path d="M290 553 C313 567 314 603 291 618 C276 600 278 573 290 553 Z" fill="{metal}"/>']
    if "项链" in accessories:
        items += [f'<path d="M246 467 Q300 560 354 467" fill="none" stroke="{metal}" stroke-width="3"/><circle cx="300" cy="554" r="8" fill="{metal}"/>']
    if "项圈" in accessories:
        items += [f'<path d="M261 460 Q300 490 339 460" fill="none" stroke="#2b2b3a" stroke-width="9"/><circle cx="300" cy="485" r="9" fill="{metal}"/>']
    if "书" in accessories:
        items += [f'<g transform="rotate(-12 420 704)"><rect x="380" y="642" width="79" height="110" rx="6" fill="{_darken(accent, 0.2)}"/><rect x="391" y="654" width="57" height="86" rx="3" fill="#e9dfca"/><path d="M420 655 L420 738" stroke="{metal}" stroke-width="3"/></g>']
    if "剑" in accessories or "刀" in accessories:
        items += [f'<path d="M411 610 L428 600 L463 760 L442 768 Z" fill="{metal}" opacity=".9"/><path d="M403 606 L434 594" stroke="{accent}" stroke-width="9" stroke-linecap="round"/>']
    if "弓" in accessories:
        items += [f'<path d="M154 530 Q112 660 158 787" fill="none" stroke="{metal}" stroke-width="10" stroke-linecap="round"/><path d="M157 534 L157 784" stroke="#f1ead7" stroke-width="2"/>']
    if "法杖" in accessories:
        items += [f'<path d="M445 793 L461 503" stroke="{_darken(accent, 0.15)}" stroke-width="11" stroke-linecap="round"/><circle cx="463" cy="488" r="17" fill="{metal}"/>']
    if "扫帚" in accessories:
        items += [f'<path d="M440 585 L476 782" stroke="{_darken(hair, 0.1)}" stroke-width="9"/><path d="M442 754 L487 742 L513 792 L430 801 Z" fill="{_lighten(metal, 0.24)}"/>']
    if "羽毛" in accessories:
        items += [f'<g transform="rotate(-25 442 235)"><path d="M442 180 Q489 208 463 289 Q432 264 442 180 Z" fill="{_lighten(hair, 0.35)}"/><path d="M442 180 Q453 234 446 283" fill="none" stroke="{_darken(hair, 0.26)}" stroke-width="2"/></g>']
    if "花" in accessories:
        items += [f'<g transform="translate(430 234)">' + "".join(f'<ellipse cx="0" cy="-15" rx="10" ry="16" fill="{accent}" transform="rotate({i * 72})"/>' for i in range(5)) + f'<circle r="8" fill="{metal}"/></g>']
    return "".join(items)


def _head_features_svg(style: dict[str, Any]) -> str:
    skin = style["skin"]
    skin_shadow = _mix(skin, "#8b4d4e", 0.28)
    eye = style["eye_color"]
    eye_dark = _darken(eye, 0.34)
    eye_light = _lighten(eye, 0.42)
    hair = style["hair_color"]
    accessories = style["accessories"]
    pieces: list[str] = []
    # ears and face
    pieces += [
        f'<ellipse cx="213" cy="321" rx="21" ry="31" fill="{skin}" stroke="{skin_shadow}" stroke-width="2"/>',
        f'<ellipse cx="387" cy="321" rx="21" ry="31" fill="{skin}" stroke="{skin_shadow}" stroke-width="2"/>',
        f'<path d="M225 271 C226 335 249 392 300 423 C351 392 374 335 375 271 C369 221 347 193 300 188 C253 193 231 221 225 271 Z" fill="url(#l2d-skin-grad)" stroke="{skin_shadow}" stroke-width="2.5"/>',
        f'<path d="M226 284 C226 296 227 306 230 317 C235 298 238 285 240 272 Z" fill="{skin_shadow}" opacity=".24"/>',
        f'<ellipse cx="254" cy="353" rx="19" ry="7" fill="#ef8ca0" opacity=".24"/>',
        f'<ellipse cx="346" cy="353" rx="19" ry="7" fill="#ef8ca0" opacity=".24"/>',
    ]
    if "freckles" in style["marks"]:
        pieces += [f'<g fill="{_darken(skin, 0.32)}" opacity=".7">' + "".join(f'<circle cx="{x}" cy="{y}" r="1.7"/>' for x, y in ((244, 345), (252, 350), (260, 344), (250, 341), (340, 345), (348, 350), (356, 344), (348, 340))) + "</g>"]
    if "scar" in style["marks"]:
        pieces += [f'<path d="M352 332 L366 348 L360 352" fill="none" stroke="{_mix(skin, "#9b4b52", 0.48)}" stroke-width="2.4" opacity=".7"/>']
    for side, cx in (("left", 258), ("right", 342)):
        pieces.append(
            f'<g transform="translate({cx} 314)">'
            f'<g class="l2d-eye-inner">'
            f'<path d="M-25 -1 Q-15 -21 12 -18 Q25 -12 26 1 Q12 18 -12 15 Q-22 9 -25 -1 Z" fill="#fffaf6" stroke="#45313d" stroke-width="1.4"/>'
            f'<g class="l2d-gaze">'
            f'<ellipse cx="0" cy="0" rx="13" ry="17" fill="url(#l2d-iris-grad)"/>'
            f'<ellipse cx="0" cy="2" rx="6.5" ry="10.5" fill="{eye_dark}"/>'
            f'<circle cx="-4.5" cy="-6.5" r="4" fill="#ffffff" opacity=".95"/>'
            f'<circle cx="4.7" cy="5.7" r="2.1" fill="{eye_light}" opacity=".9"/>'
            f'<path d="M-5 10 Q0 14 6 10" fill="none" stroke="{eye_light}" stroke-width="2" opacity=".85"/>'
            f'</g>'
            f'<path d="M-26 -2 Q-16 -22 12 -19 Q26 -13 29 -1" fill="none" stroke="#2f2432" stroke-width="4" stroke-linecap="round"/>'
            f'<path d="M-26 -2 L-33 -8 M25 -8 L31 -13" fill="none" stroke="#2f2432" stroke-width="2.8" stroke-linecap="round"/>'
            f'<path d="M-15 12 Q2 18 17 10" fill="none" stroke="#674957" stroke-width="1.2" opacity=".55"/>'
            f'</g>'
            f'<g id="l2d-brow-{side}" class="l2d-brow"><path d="M-23 -31 Q-5 -38 20 -31" fill="none" stroke="{_darken(hair, 0.28)}" stroke-width="4.5" stroke-linecap="round"/></g>'
            f'</g>'
        )
    pieces.append(f'<path d="M298 343 Q302 348 298 351" fill="none" stroke="{skin_shadow}" stroke-width="2.2" stroke-linecap="round"/>')
    # mouth silhouettes: the player chooses exactly one based on expression/talk phase.
    mouth = {
        "neutral": f'<path d="M283 372 Q300 377 317 372" fill="none" stroke="#773e4c" stroke-width="3" stroke-linecap="round"/>',
        "smile": f'<path d="M280 369 Q300 392 320 369" fill="none" stroke="#773e4c" stroke-width="3.2" stroke-linecap="round"/>',
        "frown": f'<path d="M284 383 Q300 365 316 383" fill="none" stroke="#773e4c" stroke-width="3" stroke-linecap="round"/>',
        "open": f'<ellipse cx="300" cy="376" rx="11" ry="7.5" fill="#6d3343" stroke="#4b2732" stroke-width="1.6"/><path d="M291 378 Q300 386 309 378" fill="#db8795" opacity=".75"/>',
        "wide": f'<ellipse cx="300" cy="378" rx="15" ry="12" fill="#6d3343" stroke="#4b2732" stroke-width="1.8"/><path d="M288 372 Q300 367 312 372 L309 377 Q300 373 291 377 Z" fill="#fff7ed" opacity=".85"/><path d="M290 384 Q300 394 310 384" fill="#db8795" opacity=".7"/>',
    }
    for index, (name, content) in enumerate(mouth.items()):
        pieces.append(f'<g class="l2d-mouth" data-mouth="{name}" style="display:{"inline" if index == 0 else "none"}">{content}</g>')
    # glasses / earrings / hat go over the face; placed in the same movable head group.
    if "眼镜" in accessories:
        pieces += [
            f'<g fill="rgba(195,225,255,.10)" stroke="{style["metal"]}" stroke-width="4" stroke-linejoin="round">'
            f'<circle cx="258" cy="315" r="38"/><circle cx="342" cy="315" r="38"/>'
            f'<path d="M296 312 Q300 306 304 312" fill="none"/>'
            f'<path d="M220 310 L207 302 M380 310 L393 302" fill="none"/></g>'
        ]
    if "耳坠" in accessories:
        pieces += [f'<circle cx="209" cy="359" r="6" fill="{style["metal"]}"/><path d="M209 365 L204 388 L214 388 Z" fill="{style["metal"]}"/>', f'<circle cx="391" cy="359" r="6" fill="{style["metal"]}"/><path d="M391 365 L386 388 L396 388 Z" fill="{style["metal"]}"/>']
    if "头纱" in accessories:
        pieces += [f'<path d="M238 222 Q173 338 195 538 Q235 504 242 367 Q252 288 275 245 Z" fill="#eef4ff" opacity=".38"/>']
    if "耳机" in accessories:
        pieces += [f'<path d="M203 297 C205 132 395 132 397 297" fill="none" stroke="{style["accent"]}" stroke-width="12" stroke-linecap="round"/><rect x="188" y="282" width="28" height="58" rx="12" fill="{style["metal"]}"/><rect x="384" y="282" width="28" height="58" rx="12" fill="{style["metal"]}"/>']
    if "帽" in accessories:
        pieces += [f'<path d="M211 205 Q241 124 351 138 Q412 151 407 194 Q328 169 211 205 Z" fill="{style["accent"]}" stroke="{_darken(style["accent"], 0.3)}" stroke-width="3"/><path d="M198 213 Q301 168 419 200 Q386 224 304 218 Q237 226 198 213 Z" fill="{_darken(style["accent"], 0.18)}"/>']
    for ear_tag, label in (("猫耳", "cat"), ("狐耳", "fox"), ("兔耳", "bunny")):
        if ear_tag in accessories:
            if label == "bunny":
                pieces += [f'<ellipse cx="232" cy="155" rx="18" ry="64" fill="{style["hair_color"]}" transform="rotate(-12 232 155)"/><ellipse cx="232" cy="155" rx="8" ry="43" fill="#f3bdc7" transform="rotate(-12 232 155)"/>', f'<ellipse cx="368" cy="155" rx="18" ry="64" fill="{style["hair_color"]}" transform="rotate(12 368 155)"/><ellipse cx="368" cy="155" rx="8" ry="43" fill="#f3bdc7" transform="rotate(12 368 155)"/>']
            else:
                pieces += [f'<path d="M209 176 L221 100 L265 155 Z" fill="{style["hair_color"]}"/><path d="M391 176 L379 100 L335 155 Z" fill="{style["hair_color"]}"/><path d="M222 158 L228 126 L247 156 Z" fill="#e8a0ab" opacity=".7"/><path d="M378 158 L372 126 L353 156 Z" fill="#e8a0ab" opacity=".7"/>']
            break
    if "面具" in accessories:
        pieces += [f'<path d="M218 270 Q300 242 382 270 L366 336 Q300 362 234 336 Z" fill="{style["accent"]}" opacity=".55" stroke="{style["metal"]}" stroke-width="3"/>']
    return "".join(pieces)


def build_svg(card: dict[str, Any], style: dict[str, Any] | None = None) -> str:
    style = style or style_from_card(card)
    hair = style["hair_color"]
    hair_light = _lighten(hair, 0.34)
    hair_dark = _darken(hair, 0.42)
    outfit = style["outfit_color"]
    accent = style["accent"]
    metal = style["metal"]
    title = html.escape(f"{style['name']} · 程序化 Live2D 立绘")
    clothing = _body_svg(style)
    body_extras = _accessory_body_svg(style["accessories"], metal, accent, hair)
    features = _head_features_svg(style)
    defs = (
        '<defs>'
        f'<linearGradient id="l2d-hair-grad" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{hair_light}"/><stop offset=".52" stop-color="{hair}"/><stop offset="1" stop-color="{hair_dark}"/></linearGradient>'
        f'<linearGradient id="l2d-outfit-grad" x1=".1" y1="0" x2=".9" y2="1"><stop offset="0" stop-color="{_lighten(outfit, 0.18)}"/><stop offset=".55" stop-color="{outfit}"/><stop offset="1" stop-color="{_darken(outfit, 0.3)}"/></linearGradient>'
        f'<linearGradient id="l2d-skin-grad" x1=".2" y1="0" x2=".8" y2="1"><stop offset="0" stop-color="{style["skin"]}"/><stop offset="1" stop-color="{_mix(style["skin"], "#9c5650", 0.16)}"/></linearGradient>'
        f'<radialGradient id="l2d-iris-grad" cx=".42" cy=".34" r=".72"><stop offset="0" stop-color="{_lighten(style["eye_color"], 0.45)}"/><stop offset=".52" stop-color="{style["eye_color"]}"/><stop offset="1" stop-color="{_darken(style["eye_color"], 0.44)}"/></radialGradient>'
        '<radialGradient id="l2d-aura-grad" cx=".5" cy=".45" r=".62"><stop offset="0" stop-color="#9dbbd4" stop-opacity=".28"/><stop offset="1" stop-color="#9dbbd4" stop-opacity="0"/></radialGradient>'
        f'<linearGradient id="l2d-ground-grad" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="{accent}" stop-opacity="0"/><stop offset=".5" stop-color="{accent}" stop-opacity=".22"/><stop offset="1" stop-color="{accent}" stop-opacity="0"/></linearGradient>'
        '</defs>'
    )
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 600 820" class="l2d-svg" id="l2d-svg" role="img" aria-labelledby="l2d-title" data-expression="{style["expression"]}">'
        f'<title id="l2d-title">{title}</title>{defs}'
        f'<ellipse cx="300" cy="421" rx="262" ry="350" fill="url(#l2d-aura-grad)"/>'
        f'<ellipse cx="300" cy="798" rx="198" ry="15" fill="url(#l2d-ground-grad)"/>'
        '<g id="l2d-rig" class="l2d-rig">'
        f'<g id="l2d-hair-back" class="l2d-layer l2d-hair-back">{_hair_back(style["hair_style"], hair, hair_dark)}</g>'
        f'<g id="l2d-body" class="l2d-layer l2d-body">{clothing}{body_extras}</g>'
        '<g id="l2d-head" class="l2d-layer l2d-head">'
        f'<g id="l2d-face" class="l2d-face">{features}</g>'
        f'<g id="l2d-hair-front" class="l2d-layer l2d-hair-front">{_hair_front(style["hair_style"], hair, hair_light, hair_dark)}</g>'
        '</g></g></svg>'
    )
    return svg


def _render_model(card: dict[str, Any], fingerprint: str) -> tuple[dict[str, Any], str]:
    style = style_from_card(card)
    svg = build_svg(card, style)
    motions = {
        "idle": {"label": "呼吸待机", "loop": True, "period": 4.6, "breath_y": 4.2, "head_angle": 1.3, "hair_sway": 1.6},
        "talk": {"label": "说话", "loop": True, "period": 0.34, "mouth_cycle": ["small", "open", "mid", "wide", "mid", "small"]},
        "greet": {"label": "招呼", "loop": False, "seconds": 2.8, "head_angle": 7.0, "body_shift": 6.0},
        "nod": {"label": "点头", "loop": False, "seconds": 1.5, "head_pitch": 7.0},
    }
    layers = [
        {"id": "l2d-hair-back", "label": "后发", "kind": "hair", "motion": "head sway + gravity"},
        {"id": "l2d-body", "label": "身体与服装", "kind": "body", "motion": "breath + shoulder shift"},
        {"id": "l2d-head", "label": "脸、五官、前发", "kind": "head", "motion": "head sway + blink + gaze + mouth"},
        {"id": "l2d-hair-front", "label": "前发", "kind": "hair", "motion": "secondary sway"},
    ]
    model = {
        "schema": 1,
        "engine": ENGINE,
        "kind": "procedural-live2d-lite",
        "name": style["name"],
        "fingerprint": fingerprint,
        "generated_at": _now_iso(),
        "style": style,
        "layers": layers,
        "motions": motions,
        "expressions": [{"id": key, "label": EXPRESSION_LABELS[key]} for key in EXPRESSIONS],
        "viewport": {"width": 600, "height": 820, "base": [300, 420]},
        "svg_file": SVG_FILE,
    }
    return model, svg


def _slug(name: str, used: set[str]) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(name)).strip().rstrip(". ")
    cleaned = cleaned or "character"
    if cleaned.upper() in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}:
        cleaned = "_" + cleaned
    candidate = cleaned
    suffix = 2
    while candidate.lower() in used:
        candidate = f"{cleaned}-{suffix}"
        suffix += 1
    used.add(candidate.lower())
    return candidate


def ensure_live2d_project(project_dir: str | Path, *, force: bool = False, name: str | None = None) -> dict[str, Any]:
    """Materialise/refresh one puppet per character card.

    This function is cheap when the card fingerprint is unchanged.  It is called
    on project creation, cloning, opening the project and creating a character,
    which is what makes the puppet exist before the first chapter is written.
    """
    project_dir = Path(project_dir).resolve()
    paths = list_character_card_paths(project_dir)
    entries: list[tuple[str, dict[str, Any]]] = []
    used: set[str] = set()
    if paths:
        for card_path in paths:
            try:
                card = read_json(card_path)
            except Exception:
                continue
            if isinstance(card, dict):
                entries.append((card_path.parent.name, card))
    if not entries:
        try:
            payloads = load_character_card_payloads(project_dir)
        except Exception:
            payloads = []
        if isinstance(payloads, list):
            for card in payloads:
                if isinstance(card, dict):
                    entries.append((_slug(str(card.get("name") or "character"), used), card))
    folder = project_dir / LIVE2D_DIR
    folder.mkdir(parents=True, exist_ok=True)
    previous: dict[str, Any] = {}
    old_index: dict[str, Any] = {}
    index_path = folder / INDEX_FILE
    if index_path.is_file():
        try:
            old = read_json(index_path)
            if isinstance(old, dict):
                old_index = old
                previous = {str(item.get("dir") or ""): item for item in old.get("models") or [] if isinstance(item, dict)}
        except Exception:
            previous = {}
    # Fallback names were slugged while reading legacy aggregate cards; slug
    # once more against a clean set so the output directory is not suffixed.
    used = set()
    summaries: list[dict[str, Any]] = []
    rebuilt = 0
    for dirname, card in entries:
        safe_dir = _slug(dirname, used)
        fp = _fingerprint(card)
        target = folder / safe_dir
        model_path = target / MODEL_FILE
        svg_path = target / SVG_FILE
        current = previous.get(safe_dir)
        current_ok = False
        want_rebuild = bool(force and (name is None or str(card.get("name") or "") == name))
        if not want_rebuild and model_path.is_file() and svg_path.is_file():
            if current is not None and current.get("fingerprint") == fp:
                current_ok = True
            else:
                try:
                    stored = read_json(model_path)
                    current_ok = isinstance(stored, dict) and stored.get("fingerprint") == fp and stored.get("engine") == ENGINE
                except Exception:
                    current_ok = False
        if current_ok:
            try:
                stored = read_json(model_path)
                built = str(stored.get("generated_at") or current.get("generated_at") or "")
                style = stored.get("style") if isinstance(stored.get("style"), dict) else style_from_card(card)
            except Exception:
                current_ok = False
        if not current_ok:
            model, svg = _render_model(card, fp)
            _atomic_text(model_path, json.dumps(model, ensure_ascii=False, indent=2) + "\n")
            _atomic_text(svg_path, svg)
            rebuilt += 1
            style = model["style"]
            built = model["generated_at"]
        summaries.append({
            "name": str(card.get("name") or ""),
            "dir": safe_dir,
            "fingerprint": fp,
            "generated_at": built,
            "has_svg": True,
            "traits": {
                "hair_style": style["hair_style"],
                "hair_style_label": _HAIR_STYLE_LABELS.get(style["hair_style"], style["hair_style"]),
                "hair_color": style["hair_color_name"],
                "eye_color": style["eye_color_name"],
                "outfit_style": style["outfit_style"],
                "outfit_style_label": _OUTFIT_STYLE_LABELS.get(style["outfit_style"], style["outfit_style"]),
                "outfit_color": style["outfit_color_name"],
                "accessories": style.get("accessory_labels") or [],
                "expression": style["expression"],
                "expression_label": EXPRESSION_LABELS.get(style["expression"], style["expression"]),
            },
        })
    current_dirs = {item["dir"] for item in summaries}
    for stale in list(folder.iterdir()):
        if stale.is_dir() and stale.name not in current_dirs and stale.name in previous:
            shutil.rmtree(stale, ignore_errors=True)
    index = {"schema": 1, "engine": ENGINE, "updated_at": _now_iso(), "models": summaries}
    old_shape = {key: value for key, value in old_index.items() if key != "updated_at"}
    new_shape = {key: value for key, value in index.items() if key != "updated_at"}
    if old_shape == new_shape and old_index.get("updated_at"):
        # Keep a stable index mtime on cheap fingerprint checks so the web
        # cache and the file system are not touched by every dashboard poll.
        index["updated_at"] = old_index["updated_at"]
    else:
        _atomic_text(index_path, json.dumps(index, ensure_ascii=False, indent=2) + "\n")
    return {
        "ok": True, "engine": ENGINE, "count": len(summaries), "rebuilt": rebuilt,
        "models": summaries, "index": f"{LIVE2D_DIR}/{INDEX_FILE}",
    }


def live2d_payload(project_dir: str | Path, *, name: str | None = None, force: bool = False) -> dict[str, Any]:
    """Full payload for the Live2D studio: summaries plus rig JSON and SVG."""
    project_dir = Path(project_dir).resolve()
    summary = ensure_live2d_project(project_dir, force=force, name=name if force else None)
    folder = project_dir / LIVE2D_DIR
    models: list[dict[str, Any]] = []
    for entry in summary["models"]:
        target = folder / entry["dir"]
        try:
            model = read_json(target / MODEL_FILE)
            svg = (target / SVG_FILE).read_text(encoding="utf-8")
        except Exception:
            continue
        models.append({**entry, "model": model, "svg": svg})
    return {
        "ok": True, "engine": ENGINE, "kind": "procedural-live2d-lite",
        "count": len(summary["models"]), "rebuilt": summary["rebuilt"],
        "models": models, "index": summary["index"],
        "note": "按人物卡首次打开项目即生成；修改人物卡后自动同步。由 Spinning Mist 原生渲染，无需外部编辑器或网络。",
    }


def model_asset_path(project_dir: str | Path, dirname: str, filename: str = SVG_FILE) -> Path | None:
    """Resolve one generated asset without allowing path traversal."""
    folder = Path(project_dir).resolve() / LIVE2D_DIR
    if not folder.is_dir() or dirname not in {p.name for p in folder.iterdir() if p.is_dir()}:
        return None
    if filename not in (SVG_FILE, MODEL_FILE):
        return None
    candidate = (folder / dirname / filename).resolve()
    try:
        candidate.relative_to(folder)
    except ValueError:
        return None
    return candidate if candidate.is_file() else None


def list_live2d_hd(project_dir: str | Path, *, name: str | None = None) -> list[dict[str, Any]]:
    """List installed high-fidelity Cubism bundles for a project.

    A bundle lives at ``live2d_hd/<id>/`` and contains a real ``.moc3``,
    ``*.model3.json``, textures, physics, motions and a small ``manifest.json``.
    The studio prefers these models whenever present; the Lite paper puppet is
    only used for characters that do not have an HD bundle yet.
    """
    root = Path(project_dir).resolve() / LIVE2D_HD_DIR
    if not root.is_dir():
        return []
    found: list[dict[str, Any]] = []
    for manifest_path in sorted(root.glob(f"*/{HD_MANIFEST_FILE}")):
        folder = manifest_path.parent
        try:
            manifest = read_json(manifest_path)
        except Exception:
            continue
        if not isinstance(manifest, dict):
            continue
        character = str(manifest.get("character") or manifest.get("name") or "").strip()
        if not character or (name and character != name):
            continue
        model_file = str(manifest.get("model_file") or "").strip()
        moc_file = str(manifest.get("moc_file") or "").strip()
        if not model_file or not moc_file:
            continue
        model_path = (folder / model_file).resolve()
        moc_path = (folder / moc_file).resolve()
        try:
            model_path.relative_to(folder)
            moc_path.relative_to(folder)
        except ValueError:
            continue
        if not model_path.is_file() or not moc_path.is_file():
            continue
        motion_groups: list[str] = []
        try:
            model3 = read_json(model_path)
            motion_groups = [str(key) for key in (model3.get("FileReferences", {}).get("Motions") or {}).keys()]
        except Exception:
            motion_groups = [str(key) for key in (manifest.get("motion_groups") or [])]
        found.append({
            "available": True,
            "id": folder.name,
            "name": character,
            "engine": str(manifest.get("engine") or "live2d-cubism-5"),
            "model_file": model_file,
            "moc_file": moc_file,
            "moc_bytes": moc_path.stat().st_size,
            "part_count": int(manifest.get("part_count") or 0),
            "parameter_count": int(manifest.get("parameter_count") or 0),
            "motion_count": int(manifest.get("motion_count") or len(motion_groups)),
            "motion_groups": motion_groups,
            "physics": bool(manifest.get("physics", True)),
            "auto_rig": str(manifest.get("auto_rig") or manifest.get("pipeline") or ""),
            "quality": str(manifest.get("quality") or "high-fidelity auto-rig"),
            "generated_at": str(manifest.get("generated_at") or ""),
            "source": str(manifest.get("source") or ""),
            "files": int(manifest.get("files") or 0),
        })
    return found
