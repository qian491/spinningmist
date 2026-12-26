"""Per-role neural TTS dubbing and timeline mix for a storyboard episode.

Voices are chosen from the character card's gender, age and speaking-style
prose. Each line is synthesized separately, cached, measured, and laid on the
shot timeline. Shot durations grow when needed so spoken lines are not cut off.
"""
from __future__ import annotations

import asyncio
import math
import re
import time
import wave
from pathlib import Path
from typing import Any

import numpy as np

VOICE_CATALOG: list[dict[str, str]] = [
    {"id": "zh-CN-XiaoxiaoNeural", "name": "晓晓", "gender": "女", "style": "温暖亲和"},
    {"id": "zh-CN-XiaoyiNeural", "name": "晓伊", "gender": "女", "style": "活泼明亮"},
    {"id": "zh-CN-XiaobeiNeural", "name": "晓北", "gender": "女", "style": "俏皮幽默"},
    {"id": "zh-CN-XiaoniNeural", "name": "晓妮", "gender": "女", "style": "清脆爽利"},
    {"id": "zh-TW-HsiaoChenNeural", "name": "晓臻", "gender": "女", "style": "温柔优雅"},
    {"id": "zh-TW-HsiaoYuNeural", "name": "晓雨", "gender": "女", "style": "沉静知性"},
    {"id": "zh-CN-YunxiNeural", "name": "云希", "gender": "男", "style": "明朗少年"},
    {"id": "zh-CN-YunjianNeural", "name": "云健", "gender": "男", "style": "热血有力"},
    {"id": "zh-CN-YunyangNeural", "name": "云扬", "gender": "男", "style": "旁白沉稳"},
    {"id": "zh-CN-YunxiaNeural", "name": "云夏", "gender": "男", "style": "稚气童声"},
]
VOICE_BY_ID = {v["id"]: v for v in VOICE_CATALOG}
NARRATOR_VOICE = "zh-CN-YunyangNeural"
SAMPLE_RATE = 24000


class DubbingError(RuntimeError):
    pass


def catalog() -> list[dict[str, str]]:
    return [dict(v) for v in VOICE_CATALOG]


def pick_voice(card: dict[str, Any]) -> dict[str, Any]:
    gender = str(card.get("gender") or "")
    is_male = gender.strip() in ("男", "男性", "male", "Male")
    text = " ".join(str(card.get(k) or "") for k in ("voice", "personality", "age", "identity", "occupation"))
    rules = [
        (["活泼", "明快", "爽朗", "朝气", "清脆", "俏皮", "亢奋", "大声", "笑声", "开朗"], ["zh-CN-XiaoyiNeural", "zh-CN-XiaoniNeural"]),
        (["温和", "温柔", "温暖", "亲切", "笑意", "柔和", "轻飘", "洪亮", "呵呵", "有条理", "耐心"], ["zh-CN-XiaoxiaoNeural", "zh-TW-HsiaoChenNeural"]),
        (["吐槽", "幽默", "戏谑", "挖苦", "调侃", "狡黠", "反问", "慵懒", "玩笑"], ["zh-CN-XiaobeiNeural", "zh-CN-XiaoyiNeural"]),
        (["优雅", "从容", "礼貌", "有礼", "端庄", "公主", "古风", "威严", "古老"], ["zh-TW-HsiaoChenNeural", "zh-TW-HsiaoYuNeural"]),
        (["冷静", "安静", "平淡", "简洁", "缓慢", "书面", "精确", "沉稳", "低声", "慢条斯理"], ["zh-TW-HsiaoYuNeural", "zh-CN-XiaoxiaoNeural"]),
        (["利落", "干脆", "直接", "简短", "笃定", "坚决"], ["zh-CN-XiaoniNeural", "zh-CN-XiaoyiNeural"]),
    ]
    male_rules = [
        (["少年", "孩子", "稚", "顽皮", "活泼"], ["zh-CN-YunxiaNeural", "zh-CN-YunxiNeural"]),
        (["热血", "冲", "激情", "有力"], ["zh-CN-YunjianNeural", "zh-CN-YunxiNeural"]),
        (["沉稳", "播音", "专业", "叙述"], ["zh-CN-YunyangNeural", "zh-CN-YunjianNeural"]),
    ]
    scores: dict[str, int] = {}
    matched: dict[str, list[str]] = {}
    for words, candidates in (male_rules if is_male else rules):
        for word in words:
            if word in text:
                for cand in candidates:
                    scores[cand] = scores.get(cand, 0) + (2 if cand == candidates[0] else 1)
                    matched.setdefault(cand, []).append(word)
                break
    pool = [v for v in VOICE_CATALOG if (v["gender"] == "男") == is_male]
    pool_ids = {v["id"] for v in pool}
    scores = {k: v for k, v in scores.items() if k in pool_ids}
    if not scores:
        # Deterministic fallback from the name; still uses the matching gender pool.
        stable = sum((i + 1) * ord(ch) for i, ch in enumerate(str(card.get("name") or "角色")))
        chosen = pool[stable % len(pool)]["id"]
    else:
        max_score = max(scores.values())
        top = [k for k, v in scores.items() if v == max_score]
        stable = sum((i + 1) * ord(ch) for i, ch in enumerate(str(card.get("name") or "角色")))
        chosen = top[stable % len(top)]
    info = VOICE_BY_ID[chosen]
    rate, pitch = 0, 0
    if re.search("语速快|亢奋|利落|干脆|朝气|活泼|吵架|冲", text): rate += 6
    if re.search("慢条斯理|缓慢|慢|安静|轻声|低声|从容|轻飘", text): rate -= 8
    if re.search("清脆|俏皮|笑声|活泼|俏皮|稚|儿童|妖精", text): pitch += 10
    if re.search("从容|低沉|沉稳|古老|威严|安静|慢", text): pitch -= 4
    rate = max(-25, min(25, rate)); pitch = max(-20, min(25, pitch))
    reason = f"角色卡：{gender or '性别未填'}；语气关键词 {'、'.join(matched.get(chosen, []) or ['匹配声线'])} → {info['style']}"
    return {"voice": chosen, "name": info["name"], "style": info["style"], "rate": rate, "pitch": pitch, "reason": reason}


