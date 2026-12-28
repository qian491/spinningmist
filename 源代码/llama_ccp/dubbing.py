"""Per-role neural TTS dubbing and timeline mix for a storyboard episode.

Voices are chosen from the character card's gender, age and speaking-style
prose. Each line is synthesized separately, cached, measured, and laid on the
shot timeline. Shot durations grow when needed so spoken lines are not cut off.
"""
from __future__ import annotations

import asyncio
import json
import math
import os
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
    # Edge TTS ships these two Japanese neural voices by default; no extra voice
    # pack install is needed.  Per-character rate/pitch variants keep the cast distinct.
    {"id": "ja-JP-NanamiNeural", "name": "七海（日语）", "gender": "女", "style": "日语·温柔自然"},
    {"id": "ja-JP-KeitaNeural", "name": "圭太（日语）", "gender": "男", "style": "日语·沉稳青年"},
]
VOICE_BY_ID = {v["id"]: v for v in VOICE_CATALOG}
NARRATOR_VOICE = "zh-CN-YunyangNeural"
NARRATOR_VOICE_JA = "ja-JP-KeitaNeural"
SAMPLE_RATE = 24000
TTS_MAX_CONCURRENCY = max(1, min(32, int(os.environ.get("SPINNINGMIST_TTS_CONCURRENCY", "16") or 16)))
TTS_ATTEMPT_TIMEOUT_SECONDS = max(2.0, float(os.environ.get("SPINNINGMIST_TTS_TIMEOUT_SECONDS", "8") or 8))
TTS_ATTEMPTS = 3


class DubbingError(RuntimeError):
    pass


def catalog() -> list[dict[str, str]]:
    return [dict(v) for v in VOICE_CATALOG]


def normalize_language(value: Any) -> str:
    text = str(value or "zh").strip().lower()
    return "ja" if text in {"ja", "jp", "ja-jp", "日本語", "日语", "japanese"} else "zh"


def _voice_language(voice_id: Any) -> str:
    return "ja" if str(voice_id or "").startswith("ja-") else "zh"


def pick_voice(card: dict[str, Any], language: str = "zh") -> dict[str, Any]:
    language = normalize_language(language)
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
    pool = [v for v in VOICE_CATALOG if (v["gender"] == "男") == is_male and _voice_language(v["id"]) == language]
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
    if language == "ja":
        seed = sum((i + 1) * ord(ch) for i, ch in enumerate(str(card.get("name") or "角色")))
        rate += (seed % 5 - 2) * 2
        pitch += (seed % 7 - 3) * 2
    rate = max(-25, min(25, rate)); pitch = max(-20, min(25, pitch))
    reason = f"角色卡：{gender or '性别未填'}；语气关键词 {'、'.join(matched.get(chosen, []) or ['匹配声线'])} → {info['style']}"
    return {"voice": chosen, "name": info["name"], "style": info["style"], "rate": rate, "pitch": pitch, "reason": reason}


def assign_voices(characters: list[Any], overrides: dict[str, str] | None = None, language: str = "zh") -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    overrides = overrides or {}
    language = normalize_language(language)
    for card in characters:
        if not isinstance(card, dict):
            from dataclasses import asdict
            card = asdict(card)
        if not isinstance(card, dict): continue
        name = str(card.get("name") or "")
        if not name: continue
        chosen = pick_voice(card, language=language)
        override = overrides.get(name)
        if override in VOICE_BY_ID and _voice_language(override) == language:
            chosen = {**chosen, **{k: VOICE_BY_ID[override][k] for k in ("voice", "name", "style")}, "reason": "手动指定"}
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
    # miniaudio's decode_file uses a narrow path on Windows and fails with
    # DecodeError(-7) for any project under a non-ASCII directory (e.g. 新建文件夹).
    # Reading bytes in Python and decoding from memory avoids that path layer.
    raw = Path(path).read_bytes()
    decoded = miniaudio.decode(raw, output_format=miniaudio.SampleFormat.SIGNED16, nchannels=1, sample_rate=SAMPLE_RATE)
    samples = np.frombuffer(decoded.samples, dtype=np.int16).astype(np.float32) / 32768.0
    return samples, int(decoded.sample_rate)


def _tts_sidecar(path: Path) -> Path:
    return path.with_name(path.name + ".json")


