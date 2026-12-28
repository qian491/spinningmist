"""Spinning Mist dynamic-comic motion plan.

The plan is the single mathematical source of truth for in-app Canvas playback.
Each shot owns a normalized time ``u in [0, 1]`` and five layer trajectories:

    g_k(u) = (scale_k(u), tx_k(u), ty_k(u), alpha_k(u))

with piecewise-linear interpolation.  Unlike a static image track (or a draft
whose renderer ignores keyframes), a plan shot always has a non-zero motion
energy:

    E = |log(s(1) / s(0))| + |tx(1)-tx(0)| + |ty(1)-ty(0)|

so "dynamic comic" is verifiable by construction rather than by label.
"""
from __future__ import annotations

import math
import hashlib
import json
import os
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont

try:  # Optional fast path; the Pillow compositor remains the portable fallback.
    import cv2
except Exception:  # pragma: no cover - exercised on machines without OpenCV
    cv2 = None

PLAN_VERSION = 2
ENGINE = "Spinning Mist Canvas 2D · cinematic layered motion v2"
TRANSITION = {"type": "crossfade", "duration": 0.45}
LAYER_ORDER = ("background", "actors", "mist", "dust", "vignette")
ENERGY_VERSION = 2
RENDER_PIPELINE_VERSION = 3