def assign_voices(characters: list[Any], overrides: dict[str, str] | None = None) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    overrides = overrides or {}
    for card in characters:
        if not isinstance(card, dict):
            from dataclasses import asdict
            card = asdict(card)
        if not isinstance(card, dict): continue
        name = str(card.get("name") or "")
        if not name: continue
        chosen = pick_voice(card)
        if overrides.get(name) in VOICE_BY_ID:
            chosen = {**chosen, **{k: VOICE_BY_ID[overrides[name]][k] for k in ("voice", "name", "style")}, "reason": "手动指定"}
        result[name] = {**chosen, "card_voice": str(card.get("voice") or "")[:240]}
    return result


def _speaker_name(raw: str, characters: list[Any], voices: dict[str, dict[str, Any]]) -> str:
    raw = str(raw or "").strip()
    found: list[tuple[int, str]] = []
    for card in characters:
        name = str(card.get("name") or "") if isinstance(card, dict) else str(getattr(card, "name", "") or "")
        if name and name in raw and name in voices: found.append((raw.index(name), name))
    if found: return sorted(found)[0][1]
    return raw.split("/")[0].split("、")[0].strip()


async def _save_tts(text: str, voice: str, rate: int, pitch: int, path: Path) -> None:
    import edge_tts
    communicate = edge_tts.Communicate(text, voice, rate=f"{rate:+d}%", pitch=f"{pitch:+d}Hz")
    await communicate.save(str(path))


def _synthesize(text: str, voice: str, rate: int, pitch: int, path: Path) -> None:
    last: Exception | None = None
    for attempt in range(3):
        try:
            asyncio.run(_save_tts(text, voice, rate, pitch, path))
            if path.is_file() and path.stat().st_size > 512:
                # Validate that the produced audio is decodable.
                if _decode_audio(path)[0].size > 0: return
            raise DubbingError("TTS 没有返回有效音频")
        except Exception as exc:
            last = exc
            if path.exists(): path.unlink()
            if attempt < 2: time.sleep(1.5 * (attempt + 1))
    raise DubbingError(f"TTS 失败（{voice}）：{last}")


def _decode_audio(path: Path) -> tuple[np.ndarray, int]:
    import miniaudio
    decoded = miniaudio.decode_file(str(path), output_format=miniaudio.SampleFormat.SIGNED16, nchannels=1, sample_rate=SAMPLE_RATE)
    samples = np.frombuffer(decoded.samples, dtype=np.int16).astype(np.float32) / 32768.0
    return samples, int(decoded.sample_rate)


