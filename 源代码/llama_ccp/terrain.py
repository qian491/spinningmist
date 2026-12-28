"""Dice + previous-chapter-text driven procedural terrain 3DGS scenes.

v0.4.1 alignment pass
---------------------
Text and geometry are produced from ONE scene plan:

* previous-chapter keywords -> terrain candidates + geometry "text anchors"
* dice -> chosen archetype, ambient entity counts, landmark + modifier, hazard,
  fog/altitude/moisture/time
* the SAME entity plan builds the Gaussian splats (each splat is tagged with its
  structure id), the PLY, the literary summary and the model prompt
* ``alignment`` / ``verify_alignment`` checks every textual claim against
  measured geometry (structure Gaussian counts, roles, bbox, lighting, fog, ...)

The PLY is a procedural 3DGS-style point cloud (not a trained reconstruction):
x/y/z, normals, SH DC RGB, logit opacity, log scales, rotation quaternion.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
import re
import shutil
import struct
from pathlib import Path
from typing import Any

SH_C0 = 0.28209479177387814
TAU = math.tau
RENDER_VERSION = 2

ARCHETYPES: dict[str, dict[str, Any]] = {
    "harbor": {
        "label": "雾港潮汐码头", "keywords": ["海", "潮", "港", "码头", "渡", "船", "灯塔", "雾", "浪"],
        "landmarks": ["歪斜的系船桩", "搁浅的旧渡船", "长满藤壶的石阶", "悬在雾里的灯"],
        "palette": ["#203548", "#37566b", "#6d8fa1", "#d6b678"], "water": 0.24, "rise": 0.5,
    },
    "bell_tower": {
        "label": "钟楼石阶广场", "keywords": ["钟楼", "钟", "塔", "广场", "石阶", "台阶", "尖顶", "钟声"],
        "landmarks": ["钟楼尖顶", "断裂的钟绳", "石阶中央的铜环", "被磨平的石狮"],
        "palette": ["#2a2d34", "#4a4f55", "#8a8c86", "#c9a86a"], "water": 0.0, "rise": 0.8,
    },
    "warehouse": {
        "label": "旧仓库与暗道", "keywords": ["仓库", "渡鸦社", "木箱", "货栈", "煤道", "暗道", "地道", "隧道", "铁门"],
        "landmarks": ["半塌的货箱堆", "拱形砖梁", "生锈的铁门", "通往地下的暗道口"],
        "palette": ["#241d19", "#45372c", "#6d5945", "#c29055"], "water": 0.05, "rise": 0.25,
    },
    "library": {
        "label": "轨道图书馆", "keywords": ["图书馆", "书架", "书", "档案", "卷宗", "阅览", "典籍", "纸页"],
        "landmarks": ["悬浮阅览台", "顶到穹顶的书架", "轨道接驳口", "垂落的目录签"],
        "palette": ["#2d2433", "#4e3c59", "#8b6d7f", "#e0bd83"], "water": 0.0, "rise": 0.35,
    },
    "forest": {
        "label": "雾林秘径", "keywords": ["林", "树", "花", "草", "园", "藤", "叶", "根"],
        "landmarks": ["中空的巨树", "覆苔的石碑", "倒伏的枯木", "林间小径"],
        "palette": ["#1c2b24", "#2f4a3b", "#57785d", "#d9c477"], "water": 0.05, "rise": 0.65,
    },
    "mountain": {
        "label": "雾岭山道", "keywords": ["山", "崖", "坡", "峰", "栈道", "岭", "岩", "谷"],
        "landmarks": ["悬空栈道", "孤峰", "山神庙残墙", "风口经幡"],
        "palette": ["#252a2e", "#414b52", "#7c8a8f", "#e2d5b5"], "water": 0.0, "rise": 1.0,
    },
    "street": {
        "label": "雾港旧街", "keywords": ["街", "巷", "市集", "路灯", "城", "铺", "招牌", "石路"],
        "landmarks": ["弯巷转角的招牌", "煤气路灯", "拱形门洞", "湿亮石板路"],
        "palette": ["#1f252e", "#35414c", "#6f7b82", "#e3b36d"], "water": 0.0, "rise": 0.3,
    },
    "snow": {
        "label": "霜雪荒原", "keywords": ["雪", "冰", "霜", "寒", "冻", "极地", "冰川"],
        "landmarks": ["冰封的石柱", "风吹开的岩脊", "雪下残垣", "孤零零的界碑"],
        "palette": ["#26313c", "#516779", "#a7bccb", "#f2eee6"], "water": 0.02, "rise": 0.55,
    },
    "wasteland": {
        "label": "未定之境", "keywords": [],
        "landmarks": ["孤立的残柱", "分叉的土径", "风化的石堆", "倒塌的界墙"],
        "palette": ["#2a2824", "#4d463c", "#877b67", "#d5b986"], "water": 0.0, "rise": 0.45,
    },
}

TIME_OF_DAY = ["拂晓薄雾", "阴云正午", "暮色黄昏", "深夜无月", "雨雾清晨", "寒潮夜半"]
TIME_TINTS: dict[str, tuple[float, float, float]] = {
    "拂晓薄雾": (0.90, 0.98, 1.05), "阴云正午": (0.96, 0.98, 1.0), "暮色黄昏": (1.10, 0.95, 0.82),
    "深夜无月": (0.72, 0.82, 1.05), "雨雾清晨": (0.92, 0.99, 1.02), "寒潮夜半": (0.80, 0.94, 1.10),
}
HAZARDS = ["湿滑的青苔石面", "突然收窄的通道", "看不见底的暗水洼", "若有若无的铃声回响", "摇摇欲坠的旧梁", "遮蔽视线的浓雾"]
HAZARD_KINDS = ["moss", "passage", "puddle", "bell", "beam", "dense_fog"]
HAZARD_DESC = [
    "青苔贴着石面蔓延，脚下一滑便会失去平衡。", "两侧石壁向中间挤压，只剩一人侧身通过的缝隙。",
    "一洼暗水反着微光，看不清深浅。", "梁下悬着一枚旧铜铃，风一过便发出若有若无的响声。",
    "头顶的旧梁歪斜着，灰尘不断从缝隙里落下。", "浓雾贴地堆叠，几步之外只剩模糊轮廓。",
]
LANDMARK_ADJ = ["倾斜的", "半毁的", "被藤蔓缠住的", "泛着冷光的", "埋在雾里的", "新近出现的"]
MODIFIER_DESC = {
    "倾斜的": "地标整体沿一侧倾摆，重心偏移。",
    "半毁的": "地标残去近半，脚下添了一堆碎屑。",
    "被藤蔓缠住的": "地标外缘缠着成团的藤蔓高斯。",
    "泛着冷光的": "地标周围浮着一圈冷色光晕高斯。",
    "埋在雾里的": "地标半截被局部雾团包住。",
    "新近出现的": "地标基座周围有一圈崭新的亮色界环。",
}

# Previous-chapter text anchors -> geometry kinds.
ANCHOR_RULES = [
    ("钟楼", "tower"), ("钟绳", "rope"), ("铜环", "ring"), ("石狮", "statue"), ("渡船", "boat"), ("渔船", "boat"),
    ("木箱", "crates"), ("铁门", "gate"), ("书架", "shelves"), ("路灯", "lamp"), ("藤蔓", "vines"), ("石阶", "stairs"),
    ("石柱", "pillar"), ("界碑", "stele"), ("巨树", "tree"), ("枯木", "log"), ("栈道", "plank"), ("石碑", "stele"),
    ("货箱", "crates"), ("目录签", "tags"), ("经幡", "flags"), ("招牌", "sign"), ("门洞", "arch"), ("石墙", "wall"),
]
# Kind -> base landmark label knowledge (used for anchor satisfaction and descriptions).
LANDMARK_KIND_RULES = [
    ("钟楼尖顶", "spire"), ("钟绳", "rope"), ("铜环", "ring"), ("石狮", "statue"), ("系船桩", "post"), ("旧渡船", "boat"),
    ("石阶", "stairs"), ("悬在雾里的灯", "lamp"), ("货箱", "crates"), ("砖梁", "arches"), ("铁门", "gate"),
    ("暗道口", "tunnel"), ("阅览台", "platform"), ("书架", "shelves"), ("接驳口", "tracks"), ("目录签", "tags"),
    ("巨树", "tree"), ("石碑", "stele"), ("枯木", "log"), ("小径", "path"), ("栈道", "plank"), ("孤峰", "peak"),
    ("残墙", "shrine"), ("经幡", "flags"), ("招牌", "sign"), ("路灯", "lamp"), ("门洞", "arch"), ("石板路", "road"),
    ("石柱", "pillar"), ("岩脊", "ridge"), ("残垣", "wall"), ("界碑", "stele"), ("残柱", "pillar"), ("土径", "path"),
    ("石堆", "cairn"), ("界墙", "wall"),
]
LANDMARK_DESC = {
    "spire": "塔尖自钟楼顶层层收窄，直指雾中的天光。", "rope": "一根断裂的钟绳从梁上垂下，绳结悬在离地一人高的位置。",
    "ring": "铜环嵌在石阶正中，被无数脚步磨得发亮。", "statue": "石狮蹲坐在方形基座上，轮廓被水汽和岁月磨钝。",
    "post": "系船桩斜插在栈道边，桩身缠着发黑的旧缆。", "boat": "旧渡船的船身横在岸边，桅杆斜指天空。",
    "stairs": "一段开裂的石阶斜斜抬起，阶面覆着湿苔。", "lamp": "一盏灯悬在细长的灯架上，光晕被雾切成毛边。",
    "crates": "货箱堆叠成两层，箱角已经发霉。", "arches": "一道拱形砖梁横跨头顶，砖缝里渗着潮气。",
    "gate": "生锈的铁门半掩着，门轴在风里轻轻呻吟。", "tunnel": "通往地下的暗道口只有半人高，里面看不到底。",
    "platform": "悬浮阅览台停在高窗漏下的光柱里，下方没有支撑。", "shelves": "弧形书架一直顶到穹顶，像一圈圈收紧的肋骨。",
    "tracks": "轨道接驳口从长廊地面穿过，枕木被磨得发亮。", "tags": "一串串目录签从高处垂落，在气流里轻碰。",
    "tree": "巨树中空的树干比人还宽，根须拱出地面。", "stele": "石碑半边埋在土里，碑面覆着厚苔。",
    "log": "倒伏的枯木横在路边，树皮一按就陷下去。", "path": "一条窄径从脚下分出去，被落叶遮去大半。",
    "plank": "悬空栈道贴着崖壁伸出，木板在风里轻颤。", "peak": "孤峰从雾海里冒出一个尖角，像被刀削过。",
    "shrine": "山神庙只剩一堵残墙，墙头长满荒草。", "flags": "风口拴着一排经幡，布条被吹得几乎拉平。",
    "sign": "弯巷转角的招牌斜挂着，字迹被雨水泡花。", "arch": "拱形门洞把巷子压成一道窄缝，门楣落着灰。",
    "road": "湿亮的石板路一直铺到巷子尽头，反着路灯的光。", "pillar": "石柱半截被冰封住，柱面结着薄霜。",
    "ridge": "岩脊从雪里翻出来，边缘像被风削过。", "wall": "残垣塌了一半，砖石散在脚边。",
    "cairn": "风化的石堆垒到膝盖高，顶上压着一块黑石。", "marker": "一座不起眼的路标立在空地上。",
}

# Ambient entities: (kind, label, unit, min_count, max_count, weight)
AMBIENT_SPECS: dict[str, list[tuple[str, str, str, int, int, float]]] = {
    "harbor": [("water", "潮水水面", "片", 1, 1, 1.0), ("pier", "潮湿的木板栈道", "段", 2, 3, 1.2), ("rocks", "礁石岸线", "处", 2, 3, 1.0), ("boat", "旧渡船", "艘", 1, 2, 1.1), ("lamp", "水面灯影", "盏", 1, 2, 0.7)],
    "bell_tower": [("tower", "高耸的钟楼", "座", 1, 1, 1.4), ("stairs", "石阶", "级", 4, 6, 1.1), ("posts", "石墩", "个", 3, 5, 0.9), ("lamp", "灯柱", "根", 2, 3, 0.8)],
    "warehouse": [("crates", "货箱", "堆", 2, 3, 1.2), ("arches", "拱形砖梁", "道", 2, 3, 1.1), ("gate", "生锈的铁门", "扇", 1, 1, 0.9), ("floor", "潮湿的地砖", "片", 1, 1, 0.8)],
    "library": [("shelves", "弧形书架长廊", "列", 3, 4, 1.4), ("platform", "悬浮阅览平台", "座", 1, 2, 1.0), ("tracks", "轨道接驳口", "段", 1, 2, 0.8), ("tags", "垂落的目录签", "串", 2, 3, 0.7)],
    "forest": [("trees", "密林古树", "棵", 5, 8, 1.4), ("roots", "盘根错节的树根", "处", 3, 4, 0.9), ("path", "林间小径", "条", 1, 1, 0.8), ("leaves", "压低的树冠", "片", 2, 3, 0.9)],
    "mountain": [("ridge", "陡峭山岭", "道", 2, 3, 1.4), ("plank", "贴崖栈道", "段", 2, 3, 1.0), ("peak", "云雾里的峰顶", "座", 1, 2, 0.9), ("shrine", "山神庙残墙", "堵", 1, 1, 0.8)],
    "street": [("buildings", "层叠的屋顶", "排", 3, 4, 1.3), ("road", "湿亮石板路", "条", 1, 2, 1.0), ("lamp", "煤气路灯", "盏", 3, 4, 0.9), ("sign", "弯巷招牌", "块", 2, 3, 0.8)],
    "snow": [("snow_hill", "起伏的雪丘", "座", 3, 4, 1.3), ("rocks", "露出雪面的黑岩", "处", 3, 4, 1.0), ("pillar", "冰封石柱", "根", 1, 2, 0.9), ("stele", "孤零零的界碑", "块", 1, 1, 0.7)],
    "wasteland": [("ridge", "低矮土丘", "座", 3, 4, 1.2), ("pillar", "孤立的残柱", "根", 2, 3, 1.0), ("path", "分叉的土径", "条", 1, 2, 0.9), ("cairn", "风化的石堆", "处", 2, 3, 0.8), ("wall", "倒塌的界墙", "堵", 1, 1, 0.8)],
}


def _hex(value: str) -> tuple[float, float, float]:
    h = value.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))  # type: ignore[return-value]


def _mix(a: tuple[float, float, float], b: tuple[float, float, float], t: float) -> tuple[float, float, float]:
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t)


def _tint(color: tuple[float, float, float], tint: tuple[float, float, float], strength: float = 1.0) -> tuple[float, float, float]:
    return tuple(max(0.0, min(1.0, color[i] * (1.0 + (tint[i] - 1.0) * strength))) for i in range(3))  # type: ignore[return-value]


def _rng(seed: int, chapter: int, reroll: int) -> random.Random:
    return random.Random(f"{seed}:{chapter}:terrain:{reroll}")


def _dice(rng: random.Random, sides: int) -> int:
    return rng.randint(1, sides)


def _candidate_archetypes(previous_text: str, rng: random.Random) -> tuple[list[dict[str, Any]], dict[str, int]]:
    text = str(previous_text or "")
    scores: dict[str, int] = {}
    for key, archetype in ARCHETYPES.items():
        hits = sum(text.count(word) for word in archetype["keywords"])
        if hits:
            scores[key] = hits
    ranked = sorted(ARCHETYPES, key=lambda key: (-scores.get(key, 0), key))
    top = ranked[0] if scores else None
    others = [key for key in ARCHETYPES if key != top]
    rng.shuffle(others)
    picked = [others[0], others[1], others[2]] if top is None else [top, others[0], others[1]]
    candidates = []
    for key in picked:
        archetype = ARCHETYPES[key]
        candidates.append({
            "id": key, "name": archetype["label"], "keywords": [word for word in archetype["keywords"] if word in text],
            "score": scores.get(key, 0), "reason": "前文关键词命中" if scores.get(key, 0) else "骰子引入的新地貌可能",
        })
    return candidates, scores


def _landmark_kind(label: str) -> str:
    for needle, kind in LANDMARK_KIND_RULES:
        if needle in label:
            return kind
    return "marker"


def _clean_landmark(label: str) -> str:
    """Strip baked-in adjective phrases so dice modifiers never double up (倾斜的歪斜的…)."""
    text = str(label)
    prefixes = [
        "歪斜的", "搁浅的", "长满藤壶的", "悬在雾里的", "断裂的", "石阶中央的", "被磨平的", "半塌的", "生锈的", "通往地下的",
        "悬浮", "顶到穹顶的", "垂落的", "中空的", "覆苔的", "倒伏的", "悬空", "风口", "弯巷转角的", "煤气", "拱形", "湿亮",
        "冰封的", "风吹开的", "雪下", "孤零零的", "孤立的", "分叉的", "风化的", "倒塌的", "石阶中央",
    ]
    for prefix in prefixes:
        if text.startswith(prefix):
            text = text[len(prefix):]
            break
    if text.startswith("的"):
        text = text[1:]
    return text or str(label)


def _visibility_phrase(level: int) -> str:
    if level >= 5:
        return "能见度很低，浓雾贴地流动"
    if level >= 3:
        return "能见度较低，远景被雾切成剪影"
    return "能见度尚可，远处轮廓清晰"


def _moisture_phrase(level: int) -> str:
    if level >= 5:
        return "空气潮湿得能拧出水"
    if level >= 3:
        return "空气带着凉意与水汽"
    return "空气偏干冷"


def _height(x: float, z: float, params: dict[str, float], shore: float) -> float:
    h = math.sin(x * 2.1 + params["phase"]) * math.cos(z * 1.7 - params["phase"] * 0.6) * 0.34
    h += math.sin((x + z) * 3.3 + params["phase"] * 1.7) * 0.12
    h *= params["rise"]
    if shore > 0:
        h = h * max(0.15, 1.0 - max(0.0, x) * 1.1) - max(0.0, x) * 0.35
    return h


def _allocate(total: int, weights: list[float], minimums: list[int]) -> list[int]:
    """Integer allocation summing exactly to total, respecting minimums."""
    n = len(weights)
    if total <= sum(minimums):
        return list(minimums)
    spare = total - sum(minimums)
    wsum = sum(weights) or 1.0
    raw = [spare * w / wsum for w in weights]
    out = [minimums[i] + int(raw[i]) for i in range(n)]
    remainder = total - sum(out)
    order = sorted(range(n), key=lambda i: -(raw[i] - int(raw[i])))
    for i in range(remainder):
        out[order[i % n]] += 1
    return out


def _unit_offsets(units: int, spacing: float, rng: random.Random) -> list[tuple[float, float]]:
    if units <= 1:
        return [(0.0, 0.0)]
    cols = math.ceil(math.sqrt(units))
    rows = math.ceil(units / cols)
    offsets = []
    for u in range(units):
        col, row = u % cols, u // cols
        dx = (col - (cols - 1) / 2.0) * spacing + rng.uniform(-0.025, 0.025)
        dz = (row - (rows - 1) / 2.0) * spacing + rng.uniform(-0.025, 0.025)
        offsets.append((dx, dz))
    return offsets


def _build_kind(kind: str, n: int, units: int, rng: random.Random, palette: list[str], cx: float = 0.0, cz: float = 0.0, tilt: float = 0.0, base_y: float = 0.0, tint: tuple[float, float, float] = (1.0, 1.0, 1.0), accent_strength: float = 1.0) -> list[tuple[float, float, float, tuple[float, float, float], float, float]]:
    """Build ``n`` splat tuples (x,y,z,rgb,size,opacity) for a named entity kind."""
    if n <= 0:
        return []
    pal = [tuple(max(0.0, min(1.0, c * (1.0 + (tint[i] - 1.0) * 0.8))) for i, c in enumerate(_hex(h))) for h in palette]
    dark, g1, g2, accent = pal[0], pal[1], pal[2], pal[3]
    green = _hex("#2f6b3f")
    leaf = _hex("#3c6b4c")
    water_c = _hex("#294b63")
    snow_c = _hex("#c7d7e2")
    cool = _hex("#b9ddff")
    blue = _hex("#1d3348")
    out: list[tuple[float, float, float, tuple[float, float, float], float, float]] = []

    def add(x: float, y: float, z: float, c: tuple[float, float, float], size: float, op: float) -> None:
        out.append((x, y, z, c, size, op))

    def jitter_color(c: tuple[float, float, float], amount: float = 0.07) -> tuple[float, float, float]:
        return tuple(max(0.0, min(1.0, c[i] + rng.uniform(-amount, amount))) for i in range(3))  # type: ignore[return-value]

    def column(x0: float, z0: float, count: int, w: float, h: float, base: float, c1: tuple[float, float, float], c2: tuple[float, float, float], size: float, taper: bool = True, lean: float = 0.0) -> None:
        for _ in range(count):
            t = rng.random()
            y = base + t * h
            radius = w * (1.0 - 0.45 * t if taper else 1.0)
            ang = rng.random() * TAU
            # Outer shell (not a solid volume): crisp architectural silhouettes
            # at a fraction of the Gaussian budget.
            rr = radius * (0.88 + rng.random() * 0.14)
            color = jitter_color(_mix(c1, c2, t), 0.045)
            add(x0 + math.cos(ang) * rr + lean * (y - base), y, z0 + math.sin(ang) * rr, color, rng.uniform(size * 0.78, size * 1.2), rng.uniform(0.76, 0.96))

    def box(x0: float, z0: float, count: int, w: float, h: float, depth: float, base: float, c1: tuple[float, float, float], c2: tuple[float, float, float], size: float, lean: float = 0.0) -> None:
        for _ in range(count):
            face = rng.randrange(5)
            if face == 0:  # top
                x = x0 + rng.uniform(-w, w); z = z0 + rng.uniform(-depth, depth); y = base + h
            elif face <= 2:  # front / back
                x = x0 + rng.uniform(-w, w); y = base + rng.random() * h; z = z0 + (-depth if face == 1 else depth)
            else:  # left / right
                y = base + rng.random() * h; z = z0 + rng.uniform(-depth, depth); x = x0 + (-w if face == 3 else w)
            t = (y - base) / max(1e-4, h)
            add(x + lean * (y - base), y, z, jitter_color(_mix(c1, c2, t), 0.045), rng.uniform(size * 0.76, size * 1.18), rng.uniform(0.72, 0.95))

    def ellipse(x0: float, z0: float, count: int, y: float, rx: float, rz: float, ry: float, c1: tuple[float, float, float], c2: tuple[float, float, float], size: float, op_lo: float, op_hi: float) -> None:
        for _ in range(count):
            ang = rng.random() * TAU
            rr = math.sqrt(rng.random())
            t = rng.random()
            add(x0 + math.cos(ang) * rx * rr, y + rng.uniform(-ry, ry), z0 + math.sin(ang) * rz * rr, jitter_color(_mix(c1, c2, t)), rng.uniform(size * 0.7, size * 1.35), rng.uniform(op_lo, op_hi))

    def strip(x0: float, z0: float, count: int, length: float, width: float, base: float, rise: float, c1: tuple[float, float, float], c2: tuple[float, float, float], size: float, axis: str = "x", op_lo: float = 0.65, op_hi: float = 0.95) -> None:
        for _ in range(count):
            t = rng.random()
            across = rng.uniform(-width, width)
            if axis == "x":
                x, z = x0 + (t - 0.5) * length, z0 + across
            else:
                x, z = x0 + across, z0 + (t - 0.5) * length
            add(x, base + t * rise + rng.uniform(-0.012, 0.012), z, jitter_color(_mix(c1, c2, t)), rng.uniform(size * 0.7, size * 1.25), rng.uniform(op_lo, op_hi))

    # ---- grouped vertical / boxed entities ---------------------------------
    if kind in ("tower",):
        if n < 40:
            column(cx, cz, n, 0.20, 0.74, 0.16 + base_y, g1, g2, 0.032, taper=True, lean=tilt)
            return out
        base_n = max(4, int(n * 0.18))
        upper_n = max(4, int(n * 0.16))
        roof_n = max(4, int(n * 0.22))
        ring_n = max(3, min(16, int(n * 0.06)))
        window_n = max(2, min(12, int(n * 0.03)))
        shaft_n = max(4, n - base_n - upper_n - roof_n - ring_n - window_n)
        roof_n = max(0, n - base_n - upper_n - shaft_n - ring_n - window_n)
        # Wide plinth -> tapered stone shaft -> belfry -> flared cornice ring ->
        # conical tiled roof, with a few warm loophole windows.
        box(cx, cz, base_n, 0.23, 0.115, 0.21, 0.045 + base_y, g1, g2, 0.027, lean=tilt)
        column(cx, cz, shaft_n, 0.145, 0.30, 0.145 + base_y, g1, g2, 0.024, taper=True, lean=tilt)
        column(cx, cz, upper_n, 0.108, 0.25, 0.435 + base_y, g1, g2, 0.022, taper=False, lean=tilt)
        for _ in range(ring_n):
            ang = rng.random() * TAU
            rad = 0.158 + rng.uniform(-0.012, 0.012)
            add(cx + math.cos(ang) * rad + tilt * 0.42, 0.43 + base_y + rng.uniform(-0.012, 0.012),
                cz + math.sin(ang) * rad, jitter_color(_mix(g2, accent, 0.38)), 0.022, 0.92)
        for _ in range(roof_n):
            t = rng.random()
            y = 0.68 + base_y + t * 0.33
            rad = max(0.008, 0.145 * (1.0 - t) ** 1.28 + 0.008)
            ang = rng.random() * TAU
            add(cx + math.cos(ang) * rad + tilt * (y - 0.68), y, cz + math.sin(ang) * rad,
                jitter_color(_mix(_mix(g1, g2, 0.55), accent, 0.14 + t * 0.28)), rng.uniform(0.018, 0.030) * (1.0 - 0.24 * t), rng.uniform(0.76, 0.95))
        for j in range(window_n):
            y = 0.23 + (j % 3) * 0.115 + rng.uniform(-0.010, 0.010)
            ang = j * 2.35 + rng.uniform(-0.25, 0.25)
            add(cx + math.cos(ang) * 0.149 + tilt * (y - 0.15), y + base_y, cz + math.sin(ang) * 0.149,
                jitter_color(accent, 0.02), 0.021, 0.94)
        return out[:n]
    if kind == "spire":
        for _ in range(n):
            t = rng.random()
            y = 0.985 + base_y + t * 0.50
            rad = max(0.004, 0.058 * (1.0 - t) ** 1.20 + 0.006)
            ang = rng.random() * TAU
            add(cx + math.cos(ang) * rad + tilt * (y - 0.985), y, cz + math.sin(ang) * rad,
                jitter_color(_mix(_mix(g1, g2, 0.45 + t * 0.25), accent, 0.18 + t * 0.24)), rng.uniform(0.018, 0.030) * (1.0 - 0.28 * t), rng.uniform(0.74, 0.95))
        return out
    if kind in ("post", "pillar", "statue", "stele", "shrine", "cairn", "sign", "marker", "peak"):
        params = {
            "post": (0.045, 0.34, 0.04, 0.026, g1, g2, False, 0.26), "pillar": (0.07, 0.56, 0.04, 0.038, g1, accent, True, 0.23),
            "statue": (0.10, 0.31, 0.04, 0.046, g2, g2, True, 0.22), "stele": (0.075, 0.42, 0.04, 0.042, g1, g2, True, 0.22),
            "shrine": (0.16, 0.34, 0.05, 0.052, g1, g2, False, 0.26), "cairn": (0.13, 0.17, 0.04, 0.044, g1, accent, True, 0.22),
            "sign": (0.022, 0.34, 0.04, 0.026, g1, g1, False, 0.24), "marker": (0.055, 0.28, 0.04, 0.035, g1, accent, True, 0.22),
            "peak": (0.21, 0.78, 0.05, 0.052, g1, g2, True, 0.34),
        }
        w, h, base, size, c1, c2, taper, spacing = params[kind]
        for idx, (dx, dz) in enumerate(_unit_offsets(units, spacing, rng)):
            count = n // units + (1 if idx < n % units else 0)
            column(cx + dx, cz + dz, count, w, h, base + base_y, c1, c2, size, taper=taper, lean=tilt)
        if kind == "sign":
            for dx, dz in _unit_offsets(units, 0.24, rng):
                box(cx + dx, cz + dz, max(4, n // 6), 0.11, 0.10, 0.015, 0.34 + base_y, accent, accent, 0.034)
        return out
    if kind in ("crates", "shelves", "platform", "buildings", "wall", "ruin", "log"):
        params = {
            "crates": (0.13, 0.17, 0.11, 0.04, g1, g2, 0.044, 0.27), "shelves": (0.10, 0.60, 0.06, 0.05, g1, g2, 0.046, 0.28),
            "platform": (0.24, 0.06, 0.20, 0.42, g2, accent, 0.052, 0.28), "buildings": (0.22, 0.48, 0.15, 0.05, g1, g2, 0.052, 0.32),
            "wall": (0.30, 0.21, 0.045, 0.05, g1, g2, 0.045, 0.36), "ruin": (0.19, 0.15, 0.05, 0.04, g1, g2, 0.044, 0.25),
            "log": (0.24, 0.09, 0.07, 0.05, g1, accent, 0.044, 0.22),
        }
        w, h, depth, base, c1, c2, size, spacing = params[kind]
        for idx, (dx, dz) in enumerate(_unit_offsets(units, spacing, rng)):
            count = n // units + (1 if idx < n % units else 0)
            box(cx + dx, cz + dz, count, w, h, depth, base + base_y, c1, c2, size, lean=tilt)
        return out
    if kind == "trees":
        for idx, (dx, dz) in enumerate(_unit_offsets(units, 0.33, rng)):
            count = n // units + (1 if idx < n % units else 0)
            trunk_n = int(count * 0.42)
            trunk_lean = rng.uniform(-0.08, 0.08) + tilt
            column(cx + dx, cz + dz, trunk_n, 0.045, 0.46, 0.04 + base_y, g1, g2, 0.038, taper=True, lean=trunk_lean)
            canopy_n = count - trunk_n
            for _ in range(canopy_n):
                ang = rng.random() * TAU
                ydir = rng.uniform(-1.0, 1.0)
                ring = math.sqrt(max(0.0, 1.0 - ydir * ydir))
                rr = 0.88 + rng.random() * 0.16
                add(cx + dx + math.cos(ang) * ring * 0.15 * rr, 0.58 + base_y + ydir * 0.135 * rr,
                    cz + dz + math.sin(ang) * ring * 0.15 * rr, jitter_color(_mix(leaf, g2, 0.15 + 0.42 * max(0.0, ydir)), 0.045),
                    rng.uniform(0.032, 0.054), rng.uniform(0.34, 0.58))
        return out
    if kind == "leaves":
        for idx, (dx, dz) in enumerate(_unit_offsets(units, 0.36, rng)):
            count = n // units + (1 if idx < n % units else 0)
            for _ in range(count):
                ang = rng.random() * TAU
                rr = math.sqrt(rng.random())
                add(cx + dx + math.cos(ang) * rr * 0.16, 0.50 + base_y + rng.uniform(-0.035, 0.035), cz + dz + math.sin(ang) * rr * 0.14,
                    jitter_color(_mix(leaf, g2, rng.random() * 0.5), 0.04), rng.uniform(0.036, 0.060), rng.uniform(0.32, 0.56))
        return out
    if kind == "boat":
        for idx, (dx, dz) in enumerate(_unit_offsets(units, 0.30, rng)):
            count = n // units + (1 if idx < n % units else 0)
            hull_n = int(count * 0.72)
            for _ in range(hull_n):
                t = rng.uniform(-1, 1)
                add(cx + dx + t * 0.25, (shore_y := base_y - 0.33) + 0.07 * (1 - t * t) + rng.uniform(-0.025, 0.03), cz + dz + rng.uniform(-0.075, 0.075), jitter_color(_mix(g1, g2, (t + 1) / 2)), rng.uniform(0.032, 0.062), rng.uniform(0.72, 0.94))
            rest = count - hull_n
            for _ in range(rest):
                add(cx + dx + rng.uniform(-0.015, 0.015), base_y - 0.26 + rng.random() * 0.55, cz + dz + rng.uniform(-0.015, 0.015), jitter_color(accent if rng.random() < 0.35 else g2), rng.uniform(0.02, 0.038), rng.uniform(0.7, 0.93))
        return out
    if kind in ("gate", "arch"):
        for idx, (dx, dz) in enumerate(_unit_offsets(units, 0.28, rng)):
            count = n // units + (1 if idx < n % units else 0)
            post_n = int(count * 0.36)
            column(cx + dx - 0.14, cz + dz, post_n, 0.05, 0.55, 0.05 + base_y, g1, g2, 0.042, taper=False, lean=tilt)
            column(cx + dx + 0.14, cz + dz, post_n, 0.05, 0.55, 0.05 + base_y, g1, g2, 0.042, taper=False, lean=tilt)
            box(cx + dx, cz + dz, count - 2 * post_n, 0.19, 0.10 if kind == "arch" else 0.07, 0.035, 0.58 + base_y, g2, accent, 0.045, lean=tilt)
        return out
    if kind in ("tunnel", "passage"):
        for _ in range(n):
            side = -1 if rng.random() < 0.5 else 1
            t = rng.random()
            add(cx + side * (0.135 + rng.uniform(-0.025, 0.025)), 0.04 + t * 0.24, cz + rng.uniform(-0.34, 0.34), jitter_color(_mix(dark, g2, t * 0.6)), rng.uniform(0.04, 0.075), rng.uniform(0.7, 0.95))
        return out
    if kind == "beam":
        for _ in range(n):
            t = rng.random()
            add(cx + (t - 0.5) * 0.46 + tilt * 0.2, 0.84 + (t - 0.5) * tilt * 0.4 + rng.uniform(-0.02, 0.02), cz + rng.uniform(-0.035, 0.035), jitter_color(_mix(g1, accent, t * 0.10)), rng.uniform(0.026, 0.043), rng.uniform(0.76, 0.96))
        return out
    if kind == "rope":
        for _ in range(n):
            t = rng.random()
            y = 0.90 - t * 0.62
            add(cx + tilt * (y - 0.4) + rng.uniform(-0.02, 0.02), y, cz + rng.uniform(-0.02, 0.02), jitter_color(accent if rng.random() < 0.3 else g2), rng.uniform(0.022, 0.038), rng.uniform(0.7, 0.95))
        return out
    if kind == "tags":
        for idx, (dx, dz) in enumerate(_unit_offsets(units, 0.26, rng)):
            count = n // units + (1 if idx < n % units else 0)
            for _ in range(count):
                y = rng.uniform(0.50, 0.96)
                add(cx + dx + rng.uniform(-0.045, 0.045), y, cz + dz + rng.uniform(-0.035, 0.035), jitter_color(accent if rng.random() < 0.4 else g2), rng.uniform(0.024, 0.045), rng.uniform(0.65, 0.9))
        return out
    if kind == "flags":
        strip(cx, cz - 0.2, n, 0.42, 0.015, 0.72 + base_y, 0.16, accent, g2, 0.036, axis="x", op_lo=0.68, op_hi=0.92)
        return out
    if kind == "lamp":
        for idx, (dx, dz) in enumerate(_unit_offsets(units, 0.29, rng)):
            count = n // units + (1 if idx < n % units else 0)
            post_n = max(1, int(count * 0.68))
            column(cx + dx, cz + dz, post_n, 0.024, 0.52, 0.04 + base_y, g1, g2, 0.028, taper=True, lean=tilt)
            ellipse(cx + dx, cz + dz, count - post_n, 0.60 + base_y, 0.044, 0.044, 0.042, accent, accent, 0.022, 0.10, 0.22)
        return out
    if kind == "bell":
        ellipse(cx, cz, n, 0.80 + base_y, 0.04, 0.04, 0.09, accent, g2, 0.035, 0.55, 0.9)
        return out
    if kind == "ring":
        for _ in range(n):
            ang = rng.random() * TAU
            r = 0.22 + rng.uniform(-0.025, 0.025)
            add(cx + math.cos(ang) * r, 0.045 + base_y + rng.uniform(0, 0.025), cz + math.sin(ang) * r, jitter_color(accent), rng.uniform(0.028, 0.046), rng.uniform(0.72, 0.95))
        return out
    if kind in ("moss",):
        ellipse(cx, cz, n, 0.045 + base_y, 0.34, 0.28, 0.012, green, _mix(green, g2, 0.45), 0.052, 0.62, 0.9)
        return out
    if kind in ("puddle",):
        ellipse(cx + 0.12, cz + 0.18, n, 0.035 + base_y, 0.20, 0.14, 0.008, blue, _mix(blue, g2, 0.35), 0.058, 0.35, 0.62)
        return out
    if kind == "water":
        ellipse(cx + 0.54, cz, n, -0.17 + base_y, 0.45, 0.84, 0.012, water_c, _mix(water_c, g2, 0.5), 0.10, 0.22, 0.46)
        return out
    if kind == "pier":
        for idx, (dx, dz) in enumerate(_unit_offsets(units, 0.0, rng)):
            count = n // units + (1 if idx < n % units else 0)
            strip(cx + 0.44, cz - 0.26 + idx * 0.13 + dz, count, 0.74, 0.055, -0.13 + base_y + rng.uniform(-0.015, 0.015), 0.015, g1, g2, 0.052, axis="x")
        return out
    if kind in ("rocks", "snow_hill"):
        for idx, (dx, dz) in enumerate(_unit_offsets(units, 0.33, rng)):
            count = n // units + (1 if idx < n % units else 0)
            if kind == "snow_hill":
                ellipse(cx + dx, cz + dz, count, 0.13 + base_y, 0.25, 0.21, 0.10, snow_c, g2, 0.072, 0.55, 0.86)
            else:
                box(cx + dx, cz + dz, count, 0.10, 0.075, 0.09, 0.04 + base_y, g1, g2, 0.048)
        return out
    if kind == "stairs":
        for u in range(units):
            t = u / max(1, units - 1)
            count = n // units + (1 if u < n % units else 0)
            for _ in range(count):
                add(cx - 0.24 + t * 0.48 + rng.uniform(-0.015, 0.015), 0.05 + t * 0.16 + rng.uniform(-0.012, 0.012), cz + rng.uniform(-0.16, 0.16), jitter_color(_mix(g1, g2, t)), rng.uniform(0.038, 0.062), rng.uniform(0.7, 0.95))
        return out
    if kind == "tracks":
        for idx, (dx, dz) in enumerate(_unit_offsets(units, 0.16, rng)):
            count = n // units + (1 if idx < n % units else 0)
            strip(cx, cz + dz, count, 0.72, 0.035, 0.04 + base_y, 0.0, g1, accent, 0.044, axis="x")
        return out
    if kind == "plank":
        for idx, (dx, dz) in enumerate(_unit_offsets(units, 0.13, rng)):
            count = n // units + (1 if idx < n % units else 0)
            strip(cx, cz + dz, count, 0.46, 0.045, 0.36 + idx * 0.065 + base_y, 0.10, g1, accent, 0.042, axis="x")
        return out
    if kind == "roots":
        for idx, (dx, dz) in enumerate(_unit_offsets(units, 0.22, rng)):
            count = n // units + (1 if idx < n % units else 0)
            ellipse(cx + dx, cz + dz, count, 0.06 + base_y, 0.11, 0.14, 0.035, g1, _mix(g1, green, 0.5), 0.042, 0.6, 0.9)
        return out
    if kind == "ridge":
        for idx, (dx, dz) in enumerate(_unit_offsets(units, 0.34, rng)):
            count = n // units + (1 if idx < n % units else 0)
            for _ in range(count):
                z = (rng.random() - 0.5) * 0.85
                x = cx + dx + rng.uniform(-0.12, 0.12) + tilt * 0.1
                y = 0.07 + base_y + max(0.0, 1 - abs(z) / 0.48) * rng.uniform(0.35, 0.72)
                add(x, y, cz + dz + z, jitter_color(_mix(g1, g2 if kind else accent, min(1, y))), rng.uniform(0.04, 0.075), rng.uniform(0.68, 0.94))
        return out
    if kind == "vines":
        for _ in range(n):
            ang = rng.random() * TAU
            rad = rng.uniform(0.10, 0.24)
            y = rng.uniform(0.06, 0.72)
            add(cx + math.cos(ang) * rad, y, cz + math.sin(ang) * rad * 0.8, jitter_color(green), rng.uniform(0.026, 0.048), rng.uniform(0.62, 0.9))
        return out
    if kind == "glow":
        ellipse(cx, cz, n, 0.56 + base_y, 0.16, 0.16, 0.17, cool, cool, 0.036, 0.012, 0.034)
        return out
    if kind == "buried_fog":
        ellipse(cx, cz, n, 0.46 + base_y, 0.24, 0.22, 0.15, (0.72, 0.8, 0.86), (0.8, 0.86, 0.9), 0.056, 0.010, 0.024)
        return out
    if kind == "fresh":
        for _ in range(n):
            ang = rng.random() * TAU
            r = 0.25 + rng.uniform(-0.018, 0.018)
            add(cx + math.cos(ang) * r, 0.055 + base_y + rng.uniform(0, 0.02), cz + math.sin(ang) * r, jitter_color(accent, 0.04), rng.uniform(0.026, 0.042), rng.uniform(0.75, 0.96))
        return out
    if kind == "rubble":
        box(cx, cz, n, 0.24, 0.11, 0.21, 0.04 + base_y, g1, g2, 0.046)
        return out
    if kind == "fog_puff":
        ellipse(cx, cz, n, 0.48 + base_y, 0.25, 0.23, 0.16, (0.7, 0.78, 0.84), (0.78, 0.84, 0.88), 0.05, 0.012, 0.03)
        return out
    # floor / road / path / generic strip
    if kind == "floor":
        strip(cx, cz, n, 1.15, 0.65, 0.035 + base_y, 0.0, g1, dark, 0.055, axis="x", op_lo=0.45, op_hi=0.78)
        return out
    if kind in ("road", "path"):
        for idx, (dx, dz) in enumerate(_unit_offsets(units, 0.20, rng)):
            count = n // units + (1 if idx < n % units else 0)
            strip(cx + dx, cz + dz, count, 0.95, 0.065 if kind == "path" else 0.15, 0.04 + base_y, 0.015, g1, g2, 0.05 if kind == "path" else 0.06, axis="x", op_lo=0.55, op_hi=0.9)
        return out
    if kind == "dense_fog":
        ellipse(cx, cz, n, 0.40 + base_y, 0.55, 0.55, 0.22, (0.74, 0.82, 0.88), (0.82, 0.87, 0.91), 0.13, 0.08, 0.20)
        return out
    # fallback: marker
    column(cx, cz, n, 0.06, 0.3, 0.04 + base_y, g1, accent, 0.036, taper=True, lean=tilt)
    return out


def _stats(points: list[dict[str, Any]]) -> dict[str, Any]:
    if not points:
        return {"gaussians": 0, "bbox": [0, 0, 0, 0, 0, 0], "centroid": [0, 0, 0]}
    xs = [p["x"] for p in points]
    ys = [p["y"] for p in points]
    zs = [p["z"] for p in points]
    return {
        "gaussians": len(points),
        "bbox": [round(min(xs), 3), round(min(ys), 3), round(min(zs), 3), round(max(xs), 3), round(max(ys), 3), round(max(zs), 3)],
        "centroid": [round(sum(xs) / len(xs), 3), round(sum(ys) / len(ys), 3), round(sum(zs) / len(zs), 3)],
    }


def _anchors_in_text(text: str, ambient_kinds: set[str], landmark_kind: str, hazard_kind: str, modifier: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for word, kind in ANCHOR_RULES:
        if word in text and word not in seen:
            seen.add(word)
            if kind == "vines":
                satisfied = modifier == "被藤蔓缠住的"
            else:
                satisfied = kind in ambient_kinds or kind == landmark_kind or kind == hazard_kind
            found.append({"word": word, "kind": kind, "satisfied_by_kind": satisfied, "inherited": not satisfied})
    return found


def generate_terrain(seed: int, chapter: int, previous_text: str = "", *, reroll: int = 0, gaussian_count: int = 18000, preview_limit: int = 360) -> tuple[dict[str, Any], list[dict[str, Any]], bytes]:
    rng = _rng(seed, chapter, reroll)
    text = str(previous_text or "")
    candidates, scores = _candidate_archetypes(text, rng)
    choice_roll = _dice(rng, len(candidates))
    chosen = candidates[choice_roll - 1]
    key = chosen["id"]
    arch = ARCHETYPES[key]
    rolls = [
        {"kind": "terrain_candidates", "label": "可能出现的地形", "notation": f"1d{len(candidates)}", "roll": choice_roll, "result": chosen["name"], "candidates": [c["name"] for c in candidates]},
        {"kind": "terrain_altitude", "label": "地势起伏", "notation": "1d6", "roll": _dice(rng, 6)},
        {"kind": "terrain_moisture", "label": "湿度/水汽", "notation": "1d6", "roll": _dice(rng, 6)},
        {"kind": "terrain_fog", "label": "能见度", "notation": "1d6", "roll": _dice(rng, 6)},
        {"kind": "terrain_hazard", "label": "地形危险", "notation": "1d6", "roll": _dice(rng, 6)},
        {"kind": "terrain_time", "label": "天时光线", "notation": "1d6", "roll": _dice(rng, 6)},
        {"kind": "terrain_landmark", "label": "地标类型", "notation": "1d6", "roll": _dice(rng, 6)},
    ]
    by_kind = {item["kind"]: item for item in rolls}
    altitude = by_kind["terrain_altitude"]["roll"]
    moisture = by_kind["terrain_moisture"]["roll"]
    fog_level = by_kind["terrain_fog"]["roll"]
    hazard_idx = by_kind["terrain_hazard"]["roll"] - 1
    hazard_label = HAZARDS[hazard_idx]
    hazard_kind = HAZARD_KINDS[hazard_idx]
    time_label = TIME_OF_DAY[by_kind["terrain_time"]["roll"] - 1]
    time_tint = TIME_TINTS[time_label]
    landmark_roll = by_kind["terrain_landmark"]["roll"]
    modifier = LANDMARK_ADJ[landmark_roll - 1]
    original_landmark = arch["landmarks"][(landmark_roll - 1) % len(arch["landmarks"])]
    base_landmark = _clean_landmark(original_landmark)
    landmark_label = modifier + base_landmark
    landmark_kind = _landmark_kind(original_landmark)
    rise = 0.35 + 0.11 * altitude * (arch["rise"] + 0.25)
    shore = float(arch["water"])

    ambient_specs = AMBIENT_SPECS[key]
    ambient_kinds = {spec[0] for spec in ambient_specs}
    anchor_info = _anchors_in_text(text, ambient_kinds, landmark_kind, hazard_kind, modifier)
    # Only two inherited anchors, in text order, to keep the scene readable.
    inherited = [item for item in anchor_info if item["inherited"]][:2]
    for item in anchor_info:
        if item["inherited"] and item not in inherited:
            item["skipped"] = True
    n = int(gaussian_count)
    # v3: more, smaller, much lighter wisps for true volumetric-looking fog.
    fog_target = max(18, min(int(n * 0.10), 24 + fog_level * 16))
    # v3 visual rebalance: fewer, flatter ground splats + a much richer
    # architecture / landmark layer so silhouettes stay crisp at high density.
    base_weights = [0.36, 0.27, 0.23, 0.075] + ([0.065] * len(inherited))
    minimums = [max(30, int(n * 0.25)), max(len(ambient_specs) * 3, int(n * 0.08)), 12, 8] + ([10] * len(inherited))
    allocations = _allocate(n - fog_target, base_weights, minimums)
    ground_target = allocations[0]
    ambient_target = allocations[1]
    landmark_target = allocations[2]
    hazard_target = allocations[3]
    inherited_targets = allocations[4:]

    params = {"phase": rng.random() * TAU, "rise": rise}
    palette = arch["palette"]
    splats: list[dict[str, Any]] = []
    structures: list[dict[str, Any]] = []

    def record(sid: str, label: str, kind: str, role: str, count: int, unit: str, claim: str, pts: list[tuple[float, float, float, tuple[float, float, float], float, float]], description: str = "", extra: dict[str, Any] | None = None) -> None:
        base_points = [{"x": round(p[0], 5), "y": round(p[1], 5), "z": round(p[2], 5), "r": round(p[3][0], 4), "g": round(p[3][1], 4), "b": round(p[3][2], 4), "size": round(p[4], 5), "opacity": round(p[5], 4), "role": role, "sid": sid} for p in pts]
        splats.extend(base_points)
        info = {"id": sid, "label": label, "kind": kind, "role": role, "count": count, "unit": unit, "claim": claim, "description": description, **_stats(base_points)}
        if extra:
            info["evidence"] = extra
        structures.append(info)

    # 1) Ground: heightfield + moisture scaling; mean size is measured for alignment.
    ground_pts: list[tuple[float, float, float, tuple[float, float, float], float, float]] = []
    side = max(1, int(math.sqrt(max(1, ground_target))))
    ground_palette = [_hex(h) for h in palette]
    g_dark, g_mid, g_light = ground_palette[0], ground_palette[1], ground_palette[2]
    wet_color = (0.105, 0.16, 0.195)
    moisture_factor = 0.78 + 0.085 * moisture
    while len(ground_pts) < ground_target:
        ix = len(ground_pts) % side
        iz = (len(ground_pts) // side) % side
        x = ((ix + rng.random()) / side * 2 - 1) * 1.16
        z = ((iz + rng.random()) / side * 2 - 1) * 1.16
        y = _height(x, z, params, shore) + rng.uniform(-0.035, 0.035) + 0.03
        # Coherent height + low-frequency ripple palette: reads as one mossy floor
        # instead of thousands of unrelated confetti coloured dots.
        h_t = max(0.0, min(1.0, (y + 0.24) / 0.70))
        ripple = 0.5 + 0.5 * math.sin(x * 4.1 + params["phase"]) * math.cos(z * 3.2 - params["phase"] * 0.6)
        ripple2 = 0.5 + 0.5 * math.sin((x - z) * 8.2 + params["phase"] * 1.8)
        t = max(0.0, min(1.0, 0.18 + 0.38 * h_t + 0.26 * ripple + 0.13 * ripple2))
        low_mix = _mix(g_dark, g_mid, 0.42)
        high_mix = _mix(g_mid, g_light, 0.50)
        color = _mix(low_mix, high_mix, t * t * (3.0 - 2.0 * t))
        if moisture > 3:
            color = _mix(color, wet_color, min(0.30, (moisture - 3) * 0.065))
        color = _tint(color, time_tint, 0.62)
        color = tuple(max(0.0, min(1.0, color[i] + rng.uniform(-0.012, 0.012))) for i in range(3))
        size = rng.uniform(0.0065, 0.0132) * (0.86 + 0.052 * moisture)
        ground_pts.append((x, y, z, color, size, rng.uniform(0.46, 0.80)))
    record("ground", "地形基底", "ground", "ground", 1, "片", "", ground_pts, "由高度场与湿度/天时着色的地面高斯")
    # Effective major-axis sigma after ground anisotropy, measured in world units.
    ground_mean_scale = round(1.85 * sum(p[4] for p in ground_pts) / max(1, len(ground_pts)), 5)
    ground_mean_rgb = [round(sum(p[3][i] for p in ground_pts) / max(1, len(ground_pts)), 4) for i in range(3)]

    # 2) Ambient entities (counts rolled so claims match geometry).
    ambient_weights = [spec[5] for spec in ambient_specs]
    ambient_alloc = _allocate(ambient_target, ambient_weights, [max(4, spec[3] * 2) for spec in ambient_specs])
    ambient_structures: list[dict[str, Any]] = []
    special_centers = {
        "tower": (0.0, 0.0), "water": (0.0, 0.0), "pier": (0.0, 0.0), "road": (0.0, 0.0),
        "tracks": (0.0, 0.0), "floor": (0.0, 0.0), "stairs": (0.0, -0.12), "ridge": (0.0, 0.1),
        "peak": (0.12, -0.12), "platform": (0.0, -0.1), "shelves": (0.0, 0.0),
        # Keep human-scale props out of the landmark footprint so the hero silhouette reads.
        "lamp": (0.48, 0.15), "posts": (-0.38, 0.25), "rocks": (-0.32, -0.25),
        "boat": (-0.30, 0.22), "snow_hill": (0.0, 0.18), "pillar": (-0.42, 0.18),
        "stele": (0.42, -0.20), "cairn": (0.35, -0.28), "wall": (0.20, 0.42),
        "buildings": (0.0, 0.34), "leaves": (0.0, 0.0), "trees": (0.0, 0.0),
        "roots": (0.0, 0.0), "plank": (0.0, 0.1), "shrine": (0.3, 0.25),
    }
    for spec, budget in zip(ambient_specs, ambient_alloc):
        kind, label, unit, lo, hi, _weight = spec
        units = rng.randint(lo, hi)
        center = special_centers.get(kind, (0.0, 0.0))
        pts = _build_kind(kind, budget, units, rng, palette, cx=center[0], cz=center[1], tint=time_tint)
        claim = f"{units}{unit}{label}"
        record(f"ambient-{kind}", label, kind, "ambient", units, unit, claim, pts, extra={"display_claim": claim})
        ambient_structures.append(structures[-1])

    # 3) Landmark + modifier (modifier changes geometry, not just wording).
    lm_center = {"spire": (0.0, 0.0), "rope": (0.12, 0.02), "ring": (0.0, -0.16), "statue": (-0.22, 0.12), "post": (0.3, 0.1), "boat": (0.3, 0.15), "stairs": (0.0, -0.15), "lamp": (0.28, -0.2), "crates": (-0.18, 0.12), "arches": (0.0, 0.0), "gate": (0.0, 0.2), "tunnel": (0.2, 0.1), "platform": (0.0, -0.1), "shelves": (0.0, 0.0), "tracks": (0.0, 0.0), "tags": (0.0, -0.15), "tree": (-0.18, 0.05), "stele": (-0.2, 0.15), "log": (0.15, 0.2), "path": (0.0, 0.0), "plank": (0.0, 0.0), "peak": (0.1, -0.1), "shrine": (0.22, 0.1), "flags": (0.0, 0.0), "sign": (0.22, 0.05), "arch": (0.0, 0.1), "road": (0.0, 0.0), "pillar": (-0.15, 0.0), "ridge": (0.0, 0.0), "wall": (0.12, 0.15), "cairn": (-0.15, 0.15), "marker": (0.0, 0.1)}.get(landmark_kind, (0.0, 0.0))
    lm_cx, lm_cz = lm_center
    tilt_value = 0.0
    if modifier == "倾斜的":
        tilt_value = 0.26 if rng.random() < 0.5 else -0.26
    if modifier == "被藤蔓缠住的":
        base_n = int(landmark_target * 0.72)
        vine_n = landmark_target - base_n
        lm_pts = _build_kind(landmark_kind, base_n, 1, rng, palette, cx=lm_cx, cz=lm_cz, tint=time_tint)
        lm_pts += _build_kind("vines", vine_n, 1, rng, palette, cx=lm_cx, cz=lm_cz)
        modifier_effects = {"vines_gaussians": vine_n, "vine_color": "#2f6b3f"}
    elif modifier == "泛着冷光的":
        glow_n = max(8, min(120, int(landmark_target * 0.035)))
        base_n = landmark_target - glow_n
        lm_pts = _build_kind(landmark_kind, base_n, 1, rng, palette, cx=lm_cx, cz=lm_cz, tint=time_tint)
        lm_pts += _build_kind("glow", glow_n, 1, rng, palette, cx=lm_cx, cz=lm_cz)
        modifier_effects = {"glow_gaussians": glow_n, "glow_color": "#b9ddff"}
    elif modifier == "埋在雾里的":
        fog_n = max(4, min(60, int(landmark_target * 0.012)))
        base_n = landmark_target - fog_n
        lm_pts = _build_kind(landmark_kind, base_n, 1, rng, palette, cx=lm_cx, cz=lm_cz, tint=time_tint)
        lm_pts += _build_kind("buried_fog", fog_n, 1, rng, palette, cx=lm_cx, cz=lm_cz)
        modifier_effects = {"buried_fog_gaussians": fog_n}
    elif modifier == "半毁的":
        base_n = int(landmark_target * 0.66)
        rubble_n = landmark_target - base_n
        lm_pts = _build_kind(landmark_kind, base_n, 1, rng, palette, cx=lm_cx, cz=lm_cz, tint=time_tint)
        lm_pts += _build_kind("rubble", rubble_n, 1, rng, palette, cx=lm_cx, cz=lm_cz)
        modifier_effects = {"rubble_gaussians": rubble_n, "remaining_ratio": round(base_n / max(1, landmark_target), 2)}
    elif modifier == "新近出现的":
        base_n = int(landmark_target * 0.75)
        fresh_n = landmark_target - base_n
        lm_pts = _build_kind(landmark_kind, base_n, 1, rng, palette, cx=lm_cx, cz=lm_cz, tint=time_tint)
        lm_pts += _build_kind("fresh", fresh_n, 1, rng, palette, cx=lm_cx, cz=lm_cz, tint=time_tint)
        modifier_effects = {"fresh_ring_gaussians": fresh_n}
    else:
        lm_pts = _build_kind(landmark_kind, landmark_target, 1, rng, palette, cx=lm_cx, cz=lm_cz, tilt=tilt_value, tint=time_tint)
        if modifier == "倾斜的":
            # Apply a global lean to every landmark point (flat landmarks included), then
            # measure the maximum horizontal displacement that was actually written into geometry.
            lean_pts = []
            shifts = []
            base_floor = min((point[1] for point in lm_pts), default=0.05)
            for (x, y, z, c, size, op) in lm_pts:
                # Pivot at the footprint so a leaning tower/spire stays anchored to
                # its base instead of shearing away like a floating cone.
                dx = tilt_value * (y - base_floor) + tilt_value * 0.55 * (z - lm_cz)
                lean_pts.append((x + dx, y, z, c, size, op))
                shifts.append(abs(dx))
            lm_pts = lean_pts
            modifier_effects = {"tilt": round(tilt_value, 2), "measured_x_shift": round(max(shifts) if shifts else 0.0, 3)}
        else:
            modifier_effects = {"no_extra_geometry": True}
    lm_pts = lm_pts[:landmark_target]
    while len(lm_pts) < landmark_target:
        lm_pts.append(lm_pts[-1] if lm_pts else (lm_cx, 0.1, lm_cz, _hex(palette[-1]), 0.04, 0.8))
    record("landmark", landmark_label, landmark_kind, "landmark", 1, "处", f"地标「{landmark_label}」", lm_pts, LANDMARK_DESC.get(landmark_kind, LANDMARK_DESC["marker"]), extra={"modifier": modifier, "base_label": base_landmark, "modifier_effects": modifier_effects})

    # 4) Hazard prop.
    hz_center = {"moss": (-0.16, -0.12), "passage": (0.12, 0.18), "puddle": (0.12, -0.18), "bell": (0.28, 0.15), "beam": (0.27, 0.20), "dense_fog": (0.0, 0.0)}[hazard_kind]
    hz_pts = _build_kind(hazard_kind, hazard_target, 1, rng, palette, cx=hz_center[0], cz=hz_center[1], tint=time_tint)
    hz_pts = hz_pts[:hazard_target]
    while len(hz_pts) < hazard_target:
        hz_pts.append(hz_pts[-1])
    record("hazard", hazard_label, hazard_kind, "hazard", 1, "处", f"地形危险「{hazard_label}」", hz_pts, HAZARD_DESC[hazard_idx], extra={"hazard_index": hazard_idx})

    # 5) Inherited text anchors (previous-chapter text -> actual geometry, beyond archetype ambient set).
    inherited_structures: list[dict[str, Any]] = []
    for idx, (item, budget) in enumerate(zip(inherited, inherited_targets)):
        kind = item["kind"]
        anchor_cx = -0.34 + 0.22 * idx
        anchor_cz = 0.34 - 0.12 * idx
        pts = _build_kind(kind, max(6, budget), 1, rng, palette, cx=anchor_cx, cz=anchor_cz, tint=time_tint)
        label = f"前文提到的{kind}" if kind != "vines" else "前文提到的藤蔓"
        # Prefer the actual matched word for readability, e.g. “前文提到的渡船”.
        label = f"前文提到的{item['word']}"
        claim = label
        record(f"anchor-{idx}", label, kind, "inherited", 1, "处", claim, pts, f"由上一章文本锚点「{item['word']}」触发并实际生成的 {kind} 几何", extra={"anchor_word": item["word"], "anchor_kind": kind})
        item["satisfied_by"] = structures[-1]["id"]
        inherited_structures.append(structures[-1])
    for item in anchor_info:
        if item.get("skipped"):
            item["satisfied_by"] = None
            continue
        if not item.get("satisfied_by") and not item.get("inherited"):
            item["satisfied_by"] = f"kind:{item['kind']}"

    # 6) Fog layer.
    fog_pts: list[tuple[float, float, float, tuple[float, float, float], float, float]] = []
    fog_color = _tint((0.72, 0.8, 0.86), time_tint, 0.35)
    for _ in range(fog_target):
        low = rng.random() < 0.82
        fy = rng.uniform(0.06, 0.42) if low else rng.uniform(0.46, 0.95)
        fsize = rng.uniform(0.055, 0.125) * (0.80 + 0.055 * fog_level)
        fopacity = rng.uniform(0.018, 0.055) * (0.82 + 0.05 * fog_level)
        fog_pts.append((rng.uniform(-1, 1), fy, rng.uniform(-1, 1), fog_color, fsize, fopacity))
    record("fog", "低空雾层", "fog", "atmosphere", 1, "层", "低空雾层", fog_pts, "与能见度骰子对应的半透明雾高斯")

    # 7) Exact N and per-role evidence.
    if len(splats) > n:
        excess = len(splats) - n
        # trim from the end of the landmark / hazard / fog only if budgets overflowed (should not).
        splats = splats[:n]
    elif len(splats) < n:
        for _ in range(n - len(splats)):
            splats.append({"x": round(rng.uniform(-1, 1), 5), "y": 0.9, "z": round(rng.uniform(-1, 1), 5), "r": 0.8, "g": 0.84, "b": 0.88, "size": 0.1, "opacity": 0.08, "role": "fog", "sid": "fog"})
    # Recompute structure stats from the final per-sid point lists (after any trim/pad).
    by_sid: dict[str, list[dict[str, Any]]] = {}
    for p in splats:
        by_sid.setdefault(p["sid"], []).append(p)
    for s in structures:
        pts_for = by_sid.get(s["id"], [])
        s.update(_stats(pts_for))
        if s["role"] == "atmosphere":
            s["gaussians"] = len(pts_for)
    # Surface normals for a real directional-light pass (stored in the standard
    # 3DGS PLY nxyz fields; legacy files simply left them zero).
    flat_normal_kinds = {"water", "puddle", "moss", "floor", "road", "path", "tracks", "stairs", "plank", "ring", "fresh"}
    for s in structures:
        pts_for = by_sid.get(s["id"], [])
        if not pts_for:
            continue
        bbox = s.get("bbox") or [0, 0, 0, 0, 0, 0]
        bcx, bcz = (bbox[0] + bbox[3]) * 0.5, (bbox[2] + bbox[5]) * 0.5
        bhy = max(0.04, (bbox[4] - bbox[1]) * 0.5)
        bhx = max(0.04, (bbox[3] - bbox[0]) * 0.5)
        bhz = max(0.04, (bbox[5] - bbox[2]) * 0.5)
        for point in pts_for:
            if s["role"] == "ground":
                eps = 0.015
                nx = -(_height(point["x"] + eps, point["z"], params, shore) - _height(point["x"] - eps, point["z"], params, shore)) / (2 * eps)
                nz = -(_height(point["x"], point["z"] + eps, params, shore) - _height(point["x"], point["z"] - eps, params, shore)) / (2 * eps)
                ny = 1.0
            elif s["kind"] in flat_normal_kinds:
                nx, ny, nz = 0.0, 1.0, 0.0
            else:
                nx = (point["x"] - bcx) / bhx
                nz = (point["z"] - bcz) / bhz
                ny = (point["y"] - (bbox[1] + bbox[4]) * 0.5) / bhy * 0.75
            norm = max(1e-6, math.sqrt(nx * nx + ny * ny + nz * nz))
            point["nx"], point["ny"], point["nz"] = round(nx / norm, 4), round(ny / norm, 4), round(nz / norm, 4)
    role_counts: dict[str, int] = {}
    for p in splats:
        role_counts[p["role"]] = role_counts.get(p["role"], 0) + 1
    if "fog" not in role_counts:
        role_counts["fog"] = 0
    if "ground" not in role_counts:
        role_counts["ground"] = 0
    fog_total = role_counts.get("fog", 0) + role_counts.get("hazard", 0) * 0  # hazard dense_fog counted in its structure

    landmark_struct = next(s for s in structures if s["role"] == "landmark")
    hazard_struct = next(s for s in structures if s["role"] == "hazard")
    fog_struct = next(s for s in structures if s["role"] == "atmosphere")
    fog_geometry_gaussians = fog_struct["gaussians"] + (hazard_struct["gaussians"] if hazard_kind == "dense_fog" else 0)

    # ---- Text summary: composed ONLY from the entities & measured values above ----
    ambient_claim_text = "、".join(s["claim"] for s in ambient_structures)
    anchor_sentence = ""
    if anchor_info:
        bits = []
        for item in anchor_info:
            if item.get("skipped"):
                bits.append(f"「{item['word']}」→ 超出继承上限，未生成几何（不写入场景要求）")
            elif (item.get("satisfied_by") or "").startswith("anchor-"):
                target = next(s for s in structures if s["id"] == item["satisfied_by"])
                bits.append(f"「{item['word']}」→ 新生成「{target['label']}」（{target['gaussians']} 高斯）")
            elif item.get("inherited"):
                bits.append(f"「{item['word']}」→ 未生成几何（不写入场景要求）")
            else:
                bits.append(f"「{item['word']}」→ 由场景中的 {item['kind']} 几何承载")
        anchor_sentence = "上章文本锚点：" + "；".join(bits) + "。"
    visibility = _visibility_phrase(fog_level)
    moist_text = _moisture_phrase(moisture)
    summary = (
        f"{arch['label']}地形。实际生成的场景：{ambient_claim_text}。"
        f"地标「{landmark_label}」：{LANDMARK_DESC.get(landmark_kind, LANDMARK_DESC['marker'])}{MODIFIER_DESC[modifier]}"
        f"地形危险「{hazard_label}」：{HAZARD_DESC[hazard_idx]}"
        f"此刻是{time_label}，{visibility}；低空雾层由 {fog_geometry_gaussians} 个半透明雾高斯铺开；{moist_text}。{anchor_sentence}"
    ).strip()
    prompt = (
        "【本章可能地形（由骰子与上一章文本生成，并与 3DGS 几何对齐）】\n"
        f"- 地形：{arch['label']}（候选：{'、'.join(c['name'] for c in candidates)}）\n"
        f"- 场景中实际可见：{ambient_claim_text}。\n"
        f"- 地标：{landmark_label}——{LANDMARK_DESC.get(landmark_kind, LANDMARK_DESC['marker'])}{MODIFIER_DESC[modifier]}\n"
        f"- 地形危险：{hazard_label}——{HAZARD_DESC[hazard_idx]}\n"
        f"- 天时：此刻是{time_label}，{visibility}；低空雾层 {fog_geometry_gaussians} 个雾高斯；{moist_text}。\n"
        + (f"- 上章锚点：{anchor_sentence}\n" if anchor_sentence else "")
        + "请让本章的场景、人物行动与冲突发生在符合该地形的空间中，把上述实际生成的地标、环境物件、地貌和天气自然写进动作与画面；不要提到骰子、3DGS、程序化生成、高斯或字数目标等幕后词。"
    )

    terrain_id = "ter-" + hashlib.sha1(f"{seed}:{chapter}:{reroll}:{key}:{landmark_kind}:{hashlib.sha1(text.encode('utf-8')).hexdigest()[:8]}".encode("utf-8")).hexdigest()[:10]
    features = {
        "time_of_day": time_label, "hazard": hazard_label, "fog_level": fog_level, "moisture": moisture,
        "altitude": altitude, "landmark": landmark_label, "landmark_base": base_landmark, "landmark_modifier": modifier,
        "rise": round(rise, 3), "water": shore, "landmark_gaussians": landmark_struct["gaussians"],
        "hazard_gaussians": hazard_struct["gaussians"], "fog_gaussians": fog_geometry_gaussians,
        "ambient_claims": [s["claim"] for s in ambient_structures], "anchors": anchor_info,
    }
    feature_evidence = {
        "total_gaussians": len(splats), "role_counts": role_counts,
        "fog": {"level": fog_level, "visibility_phrase": visibility, "gaussians": fog_geometry_gaussians, "hazard_dense_fog": hazard_kind == "dense_fog"},
        "moisture": {"level": moisture, "phrase": moist_text, "ground_mean_scale": ground_mean_scale},
        "lighting": {"time_of_day": time_label, "summary_phrase": f"此刻是{time_label}", "ground_mean_rgb": ground_mean_rgb, "tint": list(time_tint)},
        "landmark": {"label": landmark_label, "base": base_landmark, "modifier": modifier, "kind": landmark_kind, "gaussians": landmark_struct["gaussians"], "modifier_effects": modifier_effects},
        "hazard": {"label": hazard_label, "kind": hazard_kind, "gaussians": hazard_struct["gaussians"]},
        "ambient": [{"id": s["id"], "claim": s["claim"], "gaussians": s["gaussians"], "kind": s["kind"], "count": s["count"]} for s in ambient_structures],
        "anchors": anchor_info,
    }
    meta: dict[str, Any] = {
        "version": 3, "render_version": RENDER_VERSION, "alignment_version": 1, "id": terrain_id, "seed": int(seed), "chapter": int(chapter), "reroll": int(reroll),
        "archetype": key, "name": arch["label"], "summary": summary, "prompt": prompt,
        "candidates": candidates, "chosen_index": choice_roll, "rolls": rolls, "features": features,
        "structures": structures, "anchors": anchor_info, "anchor_claims": anchor_sentence,
        "modifier": modifier, "landmark_base": base_landmark, "feature_evidence": feature_evidence,
        "palette": palette, "gaussians": len(splats), "preview": [],
        "previous_text_sha1": hashlib.sha1(text.encode("utf-8")).hexdigest()[:16], "previous_text_chars": len(re.sub(r"\s+", "", text)),
        "ply": f"terrain/chapter-{int(chapter)}.ply", "json": f"terrain/chapter-{int(chapter)}.json",
        "format": "3DGS-style binary PLY (x,y,z,nx,ny,nz,f_dc_0..2,opacity,scale_0..2,rot_0..3)",
    }

    # ---- 3DGS PLY (binary little endian) from the same splats ----
    header = (
        "ply\nformat binary_little_endian 1.0\n"
        f"element vertex {len(splats)}\n"
        "property float x\nproperty float y\nproperty float z\nproperty float nx\nproperty float ny\nproperty float nz\n"
        "property float f_dc_0\nproperty float f_dc_1\nproperty float f_dc_2\nproperty float opacity\n"
        "property float scale_0\nproperty float scale_1\nproperty float scale_2\n"
        "property float rot_0\nproperty float rot_1\nproperty float rot_2\nproperty float rot_3\nend_header\n"
    ).encode("ascii")
    kind_by_sid = {s["id"]: s["kind"] for s in structures}

    def _ply_axes(shot: dict[str, Any], index: int) -> tuple[float, float, float, float]:
        """Anisotropic kernel per role.  Returns (fx, fy, fz, yaw)."""
        kind = kind_by_sid.get(str(shot.get("sid") or ""), "")
        raw_yaw = math.sin(shot["x"] * 12.9898 + shot["z"] * 78.233 + shot["y"] * 37.719 + index * 0.173) * 43758.5453
        yaw = (raw_yaw - math.floor(raw_yaw)) * TAU
        if kind == "ground":
            return 1.85, 0.25, 1.10, yaw
        if kind in ("water", "puddle", "moss"):
            return 1.48, 0.13, 1.25, yaw
        if kind == "floor":
            return 1.36, 0.22, 1.18, yaw
        if kind == "road":
            return 1.48, 0.24, 1.08, 0.0
        if kind == "path":
            return 1.50, 0.28, 0.90, 0.0
        if kind == "leaves":
            return 1.42, 0.55, 1.12, yaw
        if kind == "fog":
            return 1.50, 0.80, 1.20, yaw
        if kind == "glow":
            return 0.86, 0.76, 0.84, yaw
        if kind in ("lamp", "fresh", "ring"):
            return 0.46, 0.40, 0.44, yaw
        return 0.44, 0.37, 0.40, yaw

    body = bytearray()
    for splat_index, p in enumerate(splats):
        alpha = max(0.02, min(0.98, float(p["opacity"])))
        logit = math.log(alpha / (1.0 - alpha))
        size = max(0.004, float(p["size"]))
        fx, fy, fz, yaw = _ply_axes(p, splat_index)
        sx = max(0.0015, size * fx)
        sy = max(0.0010, size * fy)
        sz = max(0.0015, size * fz)
        quat = (math.cos(yaw * 0.5), 0.0, math.sin(yaw * 0.5), 0.0)
        body += struct.pack(
            "<17f", p["x"], p["y"], p["z"], p.get("nx", 0.0), p.get("ny", 0.0), p.get("nz", 0.0),
            (p["r"] - 0.5) / SH_C0, (p["g"] - 0.5) / SH_C0, (p["b"] - 0.5) / SH_C0,
            logit, math.log(sx), math.log(sy), math.log(sz), quat[0], quat[1], quat[2], quat[3],
        )
    ply = header + bytes(body)
    step = max(1, len(splats) // max(1, preview_limit))
    meta["preview"] = [
        {"x": round(p["x"], 4), "y": round(p["y"], 4), "z": round(p["z"], 4), "r": round(p["r"], 3), "g": round(p["g"], 3), "b": round(p["b"], 3), "s": round(p["size"], 4), "o": round(p["opacity"], 3), "role": p["role"]}
        for p in splats[::step][:preview_limit]
    ]
    meta["ply_bytes"] = len(ply)

    # ---- Alignment self-check (computed from serialized geometry evidence) ----
    alignment = verify_alignment(meta)
    meta["alignment"] = alignment
    meta["features"]["alignment_score"] = alignment["score"]
    meta["features"]["alignment_passed"] = alignment["passed"]
    meta["features"]["alignment_total"] = alignment["total"]
    return meta, meta["preview"], ply


def verify_alignment(meta: dict[str, Any]) -> dict[str, Any]:
    """Check that summary/prompt claims are backed by measured geometry.

    Recomputes from serialized metadata only (structures, feature_evidence, summary,
    prompt, previous_text_sha1); returns checks, score and aligned flag.
    """
    summary = str(meta.get("summary") or "")
    prompt = str(meta.get("prompt") or "")
    features = meta.get("features") or {}
    ev = meta.get("feature_evidence") or {}
    structures = meta.get("structures") or []
    checks: list[dict[str, Any]] = []

    def add(cid: str, claim: str, evidence: str, ok: bool) -> None:
        checks.append({"id": cid, "claim": claim, "evidence": evidence, "ok": bool(ok)})

    role_sums: dict[str, int] = {}
    for s in structures:
        role_sums[s["role"]] = role_sums.get(s["role"], 0) + int(s.get("gaussians", 0))
    total = int(meta.get("gaussians", 0))
    add("geometry_total", f"总高斯数 = {total}", f"structures 按角色求和 = {sum(role_sums.values())}；feature_evidence.total = {ev.get('total_gaussians')}", total == sum(role_sums.values()) == int(ev.get("total_gaussians", -1)) and total > 0)

    landmarks = [s for s in structures if s["role"] == "landmark"]
    lm = landmarks[0] if landmarks else None
    lm_label = str((ev.get("landmark") or {}).get("label", ""))
    add("landmark_geometry", f"地标「{lm_label}」有独立几何", f"role=landmark: {lm['gaussians'] if lm else 0} 高斯, kind={lm['kind'] if lm else '?'}, bbox={lm['bbox'] if lm else '?'}", bool(lm and lm["gaussians"] > 0 and lm["gaussians"] == features.get("landmark_gaussians")))
    add("landmark_text", "摘要与提示词都提到同一地标", f"summary contains={lm_label in summary}, prompt contains={lm_label in prompt}, features.landmark={features.get('landmark')}", bool(lm_label and lm_label == features.get("landmark") and lm_label in summary and lm_label in prompt))

    modifiers = [m for m in LANDMARK_ADJ if lm_label.startswith(m)]
    modifier = modifiers[0] if modifiers else ""
    effects = (ev.get("landmark") or {}).get("modifier_effects") or {}
    if modifier:
        if modifier == "倾斜的":
            effect_ok = abs(float(effects.get("measured_x_shift", effects.get("tilt", 0.0)))) > 0.015
            effect_ev = f"measured x shift={effects.get('measured_x_shift')} (tilt={effects.get('tilt')})"
        else:
            effect_ok = any(int(v) > 0 for k, v in effects.items() if k.endswith("_gaussians") or k == "remaining_ratio")
            effect_ev = json.dumps(effects, ensure_ascii=False)
        add("modifier_geometry", f"修饰「{modifier}」改变了几何并写入摘要", f"effects={effect_ev}; summary contains modifier={modifier in summary}", bool(effect_ok and modifier in summary and modifier in lm_label))

    hazards = [s for s in structures if s["role"] == "hazard"]
    hz = hazards[0] if hazards else None
    hz_label = str(features.get("hazard", ""))
    add("hazard_geometry", f"地形危险「{hz_label}」有对应几何", f"role=hazard: {hz['gaussians'] if hz else 0} 高斯, kind={hz['kind'] if hz else '?'}, evidence.gaussians={features.get('hazard_gaussians')}", bool(hz and hz["gaussians"] > 0 and hz["gaussians"] == features.get("hazard_gaussians") and hz["label"] == hz_label))
    add("hazard_text", "摘要与提示词都提到该危险", f"summary contains={hz_label in summary}, prompt contains={hz_label in prompt}", bool(hz_label and hz_label in summary and hz_label in prompt))

    ambient = [s for s in structures if s["role"] == "ambient"]
    ambient_evidence = ev.get("ambient") or []
    ambient_ok = bool(ambient) and all(s["gaussians"] > 0 and s["claim"] in summary and s["claim"] in prompt for s in ambient) and len(ambient) == len(ambient_evidence)
    ambient_ev = "；".join(f"{s['claim']} → {s['gaussians']} 高斯" for s in ambient)
    add("ambient_claims_geometry", f"{len(ambient)} 条环境物件声明均对应实际高斯", ambient_ev or "无", ambient_ok)
    add("ambient_counts_match", "声明中的数量 = 生成实体数量", "；".join(f"{s['claim']} (count={s['count']}, unit={s['unit']})" for s in ambient), ambient_ok and all(str(s["count"]) in s["claim"] and s["count"] == next((a.get("count") for a in ambient_evidence if a.get("id") == s["id"]), s["count"]) for s in ambient))

    fog = ev.get("fog") or {}
    lvl = int(fog.get("level", features.get("fog_level", 0)))
    vis = _visibility_phrase(lvl)
    fog_ok = (str(ev.get("fog", {}).get("visibility_phrase", "")).strip() == vis) and (vis in summary) and (vis in prompt) and int(fog.get("gaussians", 0)) > 0
    add("fog_level_geometry", f"能见度骰子 {lvl} → 文本「{vis}」↔ 雾/浓雾高斯", f"fog gaussians={fog.get('gaussians')}, hazard_dense_fog={fog.get('hazard_dense_fog')}, level={lvl}", fog_ok)
    fog_structs = [s for s in structures if s["kind"] == "fog"]
    add("fog_gaussians_measured", "雾高斯数来自实际 role=atmosphere 点 + 浓雾危险点", f"atmosphere={role_sums.get('atmosphere', 0)}, hazard dense_fog={fog.get('gaussians', 0) - role_sums.get('atmosphere', 0)}", int(fog.get("gaussians", -1)) == role_sums.get("atmosphere", 0) + (role_sums.get("hazard", 0) if fog.get("hazard_dense_fog") else 0))
    fog_label = fog_structs[0]["label"] if fog_structs else "低空雾层"
    add("fog_layer_text", f"雾层「{fog_label}」在摘要与提示词中显式出现并对应 {fog.get('gaussians')} 个雾高斯", f"summary contains={fog_label in summary}, prompt contains={fog_label in prompt}, atmosphere={role_sums.get('atmosphere', 0)}", bool(fog_structs and fog_structs[0]["gaussians"] > 0 and fog_label in summary and fog_label in prompt and int(fog.get("gaussians", 0)) > 0))

    moist = ev.get("moisture") or {}
    m_lvl = int(moist.get("level", 0))
    m_phrase = _moisture_phrase(m_lvl)
    mean_scale = float(moist.get("ground_mean_scale", 0))
    m_ok = (moist.get("phrase") == m_phrase) and (m_phrase in summary) and (m_phrase in prompt) and ((m_lvl >= 3 and mean_scale > 0.010) or (m_lvl < 3 and mean_scale > 0))
    add("moisture_text_geometry", f"湿度骰子 {m_lvl} → 文本「{m_phrase}」↔ 地面高斯平均尺度 {mean_scale}", f"ground_mean_scale={mean_scale}, level={m_lvl}", m_ok)

    lighting = ev.get("lighting") or {}
    time_label = str(lighting.get("time_of_day", ""))
    tint = lighting.get("tint") or [1, 1, 1]
    time_ok = bool(time_label) and time_label in summary and time_label in prompt and features.get("time_of_day") == time_label and (round(sum(tint) / 3, 3) != 1.0 or time_label == "阴云正午")
    add("time_lighting_geometry", f"天时「{time_label}」→ 地面/环境着色 tint {tint}", f"ground_mean_rgb={lighting.get('ground_mean_rgb')}, summary contains={time_label in summary}", time_ok)

    anchors = ev.get("anchors") or []
    anchor_checks = []
    for item in anchors:
        if item.get("skipped"):
            anchor_checks.append((item["word"], item["kind"], "skipped-over-limit", True, 0))
            continue
        sid = item.get("satisfied_by") or ""
        if sid.startswith("anchor-"):
            target = next((s for s in structures if s["id"] == sid), None)
            ok = bool(target and target["gaussians"] > 0 and target["kind"] == item["kind"] and target["label"] in summary)
            anchor_checks.append((item["word"], item["kind"], sid, ok, target["gaussians"] if target else 0))
        else:
            kind = item["kind"]
            if kind == "vines":
                ok = modifier == "被藤蔓缠住的"
            else:
                ok = any(s["kind"] == kind for s in structures if s["role"] in ("ambient", "landmark", "hazard", "inherited"))
            anchor_checks.append((item["word"], item["kind"], "matched-existing-kind" if ok else "missing", ok, 0))
    add("previous_text_anchors", f"上一章锚点 {len(anchors)} 个 → 几何承载或继承生成", "；".join(f"{w}/{k}→{sid}{'(ok)' if ok else '(MISS)'}" for w, k, sid, ok, _ in anchor_checks) or "无锚点", all(ok for *_, ok, _ in anchor_checks) if anchor_checks else True)

    inherited = [s for s in structures if s["role"] == "inherited"]
    inherited_ok = all(s["gaussians"] > 0 and s["label"] in summary and s["label"] in prompt for s in inherited)
    add("inherited_anchor_geometry", f"{len(inherited)} 个继承锚点有真实几何且写入摘要", "；".join(f"{s['label']} → {s['gaussians']} 高斯 ({s['kind']})" for s in inherited) or "无继承锚点", inherited_ok)

    # Every text claim in summary about generated structures must appear in prompt too.
    all_claims = [s["claim"] for s in ambient] + [s["label"] for s in inherited]
    claims_in_prompt = all(claim in prompt for claim in all_claims)
    add("summary_prompt_consistency", "摘要中的场景声明同步进入模型提示词", f"claims={len(all_claims)}, all_in_prompt={claims_in_prompt}", claims_in_prompt)

    passed = sum(1 for c in checks if c["ok"])
    total_checks = len(checks)
    score = round(passed / total_checks, 4) if total_checks else 0.0
    return {"aligned": passed == total_checks, "score": score, "passed": passed, "total": total_checks, "method": "single scene plan -> geometry -> measured evidence -> summary/prompt", "checks": checks}


def terrain_paths(project_dir: Path, chapter: int) -> tuple[Path, Path]:
    base = Path(project_dir) / "terrain"
    return base / f"chapter-{int(chapter)}.json", base / f"chapter-{int(chapter)}.ply"


def save_terrain(project_dir: Path, meta: dict[str, Any], ply: bytes) -> None:
    json_path, ply_path = terrain_paths(project_dir, int(meta["chapter"]))
    json_path.parent.mkdir(parents=True, exist_ok=True)
    ply_path.write_bytes(ply)
    json_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_terrain(project_dir: Path, chapter: int) -> dict[str, Any] | None:
    json_path, ply_path = terrain_paths(project_dir, chapter)
    if not json_path.is_file() or not ply_path.is_file():
        return None
    try:
        meta = json.loads(json_path.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(meta, dict) or meta.get("chapter") != int(chapter):
        return None
    return meta


def ensure_terrain(project_dir: Path, seed: int, chapter: int, previous_text: str = "", *, reroll: int | None = None) -> dict[str, Any]:
    """Return the chapter's persisted terrain (generating and saving it on first use).

    Existing files are authoritative unless ``reroll`` is given. A legacy v1 file
    (without alignment metadata) is regenerated once so text and geometry align.
    """
    existing = load_terrain(project_dir, chapter)
    up_to_date = existing is not None and int(existing.get("alignment_version", 0)) >= 1 and int(existing.get("render_version", 0)) >= RENDER_VERSION
    if existing is not None and reroll is None and up_to_date:
        return existing
    if existing is not None:
        if reroll is not None:
            reroll = max(int(reroll), int(existing.get("reroll", 0)) + 1)
        else:
            # One-time visual migration keeps the same dice/reroll so the narrative
            # identity stays stable; archive the old files before replacing them.
            reroll = int(existing.get("reroll", 0))
            archive = Path(project_dir) / "terrain" / "archive"
            archive.mkdir(parents=True, exist_ok=True)
            old_version = int(existing.get("render_version") or existing.get("version") or 1)
            for suffix in (".json", ".ply", ".inspect.json"):
                old_file = Path(project_dir) / "terrain" / f"chapter-{int(chapter)}{suffix}"
                backup_file = archive / f"chapter-{int(chapter)}-render{old_version}{suffix}"
                if old_file.is_file() and not backup_file.exists():
                    shutil.copy2(old_file, backup_file)
    meta, _, ply = generate_terrain(seed, chapter, previous_text, reroll=0 if reroll is None else int(reroll))
    save_terrain(project_dir, meta, ply)
    return meta


def terrain_summary(meta: dict[str, Any]) -> dict[str, Any]:
    """Compact metadata stored in state.json chapter record (no preview splats)."""
    alignment = meta.get("alignment") or {}
    return {
        "id": meta["id"], "name": meta["name"], "archetype": meta["archetype"], "summary": meta["summary"],
        "candidates": meta["candidates"], "chosen_index": meta["chosen_index"], "rolls": meta["rolls"],
        "features": meta["features"], "palette": meta["palette"], "gaussians": meta["gaussians"],
        "ply": meta["ply"], "json": meta["json"], "reroll": meta.get("reroll", 0), "prompt": meta.get("prompt", ""),
        "alignment": {"aligned": alignment.get("aligned"), "score": alignment.get("score"), "passed": alignment.get("passed"), "total": alignment.get("total")},
        "structures": [
            {"id": s["id"], "label": s["label"], "kind": s["kind"], "role": s["role"], "claim": s["claim"], "gaussians": s["gaussians"], "bbox": s["bbox"]}
            for s in meta.get("structures", [])
        ],
        "alignment_version": meta.get("alignment_version", 1),
    }