def _f(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _curve(a: float, b: float, duration: float, q: int = 5, *, samples: int = 14,
           sway: float = 0.0, cycles: float = 1.0, phase: float = 0.0) -> list[list[float]]:
    """Eased keyframe curve sampled finely enough for Canvas and Pillow to share.

    The smoothstep term removes the velocity jump of linear keyframes.  An
    optional envelope-zero sine term adds organic hand-held / breathing sway
    without changing the endpoints or the shot's endpoint energy.
    """
    if duration <= 0:
        return [[0.0, round(a, q)], [0.0, round(b, q)]]
    points: list[list[float]] = []
    for k in range(samples + 1):
        u = k / samples
        ease = u * u * (3.0 - 2.0 * u)
        value = a + (b - a) * ease
        if sway:
            value += sway * math.sin(2.0 * math.pi * cycles * u + phase) * (math.sin(math.pi * u) ** 1.4)
        if k == 0: value = a
        elif k == samples: value = b
        points.append([round(duration * u, 4), round(value, q)])
    return points


def _still(value: float, duration: float, *, sway: float = 0.0, cycles: float = 1.0, phase: float = 0.0) -> list[list[float]]:
    return _curve(value, value, duration, sway=sway, cycles=cycles, phase=phase)


def _curve_span(points: list[list[float]]) -> float:
    values = [float(value) for _time, value in (points or [])]
    return max(values) - min(values) if values else 0.0


def motion_energy(motion: dict[str, Any]) -> float:
    """Full-channel motion energy for one shot.

    E = sum over bg/actors/mist/dust of
        |log(scale_max/scale_min)| + span(x) + span(y) + span(rotation in radians)
    Unlike v1's endpoint score this samples the whole curve, so sway and
    rotations are included.  Vignette is fixed and intentionally excluded.
    """
    total = 0.0
    for name in LAYER_ORDER[:-1]:
        spec = motion.get(name) if isinstance(motion.get(name), dict) else {}
        if not spec:
            continue
        scales = [max(1e-9, float(value)) for _t, value in (spec.get("scale") or [])]
        if not scales:
            continue
        total += abs(math.log(max(scales) / min(scales)))
        total += _curve_span(spec.get("x") or [])
        total += _curve_span(spec.get("y") or [])
        rotations = [float(value) for _t, value in (spec.get("rotation") or [])]
        if rotations:
            total += math.radians(max(rotations) - min(rotations))
    return total


def motion_for_shot(camera: str, index: int, duration: float) -> dict[str, Any]:
    """Deterministic v2 shot choreography: eased push/pan + layered breathing."""
    cam = str(camera or "")
    duration = max(0.2, float(duration or 3.0))
    direction = 1 if index % 2 == 0 else -1
    # Endpoint scale / drift for the background and the character cutout.
    # All layers get a safety margin >= the combined drift + roll + sway.
    if "拉远" in cam:
        bg_s = (1.19, 1.065); fg_s = (1.115, 1.065)
        bg_x = (0.022 * direction, -0.022 * direction); fg_x = (-0.010 * direction, 0.010 * direction)
        bg_y = (-0.008, 0.008); fg_y = (0.004, -0.004)
        bg_rot = (-0.28 * direction, 0.28 * direction); fg_rot = (0.25 * direction, -0.25 * direction)
        name = "缓拉 + 前景呼吸视差"
    elif "横移" in cam:
        bg_s = (1.18, 1.18); fg_s = (1.11, 1.11)
        bg_x = (-0.074 * direction, 0.074 * direction); fg_x = (0.034 * direction, -0.034 * direction)
        bg_y = (-0.008, 0.008); fg_y = (0.007, -0.007)
        bg_rot = (-0.20 * direction, 0.20 * direction); fg_rot = (0.28 * direction, -0.28 * direction)
        name = "大幅横移 + 多层纵深视差"
    elif "上移" in cam:
        bg_s = (1.125, 1.125); fg_s = (1.105, 1.105)
        bg_x = (0.012 * direction, -0.012 * direction); fg_x = (-0.008 * direction, 0.008 * direction)
        bg_y = (-0.046, 0.046); fg_y = (0.020, -0.020)
        bg_rot = (-0.22 * direction, 0.22 * direction); fg_rot = (0.20 * direction, -0.20 * direction)
        name = "上摇 + 前景反向跟随"
    elif "下移" in cam:
        bg_s = (1.125, 1.125); fg_s = (1.105, 1.105)
        bg_x = (-0.012 * direction, 0.012 * direction); fg_x = (0.008 * direction, -0.008 * direction)
        bg_y = (0.046, -0.046); fg_y = (-0.020, 0.020)
        bg_rot = (0.22 * direction, -0.22 * direction); fg_rot = (-0.20 * direction, 0.20 * direction)
        name = "下摇 + 前景反向跟随"
    elif "推近" in cam:
        bg_s = (1.06, 1.195); fg_s = (1.075, 1.115)
        bg_x = (-0.018 * direction, 0.020 * direction); fg_x = (0.010 * direction, -0.012 * direction)
        bg_y = (-0.010, 0.010); fg_y = (0.005, -0.005)
        bg_rot = (-0.28 * direction, 0.28 * direction); fg_rot = (0.22 * direction, -0.22 * direction)
        name = "缓推近 + 多层视差"
    elif "俯拍" in cam or "仰拍" in cam:
        bg_s = (1.07, 1.175); fg_s = (1.08, 1.12)
        bg_x = (-0.015 * direction, 0.015 * direction); fg_x = (0.007 * direction, -0.007 * direction)
        tilt = -1 if "俯拍" in cam else 1
        bg_y = (0.025 * tilt, -0.025 * tilt); fg_y = (-0.010 * tilt, 0.010 * tilt)
        bg_rot = (-0.30 * direction, 0.30 * direction); fg_rot = (0.25 * direction, -0.25 * direction)
        name = "俯仰推进 + 前景抬升视差"
    else:
        # No camera verb still gets a living close-up: alternating push/pull,
        # hand-held sway and a breathing character layer.
        pull = index % 4 in (1, 2)
        if pull:
            bg_s = (1.175, 1.07); fg_s = (1.11, 1.075)
            bg_x = (0.022 * direction, -0.022 * direction); fg_x = (-0.010 * direction, 0.010 * direction)
            bg_y = (0.010, -0.010); fg_y = (-0.004, 0.004)
            bg_rot = (0.24 * direction, -0.24 * direction); fg_rot = (-0.24 * direction, 0.24 * direction)
            name = "静镜头呼吸拉远（缓入缓出）"
        else:
            bg_s = (1.065, 1.175); fg_s = (1.075, 1.11)
            bg_x = (-0.022 * direction, 0.022 * direction); fg_x = (0.010 * direction, -0.010 * direction)
            bg_y = (-0.010, 0.010); fg_y = (0.004, -0.004)
            bg_rot = (-0.24 * direction, 0.24 * direction); fg_rot = (0.24 * direction, -0.24 * direction)
            name = "静镜头呼吸推近（缓入缓出）"
    cycle = max(1.0, min(2.0, duration / 4.8)) + 0.06 * (index % 3)
    ph = 0.55 + index * 0.73
    bg = {
        "scale": _curve(*bg_s, duration, sway=0.004, cycles=cycle, phase=ph),
        "x": _curve(*bg_x, duration, sway=0.003, cycles=cycle + .17, phase=ph + .8),
        "y": _curve(*bg_y, duration, sway=0.003, cycles=cycle + .09, phase=ph + 1.7),
        "rotation": _curve(*bg_rot, duration, sway=0.13, cycles=cycle, phase=ph + .35),
        "alpha": _still(1.0, duration),
    }
    fg = {
        "scale": _curve(*fg_s, duration, sway=0.0035, cycles=cycle + .11, phase=ph + 2.1),
        "x": _curve(*fg_x, duration, sway=0.0025, cycles=cycle + .21, phase=ph + 2.8),
        "y": _curve(*fg_y, duration, sway=0.0035, cycles=cycle + .13, phase=ph + 3.6),
        "rotation": _curve(*fg_rot, duration, sway=0.16, cycles=cycle + .1, phase=ph + 1.15),
        "alpha": _still(1.0, duration),
    }
    mist = {
        "scale": _still(1.22, duration, sway=0.012, cycles=cycle + .07, phase=ph + .4),
        "x": _curve(-0.075 * direction, 0.075 * direction, duration, sway=0.010, cycles=cycle + .19, phase=ph + 1.2),
        "y": _curve(0.016, -0.016, duration, sway=0.009, cycles=cycle + .12, phase=ph + .5),
        "rotation": _curve(-0.45 * direction, 0.45 * direction, duration, sway=0.16, cycles=cycle, phase=ph),
        "alpha": _still(0.80, duration, sway=0.06, cycles=cycle + .22, phase=ph + .7),
    }
    dust = {
        "scale": _still(1.14, duration, sway=0.012, cycles=cycle + .25, phase=ph + 2.6),
        "x": _curve(-0.032 * direction, 0.032 * direction, duration, sway=0.008, cycles=cycle + .3, phase=ph + 3.2),
        "y": _curve(0.030, -0.034, duration, sway=0.009, cycles=cycle + .16, phase=ph + 4.1),
        "rotation": _curve(-1.0 * direction, 1.0 * direction, duration, sway=0.3, cycles=cycle + .08, phase=ph + 1.9),
        "alpha": _still(0.88, duration, sway=0.08, cycles=cycle + .18, phase=ph + 1.4),
    }
    vignette = {"scale": _still(1.0, duration), "x": _still(0.0, duration), "y": _still(0.0, duration),
                "rotation": _still(0.0, duration), "alpha": _still(1.0, duration)}
    endpoint_energy = abs(math.log(bg_s[1] / bg_s[0])) + abs(bg_x[1] - bg_x[0]) + abs(bg_y[1] - bg_y[0])
    motion = {"name": name, "energy": 0.0, "endpoint_energy": round(endpoint_energy, 5),
              "background": bg, "actors": fg, "mist": mist, "dust": dust, "vignette": vignette}
    motion["energy"] = round(motion_energy(motion), 5)
    return motion


def _fallback_image(episode: dict[str, Any], sid: str) -> str:
    entry = (episode.get("generated_images") or {}).get(sid) or {}
    candidates = [x for x in (entry.get("clean_images") or []) if isinstance(x, dict) and x.get("path")]
    if not candidates:
        candidates = [x for x in (entry.get("images") or []) if isinstance(x, dict) and x.get("path")]
    if not candidates:
        return ""
    selections = (episode.get("gallery") or {}).get("selections") or {}
    index = min(max(0, int(_f(selections.get(sid, 0), 0))), len(candidates) - 1)
    return str(candidates[index]["path"])


def build_plan(episode: dict[str, Any], project_dir: Path | None = None) -> dict[str, Any]:
    """Create the complete deterministic motion + subtitle plan for the timeline."""
    shots = (episode.get("storyboard") or {}).get("shots") or []
    if not shots:
        return {"version": PLAN_VERSION, "engine": ENGINE, "energy_version": ENERGY_VERSION, "layer_order": list(LAYER_ORDER),
                "shots": [], "subtitles": [], "duration": 0.0, "has_layers": False, "transition": dict(TRANSITION),
                "summary": {"shot_count": 0, "moving_shots": 0, "min_energy": 0.0}}
    dubbing = episode.get("dubbing") or {}
    dshots = {str(x.get("shot_id") or ""): x for x in (dubbing.get("shots") or []) if isinstance(x, dict)}
    layer_root = episode.get("layers") or {}
    layer_shots = layer_root.get("shots") if isinstance(layer_root.get("shots"), dict) else {}
    atmosphere = layer_root.get("atmosphere") if isinstance(layer_root.get("atmosphere"), dict) else {}
    cursor = 0.0
    items: list[dict[str, Any]] = []
    subtitles: list[dict[str, Any]] = []
    for index, shot in enumerate(shots):
        sid = str(shot.get("id") or "")
        dshot = dshots.get(sid) or {}
        start = _f(dshot.get("start"), cursor) if dshot else cursor
        start = max(cursor, start) if abs(start - cursor) < 0.25 else start
        duration = max(0.2, _f(dshot.get("duration"), _f(shot.get("duration"), 3.0)))
        end = start + duration
        rec = layer_shots.get(sid) if isinstance(layer_shots.get(sid), dict) else {}
        plate = str(rec.get("plate") or _fallback_image(episode, sid))
        actors = str(rec.get("actors") or "")
        subtitles_for_shot = []
        for line in (dubbing.get("lines") or []):
            if str(line.get("shot_id") or "") == sid and str(line.get("text") or "").strip():
                subtitles_for_shot.append(str(line["text"]).strip())
        items.append({
            "id": sid, "index": index, "start": round(start, 3), "end": round(end, 3), "duration": round(duration, 3),
            "camera": str(shot.get("camera") or ""), "motion": motion_for_shot(str(shot.get("camera") or ""), index, duration),
            "plate": plate, "actors": actors, "subtitle_fallback": "\n".join(subtitles_for_shot),
        })
        cursor = end
    # Build subtitles from the exact dubbing lines; fall back to storyboard text for a silent preview.
    if dubbing.get("lines"):
        for line in dubbing["lines"]:
            text = str(line.get("text") or "").strip()
            if not text:
                continue
            t0 = max(0.0, _f(line.get("start"), 0.0)); dur = max(0.2, _f(line.get("duration"), 1.0))
            subtitles.append({"start": round(t0, 3), "end": round(t0 + dur, 3), "text": text, "source_text": str(line.get("source_text") or "")})
    else:
        for item, shot in zip(items, shots):
            text = str(shot.get("narration") or shot.get("dialogue") or "").strip()
            if text:
                subtitles.append({"start": item["start"], "end": min(item["end"], item["start"] + max(1.2, item["duration"] * .9)), "text": text})
    total = round(cursor, 3)
    has_layers = bool(layer_shots) and all((layer_shots.get(str(s.get("id") or "")) or {}).get("plate") and (layer_shots.get(str(s.get("id") or "")) or {}).get("actors") for s in shots)
    if has_layers:
        if project_dir is not None:
            has_layers = all((Path(project_dir) / str((layer_shots.get(str(s.get("id") or "")) or {}).get(key))).is_file() for s in shots for key in ("plate", "actors"))
    energies = [float(x["motion"]["energy"]) for x in items]
    selected_music = episode.get("music") if isinstance(episode.get("music"), dict) else {}
    soundtrack_data = episode.get("soundtrack") if isinstance(episode.get("soundtrack"), dict) else {}
    music_title = str(selected_music.get("title") or soundtrack_data.get("bgm_title") or "雾钟夜想 · 原创合成氛围配乐")
    music_path = str(selected_music.get("path") or soundtrack_data.get("bgm") or "")
    try:
        music_volume = float(selected_music.get("volume") if selected_music else soundtrack_data.get("bgm_volume") or 0.16)
    except (TypeError, ValueError):
        music_volume = 0.16
    return {
        "version": PLAN_VERSION, "engine": ENGINE, "title": str(episode.get("title") or ""),
        "width": 540, "height": 960, "fps": 30, "duration": total,
        "shots": items, "subtitles": subtitles, "audio": str(dubbing.get("mix") or ""),
        "atmosphere": {k: str(v) for k, v in atmosphere.items()} if has_layers else {},
        "has_layers": bool(has_layers),
        "transition": dict(TRANSITION),
        "energy_version": ENERGY_VERSION,
        "layer_order": list(LAYER_ORDER),
        "music": {"title": music_title, "path": music_path, "source": "library" if selected_music.get("track_id") else "generated", "volume": music_volume},
        "summary": {"shot_count": len(items), "moving_shots": sum(e > 0.05 for e in energies), "min_energy": round(min(energies), 5) if energies else 0.0},
    }


def interpolate(points: list[list[float]], time: float) -> float:
    """Piecewise-linear evaluation used by the JS runtime as well (kept for tests)."""
    if not points:
        return 0.0
    if time <= points[0][0]:
        return float(points[0][1])
    for (ta, va), (tb, vb) in zip(points, points[1:]):
        if time <= tb:
            if tb <= ta:
                return float(vb)
            return float(va + (vb - va) * (time - ta) / (tb - ta))
    return float(points[-1][1])


class DynamicComicError(RuntimeError):
    pass


def _render_paths(plan: dict[str, Any]) -> list[str]:
    paths = set()
    for shot in plan.get("shots") or []:
        if shot.get("plate"): paths.add(str(shot["plate"]))
        if shot.get("actors"): paths.add(str(shot["actors"]))
    for p in (plan.get("atmosphere") or {}).values():
        if p: paths.add(str(p))
    if plan.get("audio"): paths.add(str(plan["audio"]))
    music = plan.get("music") or {}
    if music.get("path"): paths.add(str(music["path"]))
    for sfx in plan.get("sfx") or []:
        if sfx.get("path"): paths.add(str(sfx["path"]))
    return sorted(paths)


def layer_coverage_errors(plan: dict[str, Any], width: int | None = None, height: int | None = None,
                          fps: int | None = None) -> list[str]:
    """Sample every frame of every shot and verify backgrounds/actors never expose an edge.

    This validates the real transformed destination corners against the source
    frame for background, actors, mist and dust.  It is intentionally separate
    from endpoint energy: a layer can have nonzero energy and still leave a
    transparent corner unless scale, shift, rotation and sway are all covered.
    """
    W = float(width or plan.get("width") or 540); H = float(height or plan.get("height") or 960)
    rate = float(fps or plan.get("fps") or 30)
    errors: list[str] = []
    for shot in plan.get("shots") or []:
        duration = float(shot.get("duration") or 0.0)
        count = max(1, int(round(duration * rate)))
        times = np.arange(count + 1, dtype=np.float64) / rate
        for layer_name in ("background", "actors", "mist", "dust"):
            spec = shot.get("motion", {}).get(layer_name) if isinstance(shot.get("motion"), dict) else None
            if not isinstance(spec, dict): continue
            def sample(key: str) -> np.ndarray:
                points = spec.get(key) or []
                if not points: return np.zeros_like(times)
                return np.interp(times, [float(p[0]) for p in points], [float(p[1]) for p in points])
            scale = sample("scale"); dx = sample("x") * W; dy = sample("y") * H
            if float(np.min(scale)) <= 1e-6:
                errors.append(f"{shot.get('id')}:{layer_name}:scale<=0"); continue
            rad = np.radians(sample("rotation")); cosv, sinv = np.cos(rad), np.sin(rad)
            for px, py in ((0.0, 0.0), (W, 0.0), (0.0, H), (W, H)):
                X, Y = px - W / 2 - dx, py - H / 2 - dy
                sx = W / 2 + (cosv * X + sinv * Y) / scale
                sy = H / 2 + (-sinv * X + cosv * Y) / scale
                if float(np.min(sx)) < -0.01 or float(np.max(sx)) > W + 0.01 or float(np.min(sy)) < -0.01 or float(np.max(sy)) > H + 0.01:
                    errors.append(f"{shot.get('id')}:{layer_name}:corner({px:.0f},{py:.0f}) outside source at {W:.0f}x{H:.0f}@{rate:g}fps")
                    break
    return errors


def _file_fingerprint(project_dir: Path, path: str) -> str:
    p = Path(path); p = p if p.is_absolute() else project_dir / p
    try:
        st = p.stat()
        return f"{path}|{st.st_size}|{st.st_mtime_ns}"
    except OSError:
        return f"{path}|missing"


def plan_signature(plan: dict[str, Any], project_dir: Path) -> str:
    h = hashlib.sha256(json.dumps(plan, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    for path in _render_paths(plan):
        h.update(b"\n" + _file_fingerprint(Path(project_dir), path).encode("utf-8"))
    return h.hexdigest()


def render_signature(plan: dict[str, Any], project_dir: Path, width: int, height: int, fps: int) -> str:
    """Cache key: complete plan JSON (version/engine/layer_order/energies/music/sfx) + assets + render options."""
    backend = "cv2" if cv2 is not None else "pillow"
    key = f"{plan_signature(plan, project_dir)}|{int(width)}x{int(height)}@{int(fps)}|rp{RENDER_PIPELINE_VERSION}-{backend}"
    return hashlib.sha256(key.encode("ascii")).hexdigest()


def _open_rgba(path: Path, size: tuple[int, int]) -> Image.Image:
    try:
        image = Image.open(path).convert("RGBA")
    except Exception as exc:
        raise DynamicComicError(f"动态漫画素材读取失败：{path}（{type(exc).__name__}: {exc}）") from exc
    return image.resize(size, Image.Resampling.LANCZOS)


def _subtitle_font(text: str, width: int) -> ImageFont.FreeTypeFont:
    jp = any("\u3040" <= ch <= "\u30ff" for ch in text)
    names = ["YuGothB.ttc", "msyhbd.ttc"] if jp else ["msyhbd.ttc", "YuGothB.ttc"]
    for name in names:
        path = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / name
        if path.is_file():
            try:
                return ImageFont.truetype(str(path), max(15, int(width * 0.045)))
            except Exception:
                pass
    return ImageFont.load_default()


def _wrap_subtitle(text: str, font: ImageFont.FreeTypeFont, max_width: int) -> str:
    lines: list[str] = []
    for raw in str(text).splitlines() or [str(text)]:
        current = ""
        for ch in raw:
            trial = current + ch
            try:
                width = font.getlength(trial)
            except Exception:
                width = len(trial) * 12
            if current and width > max_width:
                lines.append(current); current = ch
            else:
                current = trial
        lines.append(current)
    return "\n".join(lines)


def _subtitle_layout(text: str, width: int, height: int) -> dict[str, Any]:
    font = _subtitle_font(text, width)
    wrapped = _wrap_subtitle(text, font, int(width * 0.88))
    stroke = max(2, int(width * 0.005))
    spacing = max(3, int(width * 0.007))
    probe = ImageDraw.Draw(Image.new("RGB", (width, height), (0, 0, 0)))
    box = probe.multiline_textbbox((0, 0), wrapped, font=font, spacing=spacing, stroke_width=stroke)
    return {"wrapped": wrapped, "font": font, "stroke": stroke, "spacing": spacing, "bbox": box,
            "bottom": int(height * .065)}


def _draw_subtitle(canvas: Image.Image, active: dict[str, Any] | None, cache: dict[str, Any], width: int, height: int) -> None:
    if not active:
        return
    text = str(active.get("text") or "")
    if not text:
        return
    item = cache.get(text)
    if item is None:
        item = _subtitle_layout(text, width, height); cache[text] = item
    if "overlay" not in item:
        box = item["bbox"]; tw = max(0, box[2] - box[0]); th = max(0, box[3] - box[1])
        x = (width - tw) / 2 - box[0]
        y = height - item["bottom"] - th - box[1]
        overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        ImageDraw.Draw(overlay).multiline_text((x, y), item["wrapped"], font=item["font"], fill=(255, 255, 255, 255),
                                              spacing=item["spacing"], stroke_width=item["stroke"],
                                              stroke_fill=(0, 0, 0, 255), align="center")
        crop = overlay.getbbox() or (0, 0, 1, 1)
        item["overlay"] = overlay.crop(crop)
        item["overlay_pos"] = (int(crop[0]), int(crop[1]))
    overlay = item["overlay"]; pos = item["overlay_pos"]
    # Paste only the tight subtitle rectangle (typically ~95% fewer pixels than
    # a full-frame overlay) using the cached alpha as mask.
    canvas.paste(overlay, pos, overlay)


def _composite_frame(shot: dict[str, Any], local: float, images: dict[str, Image.Image], plan: dict[str, Any],
                     width: int, height: int, subtitles: list[dict[str, Any]], t: float, subtitle_cache: dict[str, Any]) -> Image.Image:
    canvas = Image.new("RGB", (width, height), (0, 0, 0))
    motion = shot.get("motion") or {}
    atm = plan.get("atmosphere") or {}
    sources = {"background": shot.get("plate"), "actors": shot.get("actors"), "mist": atm.get("mist"),
               "dust": atm.get("dust"), "vignette": atm.get("vignette")}
    cx, cy = width / 2.0, height / 2.0
    # Source-over, in shared layer order: first drawn is the bottom; later layers
    # are pasted on top with their alpha mask. JS iterates the same plan.layer_order.
    for layer_name in plan.get("layer_order") or LAYER_ORDER:
        path = sources.get(layer_name)
        image = images.get(str(path or ""))
        spec = motion.get(layer_name)
        if image is None or not spec:
            continue
        alpha = max(0.0, min(1.0, interpolate(spec.get("alpha") or [], local)))
        if alpha <= 0.002:
            continue
        scale = max(0.01, interpolate(spec.get("scale") or [], local))
        dx = interpolate(spec.get("x") or [], local) * width
        dy = interpolate(spec.get("y") or [], local) * height
        rotation = interpolate(spec.get("rotation") or [], local)
        inv = 1.0 / scale
        rad = math.radians(rotation)
        cosv, sinv = math.cos(rad), math.sin(rad)
        cxd, cyd = cx + dx, cy + dy
        a, b, d, e = cosv * inv, sinv * inv, -sinv * inv, cosv * inv
        affine = (a, b, cx - a * cxd - b * cyd, d, e, cy - d * cxd - e * cyd)
        layer = image.transform((width, height), Image.Transform.AFFINE, affine, resample=Image.Resampling.BILINEAR)
        mask = layer.getchannel("A")
        if alpha < 0.999:
            mask = mask.point(lambda v: int(v * alpha))
        canvas.paste(layer, (0, 0), mask)
    active = next((s for s in subtitles if float(s.get("start", 0)) <= t < float(s.get("end", 0))), None)
    _draw_subtitle(canvas, active, subtitle_cache, width, height)
    return canvas


def _cv_affine(spec: dict[str, Any], local: float, width: int, height: int) -> np.ndarray:
    scale = max(0.01, interpolate(spec.get("scale") or [], local))
    dx = interpolate(spec.get("x") or [], local) * width
    dy = interpolate(spec.get("y") or [], local) * height
    rotation = math.radians(interpolate(spec.get("rotation") or [], local))
    inv = 1.0 / scale
    cosv, sinv = math.cos(rotation), math.sin(rotation)
    cxd, cyd = width / 2.0 + dx, height / 2.0 + dy
    a, b, d, e = cosv * inv, sinv * inv, -sinv * inv, cosv * inv
    return np.array([[a, b, width / 2.0 - a * cxd - b * cyd], [d, e, height / 2.0 - d * cxd - e * cyd]], dtype=np.float32)


def _is_identity_layer(spec: dict[str, Any]) -> bool:
    """True for a static full-frame layer such as the v2 vignette overlay."""
    for key, target in (("scale", 1.0), ("x", 0.0), ("y", 0.0), ("rotation", 0.0), ("alpha", 1.0)):
        points = spec.get(key) or []
        if not points or any(abs(float(value) - target) > 1e-8 for _time, value in points):
            return False
    return True


def _composite_frame_cv(shot: dict[str, Any], local: float, image_arrays: dict[str, np.ndarray], plan: dict[str, Any],
                        width: int, height: int) -> Image.Image:
    """Fast compositor: cv2.warpAffine (inverse affine) + Pillow source-over paste.

    cv2.warpAffine with WARP_INVERSE_MAP takes the same destination→source
    matrix as PIL Image.transform.  Premultiplied RGBA is intentionally avoided:
    using straight-alpha gives parity with the Canvas/PIL path (mean diff
    <1/255 on real shots), while Warp is ~12x faster than Pillow transform.
    """
    canvas = Image.new("RGB", (width, height), (0, 0, 0))
    motion = shot.get("motion") or {}
    atm = plan.get("atmosphere") or {}
    sources = {"background": shot.get("plate"), "actors": shot.get("actors"), "mist": atm.get("mist"),
               "dust": atm.get("dust"), "vignette": atm.get("vignette")}
    for layer_name in plan.get("layer_order") or LAYER_ORDER:
        path = str(sources.get(layer_name) or "")
        array = image_arrays.get(path)
        spec = motion.get(layer_name)
        if array is None or not spec:
            continue
        alpha = max(0.0, min(1.0, interpolate(spec.get("alpha") or [], local)))
        if alpha <= 0.002:
            continue
        if _is_identity_layer(spec):
            layer = Image.fromarray(array)
        else:
            matrix = _cv_affine(spec, local, width, height)
            warped = cv2.warpAffine(array, matrix, (width, height), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                                    borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0, 0))
            layer = Image.fromarray(warped)
        if alpha >= 0.999:
            # PIL accepts an RGBA image itself as the alpha mask of paste().
            canvas.paste(layer, (0, 0), layer)
        else:
            mask = layer.getchannel("A").point(lambda value: int(value * alpha))
            canvas.paste(layer, (0, 0), mask)
    return canvas


def _compose_plan_frame_cv(plan: dict[str, Any], t: float, image_arrays: dict[str, np.ndarray], width: int, height: int) -> Image.Image:
    shots = plan.get("shots") or []
    shot_index = len(shots) - 1
    for i, candidate in enumerate(shots):
        if float(candidate["start"]) <= t < float(candidate["end"]):
            shot_index = i; break
    shot = shots[shot_index]
    local = max(0.0, min(float(shot["duration"]), t - float(shot["start"])))
    canvas = _composite_frame_cv(shot, local, image_arrays, plan, width, height)
    transition = plan.get("transition") if isinstance(plan.get("transition"), dict) else {}
    try: transition_duration = float(transition.get("duration") or 0.0)
    except (TypeError, ValueError): transition_duration = 0.0
    if transition.get("type") == "crossfade" and transition_duration > 0 and local < transition_duration:
        w = max(0.0, min(1.0, local / transition_duration)); w = w * w * (3.0 - 2.0 * w)
        if shot_index > 0:
            previous = shots[shot_index - 1]
            previous_frame = _composite_frame_cv(previous, float(previous["duration"]), image_arrays, plan, width, height)
        else:
            previous_frame = Image.new("RGB", (width, height), (0, 0, 0))
        canvas = Image.blend(previous_frame, canvas, w)
    return canvas


def _compose_plan_frame(plan: dict[str, Any], t: float, images: dict[str, Image.Image], width: int, height: int,
                        subtitle_cache: dict[str, Any]) -> Image.Image:
    """Compose a crisp shot cut, plus its incoming crossfade when applicable."""
    shots = plan.get("shots") or []
    shot_index = len(shots) - 1
    for i, candidate in enumerate(shots):
        if float(candidate["start"]) <= t < float(candidate["end"]):
            shot_index = i; break
    shot = shots[shot_index]
    local = max(0.0, min(float(shot["duration"]), t - float(shot["start"])))
    canvas = _composite_frame(shot, local, images, plan, width, height, [], t, subtitle_cache)
    transition = plan.get("transition") if isinstance(plan.get("transition"), dict) else {}
    try: transition_duration = float(transition.get("duration") or 0.0)
    except (TypeError, ValueError): transition_duration = 0.0
    if transition.get("type") == "crossfade" and transition_duration > 0 and local < transition_duration:
        w = max(0.0, min(1.0, local / transition_duration))
        w = w * w * (3.0 - 2.0 * w)
        if shot_index > 0:
            previous = shots[shot_index - 1]
            previous_frame = _composite_frame(previous, float(previous["duration"]), images, plan, width, height, [], t, subtitle_cache)
        else:
            previous_frame = Image.new("RGB", (width, height), (0, 0, 0))
        canvas = Image.blend(previous_frame, canvas, w)
    return canvas


def _audio_wav_info(path: Path) -> tuple[int, int, int] | None:
    try:
        with wave.open(str(path), "rb") as wav:
            return int(wav.getnchannels()), int(wav.getsampwidth()), int(wav.getframerate())
    except Exception:
        return None


def _mux_pcm_audio(container: Any, stream: Any, wav_path: Path, duration: float, av_module: Any, np_module: Any) -> int:
    """Read the locally mixed WAV and encode exact-duration AAC without an external ffmpeg."""
    with wave.open(str(wav_path), "rb") as wav:
        channels = int(wav.getnchannels()); width = int(wav.getsampwidth()); rate = int(wav.getframerate())
        if width != 2:
            raise DynamicComicError("动态漫画只能封装 16-bit PCM 配音")
        total = min(int(wav.getnframes()), int(round(duration * rate)))
        layout = "mono" if channels == 1 else "stereo"
        cursor = 0
        while cursor < total:
            count = min(1024, total - cursor)
            raw = wav.readframes(count)
            pcm = np_module.frombuffer(raw, dtype="<i2").astype(np_module.float32) / 32768.0
            if channels > 1:
                pcm = pcm.reshape(-1, channels).T
            else:
                pcm = pcm.reshape(1, -1)
            frame = av_module.AudioFrame.from_ndarray(pcm, format="fltp", layout=layout)
            frame.sample_rate = rate; frame.pts = cursor
            for packet in stream.encode(frame):
                container.mux(packet)
            cursor += count
    for packet in stream.encode():
        container.mux(packet)
    return total


def _read_wav_mono(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as wav:
        if int(wav.getsampwidth()) != 2:
            raise DynamicComicError(f"音频需要 16-bit PCM：{path.name}")
        channels = int(wav.getnchannels()); rate = int(wav.getframerate())
        raw = wav.readframes(wav.getnframes())
    data = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1)
    return data, rate


def _resample_linear(audio: np.ndarray, source_rate: int, target_rate: int) -> np.ndarray:
    if int(source_rate) == int(target_rate) or len(audio) == 0:
        return audio.astype(np.float32, copy=False)
    length = max(1, int(round(len(audio) * target_rate / float(source_rate))))
    old_x = np.linspace(0.0, 1.0, len(audio), endpoint=False)
    new_x = np.linspace(0.0, 1.0, length, endpoint=False)
    return np.interp(new_x, old_x, audio).astype(np.float32)


def _write_wave_f32_mono(path: Path, audio: np.ndarray, rate: int) -> None:
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(rate)
        wav.writeframes((np.clip(audio, -1, 1) * 32767.0).astype("<i2").tobytes())


def _build_audio_mix(plan: dict[str, Any], soundtrack_data: dict[str, Any], project_dir: Path, duration: float, out_path: Path, rate: int = 24000) -> dict[str, Any]:
    """Mix voice + timeline BGM + per-shot SFX into one mono WAV for the dynamic comic.

    voice(t):     dubbing mix, gain 1.0
    bgm(t):       selected library track (looped timeline) or generated 雾钟夜想, gain 0.16
    sfx_i(t):     shot sound effect at t_i, gain 0.52
    """
    n = max(1, int(round(duration * rate)))
    mix = np.zeros(n, dtype=np.float32)
    voice_path = project_dir / str(plan.get("audio") or "")
    voice_used = False
    if str(plan.get("audio") or "") and voice_path.is_file():
        data, sr = _read_wav_mono(voice_path)
        data = _resample_linear(data, sr, rate)
        take = min(len(data), n)
        mix[:take] += data[:take]
        voice_used = True
    loudness = soundtrack_data.get("loudness") if isinstance(soundtrack_data.get("loudness"), dict) else {}
    bgm_rel = str(plan.get("music", {}).get("path") or soundtrack_data.get("bgm") or "")
    bgm_gain = float(plan.get("music", {}).get("volume") if plan.get("music", {}).get("source") == "library" else loudness.get("bgm", 0.16))
    bgm_used = False
    if bgm_rel:
        bgm_path = project_dir / bgm_rel
        if bgm_path.is_file():
            data, sr = _read_wav_mono(bgm_path)
            data = _resample_linear(data, sr, rate)
            if len(data) < n:
                data = np.resize(data, n)
            take = min(len(data), n)
            mix[:take] += data[:take] * max(0.0, min(1.0, bgm_gain))
            bgm_used = True
    sfx_gain = float(loudness.get("sfx", 0.52))
    starts = {str(s.get("id")): float(s.get("start") or 0) for s in plan.get("shots") or []}
    sfx_used = 0
    for sfx in soundtrack_data.get("sfx") or []:
        sfx_path = project_dir / str(sfx.get("path") or "")
        if not sfx_path.is_file():
            continue
        data, sr = _read_wav_mono(sfx_path)
        data = _resample_linear(data, sr, rate)
        start = starts.get(str(sfx.get("shot_id") or ""), 0.0)
        offset = max(0, int(round(start * rate)))
        end = min(n, offset + len(data))
        if end > offset:
            mix[offset:end] += data[:end - offset] * sfx_gain
            sfx_used += 1
    peak = float(np.max(np.abs(mix))) if n else 0.0
    if peak > 0.98:
        mix *= 0.98 / peak
    _write_wave_f32_mono(out_path, mix, rate)
    return {"samples": n, "rate": rate, "voice": voice_used, "bgm": bgm_used, "bgm_title": str(plan.get("music", {}).get("title") or soundtrack_data.get("bgm_title") or ""),
            "bgm_source": str(plan.get("music", {}).get("source") or soundtrack_data.get("bgm_source") or "generated"),
            "bgm_gain": round(bgm_gain, 4), "sfx": sfx_used}


def render_dynamic(project_dir: Path, episode: dict[str, Any], *, force: bool = False, width: int = 540,
                   height: int = 960, fps: int = 30, progress=None) -> dict[str, Any]:
    """Render the in-app dynamic comic to a real H.264/AAC MP4.

    The frame sampler is the persistence operator of the dynamic comic:
        t_f = f/fps → compose(Plan(t_f)) → encode → mux(mix.wav)
    """
    try:
        import av
    except Exception as exc:
        raise DynamicComicError(f"动态漫画视频编码器不可用：{type(exc).__name__}: {exc}") from exc
    from . import comic
    from . import soundtrack as soundtrack_mod

    project_dir = Path(project_dir).resolve()
    plan = build_plan(episode, project_dir)
    if not plan.get("shots"):
        raise DynamicComicError("还没有分镜，不能生成动态漫画")
    try:
        soundtrack_data = soundtrack_mod.ensure_soundtrack(project_dir, episode)
    except Exception as exc:
        raise DynamicComicError(f"动态漫画配乐/音效准备失败：{type(exc).__name__}: {exc}") from exc
    plan = build_plan(episode, project_dir)
    plan["music"] = {
        "title": str(soundtrack_data.get("bgm_title") or "雾钟夜想"),
        "path": str(soundtrack_data.get("bgm") or ""),
        "source": str(soundtrack_data.get("bgm_source") or "generated"),
        "volume": float(soundtrack_data.get("bgm_volume") or 0.16),
    }
    plan["sfx"] = [{"shot_id": str(x.get("shot_id") or ""), "path": str(x.get("path") or ""), "duration": float(x.get("duration") or 0)}
                   for x in (soundtrack_data.get("sfx") or []) if isinstance(x, dict)]
    width = int(width); height = int(height); fps = int(fps)
    if width % 2 or height % 2:
        raise DynamicComicError("动态漫画尺寸必须为偶数")
    coverage_errors = layer_coverage_errors(plan, width, height, fps)
    if coverage_errors:
        raise DynamicComicError("动态漫画运动会让图层露出源图边界：" + "；".join(coverage_errors[:3]))
    signature = render_signature(plan, project_dir, width, height, fps)
    old = episode.get("dynamic_video") if isinstance(episode.get("dynamic_video"), dict) else {}
    out_rel = f"comic/episodes/{episode.get('id') or ''}/dynamic/dynamic-comic.mp4"
    out_path = project_dir / out_rel
    if not force and old.get("signature") == signature and out_path.is_file() and out_path.stat().st_size > 0:
        return {**old, "cached": True}
    # Make sure all referenced files exist before spending minutes encoding.
    images: dict[str, Image.Image] = {}
    image_paths = set()
    for shot in plan.get("shots") or []:
        image_paths.update(str(x) for x in (shot.get("plate"), shot.get("actors")) if x)
    image_paths.update(str(x) for x in (plan.get("atmosphere") or {}).values() if x)
    for path in image_paths:
        p = Path(path); p = p if p.is_absolute() else project_dir / p
        if not p.is_file():
            raise DynamicComicError(f"动态漫画素材缺失：{path}")
        if path not in images:
            images[path] = _open_rgba(p, (width, height))
    cv_arrays: dict[str, np.ndarray] | None = None
    render_backend = "pillow-transform"
    if cv2 is not None:
        cv_arrays = {path: np.ascontiguousarray(np.asarray(image, dtype=np.uint8)) for path, image in images.items()}
        render_backend = "cv2-warpaffine+pillow-source-over"
        images = {}
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_name(out_path.stem + ".tmp.mp4")
    try:
        tmp_path.unlink()
    except OSError:
        pass
    started = time.monotonic()
    total_frames = max(1, int(round(float(plan["duration"]) * fps)))
    subtitle_cache: dict[str, Any] = {}
    audio_tmp = out_path.with_name(out_path.stem + ".audio.tmp.wav")
    try:
        audio_tmp.unlink()
    except OSError:
        pass
    audio_info = _build_audio_mix(plan, soundtrack_data, project_dir, float(plan["duration"]), audio_tmp, rate=24000)
    mix_path = audio_tmp
    wav_info = _audio_wav_info(mix_path)
    container = None
    try:
        container = av.open(str(tmp_path), "w", format="mp4")
        vstream = container.add_stream("libx264", rate=fps)
        vstream.width = width; vstream.height = height; vstream.pix_fmt = "yuv420p"
        vstream.options = {"preset": "veryfast", "crf": "25"}
        astream = None
        if wav_info:
            channels, _sample_width, rate = wav_info
            astream = container.add_stream("aac", rate=rate)
            astream.layout = "mono" if channels == 1 else "stereo"
        subtitles = plan.get("subtitles") or []
        for sub in subtitles:
            text = str(sub.get("text") or "")
            if text and text not in subtitle_cache:
                subtitle_cache[text] = _subtitle_layout(text, width, height)

        def compose_at(frame_index: int) -> Image.Image:
            t = frame_index / fps
            if cv_arrays is not None:
                return _compose_plan_frame_cv(plan, t, cv_arrays, width, height)
            return _compose_plan_frame(plan, t, images, width, height, subtitle_cache)

        def encode_at(frame_index: int, canvas: Image.Image) -> None:
            t = frame_index / fps
            active = next((s for s in subtitles if float(s.get("start", 0)) <= t < float(s.get("end", 0))), None)
            _draw_subtitle(canvas, active, subtitle_cache, width, height)
            if cv_arrays is not None:
                yuv = cv2.cvtColor(np.asarray(canvas), cv2.COLOR_RGB2YUV_I420)
                vf = av.VideoFrame.from_ndarray(yuv, format="yuv420p")
                vf.pts = frame_index
            else:
                vf = av.VideoFrame.from_image(canvas); vf.pts = frame_index
                vf = vf.reformat(format="yuv420p")
            for packet in vstream.encode(vf):
                container.mux(packet)
            if progress and (frame_index % 30 == 0 or frame_index == total_frames - 1):
                progress({"frame": frame_index + 1, "total": total_frames, "t": round(t, 2), "total_seconds": round(time.monotonic() - started, 1)})

        default_workers = 8 if cv_arrays is not None else 4
        worker_count = max(1, min(int(os.environ.get("SPINNINGMIST_DYNAMIC_WORKERS", str(default_workers)) or default_workers),
                                  os.cpu_count() or 1))
        if worker_count > 1 and total_frames > 1:
            with ThreadPoolExecutor(max_workers=worker_count) as pool:
                batch = worker_count * 2
                for batch_start in range(0, total_frames, batch):
                    indices = list(range(batch_start, min(total_frames, batch_start + batch)))
                    futures = [pool.submit(compose_at, i) for i in indices]
                    for i, future in zip(indices, futures):
                        encode_at(i, future.result())
        else:
            for frame_index in range(total_frames):
                encode_at(frame_index, compose_at(frame_index))
        for packet in vstream.encode():
            container.mux(packet)
        audio_samples = 0
        if astream is not None:
            audio_samples = _mux_pcm_audio(container, astream, mix_path, float(plan["duration"]), av, np)
        container.close(); container = None
        os.replace(tmp_path, out_path)
        try: audio_tmp.unlink()
        except OSError: pass
    except DynamicComicError:
        if container is not None:
            try: container.close()
            except Exception: pass
        try: tmp_path.unlink()
        except OSError: pass
        try: audio_tmp.unlink()
        except OSError: pass
        raise
    except Exception as exc:
        if container is not None:
            try: container.close()
            except Exception: pass
        try: tmp_path.unlink()
        except OSError: pass
        try: audio_tmp.unlink()
        except OSError: pass
        raise DynamicComicError(f"动态漫画视频生成失败：{type(exc).__name__}: {exc}") from exc
    result = {
        "path": out_rel, "width": width, "height": height, "fps": fps, "duration": round(float(plan["duration"]), 3),
        "frames": total_frames, "bytes": out_path.stat().st_size, "audio_samples": audio_samples, "audio_rate": wav_info[2] if wav_info else 0,
        "has_audio": bool(astream is not None), "has_layers": bool(plan.get("has_layers")), "signature": signature,
        "bgm_title": audio_info.get("bgm_title"), "bgm_source": audio_info.get("bgm_source"), "bgm_gain": audio_info.get("bgm_gain"),
        "sfx_count": audio_info.get("sfx"), "audio_mix": audio_info,
        "workers": worker_count,
        "render_backend": render_backend, "pipeline_version": RENDER_PIPELINE_VERSION,
        "rendered_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "seconds": round(time.monotonic() - started, 1),
        "engine": ENGINE,
    }
    episode["dynamic_video"] = result
    comic.save_episode(project_dir, episode)
    return {**result, "cached": False}
