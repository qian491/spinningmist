"""Offline original soundtrack synthesis for storyboard drafts.

No external music or sound-effect downloads: BGM is a generated ambient
D-minor bell/pad bed and per-shot SFX are synthesized from the storyboard sfx
description. Outputs are ordinary WAV files editable by Jianying.
"""
from __future__ import annotations

import wave
from pathlib import Path
from typing import Any

import numpy as np

from . import music_library

SR = 48000


def _write(path: Path, audio: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = (np.clip(audio, -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1); out.setsampwidth(2); out.setframerate(SR); out.writeframes(pcm.tobytes())


def _filtered_noise(n: int, rng: np.random.Generator, lo: float, hi: float) -> np.ndarray:
    raw = rng.standard_normal(n)
    spectrum = np.fft.rfft(raw); freq = np.fft.rfftfreq(n, 1 / SR)
    band = np.exp(-0.5 * ((freq - (lo + hi) / 2) / ((hi - lo) / 3 + 1e-6)) ** 2)
    y = np.fft.irfft(spectrum * band, n).astype(np.float32)
    return y / (np.max(np.abs(y)) + 1e-9)


def make_bgm(duration: float) -> np.ndarray:
    n = int(round(duration * SR)); t = np.arange(n, dtype=np.float32) / SR
    # D minor / Bb major / G minor / A suspended progression, 8 seconds each.
    chords = [(146.83, 174.61, 220.0), (116.54, 146.83, 174.61), (98.0, 116.54, 146.83), (110.0, 138.59, 164.81)]
    pad = np.zeros(n, dtype=np.float32)
    for idx, chord in enumerate(chords):
        for hz in chord:
            for d, w in ((0.0, 0.45), (0.18, 0.25)):
                phase = idx * 1.9 + hz * 0.13
                signal = np.sin(2 * np.pi * (hz + d) * t + phase) * (0.5 + 0.5 * np.sin(2 * np.pi * 0.055 * t + phase))
                pad += signal.astype(np.float32) * w / 3.0
    pad *= (0.5 + 0.5 * np.sin(2 * np.pi * 0.085 * t)) ** 1.5 * 0.20
    # Sparse original bell melody, D minor pentatonic.
    melody = np.zeros(n, dtype=np.float32); notes = [587.33, 440.0, 523.25, 349.23, 440.0, 587.33, 698.46, 523.25]
    rng = np.random.default_rng(20261226)
    for sec, hz in zip(np.arange(1.5, duration - 1, 4.7), notes * 100):
        start = int(sec * SR)
        if start >= n: break
        length = min(int(3.2 * SR), n - start); tt = np.arange(length, dtype=np.float32) / SR
        tone = (np.sin(2 * np.pi * hz * tt) + .34 * np.sin(2 * np.pi * hz * 2.01 * tt) + .13 * np.sin(2 * np.pi * hz * 3.02 * tt)) * np.exp(-tt * 1.6)
        melody[start:start + length] += (tone * 0.09).astype(np.float32)
    # Very quiet airy layer for clocktower fog.
    air = _filtered_noise(n, rng, 350, 1900) * (0.035 + 0.022 * np.sin(2 * np.pi * 0.04 * t))
    mix = pad + melody + air.astype(np.float32)
    fade = np.minimum(1.0, np.minimum(t / 3.0, (duration - t) / 3.0).clip(0)); mix *= fade
    return mix.astype(np.float32)


def _bell(length: float, hz: float, decay: float = 2.0) -> np.ndarray:
    t = np.arange(int(length * SR), dtype=np.float32) / SR
    signal = sum(g * np.sin(2 * np.pi * hz * ratio * t) * np.exp(-t * decay * (1 + i * .24)) for i, (ratio, g) in enumerate([(1, .58), (2.01, .24), (2.76, .13), (3.92, .07), (5.12, .035)]))
    return signal.astype(np.float32) / 1.4


def _wind(length: float, rng: np.random.Generator, low: float = 280, high: float = 1100) -> np.ndarray:
    n = int(length * SR); t = np.arange(n, dtype=np.float32) / SR
    env = np.sin(np.pi * t / max(length, .01)) ** 1.6
    return _filtered_noise(n, rng, low, high) * env * .44


def _tick(length: float, rng: np.random.Generator, count: int = 4, f: float = 1400) -> np.ndarray:
    n = int(length * SR); out = np.zeros(n, dtype=np.float32)
    for k in range(count):
        center = int((.08 + .76 * k / max(count, 1)) * n); ln = int(.06 * SR); a = max(0, center - ln // 2); b = min(n, a + ln)
        t = np.arange(b - a, dtype=np.float32) / SR
        out[a:b] += (np.sin(2 * np.pi * (f * (1 + .12 * (k % 2))) * t) * np.exp(-t * 75) + rng.normal(0, .15, b - a) * np.exp(-t * 60)).astype(np.float32) * (0.5 + .2 * (k == 0))
    return out * .55


def _creak(length: float, rng: np.random.Generator) -> np.ndarray:
    n = int(length * SR); t = np.arange(n, dtype=np.float32) / SR
    env = np.exp(-((t - length * .46) / (length * .24)) ** 2)
    return (np.sin(2 * np.pi * (185 - 55 * t / max(length, .01)) * t) * .24 + _filtered_noise(n, rng, 450, 1500) * .15) * env


def make_sfx(label: str, length: float, seed: int) -> tuple[np.ndarray, list[str]]:
    rng = np.random.default_rng(seed); n = int(length * SR); t = np.arange(n, dtype=np.float32) / SR
    out = np.zeros(n, dtype=np.float32); tags: list[str] = []
    if any(k in label for k in ("雾", "风")):
        out += _wind(length, rng); tags.append("雾气/风声")
    if "钟" in label:
        out += _bell(length, 196.0, 1.7)[:n] * .8; tags.append("远处钟鸣")
    if any(k in label for k in ("念珠", "敲", "石墩", "食盒", "脚步", "碎片", "梁", "灰尘", "盖")):
        out += _tick(length, rng, 3 if "三声" in label else 2, 1200.0 if "碎片" not in label else 2400.0); tags.append("轻响/触碰")
    if any(k in label for k in ("吱呀", "旧梁")):
        out += _creak(length, rng); tags.append("木梁吱呀")
    if any(k in label for k in ("火", "呼呼")):
        hum = _filtered_noise(n, rng, 120, 480) * (.13 + .07 * np.sin(2 * np.pi * 4.3 * t)); out += hum; tags.append("火焰")
    if any(k in label for k in ("问路", "低语", "呼吸", "低鸣")):
        whisper = _filtered_noise(n, rng, 500, 2800) * (np.sin(np.pi * t / max(length, .01)) ** 2) * .13 * (0.55 + .45 * np.sin(2 * np.pi * 2.7 * t))
        out += whisper.astype(np.float32); tags.append("低语气声")
    if not tags:
        out += _wind(length, rng, 180, 800); tags.append("环境氛围")
    fade = np.minimum(1.0, np.minimum(t / .06, (length - t) / .25).clip(0)); out *= fade
    peak = float(np.max(np.abs(out)))
    if peak > .55: out *= .55 / peak
    return out.astype(np.float32), tags


def ensure_soundtrack(project_dir: Path, episode: dict[str, Any]) -> dict[str, Any]:
    shots = (episode.get("storyboard") or {}).get("shots") or []
    total = round(sum(float(s.get("duration") or 0) for s in shots), 3)
    base = Path(project_dir) / "comic" / "episodes" / str(episode["id"]) / "soundtrack"
    bgm_path = base / "雾钟夜想-bgm.wav"
    # Regenerate if missing or timeline length changed by more than half a second.
    old = episode.get("soundtrack") or {}
    selected_info = episode.get("music") if isinstance(episode.get("music"), dict) else {}
    selected = music_library.get_track(project_dir, str(selected_info.get("track_id") or "")) if selected_info.get("track_id") else None
    bgm_source = "generated"
    bgm_title = "雾钟夜想 · 原创合成氛围配乐"
    bgm_volume = 0.16
    bgm_track_id = ""
    bgm_track_signature: list[Any] = []
    if selected:
        # External library music: build an exact-duration looped timeline so
        # both Jianying and the dynamic-comic renderer can consume plain WAV.
        timeline = base / "library-bgm-timeline.wav"
        bgm_rel = f"comic/episodes/{episode['id']}/soundtrack/{timeline.name}"
        source_path = Path(project_dir) / str(selected["path"])
        try:
            stat = source_path.stat()
            signature = [str(selected["id"]), int(stat.st_size), int(stat.st_mtime_ns), round(total, 3)]
        except OSError:
            signature = [str(selected["id"]), 0, 0, round(total, 3)]
        if (not timeline.is_file() or old.get("bgm_source") != "library" or old.get("bgm_track_id") != selected["id"]
                or old.get("bgm_track_signature") != signature):
            decoded = music_library.decode_audio_mono(source_path, SR)
            _write(timeline, music_library.loop_to_duration(decoded, SR, total))
        bgm_source = "library"; bgm_title = str(selected.get("title") or source_path.stem)
        bgm_volume = max(0.0, min(1.0, float(selected_info.get("volume") or 0.16)))
        bgm_track_id = str(selected["id"]); bgm_track_signature = signature
    else:
        bgm_rel = f"comic/episodes/{episode['id']}/soundtrack/{bgm_path.name}"
        if not bgm_path.is_file() or abs(float(old.get("duration") or 0) - total) > .5:
            _write(bgm_path, make_bgm(total + 0.8))
    sfx_records = []
    old_sfx = {str(x.get("shot_id") or ""): x for x in old.get("sfx") or [] if isinstance(x, dict)}
    for shot in shots:
        sid = str(shot.get("id") or ""); label = str(shot.get("sfx") or "").strip()
        length = round(max(.85, min(3.5, float(shot.get("duration") or 2) * .42)), 3)
        path = base / "sfx" / f"{sid}-sfx.wav"
        previous = old_sfx.get(sid) or {}
        if not path.is_file() or previous.get("label") != label:
            audio, tags = make_sfx(label, length, sum(ord(c) for c in sid) + len(label))
            _write(path, audio)
        else:
            tags = list(previous.get("tags") or [])
            if not tags:
                _, tags = make_sfx(label, length, sum(ord(c) for c in sid) + len(label))
        sfx_records.append({"shot_id": sid, "label": label, "tags": tags, "path": f"comic/episodes/{episode['id']}/soundtrack/sfx/{sid}-sfx.wav", "duration": length})
    episode["soundtrack"] = {"bgm": bgm_rel, "bgm_title": bgm_title, "bgm_source": bgm_source, "bgm_track_id": bgm_track_id,
                             "bgm_track_signature": bgm_track_signature, "bgm_volume": bgm_volume, "duration": total,
                             "sfx": sfx_records, "loudness": {"voice": 1.0, "sfx": 0.52, "bgm": bgm_volume}, "generated_at": time_string()}
    return episode["soundtrack"]


def time_string() -> str:
    from datetime import datetime
    return datetime.now().astimezone().isoformat(timespec="seconds")
