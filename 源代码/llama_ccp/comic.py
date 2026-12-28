"""AI comic-drama pipeline: novel chapters -> screenplay -> shots -> image prompts -> handoff pack.

Only standard library. External AI drawing / video editors are not called directly; the
handoff files are deliberately in the formats those apps accept via clipboard / AI import.
"""
from __future__ import annotations

import copy
import csv
import hashlib
import io
import json
import re
import shutil
import time
import zipfile
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

COMIC_DIR = "comic"
DEFAULT_ART_STYLE = "日系动画电影感，清透光影，精致线条，统一角色设定，电影构图"
DEFAULT_NEGATIVE = "low resolution, blurry, deformed anatomy, extra fingers, watermark, subtitles, text, logo, overexposed, inconsistent character design"
DEFAULT_ASPECT = "9:16"


class ComicError(ValueError):
    pass


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    # Windows refuses a rename while a concurrent progress-poll reader has the
    # destination open without FILE_SHARE_DELETE. A short bounded backoff keeps
    # polling safe; the completed tmp file is never lost on failure.
    last_error: OSError | None = None
    for attempt in range(60):
        try:
            tmp.replace(path)
            return
        except PermissionError as exc:
            last_error = exc
            time.sleep(min(0.08, 0.015 * (attempt + 1)))
    assert last_error is not None
    raise last_error