def synthesize_episode(project_dir: Path, episode: dict[str, Any], characters: list[Any], *, include_narration: bool = True, force: bool = False, overrides: dict[str, str] | None = None, progress=None) -> dict[str, Any]:
    """Synthesize dialogue (and optional narration), revise durations, and mix a WAV."""
    from . import comic
    project_dir = Path(project_dir).resolve()
    board = episode.get("storyboard") or {}
    shots = board.get("shots") or []
    if not shots: raise DubbingError("还没有分镜，不能配音")
    old = episode.get("dubbing") or {}
    previous = {str(x.get("id")): x for x in old.get("lines") or [] if isinstance(x, dict)}
    voices = assign_voices(characters, overrides or {})
    narrator_card = {"gender": "男", "voice": "旁白沉稳专业", "name": "旁白"}
    narrator = pick_voice(narrator_card); narrator = {**narrator, "voice": NARRATOR_VOICE, "name": VOICE_BY_ID[NARRATOR_VOICE]["name"], "style": VOICE_BY_ID[NARRATOR_VOICE]["style"], "rate": -4, "pitch": 0, "reason": "旁白专用声线"}
    narrator_override = (overrides or {}).get("旁白")
    if narrator_override in VOICE_BY_ID:
        narrator = {**narrator, **{k: VOICE_BY_ID[narrator_override][k] for k in ("voice", "name", "style")}, "reason": "手动指定"}
    audio_dir = project_dir / "comic" / "episodes" / str(episode["id"]) / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    line_records: list[dict[str, Any]] = []
    shot_records: list[dict[str, Any]] = []
    timeline = 0.0
    count = 0
    for shot in shots:
        sid = str(shot.get("id") or "")
        pending: list[dict[str, Any]] = []
        if str(shot.get("dialogue") or "").strip():
            speaker = _speaker_name(str(shot.get("speaker") or ""), characters, voices)
            v = voices.get(speaker) or voices.get(str(shot.get("speaker") or "").strip())
            if not v:
                # New unknown speaker: derive a stable voice from their bare card.
                v = pick_voice({"name": speaker, "gender": "女", "voice": ""}); voices[speaker] = v
            pending.append({"id": f"{sid}-dialogue", "kind": "dialogue", "speaker": speaker, "text": str(shot["dialogue"]).strip(), "voice": v})
        if include_narration and str(shot.get("narration") or "").strip():
            pending.append({"id": f"{sid}-narration", "kind": "narration", "speaker": "旁白", "text": str(shot["narration"]).strip(), "voice": narrator})
        required = 0.0
        for item in pending:
            v = item["voice"]; text = item["text"]
            path = audio_dir / (item["id"] + ".mp3")
            old_line = previous.get(item["id"], {})
            signature_ok = old_line.get("text") == text and old_line.get("voice") == v["voice"] and old_line.get("rate") == v["rate"] and old_line.get("pitch") == v["pitch"] and path.is_file()
            if not force and not signature_ok:
                _synthesize(text, v["voice"], int(v["rate"]), int(v["pitch"]), path)
            elif force:
                _synthesize(text, v["voice"], int(v["rate"]), int(v["pitch"]), path)
            samples, sr = _decode_audio(path)
            duration = round(len(samples) / float(sr or SAMPLE_RATE), 3)
            relative = f"comic/episodes/{episode['id']}/audio/{path.name}"
            line_records.append({"id": item["id"], "shot_id": sid, "kind": item["kind"], "speaker": item["speaker"], "text": text, "voice": v["voice"], "voice_name": v["name"], "rate": v["rate"], "pitch": v["pitch"], "path": relative, "duration": duration, "inline_offset": round(required, 3)})
            required += duration + 0.15
            count += 1
            if progress: progress({"done": count, "shot": sid, "text": text[:24], "seconds": duration})
        # Spoken lines must fit the shot; extend rather than cut the performance.
        original_duration = float(shot.get("duration") or 3.0)
        duration = round(max(original_duration, min(30.0, required + 0.05)), 1)
        shot["duration"] = duration
        shot_records.append({"shot_id": sid, "start": round(timeline, 3), "end": round(timeline + duration, 3), "duration": duration, "original_duration": original_duration, "extended": duration > original_duration + 0.01})
        for rec in reversed(line_records):
            if rec["shot_id"] == sid:
                rec["start"] = round(timeline + rec["inline_offset"], 3)
            else: break
        timeline += duration
    total = round(timeline, 3)
    board["total_duration"] = total
    # Mix all lines to one mono track aligned to the revised timeline.
    mix = np.zeros(int(math.ceil((total + 0.5) * SAMPLE_RATE)), dtype=np.float32)
    for rec in line_records:
        samples, sr = _decode_audio(project_dir / rec["path"])
        if sr != SAMPLE_RATE and len(samples):
            # Edge voices are 24 kHz; a deterministic linear resample for other rates.
            old_x = np.linspace(0, 1, len(samples), endpoint=False); new_len = int(len(samples) * SAMPLE_RATE / sr)
            samples = np.interp(np.linspace(0, 1, new_len, endpoint=False), old_x, samples).astype(np.float32)
        start_sample = int(round(float(rec.get("start") or 0) * SAMPLE_RATE))
        end = min(len(mix), start_sample + len(samples))
        if end > start_sample: mix[start_sample:end] += samples[:end - start_sample] * 0.88
    peak = float(np.max(np.abs(mix))) if len(mix) else 0.0
    if peak > 0.98: mix = mix * (0.98 / peak)
    mix_path = audio_dir / "mix.wav"
    with wave.open(str(mix_path), "wb") as wav:
        wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(SAMPLE_RATE)
        wav.writeframes((np.clip(mix, -1, 1) * 32767.0).astype("<i2").tobytes())
    episode["dubbing"] = {"voices": voices, "narrator": narrator, "lines": line_records, "shots": shot_records, "mix": f"comic/episodes/{episode['id']}/audio/mix.wav", "total_duration": total, "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "seconds": round(time.monotonic() - started, 1), "include_narration": include_narration, "engine": "Microsoft Edge neural TTS"}
    comic.write_exports(project_dir, episode)
    comic.copy_export_to_handoff(project_dir, episode, project_dir / "comic" / "inbox")
    return episode["dubbing"]
