"""AI comic-drama pipeline: novel chapters -> screenplay -> shots -> image prompts -> handoff pack.

Only standard library. External AI drawing / video editors are not called directly; the
handoff files are deliberately in the formats those apps accept via clipboard / AI import.
"""
from __future__ import annotations

import copy
import csv
import io
import json
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

COMIC_DIR = "comic"
DEFAULT_ART_STYLE = "日系动画电影感，清透光影，精致线条，统一角色设定，电影构图"
DEFAULT_NEGATIVE = "低清晰度，模糊，变形，多余手指，水印，字幕，文字，logo，过曝，人物不一致"
DEFAULT_ASPECT = "9:16"


class ComicError(ValueError):
    pass


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    tmp.replace(path)


def _clip(value: Any, limit: int = 4000) -> str:
    return str(value or "").strip()[:limit]


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _episodes_dir(project_dir: Path) -> Path:
    return Path(project_dir) / COMIC_DIR / "episodes"


def list_episodes(project_dir: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for path in sorted(_episodes_dir(project_dir).glob("ep-*.json")):
        try:
            ep = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        out.append({
            "id": ep.get("id"), "title": ep.get("title"), "created_at": ep.get("created_at"),
            "updated_at": ep.get("updated_at"), "chapters": ep.get("source", {}).get("chapters", []),
            "has_script": bool(ep.get("script")), "shots": len((ep.get("storyboard") or {}).get("shots") or []),
            "status": ep.get("status") or ("storyboard" if ep.get("storyboard") else "script" if ep.get("script") else "draft"),
        })
    return sorted(out, key=lambda x: x.get("updated_at") or "", reverse=True)


def load_episode(project_dir: Path, episode_id: str | None = None) -> dict[str, Any] | None:
    base = _episodes_dir(project_dir)
    if episode_id:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", episode_id):
            raise ComicError("剧集标识不合法")
        path = base / f"{episode_id}.json"
        if not path.is_file():
            raise ComicError(f"剧集不存在：{episode_id}")
    else:
        files = sorted(base.glob("ep-*.json"), key=lambda p: p.stat().st_mtime, reverse=True) if base.is_dir() else []
        if not files:
            return None
        path = files[0]
    return json.loads(path.read_text(encoding="utf-8"))


def save_episode(project_dir: Path, episode: dict[str, Any]) -> None:
    episode["updated_at"] = _now()
    _atomic(_episodes_dir(project_dir) / f"{episode['id']}.json", json.dumps(episode, ensure_ascii=False, indent=2) + "\n")


def new_episode(project_dir: Path, *, title: str, chapters: list[int], options: dict[str, Any]) -> dict[str, Any]:
    base = _episodes_dir(project_dir)
    existing = list(base.glob("ep-*.json")) if base.is_dir() else []
    nums = [int(m.group(1)) for p in existing if (m := re.search(r"ep-(\d+)", p.stem))]
    eid = f"ep-{(max(nums, default=0) + 1):03d}"
    now = _now()
    return {
        "id": eid, "title": title or "AI漫剧第1集", "status": "draft", "created_at": now, "updated_at": now,
        "source": {"project_id": Path(project_dir).name, "chapters": chapters},
        "options": {
            "art_style": _clip(options.get("art_style") or DEFAULT_ART_STYLE, 600),
            "aspect_ratio": _clip(options.get("aspect_ratio") or DEFAULT_ASPECT, 16),
            "target_duration": int(options.get("target_duration") or 60),
            "creative_brief": _clip(options.get("creative_brief"), 1200),
        },
        "script": None, "storyboard": None, "exports": {}, "review": {},
    }


def _extract_json(raw: str) -> dict[str, Any]:
    text = str(raw or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
    text = re.sub(r"\s*```$", "", text)
    candidates = [text]
    start = text.find("{")
    if start >= 0:
        decoder = json.JSONDecoder()
        try:
            obj, _end = decoder.raw_decode(text[start:])
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
    end = text.rfind("}")
    if start >= 0 and end > start:
        candidates.append(text[start:end + 1])
    for item in candidates:
        try:
            obj = json.loads(item)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            continue
    raise ComicError("模型返回的不是合法 JSON 对象")


def normalize_script(obj: dict[str, Any], *, default_title: str, options: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(obj, dict) or not isinstance(obj.get("scenes"), list) or not obj["scenes"]:
        raise ComicError("剧本 JSON 缺少非空 scenes 数组")
    chars = []
    for index, item in enumerate(_as_list(obj.get("characters")), 1):
        if isinstance(item, dict) and _clip(item.get("name")):
            chars.append({
                "name": _clip(item.get("name"), 80), "appearance": _clip(item.get("appearance"), 600),
                "outfit": _clip(item.get("outfit") or item.get("costume"), 300), "voice": _clip(item.get("voice"), 200),
                "personality": _clip(item.get("personality"), 300),
            })
    scenes = []
    for si, raw in enumerate(obj["scenes"], 1):
        if not isinstance(raw, dict):
            continue
        beats = []
        for bi, beat in enumerate(_as_list(raw.get("beats")), 1):
            if isinstance(beat, str):
                beat = {"type": "action", "text": beat}
            if not isinstance(beat, dict) or not _clip(beat.get("text")):
                continue
            kind = str(beat.get("type") or beat.get("kind") or "action").lower()
            if kind not in ("action", "dialogue", "narration", "sfx"):
                kind = "action"
            beats.append({
                "id": _clip(beat.get("id"), 24) or f"B{si:02d}-{bi:02d}", "type": kind,
                "character": _clip(beat.get("character") or beat.get("speaker"), 80),
                "text": _clip(beat.get("text"), 1600), "emotion": _clip(beat.get("emotion"), 120),
            })
        if not beats:
            continue
        scenes.append({
            "id": _clip(raw.get("id"), 24) or f"S{si:02d}", "location": _clip(raw.get("location"), 160),
            "time": _clip(raw.get("time"), 80), "summary": _clip(raw.get("summary"), 500),
            "characters": [_clip(x, 80) for x in _as_list(raw.get("characters")) if _clip(x)],
            "beats": beats,
        })
    if not scenes:
        raise ComicError("剧本没有可用的 scenes/beats")
    return {
        "title": _clip(obj.get("title"), 120) or default_title,
        "logline": _clip(obj.get("logline") or obj.get("premise"), 500),
        "tone": _clip(obj.get("tone"), 120),
        "art_style": _clip(options.get("art_style") or obj.get("art_style") or DEFAULT_ART_STYLE, 600),
        "characters": chars, "scenes": scenes,
    }


def normalize_shots(obj: dict[str, Any], *, default_title: str, options: dict[str, Any]) -> dict[str, Any]:
    raw_shots = obj.get("shots") if isinstance(obj, dict) else None
    if not isinstance(raw_shots, list) or not raw_shots:
        raise ComicError("分镜 JSON 缺少非空 shots 数组")
    shots = []
    for i, raw in enumerate(raw_shots, 1):
        if not isinstance(raw, dict) or not _clip(raw.get("image_prompt") or raw.get("prompt")):
            continue
        try:
            dur = float(raw.get("duration") or raw.get("duration_seconds") or 3)
        except (TypeError, ValueError):
            dur = 3.0
        dur = max(1.0, min(15.0, round(dur, 1)))
        dialogue = raw.get("dialogue")
        speaker = _clip(raw.get("speaker"), 80)
        if isinstance(dialogue, dict):
            speaker = _clip(dialogue.get("speaker") or dialogue.get("character"), 80) or speaker
            dialogue = dialogue.get("text")
        shots.append({
            "id": _clip(raw.get("id"), 24) or f"SH{i:03d}", "scene_id": _clip(raw.get("scene_id"), 24),
            "duration": dur, "shot_size": _clip(raw.get("shot_size"), 60) or "中景",
            "camera": _clip(raw.get("camera"), 120) or "固定镜头",
            "characters": [_clip(x, 80) for x in _as_list(raw.get("characters")) if _clip(x)],
            "action": _clip(raw.get("action") or raw.get("visual"), 900),
            "dialogue": _clip(dialogue, 900), "speaker": speaker, "narration": _clip(raw.get("narration"), 900),
            "sfx": _clip(raw.get("sfx")), "image_prompt": _clip(raw.get("image_prompt") or raw.get("prompt"), 1600),
            "negative_prompt": _clip(raw.get("negative_prompt"), 1000) or DEFAULT_NEGATIVE,
        })
    if not shots:
        raise ComicError("分镜没有可用镜头（每镜需要 image_prompt）")
    total = round(sum(x["duration"] for x in shots), 1)
    return {
        "title": _clip(obj.get("title"), 120) or default_title,
        "art_style": _clip(obj.get("art_style") or options.get("art_style") or DEFAULT_ART_STYLE, 600),
        "aspect_ratio": _clip(obj.get("aspect_ratio") or options.get("aspect_ratio") or DEFAULT_ASPECT, 16),
        "negative_prompt": _clip(obj.get("negative_prompt"), 1000) or DEFAULT_NEGATIVE,
        "shots": shots, "total_duration": total, "generated_at": _now(),
    }


def fit_durations_to_target(shots: list[dict[str, Any]], target_seconds: int) -> None:
    """Proportionally fit per-shot durations to the requested film length.

    LLMs often ignore the global duration while writing small per-scene batches.
    Keep each shot within 1–15s, round to 0.1s, and distribute rounding residual
    so the final sum matches the target when feasible.
    """
    target = round(float(target_seconds), 1)
    if target <= 0 or not shots:
        return
    raw = sum(max(0.1, float(s.get("duration") or 3)) for s in shots)
    if raw <= 0 or abs(raw - target) <= max(0.5, target * 0.03):
        return
    scale = target / raw
    for shot in shots:
        shot["duration"] = round(max(1.0, min(15.0, float(shot.get("duration") or 3) * scale)), 1)
    diff = round(target - sum(float(s["duration"]) for s in shots), 1)
    if diff > 0:
        # Add leftover tenths one by one to shots that still have room.
        guard = 0
        while diff >= 0.1 and guard < 10000:
            changed = False
            for shot in shots:
                if diff < 0.1: break
                if shot["duration"] + 0.1 <= 15.0:
                    shot["duration"] = round(shot["duration"] + 0.1, 1); diff = round(diff - 0.1, 1); changed = True
            if not changed: break
            guard += 1
    elif diff < 0:
        guard = 0
        while diff <= -0.1 and guard < 10000:
            changed = False
            for shot in shots:
                if diff > -0.1: break
                if shot["duration"] - 0.1 >= 1.0:
                    shot["duration"] = round(shot["duration"] - 0.1, 1); diff = round(diff + 0.1, 1); changed = True
            if not changed: break
            guard += 1


def script_llm_messages(project: Any, characters: list[Any], chapters: list[dict[str, Any]], options: dict[str, Any]) -> list[dict[str, str]]:
    source = "\n\n".join(f"【第 {c['number']} 章 {c.get('title','')}】\n{c['text']}" for c in chapters)
    chars = "\n".join(
        f"- {c.name}｜身份:{c.role}｜外貌:{c.appearance[:160]}｜服装/标志:{c.voice[:80]}｜性格:{c.personality[:100]}"
        for c in characters
    )
    system = (
        "你是 AI 漫剧的改编编剧和分镜导演。把小说章节改编为可拍摄、可配音、可出图的中间剧本。"
        "只输出一个合法 JSON 对象，不要 Markdown 代码块或解释。忠于原文事件、人物设定、已有关系与秘密边界，不新增原文没有的重大设定。"
    )
    user = f"""作品：{project.title}
用户创作要求：{options.get('creative_brief') or '无。'}
画风：{options.get('art_style')}
画幅比例：{options.get('aspect_ratio')}
目标成片时长：{options.get('target_duration')} 秒

【可用角色设定】
{chars}

【小说原文】
{source}

把原文改写成约 {options.get('target_duration')} 秒的漫剧中间剧本，按 JSON 结构输出：
{{
 "title":"短标题", "logline":"一句话卖点", "tone":"基调",
 "characters":[{{"name":"必须使用原文全名","appearance":"外观定妆描述","outfit":"服装与标志物","voice":"音色/语气","personality":"性格"}}],
 "scenes":[{{"id":"S01","location":"地点","time":"日/夜/黄昏","summary":"这一场要发生什么","characters":["角色全名"],
   "beats":[{{"id":"B01-01","type":"action|dialogue|narration|sfx","character":"说话人全名（非台词留空）","text":"内容","emotion":"情绪"}}]}}]
}}
要求：只使用可获得版权/已有角色；画面必须可由静态插画表达；动作要拆成可画的瞬间，避免难以画出的抽象心理；对白保留人物口吻、说人话，不要照抄冗长叙述。剧情顺序清晰有起承转合。"""
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def storyboard_scene_batches(episode: dict[str, Any], *, max_beats: int = 8) -> list[list[dict[str, Any]]]:
    """Split screenplay into small consecutive scene batches for bounded JSON output."""
    scenes = list((episode.get("script") or {}).get("scenes") or [])
    batches: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    beats = 0
    for scene in scenes:
        count = len(scene.get("beats") or [])
        if current and beats + count > max_beats:
            batches.append(current)
            current, beats = [], 0
        current.append(scene)
        beats += count
        if beats >= max_beats:
            batches.append(current)
            current, beats = [], 0
    if current:
        batches.append(current)
    return batches


def shots_llm_messages(project: Any, episode: dict[str, Any], *, scene_batch: list[dict[str, Any]] | None = None, shot_start: int = 1) -> list[dict[str, str]]:
    script = episode["script"]; opts = episode["options"]
    system = (
        "你是 AI 漫剧的镜头导演和 AI 绘图提示词工程师。把已定稿的中间剧本拆成可直接制作的镜头脚本。"
        "只输出一个合法 JSON 对象，不要 Markdown 代码块或解释。"
        "每镜 image_prompt 必须是适用于即梦/豆包/TypeTale 等中文 AI 画图工具的中文提示词，包含角色外观锚点、动作、景别构图、场景、光线、画风与画幅，避免文字和水印。"
        "角色外观和服装必须来自剧本人物设定并在各镜保持一致；不要出现未被剧本安排的额外人物或道具。"
    )
    script_batch = dict(script)
    if scene_batch is not None:
        script_batch["scenes"] = scene_batch
        beats = sum(len(s.get("beats") or []) for s in scene_batch)
        shot_hint = max(3, min(9, round(beats * 0.75)))
        batch_line = f"本批只拆解以下 {len(scene_batch)} 场（{beats} 个节拍），请生成约 {shot_hint} 个镜头（±1）；只输出属于这些场的镜头。\n"
    else:
        shot_hint = max(6, min(36, round(sum(len(s.get("beats") or []) for s in script_batch.get("scenes") or []) * 0.75)))
        batch_line = f"请生成约 {shot_hint} 个镜头；只输出属于以下剧本的镜头。\n"
    user = f"""作品：{project.title}
画风：{opts.get('art_style')}
画幅：{opts.get('aspect_ratio')}
目标总时长：{opts.get('target_duration')} 秒

【定稿中间剧本】（只能依据它拆镜）
{json.dumps(script_batch, ensure_ascii=False)}

{batch_line}总镜头号从 SH{shot_start:03d} 开始连续编号。JSON 结构：
{{
 "title":"本集标题", "art_style":"统一画风描述", "aspect_ratio":"{opts.get('aspect_ratio')}",
 "negative_prompt":"统一负面词",
 "shots":[
  {{"id":"SH001","scene_id":"S01","duration":3,
    "shot_size":"特写/近景/中景/全景/远景/俯拍等",
    "camera":"静止/缓慢推近/横移/俯拍/仰拍/跟拍等",
    "characters":["出场角色全名"],"action":"画面里此刻发生的具体动作，能在一张图里看见",
    "dialogue":"该镜台词（没有则空）","speaker":"台词角色全名或空","narration":"旁白或空","sfx":"音效或空",
    "image_prompt":"完整中文生图提示词：角色全名+固定外观服装、动作表情、景别、场景、光线、画风，不要字幕/文字/水印",
    "negative_prompt":"该镜负面词"}}
 ]
}}
要求：
1. 每个 shot 对应一个静态可画的瞬间；连续动作拆多镜。每镜 2–6 秒为主，总时长尽量接近目标。
2. 每镜 image_prompt 自包含，角色外貌/服装锚点与上方 characters 一致；不同角色同框时明确“画面左/右侧是谁”，防止串脸。
3. 中文图生图提示词不要写“请生成”“这张图片”等指令句，直接描述画面。不要把台词原样塞进画面；画面中不要出现对白字幕或漫画气泡。
4. 不要漏掉剧本关键转折；不要把杀、伤、救人、亲密等关系变化改反。"""
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def script_markdown(episode: dict[str, Any]) -> str:
    script = episode.get("script") or {}
    lines = [f"# 《{episode.get('title') or script.get('title') or 'AI漫剧'}》中间剧本", ""]
    if script.get("logline"): lines.append(f"> 卖点：{script['logline']}")
    lines.extend([f"- 画风：{script.get('art_style') or episode.get('options',{}).get('art_style','—')}",
                  f"- 目标时长：{episode.get('options',{}).get('target_duration','—')} 秒",
                  f"- 来源章节：{episode.get('source',{}).get('chapters',[])}", ""])
    if script.get("tone"): lines.append(f"**基调**：{script['tone']}\n")
    if script.get("characters"):
        lines += ["## 登场人物", "", "| 人物 | 外观 | 服装/标志 | 音色 | 性格 |", "|---|---|---|---|---|"]
        for c in script["characters"]:
            vals = [c.get("name",""),c.get("appearance",""),c.get("outfit",""),c.get("voice",""),c.get("personality","")]
            lines.append("| " + " | ".join(str(v).replace("|","／").replace("\n"," ") for v in vals) + " |")
        lines.append("")
    lines.append("## 正文")
    lines.append("")
    for scene in script.get("scenes") or []:
        lines.append(f"### {scene.get('id','')} · {scene.get('location','')} · {scene.get('time','')}")
        if scene.get("summary"): lines.append(f"*{scene['summary']}*")
        lines.append("")
        for beat in scene.get("beats") or []:
            kind = beat.get("type")
            if kind == "dialogue":
                emotion = f"（{beat.get('emotion')}）" if beat.get("emotion") else ""
                lines.append(f"**{beat.get('character') or '？'}**{emotion}：「{beat.get('text','')}」")
            elif kind == "narration":
                lines.append(f"〔旁白〕{beat.get('text','')}")
            elif kind == "sfx":
                lines.append(f"〔音效〕{beat.get('text','')}")
            else:
                lines.append(f"△ {beat.get('text','')}")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def storyboard_markdown(episode: dict[str, Any]) -> str:
    board = episode.get("storyboard") or {}
    shots = board.get("shots") or []
    lines = [f"# 《{episode.get('title') or board.get('title') or 'AI漫剧'}》AI漫剧分镜脚本", "",
             f"- 画风：{board.get('art_style') or '—'}", f"- 画幅：{board.get('aspect_ratio') or '—'}",
             f"- 镜头数：{len(shots)} · 总时长：{board.get('total_duration', sum(float(s.get('duration',0)) for s in shots))} 秒", ""]
    for i, shot in enumerate(shots, 1):
        bits = [f"{shot.get('duration',0)}秒", shot.get("shot_size",""), shot.get("camera","")]
        lines += [f"## {shot.get('id',f'SH{i:03d}')} · " + " / ".join(x for x in bits if x), "",
                  f"- **画面**：{shot.get('action','')}",
                  f"- **人物**：{'、'.join(shot.get('characters') or []) or '无'}",
                  f"- **台词**：{(shot.get('speaker') or '') + ('：' if shot.get('speaker') else '')}{shot.get('dialogue','') or '无'}",
                  f"- **旁白**：{shot.get('narration','') or '无'}",
                  f"- **音效**：{shot.get('sfx','') or '无'}",
                  f"- **生图提示词**：{shot.get('image_prompt','')}",
                  f"- **负面词**：{shot.get('negative_prompt','')}", ""]
    return "\n".join(lines).rstrip() + "\n"


CSV_COLUMNS = ["镜头号", "所属场景", "时长秒", "景别", "运镜", "出场角色", "画面动作", "说话人", "台词", "旁白", "音效", "生图提示词", "负面提示词", "画风", "画幅"]


def storyboard_csv(episode: dict[str, Any]) -> str:
    board = episode.get("storyboard") or {}
    memory = io.StringIO(newline="")
    writer = csv.writer(memory)
    writer.writerow(CSV_COLUMNS)
    for shot in board.get("shots") or []:
        writer.writerow([
            shot.get("id",""), shot.get("scene_id",""), shot.get("duration",""), shot.get("shot_size",""), shot.get("camera",""),
            "、".join(shot.get("characters") or []), shot.get("action",""), shot.get("speaker",""), shot.get("dialogue",""),
            shot.get("narration",""), shot.get("sfx",""), shot.get("image_prompt",""), shot.get("negative_prompt",""),
            board.get("art_style",""), board.get("aspect_ratio",""),
        ])
    return "\ufeff" + memory.getvalue()


def typetale_import_text(episode: dict[str, Any]) -> str:
    board = episode.get("storyboard") or {}
    lines = [f"# AI漫剧分镜导入稿｜{episode.get('title') or board.get('title') or ''}", "",
             "> 导入方式：TypeTale「创建作品 → AI 导入」选本文档或 storyboard.csv；交由模型整理成分集、分镜、台词、角色和场景。",
             f"> 画风：{board.get('art_style') or ''}；画幅：{board.get('aspect_ratio') or ''}；总时长：{board.get('total_duration','')} 秒。", "", "## 分镜"]
    for shot in board.get("shots") or []:
        lines += ["", f"### {shot.get('id','')}｜{shot.get('duration','')}秒｜{shot.get('shot_size','')}｜{shot.get('camera','')}",
                  f"- 场景：{shot.get('scene_id','')}",
                  f"- 角色：{'、'.join(shot.get('characters') or []) or '无'}",
                  f"- 画面：{shot.get('action','')}",
                  f"- 台词：{shot.get('speaker','')}：{shot.get('dialogue','')}" if shot.get("dialogue") else "- 台词：无",
                  f"- 旁白：{shot.get('narration','')}" if shot.get("narration") else "- 旁白：无",
                  f"- 音效：{shot.get('sfx','')}" if shot.get("sfx") else "- 音效：无",
                  f"- 绘图提示词：{shot.get('image_prompt','')}",
                  f"- 负面提示词：{shot.get('negative_prompt','')}"]
    return "\n".join(lines).rstrip() + "\n"


def prompt_lines(episode: dict[str, Any]) -> list[str]:
    return [f"{shot.get('id','')}｜{shot.get('image_prompt','')}" for shot in (episode.get("storyboard") or {}).get("shots") or []]


def export_files(episode: dict[str, Any]) -> dict[str, str]:
    portable_episode = {key: value for key, value in episode.items() if key != "exports"}
    return {
        "script.md": script_markdown(episode),
        "script.json": json.dumps(episode.get("script") or {}, ensure_ascii=False, indent=2) + "\n",
        "storyboard.md": storyboard_markdown(episode),
        "storyboard.json": json.dumps(episode.get("storyboard") or {}, ensure_ascii=False, indent=2) + "\n",
        "storyboard.csv": storyboard_csv(episode),
        "typetale_ai_import.md": typetale_import_text(episode),
        "prompts_jimeng.txt": "\n".join(prompt_lines(episode)) + "\n",
        "prompts_doubao.txt": "\n".join(prompt_lines(episode)) + "\n",
        "ai_comic_package.json": json.dumps({"format": "spinning-mist-ai-comic-v1", "episode": portable_episode}, ensure_ascii=False, indent=2) + "\n",
    }


def resolve_export_paths(project_dir: Path, episode: dict[str, Any]) -> tuple[Path, Path, bool]:
    """Resolve export/handoff paths on *this* machine.

    Episode JSON stores project-relative paths for in-project exports/handoff.
    Legacy absolute paths from another installation are ignored: exports go to
    the current project's comic/<id>/exports and handoff falls back to
    comic/inbox. A custom external absolute path is used only if it exists on
    this machine; otherwise the portable inbox is returned.
    """
    project_dir = Path(project_dir).resolve()
    rel_exports = Path(COMIC_DIR) / "episodes" / str(episode["id"]) / "exports"
    exports_dir = (project_dir / rel_exports).resolve()
    stored = str((episode.get("exports") or {}).get("handoff_dir") or "").strip()
    fallback = False
    if not stored:
        handoff = (project_dir / COMIC_DIR / "inbox").resolve()
    else:
        candidate = Path(stored).expanduser()
        if not candidate.is_absolute():
            handoff = (project_dir / candidate).resolve()
        elif candidate.is_dir():
            handoff = candidate.resolve()
        else:
            handoff = (project_dir / COMIC_DIR / "inbox").resolve()
            fallback = True
    return exports_dir, handoff, fallback


def _portable_handoff(project_dir: Path, target: Path) -> str:
    target = Path(target).resolve()
    try:
        return target.relative_to(Path(project_dir).resolve()).as_posix()
    except ValueError:
        return str(target)


def write_exports(project_dir: Path, episode: dict[str, Any]) -> dict[str, Any]:
    if not episode.get("script"):
        raise ComicError("还没有剧本，不能导出")
    project_dir = Path(project_dir).resolve()
    rel_dir = f"{COMIC_DIR}/episodes/{episode['id']}/exports"
    outdir = project_dir / rel_dir
    outdir.mkdir(parents=True, exist_ok=True)
    files = export_files(episode)
    if not episode.get("storyboard"):
        files = {k: v for k, v in files.items() if k in ("script.md", "script.json")}
    for name, text in files.items():
        path = outdir / name
        if name.endswith(".csv"):
            path.write_text(text, encoding="utf-8-sig", newline="")
        else:
            path.write_text(text, encoding="utf-8", newline="\n")
    old_handoff = str((episode.get("exports") or {}).get("handoff_dir") or "")
    stored = {
        "dir": rel_dir,
        "files": {name: {"path": f"{rel_dir}/{name}", "size": (outdir / name).stat().st_size} for name in files},
        "exported_at": _now(),
    }
    if old_handoff:
        stored["handoff_dir"] = old_handoff
    episode["exports"] = stored
    save_episode(project_dir, episode)
    # API-facing metadata is absolute for this process only; disk stays relative.
    return {"dir": str(outdir), "files": {name: {"path": str(outdir / name), "size": (outdir / name).stat().st_size} for name in files}, "exported_at": stored["exported_at"], "stored": stored}


def copy_export_to_handoff(project_dir: Path, episode: dict[str, Any], target_dir: str | Path | None = None) -> dict[str, Any]:
    """Write a stable 'latest' handoff folder that other local tools can watch/import."""
    project_dir = Path(project_dir).resolve()
    meta = write_exports(project_dir, episode)
    src, _default_handoff, _fallback = resolve_export_paths(project_dir, episode)
    if target_dir:
        dst = Path(target_dir).expanduser()
        if not dst.is_absolute():
            dst = project_dir / dst
        dst = dst.resolve()
        dst.mkdir(parents=True, exist_ok=True)
        for p in src.iterdir():
            if p.is_file():
                shutil.copy2(p, dst / p.name)
        episode.setdefault("exports", {})["handoff_dir"] = _portable_handoff(project_dir, dst)
        save_episode(project_dir, episode)
        return {"dir": str(dst), "files": [p.name for p in sorted(dst.iterdir()) if p.is_file()]}
    return {"dir": str(src), "files": sorted(meta["files"])}