def _clip(value: Any, limit: int = 4000) -> str:
    return str(value or "").strip()[:limit]


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _number(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    return result if result == result else default


def _next_episode_id(base: Path) -> str:
    """Allocate the next id without reusing ids that already sit in comic/_trash."""
    numbers: list[int] = []
    roots = [base, base.parent / "_trash"]
    for root in roots:
        if not root.is_dir():
            continue
        try:
            entries = list(root.iterdir())
        except OSError:
            continue
        for path in entries:
            match = re.match(r"ep-(\d+)", path.name)
            if match:
                numbers.append(int(match.group(1)))
    return f"ep-{(max(numbers, default=0) + 1):03d}"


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
    eid = _next_episode_id(base)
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


def duplicate_episode(project_dir: Path, episode_id: str | None = None, *, title: str | None = None) -> dict[str, Any]:
    """Create an independent copy containing the script/storyboard, but no derived media."""
    source = load_episode(project_dir, episode_id)
    if not source:
        raise ComicError("还没有可复制的短剧剧集")
    project_dir = Path(project_dir)
    now = _now()
    episode = copy.deepcopy(source)
    episode["id"] = _next_episode_id(_episodes_dir(project_dir))
    episode["title"] = _clip(title or f"{source.get('title') or 'AI漫剧'} · 副本", 120)
    episode["created_at"] = now
    episode["updated_at"] = now
    episode["source"] = {**dict(source.get("source") or {}), "project_id": project_dir.name}
    episode["exports"] = {}
    episode["review"] = {}
    for key in (
        "generated_images", "images_updated_at", "gallery", "dubbing", "jianying", "soundtrack",
        "layers", "prompt_translation", "storyboard_progress", "storyboard_stale",
    ):
        episode.pop(key, None)
    episode["copied_from"] = source.get("id")
    episode["status"] = "storyboard" if episode.get("storyboard") else "script" if episode.get("script") else "draft"
    save_episode(project_dir, episode)
    return episode


def rename_episode(project_dir: Path, episode_id: str | None, title: str) -> dict[str, Any]:
    clean = _clip(title, 120)
    if not clean:
        raise ComicError("剧集名称不能为空")
    episode = load_episode(project_dir, episode_id)
    if not episode:
        raise ComicError("还没有可重命名的短剧剧集")
    episode["title"] = clean
    save_episode(project_dir, episode)
    return episode


def trash_episode(project_dir: Path, episode_id: str | None = None) -> dict[str, Any]:
    """Move an episode and its derived media into comic/_trash (recoverable, never unlink)."""
    project_dir = Path(project_dir).resolve()
    episode = load_episode(project_dir, episode_id)
    if not episode:
        raise ComicError("还没有可删除的短剧剧集")
    eid = str(episode["id"])
    base = _episodes_dir(project_dir)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    trash_dir = project_dir / COMIC_DIR / "_trash" / f"{eid}-{stamp}"
    trash_dir.mkdir(parents=True, exist_ok=True)
    source_file = base / f"{eid}.json"
    if source_file.is_file():
        shutil.move(str(source_file), str(trash_dir / source_file.name))
    media_dir = base / eid
    if media_dir.is_dir():
        shutil.move(str(media_dir), str(trash_dir / eid))
    return {
        "id": eid,
        "title": episode.get("title") or eid,
        "trash_dir": _portable_handoff(project_dir, trash_dir),
        "remaining": len(list(base.glob("ep-*.json"))) if base.is_dir() else 0,
    }


def _extract_json(raw: str) -> dict[str, Any]:
    text = str(raw or "").replace("\u200b", "").lstrip("\ufeff").strip()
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


def _prompt_is_english(value: Any) -> bool:
    text = str(value or "").strip()
    return bool(re.search(r"[A-Za-z]", text)) and not bool(re.search(r"[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]", text))


def normalize_shots(obj: dict[str, Any], *, default_title: str, options: dict[str, Any], require_english: bool = False) -> dict[str, Any]:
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
        image_prompt = _clip(raw.get("image_prompt") or raw.get("prompt"), 1600)
        negative_prompt = _clip(raw.get("negative_prompt"), 1000) or DEFAULT_NEGATIVE
        if require_english and not _prompt_is_english(image_prompt):
            raise ComicError(f"分镜第 {i} 镜的 image_prompt 必须是英文生图提示词（不得混入中文字符）")
        if require_english and negative_prompt and not _prompt_is_english(negative_prompt):
            raise ComicError(f"分镜第 {i} 镜的 negative_prompt 必须是英文")
        shots.append({
            "id": _clip(raw.get("id"), 24) or f"SH{i:03d}", "scene_id": _clip(raw.get("scene_id"), 24),
            "duration": dur, "shot_size": _clip(raw.get("shot_size"), 60) or "中景",
            "camera": _clip(raw.get("camera"), 120) or "固定镜头",
            "characters": [_clip(x, 80) for x in _as_list(raw.get("characters")) if _clip(x)],
            "action": _clip(raw.get("action") or raw.get("visual"), 900),
            "dialogue": _clip(dialogue, 900), "speaker": speaker, "narration": _clip(raw.get("narration"), 900),
            "sfx": _clip(raw.get("sfx")), "image_prompt": image_prompt,
            "negative_prompt": negative_prompt,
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
        "你是 AI 竖屏短剧的改编编剧和分镜导演。把小说章节改编为可拍摄、可配音、可出图的中间剧本。"
        "只输出一个合法 JSON 对象，不要 Markdown 代码块或解释。忠于原文事件、人物设定、已有关系与秘密边界，不新增原文没有的重大设定。"
        "按短剧节奏设计：开场立即给出异常、冲突或强情绪；每 10–15 秒安排一次小转折、信息揭示或情绪爆点；结尾留下追看钩子或情绪落点。"
        "台词用口语短句，符合人物口吻，写给演员能直接说出来；重要信息用动作和台词表现，不堆抽象心理描写。"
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
要求：只使用已有角色；画面必须可由静态插画表达；动作要拆成可画的瞬间，避免难以画出的抽象心理；对白保留人物口吻、说人话，不要照抄冗长叙述。
短剧节奏：前 3 秒用异常/冲突/强情绪抓人；每 10–15 秒至少一个小转折、信息揭示或情绪起伏；结尾留下追看钩子或情绪落点。
台词量按约 3.5 字/秒估算并给动作留出时间，不要让全片被对白填满；每句尽量控制在 6–24 字。人物小传要覆盖所有登场角色，服装与标志物写具体、全片保持一致。剧情顺序清晰有起承转合。"""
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


def shots_llm_messages(
    project: Any,
    episode: dict[str, Any],
    *,
    scene_batch: list[dict[str, Any]] | None = None,
    shot_start: int = 1,
    previous_shots: list[dict[str, Any]] | None = None,
) -> list[dict[str, str]]:
    script = episode["script"]; opts = episode["options"]
    system = (
        "你是 AI 漫剧的镜头导演和 AI 绘图提示词工程师。把已定稿的中间剧本拆成可直接制作的镜头脚本。"
        "只输出一个合法 JSON 对象，不要 Markdown 代码块或解释。"
        "每镜 image_prompt 与 negative_prompt 必须使用自然、完整的英文（English only，不得包含任何中文字符或中文标点），即使剧本和其他字段是中文。适用于即梦/豆包/TypeTale/Stable Diffusion 等工具：把中文动作、服装、场景转写成英文画面描述。"
        "角色名采用一致的拼音或通用英文名（如 Hijiri Byakuren、Komeiji Satori）；将其固定外观和服装完整写入英文提示词，不用中文角色名。人物必须来自剧本设定的角色，各镜外观与服装保持一致，不出现额外人物或道具。"
        "image_prompt 包含角色外观锚点、动作与表情、景别构图、具体场景、光线、画风与画幅；避免文字和水印，不要指令句，不要台词字幕或漫画气泡。"
        "同一角色的英文外观/服装短语在所有镜头逐字复用，只改变动作、表情、机位与现场光；多角色同框时在画面描述中明确左右站位。"
        "角色外观和服装必须来自剧本人物设定并在各镜保持一致；不要出现未被剧本安排的额外人物或道具。"
    )
    script_batch = dict(script)
    all_beats = sum(len(s.get("beats") or []) for s in (script.get("scenes") or []))
    try:
        target_seconds = int(opts.get("target_duration") or 60)
    except (TypeError, ValueError):
        target_seconds = 60
    # Short-drama pacing: aim for roughly 3.5s average. Distribute the total
    # shot budget across scene batches by their share of screenplay beats.
    desired_total = max(6, min(40, int(round(target_seconds / 3.2))))
    continuity_block = ""
    if scene_batch is not None:
        script_batch["scenes"] = scene_batch
        beats = sum(len(s.get("beats") or []) for s in scene_batch)
        share = beats / all_beats if all_beats else 1.0
        shot_hint = max(2, min(12, int(round(desired_total * share))))
        batch_line = f"本批只拆解以下 {len(scene_batch)} 场（{beats} 个节拍），请生成约 {shot_hint} 个镜头（±2）；只输出属于这些场的镜头。\n"
    else:
        shot_hint = desired_total
        batch_line = f"请生成约 {shot_hint} 个镜头；只输出属于以下剧本的镜头。\n"
    continuity = [shot for shot in (previous_shots or [])[-2:] if isinstance(shot, dict)]
    if continuity:
        brief = []
        for shot in continuity:
            brief.append({
                "id": shot.get("id"), "scene_id": shot.get("scene_id"), "duration": shot.get("duration"),
                "shot_size": shot.get("shot_size"), "camera": shot.get("camera"),
                "characters": shot.get("characters"), "action": _clip(shot.get("action"), 260),
                "dialogue": _clip(shot.get("dialogue"), 180), "speaker": shot.get("speaker"),
                "image_prompt_tail": _clip(shot.get("image_prompt"), 700)[-500:],
            })
        continuity_block = (
            "\n【紧接的前序镜头（保持人物英文锚点、站位、光线与动作衔接到这些镜头）】\n"
            + json.dumps(brief, ensure_ascii=False) + "\n"
        )
    user = f"""作品：{project.title}
画风：{opts.get('art_style')}
画幅：{opts.get('aspect_ratio')}
目标总时长：{opts.get('target_duration')} 秒

【定稿中间剧本】（只能依据它拆镜）
{json.dumps(script_batch, ensure_ascii=False)}

{batch_line}总镜头号从 SH{shot_start:03d} 开始连续编号。JSON 结构：
{{
 "title":"本集标题", "art_style":"统一画风描述", "aspect_ratio":"{opts.get('aspect_ratio')}",
 "negative_prompt":"English-only shared negative prompt",
 "shots":[
  {{"id":"SH001","scene_id":"S01","duration":3,
    "shot_size":"特写/近景/中景/全景/远景/俯拍等",
    "camera":"静止/缓慢推近/横移/俯拍/仰拍/跟拍等",
    "characters":["出场角色全名"],"action":"画面里此刻发生的具体动作，能在一张图里看见",
    "dialogue":"该镜台词（没有则空）","speaker":"台词角色全名或空","narration":"旁白或空","sfx":"音效或空",
    "image_prompt":"Complete English-only image prompt: consistent romanized character name + fixed appearance/outfit anchors, action and expression, shot size/composition, location, lighting, art style and aspect ratio. No dialogue, subtitles, text or watermark.",
    "negative_prompt":"English-only negatives for this shot"}}
 ]
}}
要求：
1. 每个 shot 对应一个静态可画的瞬间；连续动作拆多镜。每镜 2–6 秒为主，总时长尽量接近目标。
2. 每镜 image_prompt 自包含，角色外貌/服装锚点与上方 characters 一致；不同角色同框时明确“画面左/右侧是谁”，防止串脸。
3. image_prompt 与 negative_prompt 只能写英文：不要夹杂中文角色名、中文标点或中文解释；角色外貌、动作、景别、场景、光线、画风、画幅都用英文写出。不要写 “please generate”“this image”等指令句，直接描述画面。不要把台词原样塞进画面；画面中不要出现对白字幕或漫画气泡。
4. 不要漏掉剧本关键转折；不要把杀、伤、救人、亲密等关系变化改反。
5. 短剧节奏：优先用近景/特写和明确的动作反应制造情绪；把关键台词、秘密揭示与反转拆成独立镜头；不要用一张长静态镜头糊过整场。"""
    if continuity_block:
        user += continuity_block
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def regenerate_shot_messages(
    project: Any,
    episode: dict[str, Any],
    shot_id: str,
    *,
    instructions: str = "",
) -> list[dict[str, str]]:
    """Prompt for a targeted single-shot rewrite that keeps neighbours and timing stable."""
    shots = _as_list((episode.get("storyboard") or {}).get("shots"))
    index = next((i for i, shot in enumerate(shots) if str(shot.get("id") or "") == str(shot_id)), -1)
    if index < 0:
        raise ComicError(f"镜头不存在：{shot_id}")
    shot = shots[index]
    script = episode.get("script") or {}
    opts = episode.get("options") or {}
    scene_id = str(shot.get("scene_id") or "")
    scene = next((item for item in _as_list(script.get("scenes")) if str(item.get("id") or "") == scene_id), None)
    if scene is None:
        scene = {"id": scene_id, "note": "该场景不在剧本场景列表，请按镜头上下文改写"}
    context = {
        "target": shot,
        "previous": shots[index - 1] if index > 0 else None,
        "next": shots[index + 1] if index + 1 < len(shots) else None,
    }
    if context["previous"]:
        context["previous"] = {
            key: context["previous"].get(key) for key in ("id", "scene_id", "shot_size", "camera", "characters", "action", "dialogue", "speaker")
        }
    if context["next"]:
        context["next"] = {
            key: context["next"].get(key) for key in ("id", "scene_id", "shot_size", "camera", "characters", "action", "dialogue", "speaker")
        }
    system = (
        "你是 AI 竖屏短剧的分镜医生和英文生图提示词工程师。只重写指定的一镜，不改变前后剧情。"
        "只输出一个合法 JSON 对象，不要 Markdown 代码块或解释。"
        "image_prompt 必须是自然、完整的英文描述，不含任何中文字符或中文标点，不使用指令句，不把台词写进画面。"
        "保留该角色的固定外观和服装锚点，并与前后镜头的服装、光线、站位和动作衔接；明确景别、机位、表情、环境与画幅。"
        "negative_prompt 只能使用英文。dialogue / narration 等中文制作字段保持中文。"
    )
    character_cards = [
        character for character in _as_list(script.get("characters"))
        if isinstance(character, dict) and (not _as_list(scene.get("characters")) or character.get("name") in _as_list(scene.get("characters")))
    ] or _as_list(script.get("characters"))
    user = f"""作品：{project.title}
剧集：{episode.get('title') or ''}
画风：{opts.get('art_style') or ''}
画幅：{opts.get('aspect_ratio') or '9:16'}
目标总时长：{opts.get('target_duration') or 60} 秒
本镜编号：{shot.get('id')}

用户改写要求：{_clip(instructions, 1000) or '在不改变剧情含义的前提下，让画面更具体、更有情绪张力，并修复提示词与节奏问题。'}

【本镜所属场景与人物小传】
{json.dumps({"scene": scene, "characters": character_cards}, ensure_ascii=False)}

【当前分镜与前后镜头】
{json.dumps(context, ensure_ascii=False)}

只输出以下 JSON（shots 数组仅含 1 镜）：
{{
 "shots":[
  {{"id":"{shot.get('id')}","scene_id":"{scene_id}","duration":{shot.get('duration') or 3},
    "shot_size":"景别","camera":"运镜",
    "characters":["出场角色全名"],"action":"画面里此刻发生的具体动作",
    "dialogue":"该镜台词（没有则空）","speaker":"台词角色全名或空","narration":"旁白或空","sfx":"音效或空",
    "image_prompt":"Complete English-only image prompt with fixed appearance/outfit anchors, action and expression, shot size/composition, location, lighting, art style and aspect ratio. No text, subtitles or watermark.",
    "negative_prompt":"English-only negatives for this shot"}}
 ]
}}
要求：保持 id 与 scene_id 不变；除非用户明确要求，duration 沿用 {shot.get('duration') or 3} 秒附近（1–15 秒）。
画面必须是静态可画的一瞬间，与上一镜和下一镜能连续剪接；不要新增原文没有的人物或重大设定。"""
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


def script_fingerprint(episode: dict[str, Any]) -> str:
    """Stable fingerprint used to resume storyboard batches only for the same script."""
    text = json.dumps(episode.get("script") or {}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def episode_stats(episode: dict[str, Any]) -> dict[str, Any]:
    script = episode.get("script") or {}
    board = episode.get("storyboard") or {}
    scenes = _as_list(script.get("scenes"))
    shots = _as_list(board.get("shots"))
    generated = episode.get("generated_images") or {}
    beats = [beat for scene in scenes for beat in _as_list(scene.get("beats")) if isinstance(beat, dict)]
    image_shots = 0
    for shot in shots:
        if not isinstance(shot, dict):
            continue
        entry = generated.get(str(shot.get("id") or "")) or {}
        if _as_list(entry.get("images")) or _as_list(entry.get("clean_images")):
            image_shots += 1
    total = round(sum(_number(shot.get("duration")) for shot in shots if isinstance(shot, dict)), 1)
    target = int(_number((episode.get("options") or {}).get("target_duration"), 0))
    return {
        "scenes": len(scenes),
        "shots": len(shots),
        "beats": len(beats),
        "characters": len(_as_list(script.get("characters"))),
        "dialogue_beats": sum(1 for beat in beats if beat.get("type") == "dialogue"),
        "dialogue_shots": sum(1 for shot in shots if isinstance(shot, dict) and _clip(shot.get("dialogue"))),
        "narration_shots": sum(1 for shot in shots if isinstance(shot, dict) and _clip(shot.get("narration"))),
        "total_duration": total,
        "target_duration": target,
        "duration_diff": round(total - target, 1) if target else 0.0,
        "image_shots": image_shots,
        "has_images": image_shots > 0,
        "has_dubbing": bool(episode.get("dubbing")),
        "exported_files": len(((episode.get("exports") or {}).get("files") or {})),
    }


def _timecode(seconds: float, separator: str = ".") -> str:
    ms = max(0, int(round(_number(seconds) * 1000)))
    hours, ms = divmod(ms, 3_600_000)
    minutes, ms = divmod(ms, 60_000)
    whole, ms = divmod(ms, 1000)
    return f"{hours:02d}:{minutes:02d}:{whole:02d}{separator}{ms:03d}"


def timeline_rows(episode: dict[str, Any], *, compact: bool = False) -> list[dict[str, Any]]:
    """Derive a continuous timeline from shot durations (the source of truth)."""
    shots = _as_list((episode.get("storyboard") or {}).get("shots"))
    generated = episode.get("generated_images") or {}
    cursor = 0.0
    rows: list[dict[str, Any]] = []
    for index, shot in enumerate(shots, 1):
        if not isinstance(shot, dict):
            continue
        duration = max(0.0, _number(shot.get("duration")))
        start = cursor
        cursor = round(cursor + duration, 3)
        shot_id = str(shot.get("id") or f"SH{index:03d}")
        if compact:
            rows.append({
                "index": index, "shot_id": shot_id, "scene_id": str(shot.get("scene_id") or ""),
                "start": round(start, 3), "end": cursor, "duration": round(duration, 1),
                "has_image": bool(_as_list((generated.get(shot_id) or {}).get("images")) or _as_list((generated.get(shot_id) or {}).get("clean_images"))),
            })
            continue
        entry = generated.get(shot_id) or {}
        rows.append({
            "index": index, "shot_id": shot_id, "scene_id": str(shot.get("scene_id") or ""),
            "start": round(start, 3), "end": cursor, "duration": round(duration, 1),
            "start_timecode": _timecode(start), "end_timecode": _timecode(cursor),
            "shot_size": str(shot.get("shot_size") or ""), "camera": str(shot.get("camera") or ""),
            "characters": [str(x) for x in _as_list(shot.get("characters")) if _clip(x)],
            "action": str(shot.get("action") or ""), "speaker": str(shot.get("speaker") or ""),
            "dialogue": str(shot.get("dialogue") or ""), "narration": str(shot.get("narration") or ""),
            "sfx": str(shot.get("sfx") or ""), "image_prompt": str(shot.get("image_prompt") or ""),
            "negative_prompt": str(shot.get("negative_prompt") or ""),
            "image_count": len(_as_list(entry.get("images"))) + len(_as_list(entry.get("clean_images"))),
        })
    return rows


def timeline_overview(episode: dict[str, Any]) -> list[dict[str, Any]]:
    return timeline_rows(episode, compact=True)


TIMELINE_COLUMNS = [
    "镜头号", "序号", "所属场景", "起始秒", "结束秒", "时长秒", "起始时间码", "结束时间码",
    "景别", "运镜", "出场角色", "画面动作", "说话人", "台词", "旁白", "音效", "生图提示词", "负面提示词", "已出图数",
]


def timeline_csv(episode: dict[str, Any]) -> str:
    memory = io.StringIO(newline="")
    writer = csv.writer(memory)
    writer.writerow(TIMELINE_COLUMNS)
    for row in timeline_rows(episode):
        writer.writerow([
            row["shot_id"], row["index"], row["scene_id"], row["start"], row["end"], row["duration"],
            row["start_timecode"], row["end_timecode"], row["shot_size"], row["camera"],
            "、".join(row["characters"]), row["action"], row["speaker"], row["dialogue"], row["narration"],
            row["sfx"], row["image_prompt"], row["negative_prompt"], row["image_count"],
        ])
    return "\ufeff" + memory.getvalue()


def srt_text(episode: dict[str, Any]) -> str:
    """Create standard SRT cues for dialogue and narration, split inside each shot."""
    cues: list[str] = []
    cursor_index = 1
    cursor = 0.0
    for shot in _as_list((episode.get("storyboard") or {}).get("shots")):
        if not isinstance(shot, dict):
            continue
        duration = max(0.0, _number(shot.get("duration")))
        if duration <= 0:
            continue
        start = cursor
        cursor = round(cursor + duration, 3)
        dialogue = _clip(shot.get("dialogue"), 2000)
        narration = _clip(shot.get("narration"), 2000)
        pieces: list[tuple[str, str]] = []
        if dialogue:
            speaker = _clip(shot.get("speaker"), 120)
            pieces.append(("dialogue", f"{speaker}：{dialogue}" if speaker else dialogue))
        if narration:
            pieces.append(("narration", f"旁白：{narration}"))
        if not pieces:
            continue
        weights = [max(1, len(piece[1])) for piece in pieces]
        total_weight = sum(weights)
        local_start = 0.0
        for piece_index, ((_kind, text), weight) in enumerate(zip(pieces, weights)):
            if piece_index == len(pieces) - 1:
                local_end = duration
            else:
                local_end = min(duration, local_start + duration * weight / total_weight)
            if local_end <= local_start:
                local_end = min(duration, local_start + 0.1)
            cue_start = start + local_start
            cue_end = start + local_end
            cues.append(
                f"{cursor_index}\n{_timecode(cue_start, ',')} --> {_timecode(cue_end, ',')}\n"
                f"{text.replace(chr(10), ' ').strip()}\n"
            )
            cursor_index += 1
            local_start = local_end
    return "\n".join(cues)


def continuity_markdown(episode: dict[str, Any]) -> str:
    script = episode.get("script") or {}
    board = episode.get("storyboard") or {}
    options = episode.get("options") or {}
    lines = [f"# 《{episode.get('title') or script.get('title') or 'AI漫剧'}》连续性制作手册", ""]
    lines += [
        f"- 一句话卖点：{script.get('logline') or '—'}",
        f"- 基调：{script.get('tone') or '—'}",
        f"- 画风：{board.get('art_style') or script.get('art_style') or options.get('art_style') or '—'}",
        f"- 画幅：{board.get('aspect_ratio') or options.get('aspect_ratio') or '—'}",
        f"- 目标时长：{options.get('target_duration') or '—'} 秒",
        f"- 共享负面词：{board.get('negative_prompt') or DEFAULT_NEGATIVE}",
        "",
        "## 一、人物定妆锚点",
        "",
    ]
    characters = _as_list(script.get("characters"))
    if characters:
        lines += ["| 人物 | 外观锚点 | 服装 / 标志物 | 音色 / 语气 | 性格 |", "|---|---|---|---|---|"]
        for character in characters:
            if not isinstance(character, dict):
                continue
            values = [character.get(key, "") for key in ("name", "appearance", "outfit", "voice", "personality")]
            lines.append("| " + " | ".join(str(value).replace("|", "／").replace("\n", " ") for value in values) + " |")
    else:
        lines.append("（剧本未登记人物小传。）")
    lines += ["", "## 二、场景与造型连续性", ""]
    scenes = _as_list(script.get("scenes"))
    if scenes:
        lines += ["| 场景 | 时空 | 在场人物 | 导演摘要 |", "|---|---|---|---|"]
        for scene in scenes:
            if not isinstance(scene, dict):
                continue
            lines.append(
                "| " + " | ".join(
                    str(value).replace("|", "／").replace("\n", " ")
                    for value in (
                        scene.get("id") or "", f"{scene.get('location') or ''} · {scene.get('time') or ''}",
                        "、".join(str(x) for x in _as_list(scene.get("characters")) if x), scene.get("summary") or "",
                    )
                ) + " |"
            )
    else:
        lines.append("（剧本未登记场景。）")
    lines += ["", "## 三、分镜时间轴", ""]
    rows = timeline_rows(episode)
    if rows:
        lines += ["| 镜头 | 时间码 | 场景 | 人物 | 画面动作 | 景别 / 运镜 |", "|---|---|---|---|---|---|"]
        for row in rows:
            action = str(row["action"]).replace("|", "／").replace("\n", " ")[:120]
            lines.append(
                f"| {row['shot_id']} | {row['start_timecode']} → {row['end_timecode']} | {row['scene_id']} | "
                f"{'、'.join(row['characters']) or '—'} | {action} | {row['shot_size']} / {row['camera']} |"
            )
    else:
        lines.append("（尚未生成分镜。）")
    lines += ["", "## 四、交接提示", "",
              "- 每个镜头的生图提示词均为自包含英文描述，请优先整段粘贴到生图工具，不要删掉人物外貌/服装锚点。",
              "- 修改人物或场景设定后，先改中间剧本，再重新生成分镜；避免只改单镜提示词而破坏连续性。",
              "- 字幕、时间轴与质检报告随成片包一同导出；剪映草稿与配音可在图库继续完成。", ""]
    return "\n".join(lines).rstrip() + "\n"


def _compact_text(value: Any) -> str:
    return re.sub(r"[\s\W_]+", "", str(value or ""), flags=re.UNICODE).lower()


def _issue(code: str, severity: str, title: str, message: str, *, shot_id: str = "", scene_id: str = "", fixable: bool = False) -> dict[str, Any]:
    return {
        "code": code, "severity": severity, "title": title, "message": message,
        "shot_id": shot_id, "scene_id": scene_id, "fixable": bool(fixable),
    }


def audit_episode(episode: dict[str, Any]) -> dict[str, Any]:
    """Deterministic film-readiness audit (no model call, safe for every state poll)."""
    episode = episode if isinstance(episode, dict) else {}
    script = episode.get("script") if isinstance(episode.get("script"), dict) else {}
    board = episode.get("storyboard") if isinstance(episode.get("storyboard"), dict) else {}
    scenes = [scene for scene in _as_list(script.get("scenes")) if isinstance(scene, dict)]
    characters = [character for character in _as_list(script.get("characters")) if isinstance(character, dict)]
    shots = [shot for shot in _as_list(board.get("shots")) if isinstance(shot, dict)]
    issues: list[dict[str, Any]] = []
    checks: list[dict[str, Any]] = []
    target = int(_number((episode.get("options") or {}).get("target_duration"), 0))
    char_names = {_clip(character.get("name")) for character in characters if _clip(character.get("name"))}
    scene_ids = [str(scene.get("id") or "") for scene in scenes if _clip(scene.get("id"))]
    allowed_characters = set(char_names)
    for scene in scenes:
        allowed_characters.update(str(name) for name in _as_list(scene.get("characters")) if _clip(name))

    def add_check(key: str, label: str, score: float, maximum: float, detail: str = "") -> None:
        value = round(max(0.0, min(float(maximum), float(score))), 1)
        checks.append({"key": key, "label": label, "score": value, "max_score": maximum, "passed": value >= maximum - 0.05, "detail": detail})

    # ---- screenplay: 40 points -------------------------------------------------
    beats = [beat for scene in scenes for beat in _as_list(scene.get("beats")) if isinstance(beat, dict)]
    valid_scenes = sum(1 for scene in scenes if _as_list(scene.get("beats")))
    if not scenes:
        issues.append(_issue("no_script", "error", "还没有中间剧本", "先根据小说章节生成或保存一版剧本。"))
        add_check("script_scenes", "剧本场次 / 节拍", 0, 20, "尚无可用场次")
    else:
        add_check("script_scenes", "剧本场次 / 节拍", 20 * valid_scenes / len(scenes), 20, f"{valid_scenes}/{len(scenes)} 场有节拍")
        if valid_scenes < len(scenes):
            issues.append(_issue("empty_scenes", "warning", "有场次没有节拍", "空场次不会进入分镜，建议补齐或删去。"))

    with_look = sum(1 for character in characters if _clip(character.get("name")) and _clip(character.get("appearance")))
    if characters:
        add_check("character_bible", "人物定妆小传", 10 * with_look / len(characters), 10, f"{with_look}/{len(characters)} 人有外貌锚点")
        if with_look < len(characters):
            issues.append(_issue("character_look_missing", "warning", "人物小传缺少外貌锚点", "为每个登场人物补充 appearance / outfit，能显著降低串脸和换装。"))
    else:
        add_check("character_bible", "人物定妆小传", 0, 10, "尚未登记人物")
        issues.append(_issue("characters_missing", "warning", "剧本没有人物小传", "补充人物外观、服装、音色与性格，才能让多镜保持同一套造型。"))

    with_text = sum(1 for beat in beats if _clip(beat.get("text")))
    add_check("beat_completeness", "节拍文本完整", 5 * with_text / len(beats) if beats else 0, 5, f"{with_text}/{len(beats)} 个节拍有文本")
    if beats and with_text < len(beats):
        issues.append(_issue("beat_text_missing", "warning", "有节拍缺少文本", "空节拍会让分镜遗漏动作或台词，请补齐。"))
    voiced_beats = sum(1 for beat in beats if beat.get("type") in ("dialogue", "narration"))
    add_check("script_voice", "台词 / 旁白信息", 5 if voiced_beats else 0, 5, f"{voiced_beats} 个可配音节拍")
    if scenes and not voiced_beats:
        issues.append(_issue("script_no_voice", "info", "剧本没有台词或旁白", "纯动作场也可成片；加入一句人物台词或旁白，成片的信息密度会更高。"))

    script_score = sum(check["score"] for check in checks)
    if not shots:
        if script:
            issues.append(_issue("no_storyboard", "info", "尚未生成分镜", "下一步：按剧本拆解分镜、台词与英文抽图提示词。"))
        score = round(script_score, 1)
        return {
            "score": score, "grade": "待分镜" if script else "—", "ready": False,
            "issues": issues, "checks": checks, "summary": _quality_summary(issues),
            "stats": episode_stats(episode),
        }

    # ---- storyboard: 60 points -------------------------------------------------
    add_check("storyboard_shots", "分镜完整", 10, 10, f"{len(shots)} 个镜头")

    scene_set = set(scene_ids)
    shot_scenes = {str(shot.get("scene_id") or "") for shot in shots}
    if scene_ids:
        covered = scene_set & shot_scenes
        scene_ratio = len(covered) / len(scene_ids)
        add_check("scene_coverage", "场景覆盖", 10 * scene_ratio, 10, f"{len(covered)}/{len(scene_ids)} 场有镜头")
        missing_scenes = [scene_id for scene_id in scene_ids if scene_id not in covered]
        if missing_scenes:
            issues.append(_issue(
                "scene_uncovered", "warning", "部分场景没有镜头",
                "这些场景未被任何镜头引用：" + "、".join(missing_scenes) + "。可在剧本里删去空场，或重新生成/补写分镜。",
            ))
    else:
        add_check("scene_coverage", "场景覆盖", 10, 10, "没有可核对的场景 ID")

    dialogue_beats: list[tuple[str, str, str]] = []
    for scene in scenes:
        for beat in _as_list(scene.get("beats")):
            if isinstance(beat, dict) and beat.get("type") == "dialogue" and _compact_text(beat.get("text")):
                dialogue_beats.append((str(scene.get("id") or ""), str(beat.get("character") or beat.get("speaker") or ""), str(beat.get("text") or "")))
    compact_dialogue = _compact_text("".join(str(shot.get("dialogue") or "") for shot in shots))
    missing_dialogue = [(scene_id, text) for scene_id, _speaker, text in dialogue_beats if _compact_text(text) not in compact_dialogue]
    dialogue_ratio = 1.0 if not dialogue_beats else (len(dialogue_beats) - len(missing_dialogue)) / len(dialogue_beats)
    add_check("dialogue_coverage", "台词覆盖", 10 * dialogue_ratio, 10, f"{len(dialogue_beats) - len(missing_dialogue)}/{len(dialogue_beats)} 条剧本台词已进入分镜")
    if missing_dialogue:
        examples = "；".join(text.replace("\n", " ")[:28] for _scene_id, text in missing_dialogue[:3])
        issues.append(_issue(
            "dialogue_uncovered", "warning", "部分剧本台词没有进入分镜",
            f"还有 {len(missing_dialogue)} 条未覆盖，例如：{examples}。可用「重写单镜」补回，或直接编辑分镜台词。",
            scene_id=missing_dialogue[0][0],
        ))
    elif scenes and not dialogue_beats:
        issues.append(_issue("storyboard_no_dialogue_script", "info", "剧本没有台词节拍", "当前以动作/旁白为主；可保留为无对白短剧。"))

    total = round(sum(_number(shot.get("duration")) for shot in shots), 1)
    tolerance = max(0.5, target * 0.05) if target else 0.0
    duration_diff = abs(total - target) if target else 0.0
    feasible_duration = (not target) or (len(shots) <= target <= 15 * len(shots))
    if not target or duration_diff <= tolerance:
        duration_score = 10.0
    else:
        overflow = (duration_diff - tolerance) / max(1.0, target * 0.20)
        duration_score = max(0.0, 10.0 * (1.0 - overflow))
        issues.append(_issue(
            "duration_off", "warning", f"成片时长比目标{'多' if total > target else '少'} {duration_diff:.1f} 秒",
            f"分镜合计 {total:.1f} 秒，目标 {target} 秒。"
            + ("可直接一键整理重排时长。" if feasible_duration else "当前镜头数无法覆盖目标，请先重写/补写镜头或调整目标时长。"),
            fixable=feasible_duration,
        ))
    add_check("duration_fit", "时长匹配", duration_score, 10, f"分镜合计 {total:.1f}s / 目标 {target or '—'}s")

    valid_english = 0
    specific = 0
    invalid_structure: set[int] = set()
    speakers = Counter()
    prompt_groups: dict[str, list[str]] = {}
    for index, shot in enumerate(shots):
        shot_id = str(shot.get("id") or f"#{index + 1}")
        image_prompt = _clip(shot.get("image_prompt"), 1600)
        negative_prompt = _clip(shot.get("negative_prompt"), 1000)
        if not _prompt_is_english(image_prompt):
            issues.append(_issue("prompt_not_english", "error", "生图提示词不是纯英文", f"{shot_id} 的 image_prompt 需为英文，且不能混入中文字符。", shot_id=shot_id))
        elif not negative_prompt:
            issues.append(_issue("negative_missing", "warning", "缺少负面提示词", f"{shot_id} 还没有负面词，可一键补齐默认负面词。", shot_id=shot_id, fixable=True))
        elif not _prompt_is_english(negative_prompt):
            issues.append(_issue("negative_not_english", "error", "负面提示词不是纯英文", f"{shot_id} 的 negative_prompt 含中文或非法字符。", shot_id=shot_id))
        if _prompt_is_english(image_prompt) and (not negative_prompt or _prompt_is_english(negative_prompt)):
            valid_english += 1
        if len(image_prompt) >= 60:
            specific += 1
        else:
            issues.append(_issue("prompt_too_short", "warning", "生图提示词过于简短", f"{shot_id} 的提示词不足 60 字符，可能缺少外观/构图/光线等画面锚点。", shot_id=shot_id))
        key = _compact_text(image_prompt)
        if key:
            prompt_groups.setdefault(key, []).append(shot_id)

        scene_id = str(shot.get("scene_id") or "")
        if scene_set and scene_id not in scene_set:
            invalid_structure.add(index)
            issues.append(_issue("scene_id_invalid", "warning", "镜头引用了不存在的场景", f"{shot_id} 的场景 {scene_id or '（空）'} 不在剧本中，可一键整理。", shot_id=shot_id, fixable=True))
        duration = _number(shot.get("duration"), -1)
        if duration < 1.0 or duration > 15.0:
            invalid_structure.add(index)
            issues.append(_issue("shot_duration_invalid", "error", "单镜时长超出 1–15 秒", f"{shot_id} 为 {duration}s，请调整到可制作范围。", shot_id=shot_id, fixable=True))
        if _clip(shot.get("dialogue")) and not _clip(shot.get("speaker")):
            invalid_structure.add(index)
            issues.append(_issue("speaker_missing", "warning", "有台词但缺少说话人", f"{shot_id} 有台词但 speaker 为空，一键整理会尝试从剧本中按台词匹配说话人。", shot_id=shot_id, fixable=True))
        if _clip(shot.get("speaker")):
            speakers[str(shot.get("speaker"))] += 1
            speaker_parts = [part.strip() for part in re.split(r"[/、,，&]", str(shot.get("speaker"))) if part.strip()]
            speaker_known = bool(speaker_parts) and all(part in allowed_characters for part in speaker_parts)
            if allowed_characters and not speaker_known:
                issues.append(_issue("speaker_unknown", "warning", "说话人不在角色小传里", f"{shot_id} 的说话人「{shot.get('speaker')}」不在剧本角色/场景角色中。", shot_id=shot_id))
        for name in _as_list(shot.get("characters")):
            if _clip(name) and allowed_characters and str(name) not in allowed_characters:
                invalid_structure.add(index)
                issues.append(_issue("character_unknown", "warning", "镜头里出现了未登记角色", f"{shot_id} 的「{name}」不在剧本角色/场景角色中，请核对统一姓名。", shot_id=shot_id))

    add_check("prompt_english", "英文提示词合规", 10 * valid_english / len(shots), 10, f"{valid_english}/{len(shots)} 镜合规")
    add_check("prompt_specific", "画面细节充分", 5 * specific / len(shots), 5, f"{specific}/{len(shots)} 镜 ≥60 字符")
    duplicates = {key: ids for key, ids in prompt_groups.items() if len(ids) > 1}
    unique_ratio = len(prompt_groups) / len(shots) if shots else 0.0
    add_check("prompt_unique", "提示词不重复", 3 * unique_ratio, 3, f"{len(prompt_groups)}/{len(shots)} 条不重复")
    for ids in duplicates.values():
        issues.append(_issue("duplicate_prompt", "warning", "多个镜头使用了同一画面提示词", "、".join(ids) + " 的 image_prompt 完全重复，容易生成同一张图，建议按各自动作区分。", shot_id=ids[1]))

    shot_ids = [str(shot.get("id") or "") for shot in shots]
    id_counts = Counter(shot_id for shot_id in shot_ids if shot_id)
    duplicate_ids = [shot_id for shot_id, count in id_counts.items() if count > 1]
    if "" in shot_ids or duplicate_ids:
        for index, shot_id in enumerate(shot_ids):
            if not shot_id or shot_id in duplicate_ids:
                invalid_structure.add(index)
        if duplicate_ids:
            issues.append(_issue("duplicate_shot_ids", "error", "镜头号重复", "重复的镜头号：" + "、".join(duplicate_ids) + "。一键整理会按时间顺序重编号并同步素材索引。", fixable=True))
        if "" in shot_ids:
            issues.append(_issue("shot_id_missing", "error", "有镜头缺少镜头号", "一键整理会按时间顺序补齐 SH 编号。", fixable=True))
    board_total = board.get("total_duration")
    total_mismatch = board_total is not None and abs(_number(board_total, -1.0) - total) > 0.11
    if total_mismatch:
        issues.append(_issue("total_duration_mismatch", "warning", "总时长字段与镜头合计不一致", f"storyboard.total_duration={board_total}，镜头合计为 {total}。一键整理会重新计算。", fixable=True))
    structure_items = len(shots) + 1
    structure_invalid = len(invalid_structure) + (1 if total_mismatch else 0)
    add_check("structure_valid", "制作结构完整性", 2 * (structure_items - structure_invalid) / structure_items, 2, f"{structure_items - structure_invalid}/{structure_items} 项结构校验通过")

    score = round(sum(check["score"] for check in checks), 1)
    if score >= 95: grade = "S"
    elif score >= 88: grade = "A"
    elif score >= 78: grade = "B"
    elif score >= 65: grade = "C"
    else: grade = "D"
    summary = _quality_summary(issues)
    if episode.get("storyboard_stale"):
        issues.append(_issue("storyboard_stale", "warning", "剧本已修改，分镜可能过期", "剧本在分镜生成后又改动过，请重新生成分镜或确认镜头仍然对得上。"))
        summary = _quality_summary(issues)
    if summary["errors"]:
        grade = {"S": "A", "A": "B", "B": "C", "C": "D"}.get(grade, grade)
    return {
        "score": score, "grade": grade, "ready": summary["errors"] == 0,
        "issues": issues, "checks": checks, "summary": summary, "stats": episode_stats(episode),
    }


def _quality_summary(issues: list[dict[str, Any]]) -> dict[str, int]:
    counts = Counter(issue.get("severity") for issue in issues)
    return {"errors": counts.get("error", 0), "warnings": counts.get("warning", 0), "info": counts.get("info", 0), "total": len(issues)}


def repair_episode(episode: dict[str, Any]) -> dict[str, Any]:
    """Apply only deterministic, reversible metadata repairs; never calls a model."""
    board = episode.get("storyboard")
    if not isinstance(board, dict):
        return {"episode": episode, "changes": [], "report": audit_episode(episode)}
    script = episode.get("script") or {}
    scenes = _as_list(script.get("scenes"))
    scene_ids = [str(scene.get("id") or "") for scene in scenes if isinstance(scene, dict) and _clip(scene.get("id"))]
    shots = [shot for shot in _as_list(board.get("shots")) if isinstance(shot, dict)]
    changes: list[str] = []
    if not shots:
        return {"episode": episode, "changes": [], "report": audit_episode(episode)}

    # Duplicate / empty ids would break image and layer lookup. Renumber and remap indexes.
    old_ids = [str(shot.get("id") or "") for shot in shots]
    if "" in old_ids or len(set(old_ids)) != len(old_ids):
        mapping: dict[str, str] = {}
        used: set[str] = set()
        for index, shot in enumerate(shots):
            candidate = f"SH{index + 1:03d}"
            while candidate in used:
                candidate += "X"
            used.add(candidate)
            old = str(shot.get("id") or "")
            if old and old not in mapping:
                mapping[old] = candidate
            shot["id"] = candidate
        generated = episode.get("generated_images")
        if isinstance(generated, dict) and mapping:
            remapped = {mapping.get(str(key), str(key)): value for key, value in generated.items()}
            # Collisions are rare, but keep data for duplicate source ids instead of silently dropping it.
            for key, value in generated.items():
                new_key = mapping.get(str(key), str(key))
                if new_key in remapped and remapped[new_key] is not value:
                    remapped[new_key] = value
            episode["generated_images"] = remapped
        layers = episode.get("layers")
        if isinstance(layers, dict) and isinstance(layers.get("shots"), dict):
            layers["shots"] = {mapping.get(str(key), str(key)): value for key, value in layers["shots"].items()}
        gallery = episode.get("gallery")
        if isinstance(gallery, dict) and isinstance(gallery.get("selections"), dict):
            gallery["selections"] = {mapping.get(str(key), str(key)): value for key, value in gallery["selections"].items()}
        dubbing = episode.get("dubbing")
        if isinstance(dubbing, dict):
            for line in _as_list(dubbing.get("lines")):
                if isinstance(line, dict) and str(line.get("shot_id")) in mapping:
                    line["shot_id"] = mapping[str(line.get("shot_id"))]
            for rec in _as_list(dubbing.get("shots")):
                if isinstance(rec, dict) and str(rec.get("shot_id")) in mapping:
                    rec["shot_id"] = mapping[str(rec.get("shot_id"))]
        changes.append("重排重复/空白镜头号，并同步素材索引")

    # Fill missing / invalid scene references deterministically.
    valid_scene_ids = [scene_id for scene_id in scene_ids if scene_id]
    last_valid = valid_scene_ids[0] if len(valid_scene_ids) == 1 else ""
    next_valid_map: dict[int, str] = {}
    upcoming = ""
    for index in range(len(shots) - 1, -1, -1):
        current = str(shots[index].get("scene_id") or "")
        if current in valid_scene_ids:
            upcoming = current
        next_valid_map[index] = upcoming
    fixed_scenes = 0
    for index, shot in enumerate(shots):
        current = str(shot.get("scene_id") or "")
        if valid_scene_ids and current not in valid_scene_ids:
            replacement = last_valid or next_valid_map[index] or valid_scene_ids[0]
            shot["scene_id"] = replacement
            fixed_scenes += 1
        if str(shot.get("scene_id") or "") in valid_scene_ids:
            last_valid = str(shot.get("scene_id"))
    if fixed_scenes:
        changes.append(f"校正 {fixed_scenes} 个镜头的场景引用")

    # Clamp durations and fill required defaults.
    fixed_durations = 0
    fixed_negatives = 0
    for shot in shots:
        value = round(max(1.0, min(15.0, _number(shot.get("duration"), 3.0))), 1)
        if shot.get("duration") != value:
            shot["duration"] = value
            fixed_durations += 1
        if not _clip(shot.get("negative_prompt")):
            shot["negative_prompt"] = DEFAULT_NEGATIVE
            fixed_negatives += 1
        if not _clip(shot.get("shot_size")):
            shot["shot_size"] = "中景"
        if not _clip(shot.get("camera")):
            shot["camera"] = "固定镜头"
    if fixed_durations:
        changes.append(f"规整 {fixed_durations} 个镜头的时长到 1–15 秒")
    if fixed_negatives:
        changes.append(f"补齐 {fixed_negatives} 个镜头的默认负面词")

    # Fill missing speakers from exact / fuzzy dialogue matching inside the screenplay.
    dialogue_lookup: dict[str, str] = {}
    dialogue_sources: list[tuple[str, str]] = []
    for scene in scenes:
        for beat in _as_list(scene.get("beats")):
            if not isinstance(beat, dict) or beat.get("type") != "dialogue":
                continue
            character = _clip(beat.get("character") or beat.get("speaker"), 80)
            compact = _compact_text(beat.get("text"))
            if character and compact:
                dialogue_lookup.setdefault(compact, character)
                dialogue_sources.append((compact, character))
    fixed_speakers = 0
    for shot in shots:
        if _clip(shot.get("speaker")) or not _clip(shot.get("dialogue")):
            continue
        key = _compact_text(shot.get("dialogue"))
        speaker = dialogue_lookup.get(key)
        if not speaker:
            candidates = [(len(source), name) for source, name in dialogue_sources if source and (source in key or key in source)]
            if candidates:
                speaker = max(candidates)[1]
        if speaker:
            shot["speaker"] = speaker
            fixed_speakers += 1
    if fixed_speakers:
        changes.append(f"从剧本补齐 {fixed_speakers} 个镜头的说话人")

    target = int(_number((episode.get("options") or {}).get("target_duration"), 0))
    before_durations = [shot.get("duration") for shot in shots]
    fit_durations_to_target(shots, target)
    if [shot.get("duration") for shot in shots] != before_durations:
        changes.append(f"按目标 {target} 秒重排镜头时值")
    total = round(sum(_number(shot.get("duration")) for shot in shots), 1)
    if board.get("total_duration") != total:
        board["total_duration"] = total
        changes.append(f"重算总时长为 {total} 秒")
    if not _clip(board.get("art_style")):
        board["art_style"] = _clip(script.get("art_style") or (episode.get("options") or {}).get("art_style") or DEFAULT_ART_STYLE, 600)
        changes.append("补齐画风设置")
    if not _clip(board.get("aspect_ratio")):
        board["aspect_ratio"] = _clip((episode.get("options") or {}).get("aspect_ratio") or DEFAULT_ASPECT, 16)
        changes.append("补齐画幅设置")
    return {"episode": episode, "changes": changes, "report": audit_episode(episode)}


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
        "timeline.csv": timeline_csv(episode),
        "subtitles.srt": srt_text(episode),
        "continuity.md": continuity_markdown(episode),
        "quality_report.json": json.dumps(audit_episode(episode), ensure_ascii=False, indent=2) + "\n",
    }


def export_zip_bytes(episode: dict[str, Any]) -> bytes:
    """Build a single downloadable handoff archive (text deliverables, no binary media)."""
    files = export_files(episode)
    if not episode.get("storyboard"):
        files = {name: value for name, value in files.items() if name in ("script.md", "script.json")}
    readme = "\n".join([
        f"《{episode.get('title') or 'AI漫剧'}》成片交接包",
        f"剧集：{episode.get('id') or ''}",
        "",
        "内容：",
        "  script.* / storyboard.*        中间剧本与分镜（JSON 可再次导入/编辑）",
        "  storyboard.csv                 兼容 TypeTale / 剪映 / Excel 的分镜表",
        "  timeline.csv                   连续时间轴（起止秒 + 时间码）",
        "  subtitles.srt                  标准字幕（台词/旁白）",
        "  continuity.md                  人物定妆锚点 · 场景表 · 跨镜连续性手册",
        "  quality_report.json            完片质检评分、问题与修复建议",
        "  prompts_*.txt                  即梦 / 豆包英文抽图提示词",
        "  typetale_ai_import.md          TypeTale AI 导入稿",
        "  ai_comic_package.json          可在多台机器恢复的便携剧集包",
        "",
        "提示：图片与音频体积较大，留在项目的 comic/episodes/<剧集>/ 目录中；",
        "      剪映草稿、配音与图库主图选择请在 Spinning Mist 图库继续完成。",
        "",
    ])
    memory = io.BytesIO()
    with zipfile.ZipFile(memory, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, text in files.items():
            if name.endswith(".csv"):
                data = text.lstrip("\ufeff").encode("utf-8-sig")
            else:
                data = text.encode("utf-8")
            archive.writestr(name, data)
        archive.writestr("README.txt", readme.encode("utf-8"))
    return memory.getvalue()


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
    stored = clean_handoff_dir((episode.get("exports") or {}).get("handoff_dir"))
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


_PATH_QUOTES = "\"'“”‘’"


def clean_handoff_dir(value: Any) -> str:
    """Normalise a hand-typed / Explorer-copied folder path.

    Windows Explorer's "Copy as path" returns ``"D:\\some folder"`` *including*
    the double quotes.  On Windows that string is not absolute (it starts with
    a quote), so the old code prefixed the project directory and produced
    WinError 123.  Quotes are never valid in a Windows file name, so stripping
    paired/edge quote characters plus zero-width whitespace is safe.
    """
    text = str(value or "").replace("\u200b", "").replace("\ufeff", "").strip()
    while text and text[0] in _PATH_QUOTES:
        text = text[1:].lstrip()
    while text and text[-1] in _PATH_QUOTES:
        text = text[:-1].rstrip()
    return text


def handoff_target(project_dir: Path, value: Any = "") -> Path:
    """Resolve a user-supplied handoff folder without trusting quoted paths."""
    base = Path(project_dir).resolve()
    cleaned = clean_handoff_dir(value)
    if any(ord(ch) < 32 for ch in cleaned):
        raise ComicError("交接目录路径不合法：不能包含换行或控制字符")
    try:
        dst = Path(cleaned).expanduser() if cleaned else base / COMIC_DIR / "inbox"
        if not dst.is_absolute():
            dst = base / dst
        return dst.resolve()
    except (OSError, ValueError) as exc:
        raise ComicError(f"交接目录路径不合法：{exc}") from exc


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
    previous_exports = dict(episode.get("exports") or {})
    previous_names = set((previous_exports.get("files") or {}).keys()) | set(previous_exports.get("stale_files") or [])
    stale_files = sorted(previous_names - set(files.keys()))
    for name, text in files.items():
        path = outdir / name
        if name.endswith(".csv"):
            path.write_text(text.lstrip("\ufeff"), encoding="utf-8-sig", newline="")
        else:
            path.write_text(text, encoding="utf-8", newline="\n")
    # When a script is regenerated without a storyboard, remove storyboard-era files
    # from this episode's managed export folder so the handoff never mixes generations.
    if previous_exports.get("dir") in (None, "", rel_dir):
        for old_name in stale_files:
            if old_name == Path(old_name).name and old_name not in files:
                stale = outdir / old_name
                if stale.is_file():
                    stale.unlink()
    old_handoff = str((episode.get("exports") or {}).get("handoff_dir") or "")
    stored = {
        "dir": rel_dir,
        "files": {name: {"path": f"{rel_dir}/{name}", "size": (outdir / name).stat().st_size} for name in files},
        "exported_at": _now(),
        "stale_files": stale_files,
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
    previous_files = set(((episode.get("exports") or {}).get("files") or {}).keys())
    meta = write_exports(project_dir, episode)
    src, _default_handoff, _fallback = resolve_export_paths(project_dir, episode)
    if target_dir:
        dst = handoff_target(project_dir, target_dir)
        dst.mkdir(parents=True, exist_ok=True)
        for p in src.iterdir():
            if p.is_file():
                shutil.copy2(p, dst / p.name)
        cleanup_names = previous_files | set(meta["stored"].get("stale_files") or [])
        for old_name in sorted(cleanup_names - set(meta["files"].keys())):
            if old_name == Path(old_name).name and old_name not in meta["files"]:
                stale = dst / old_name
                if stale.is_file():
                    stale.unlink()
        episode.setdefault("exports", {})["handoff_dir"] = _portable_handoff(project_dir, dst)
        save_episode(project_dir, episode)
        return {"dir": str(dst), "files": [p.name for p in sorted(dst.iterdir()) if p.is_file()]}
    return {"dir": str(src), "files": sorted(meta["files"])}