def _tts_signature(spec: dict[str, Any]) -> dict[str, Any]:
    voice = spec["voice"]
    return {"text": str(spec["text"]), "voice": str(voice.get("voice") or ""), "rate": int(voice.get("rate") or 0), "pitch": int(voice.get("pitch") or 0)}


def _signature_matches(meta: Any, signature: dict[str, Any]) -> bool:
    return isinstance(meta, dict) and all(meta.get(key) == signature[key] for key in signature)


def _read_cached_signature(path: Path) -> dict[str, Any] | None:
    meta = _tts_sidecar(path)
    if not meta.is_file():
        return None
    try:
        value = json.loads(meta.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else None
    except (OSError, ValueError):
        return None


def _write_cached_signature(path: Path, signature: dict[str, Any]) -> None:
    try:
        _tts_sidecar(path).write_text(json.dumps(signature, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _safe_unlink(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


async def _synthesize_many_async(specs: list[dict[str, Any]]) -> list[tuple[dict[str, Any], np.ndarray | None, int | None, str | None]]:
    import edge_tts

    gate = asyncio.Semaphore(TTS_MAX_CONCURRENCY)

    async def one(spec: dict[str, Any]):
        path = Path(spec["path"])
        voice = spec["voice"]
        last: Exception | str | None = None
        async with gate:
            for attempt in range(TTS_ATTEMPTS):
                try:
                    communicate = edge_tts.Communicate(
                        spec["text"], voice["voice"],
                        rate=f"{int(voice.get('rate') or 0):+d}%",
                        pitch=f"{int(voice.get('pitch') or 0):+d}Hz",
                    )
                    await asyncio.wait_for(communicate.save(str(path)), timeout=TTS_ATTEMPT_TIMEOUT_SECONDS)
                    if not path.is_file() or path.stat().st_size <= 512:
                        raise DubbingError("TTS 没有返回有效音频")
                    samples, sr = _decode_audio(path)
                    if samples.size <= 0:
                        raise DubbingError("TTS 返回的音频无法解码")
                    return spec, samples, sr, None
                except Exception as exc:  # one bad line must not cancel the other 15
                    last = exc
                    _safe_unlink(path)
                    if attempt + 1 < TTS_ATTEMPTS:
                        await asyncio.sleep(0.6 * (attempt + 1))
            return spec, None, None, f"TTS 失败（{voice['voice']}）：{last}"

    return list(await asyncio.gather(*(one(spec) for spec in specs)))


def _synthesize_many(specs: list[dict[str, Any]]) -> list[tuple[dict[str, Any], np.ndarray | None, int | None, str | None]]:
    if not specs:
        return []
    try:
        return asyncio.run(_synthesize_many_async(specs))
    except Exception as exc:  # e.g. event loop could not start / dependency import failed
        return [(spec, None, None, f"TTS 批次启动失败：{type(exc).__name__}: {exc}") for spec in specs]


def translation_messages(items: list[dict[str, str]]) -> list[dict[str, str]]:
    """One batched LLM request to translate all pending dubbing lines to Japanese."""
    system = (
        "你是专业的动画影视日本语字幕翻译。把中文台词与旁白翻译成自然、可直接配音的日语口语。"
        "尊重说话人的口吻、称呼、情绪、停顿与省略；不要添加原文没有的情节或说明；角色名和地名使用自然的日文写法/片假名。"
        "只输出一个合法 JSON 对象，不要 Markdown 代码块或解释。"
    )
    payload = [{"id": item["id"], "speaker": item.get("speaker") or "", "text": item["text"]} for item in items]
    schema = '{"translations":{"SH001-dialogue":"日语译文","SH001-narration":"日语旁白"}}'
    user = (
        "请逐条翻译以下中文短剧台词/旁白为日语。必须保留所有 id，不能合并或漏行，也不能输出中文原文。\n"
        f"输出格式：{schema}\n\n" + json.dumps({"lines": payload}, ensure_ascii=False)
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def normalize_translations(obj: Any, *, ids: list[str]) -> dict[str, str]:
    if not isinstance(obj, dict) or not isinstance(obj.get("translations"), dict):
        raise ValueError("日语翻译 JSON 缺少 translations 对象")
    data = obj["translations"]
    out: dict[str, str] = {}
    for line_id in ids:
        value = data.get(line_id)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"日语翻译 JSON 缺少译文：{line_id}")
        out[line_id] = value.strip()
    return out


def synthesize_episode(project_dir: Path, episode: dict[str, Any], characters: list[Any], *, include_narration: bool = True, force: bool = False, overrides: dict[str, str] | None = None, progress=None, language: str = "zh", translations: dict[str, str] | None = None) -> dict[str, Any]:
    """Synthesize dialogue (and optional narration), revise durations, and mix a WAV."""
    from . import comic
    project_dir = Path(project_dir).resolve()
    board = episode.get("storyboard") or {}
    shots = board.get("shots") or []
    if not shots: raise DubbingError("还没有分镜，不能配音")
    old = episode.get("dubbing") or {}
    previous = {str(x.get("id")): x for x in old.get("lines") or [] if isinstance(x, dict)}
    language = normalize_language(language)
    translations = dict(translations or {})
    voices = assign_voices(characters, overrides or {}, language=language)
    narrator_card = {"gender": "男", "voice": "旁白沉稳专业", "name": "旁白"}
    narrator_voice_id = NARRATOR_VOICE_JA if language == "ja" else NARRATOR_VOICE
    narrator = pick_voice(narrator_card, language=language)
    narrator = {**narrator, "voice": narrator_voice_id, "name": VOICE_BY_ID[narrator_voice_id]["name"], "style": VOICE_BY_ID[narrator_voice_id]["style"], "rate": -4, "pitch": 0, "reason": ("日语" if language == "ja" else "") + "旁白专用声线"}
    narrator_override = (overrides or {}).get("旁白")
    if narrator_override in VOICE_BY_ID and _voice_language(narrator_override) == language:
        narrator = {**narrator, **{k: VOICE_BY_ID[narrator_override][k] for k in ("voice", "name", "style")}, "reason": "手动指定"}
    audio_dir = project_dir / "comic" / "episodes" / str(episode["id"]) / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    # 1) Enumerate all lines first, then synthesize only the cache misses.  The
    # old loop awaited each line serially; 16 lines took ~98s.  Edge TTS is a
    # network service, so bounded asyncio concurrency is the real speed lever.
    shot_plan: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
    specs: list[dict[str, Any]] = []
    for shot in shots:
        sid = str(shot.get("id") or "")
        pending: list[dict[str, Any]] = []
        if str(shot.get("dialogue") or "").strip():
            speaker = _speaker_name(str(shot.get("speaker") or ""), characters, voices)
            v = voices.get(speaker) or voices.get(str(shot.get("speaker") or "").strip())
            if not v:
                # New unknown speaker: derive a stable voice from their bare card.
                v = pick_voice({"name": speaker, "gender": "女", "voice": ""}, language=language); voices[speaker] = v
            item_id = f"{sid}-dialogue"; source_text = str(shot["dialogue"]).strip()
            pending.append({"id": item_id, "kind": "dialogue", "speaker": speaker, "source_text": source_text, "text": translations.get(item_id, source_text), "voice": v})
        if include_narration and str(shot.get("narration") or "").strip():
            item_id = f"{sid}-narration"; source_text = str(shot["narration"]).strip()
            pending.append({"id": item_id, "kind": "narration", "speaker": "旁白", "source_text": source_text, "text": translations.get(item_id, source_text), "voice": narrator})
        for item in pending:
            item["path"] = audio_dir / (item["id"] + ".mp3")
            item["signature"] = _tts_signature(item)
        shot_plan.append((shot, pending))
        specs.extend(pending)

    decoded: dict[str, tuple[np.ndarray, int]] = {}
    missing: list[dict[str, Any]] = []
    for spec in specs:
        old_line = previous.get(spec["id"], {})
        cached = False
        if not force:
            side = _read_cached_signature(spec["path"])
            if side is not None:
                cached = _signature_matches(side, spec["signature"])
            elif old_line:
                # Backward compatibility with the pre-sidecar episode metadata.
                cached = _signature_matches(old_line, spec["signature"])
            if cached:
                try:
                    decoded[spec["id"]] = _decode_audio(spec["path"])
                except Exception:
                    cached = False
        if cached:
            _write_cached_signature(spec["path"], spec["signature"])
        else:
            missing.append(spec)

    failures: list[tuple[dict[str, Any], str]] = []
    if missing:
        for spec, samples, sr, error in _synthesize_many(missing):
            if error is None and samples is not None:
                decoded[spec["id"]] = (samples, int(sr or SAMPLE_RATE))
                _write_cached_signature(spec["path"], spec["signature"])
            else:
                failures.append((spec, error or "TTS 没有返回有效音频"))
    if failures:
        details = "；".join(f"{spec['id']}：{str(error)[:180]}" for spec, error in failures[:4])
        raise DubbingError(
            f"有 {len(failures)} 句配音合成失败，本次未保存音轨；"
            f"已成功 {len(specs) - len(failures)} 句已缓存，重新点击只会补跑失败句。首个错误：{details}"
        )

    line_records: list[dict[str, Any]] = []
    shot_records: list[dict[str, Any]] = []
    warnings: list[str] = []
    timeline = 0.0
    count = 0
    for shot, pending in shot_plan:
        sid = str(shot.get("id") or "")
        required = 0.0
        for item in pending:
            v = item["voice"]; text = item["text"]; path = item["path"]
            samples, sr = decoded[item["id"]]
            if sr != SAMPLE_RATE and len(samples):
                # Edge voices are 24 kHz; a deterministic linear resample for other rates.
                old_x = np.linspace(0, 1, len(samples), endpoint=False); new_len = int(len(samples) * SAMPLE_RATE / sr)
                samples = np.interp(np.linspace(0, 1, new_len, endpoint=False), old_x, samples).astype(np.float32)
                sr = SAMPLE_RATE
            decoded[item["id"]] = (samples, sr)
            duration = round(len(samples) / float(sr or SAMPLE_RATE), 3)
            relative = f"comic/episodes/{episode['id']}/audio/{path.name}"
            line_records.append({"id": item["id"], "shot_id": sid, "kind": item["kind"], "speaker": item["speaker"], "text": text, "source_text": item.get("source_text", text), "language": language, "voice": v["voice"], "voice_name": v["name"], "rate": v["rate"], "pitch": v["pitch"], "path": relative, "duration": duration, "inline_offset": round(required, 3)})
            required += duration + 0.15
            count += 1
            if progress: progress({"done": count, "shot": sid, "text": text[:24], "seconds": duration})
        # Spoken lines must fit the shot; extend rather than cut the performance.
        # Never silently cap a long performance at 30s: that shifted later lines
        # on top of the next shot.  Record a warning if a shot exceeds 30s.
        original_duration = float(shot.get("duration") or 3.0)
        desired_duration = required + 0.05
        duration = round(max(original_duration, desired_duration), 1)
        if desired_duration > 30.0:
            warnings.append(f"{sid} 的配音需要 {required:.1f} 秒，超过 30 秒；镜头已自动延长到 {duration:.1f} 秒（未截断）")
        shot["duration"] = duration
        shot_records.append({"shot_id": sid, "start": round(timeline, 3), "end": round(timeline + duration, 3), "duration": duration, "original_duration": original_duration, "extended": duration > original_duration + 0.01})
        for rec in reversed(line_records):
            if rec["shot_id"] == sid:
                rec["start"] = round(timeline + rec["inline_offset"], 3)
            else: break
        timeline += duration
    total = round(timeline, 3)
    board["total_duration"] = total
    # Mix all lines to one mono track aligned to the revised timeline.  Reuse the
    # already decoded samples instead of decoding every MP3 a second time.
    mix = np.zeros(int(math.ceil((total + 0.5) * SAMPLE_RATE)), dtype=np.float32)
    for rec in line_records:
        samples, sr = decoded[rec["id"]]
        start_sample = int(round(float(rec.get("start") or 0) * SAMPLE_RATE))
        end = min(len(mix), start_sample + len(samples))
        if end > start_sample: mix[start_sample:end] += samples[:end - start_sample] * 0.88
    peak = float(np.max(np.abs(mix))) if len(mix) else 0.0
    if peak > 0.98: mix = mix * (0.98 / peak)
    mix_path = audio_dir / "mix.wav"
    with wave.open(str(mix_path), "wb") as wav:
        wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(SAMPLE_RATE)
        wav.writeframes((np.clip(mix, -1, 1) * 32767.0).astype("<i2").tobytes())
    episode["dubbing"] = {"voices": voices, "narrator": narrator, "lines": line_records, "shots": shot_records, "mix": f"comic/episodes/{episode['id']}/audio/mix.wav", "total_duration": total, "warnings": warnings, "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "seconds": round(time.monotonic() - started, 1), "include_narration": include_narration, "language": language, "engine": "Microsoft Edge neural TTS"}
    comic.write_exports(project_dir, episode)
    comic.copy_export_to_handoff(project_dir, episode, project_dir / "comic" / "inbox")
    return episode["dubbing"]
