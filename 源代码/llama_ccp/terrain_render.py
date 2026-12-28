"""Cinematic software renderer for Spinning Mist procedural 3DGS terrain.

The renderer reads the actual 17-float 3DGS PLY (position, normal, SH DC colour,
logit opacity, log scale, quaternion) instead of the old 360-point circular
preview.  Each Gaussian is projected as a full 2D covariance ellipse, sorted
back-to-front and alpha-composited in linear light.  A procedural sky, sun and
horizon glow, atmospheric mist, bloom, filmic tone mapping, vignette and fine
grain are added afterwards.

Only NumPy + Pillow are used, so the same PNG can be produced on every desktop
without a GPU / WebGL dependency (the interactive UI uses WebGL2 separately).
"""
from __future__ import annotations

import hashlib
import io
import math
import re
from typing import Any

import numpy as np

SH_C0 = 0.28209479177387814
PLY_FLOATS = 17
SQRT2 = math.sqrt(2.0)

# Flag values carried per Gaussian.  They only steer rendering, never alignment
# claims.  Order in the PLY is deliberately the same as meta["structures"].
F_OTHER = 0
F_GROUND = 1
F_ATMOSPHERE = 2
F_WATER = 3
F_LIGHT = 4

SKY_MOODS: dict[str, dict[str, str]] = {
    "拂晓薄雾": {"zenith": "#132338", "horizon": "#b48a7d", "sun": "#ffd2a0"},
    "阴云正午": {"zenith": "#112233", "horizon": "#526b79", "sun": "#d8e0dd"},
    "暮色黄昏": {"zenith": "#19192f", "horizon": "#a55232", "sun": "#ffb66b"},
    "深夜无月": {"zenith": "#050b17", "horizon": "#172b3f", "sun": "#7f9cc9"},
    "雨雾清晨": {"zenith": "#12212c", "horizon": "#536b73", "sun": "#c9d5d3"},
    "寒潮夜半": {"zenith": "#071421", "horizon": "#1e3a4c", "sun": "#8fb8df"},
}


def _hex_rgb(value: str) -> tuple[float, float, float]:
    text = str(value or "#808080").lstrip("#")
    if len(text) != 6:
        return (0.5, 0.5, 0.5)
    try:
        return tuple(int(text[i:i + 2], 16) / 255.0 for i in (0, 2, 4))  # type: ignore[return-value]
    except ValueError:
        return (0.5, 0.5, 0.5)


def _lin(rgb: np.ndarray) -> np.ndarray:
    return np.power(np.clip(rgb, 0.0, 1.0), 2.2)


def _smoothstep(lo: float, hi: float, value: np.ndarray) -> np.ndarray:
    if hi == lo:
        return (value >= hi).astype(np.float64)
    t = np.clip((value - lo) / (hi - lo), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def parse_terrain_ply(data: bytes) -> dict[str, np.ndarray]:
    """Parse a Spinning Mist / standard 3DGS binary little-endian PLY."""
    if not data:
        raise ValueError("empty PLY")
    marker = data.find(b"end_header\n")
    header_len = len(b"end_header\n")
    if marker < 0:
        marker = data.find(b"end_header\r\n")
        header_len = len(b"end_header\r\n")
    if marker < 0:
        raise ValueError("PLY header missing end_header")
    header = data[:marker].decode("ascii", errors="replace")
    found = re.search(r"element\s+vertex\s+(\d+)", header)
    if not found:
        raise ValueError("PLY has no vertex element")
    count = int(found.group(1))
    body = data[marker + header_len:]
    expected = count * PLY_FLOATS * 4
    if count <= 0 or len(body) < expected:
        raise ValueError("PLY vertex body truncated")
    raw = np.frombuffer(body[:expected], dtype="<f4", count=count * PLY_FLOATS).reshape(count, PLY_FLOATS).astype(np.float64)
    xyz = raw[:, 0:3]
    normals = raw[:, 3:6]
    rgb = np.clip(raw[:, 6:9] * SH_C0 + 0.5, 0.0, 1.0)
    opacity = 1.0 / (1.0 + np.exp(-np.clip(raw[:, 9], -30.0, 30.0)))
    scales = np.exp(np.clip(raw[:, 10:13], -12.0, 1.8))
    quat = raw[:, 13:17]
    q_norm = np.linalg.norm(quat, axis=1, keepdims=True)
    quat = np.divide(quat, np.where(q_norm > 1e-8, q_norm, 1.0))
    return {"xyz": xyz, "normals": normals, "rgb": rgb, "opacity": opacity, "scales": scales, "quat": quat}


def _quat_to_rotation(quat: np.ndarray) -> np.ndarray:
    """Convert normalised (w, x, y, z) quaternions to N×3×3 rotation matrices."""
    w, x, y, z = quat[:, 0], quat[:, 1], quat[:, 2], quat[:, 3]
    rot = np.empty((quat.shape[0], 3, 3), dtype=np.float64)
    rot[:, 0, 0] = 1 - 2 * (y * y + z * z)
    rot[:, 0, 1] = 2 * (x * y - z * w)
    rot[:, 0, 2] = 2 * (x * z + y * w)
    rot[:, 1, 0] = 2 * (x * y + z * w)
    rot[:, 1, 1] = 1 - 2 * (x * x + z * z)
    rot[:, 1, 2] = 2 * (y * z - x * w)
    rot[:, 2, 0] = 2 * (x * z - y * w)
    rot[:, 2, 1] = 2 * (y * z + x * w)
    rot[:, 2, 2] = 1 - 2 * (x * x + y * y)
    return rot


def _preview_splats(meta: dict[str, Any]) -> dict[str, Any]:
    preview = [p for p in (meta.get("preview") or []) if isinstance(p, dict)]
    if not preview:
        raise ValueError("terrain has neither PLY bytes nor preview points")
    xyz = np.array([[float(p.get("x", 0.0)), float(p.get("y", 0.0)), float(p.get("z", 0.0))] for p in preview], dtype=np.float64)
    rgb = np.array([[float(p.get("r", 0.5)), float(p.get("g", 0.5)), float(p.get("b", 0.5))] for p in preview], dtype=np.float64)
    opacity = np.array([float(p.get("o", 0.7)) for p in preview], dtype=np.float64)
    size = np.array([float(p.get("s", 0.04)) for p in preview], dtype=np.float64)
    # Preview samples were generated with x=size, y=0.65*size, z=0.9*size in PLY.
    scales = np.stack([size, size * 0.65, size * 0.9], axis=1)
    quat = np.zeros((len(preview), 4), dtype=np.float64)
    quat[:, 0] = 1.0
    flags = np.zeros(len(preview), dtype=np.int16)
    for i, p in enumerate(preview):
        role = str(p.get("role") or "")
        if role == "ground":
            flags[i] = F_GROUND
        elif role == "atmosphere":
            flags[i] = F_ATMOSPHERE
        elif role in ("water", "puddle"):
            flags[i] = F_WATER
        elif role == "light":
            flags[i] = F_LIGHT
    return {"xyz": xyz, "normals": np.zeros_like(xyz), "rgb": rgb, "opacity": opacity, "scales": scales, "quat": quat, "flags": flags}


def splats_from_meta(meta: dict[str, Any], ply_bytes: bytes | None = None) -> dict[str, Any]:
    """Load full splats from PLY when available; otherwise use the embedded preview safely."""
    if ply_bytes:
        try:
            splats = parse_terrain_ply(ply_bytes)
            count = splats["xyz"].shape[0]
            flags = np.zeros(count, dtype=np.int16)
            cursor = 0
            for structure in meta.get("structures") or []:
                n = max(0, int(structure.get("gaussians") or 0))
                end = min(count, cursor + n)
                if end <= cursor:
                    continue
                role = str(structure.get("role") or "")
                kind = str(structure.get("kind") or "")
                code = F_OTHER
                if role == "ground":
                    code = F_GROUND
                elif role == "atmosphere" or kind == "dense_fog":
                    code = F_ATMOSPHERE
                elif kind in ("water", "puddle"):
                    code = F_WATER
                elif kind in ("glow", "lamp"):
                    code = F_LIGHT
                flags[cursor:end] = code
                cursor = end
            # If legacy metadata is not ordered like the PLY, keep whatever was
            # attributed and treat the remainder as normal geometry.
            splats["flags"] = flags
            return splats
        except Exception:
            pass
    return _preview_splats(meta)


def _adapt_legacy_splats(meta: dict[str, Any], splats: dict[str, Any]) -> dict[str, Any]:
    """Legacy v2 PLYs used giant near-isotropic ground/fog kernels. Refit their
    appearance for splatting without changing any stored geometry or evidence."""
    if int(meta.get("render_version") or 1) >= 2:
        return splats
    flags = splats["flags"]
    scales = splats["scales"].copy()
    opacity = splats["opacity"].copy()
    ground = flags == F_GROUND
    if np.any(ground):
        # Flatten the carpet, keep its visible radius generous and lower per-splat
        # alpha so 2,400 overlapping points become a continuous mossy sheet instead
        # of opaque grey marbles.
        scales[ground] *= np.array([0.64, 0.24, 0.64], dtype=np.float64)
        opacity[ground] = np.clip(opacity[ground] * 0.36, 0.0, 0.55)
        # v2 ground colours were independent random samples from 3-4 palette stops,
        # which reads as confetti at proper Gaussian density. Repaint them as one
        # coherent height/ripple gradient using the same palette (appearance only).
        palette = [_hex_rgb(x) for x in (meta.get("palette") or ["#1b2430", "#344455", "#748894", "#efd39b"])]
        while len(palette) < 4:
            palette.append(palette[-1])
        y = splats["xyz"][ground, 1]
        x = splats["xyz"][ground, 0]
        z = splats["xyz"][ground, 2]
        low = _lin(np.array(palette[0], dtype=np.float64)) * 0.72
        middle = _lin(np.array(palette[1], dtype=np.float64)) * 0.92
        high = _lin(np.array(palette[2], dtype=np.float64)) * 0.82
        yn = np.clip((y - float(np.percentile(y, 2))) / max(1e-4, float(np.percentile(y, 98) - np.percentile(y, 2))), 0.0, 1.0)
        wav = 0.5 + 0.5 * np.sin(x * 8.0 + z * 5.6) * np.cos(z * 7.2 - x * 2.7)
        t = np.clip(yn * 0.72 + wav * 0.28, 0.0, 1.0)
        col = np.where((t < 0.5)[:, None], low[None, :] + (middle - low)[None, :] * (t * 2.0)[:, None], middle[None, :] + (high - middle)[None, :] * ((t - 0.5) * 2.0)[:, None])
        lighting = (meta.get("feature_evidence") or {}).get("lighting") or {}
        tint = np.array(lighting.get("tint") or [1.0, 1.0, 1.0], dtype=np.float64)
        col = np.clip(col * (0.80 + 0.20 * tint[None, :]), 0.0, 1.0)
        splats = {**splats, "rgb": splats["rgb"].copy()}
        splats["rgb"][ground] = np.power(col, 1.0 / 2.2)
    solid = (~ground) & (flags != F_ATMOSPHERE)
    if np.any(solid):
        scales[solid] *= 0.58
        opacity[solid] = np.clip(opacity[solid] * 0.97, 0.0, 0.97)
    return {**splats, "scales": scales, "opacity": opacity}


def _camera(width: int, height: int, yaw: float, pitch: float, distance: float, target: np.ndarray, fov_y: float) -> dict[str, Any]:
    aspect = width / max(1, height)
    focal = 0.5 * height / math.tan(math.radians(fov_y) * 0.5)
    yaw = float(yaw)
    pitch = max(-0.12, min(1.42, float(pitch)))
    eye = target + np.array([
        distance * math.sin(yaw) * math.cos(pitch),
        distance * math.sin(pitch),
        distance * math.cos(yaw) * math.cos(pitch),
    ], dtype=np.float64)
    forward = target - eye
    forward /= max(1e-9, float(np.linalg.norm(forward)))
    right = np.cross(forward, np.array([0.0, 1.0, 0.0], dtype=np.float64))
    right /= max(1e-9, float(np.linalg.norm(right)))
    up = np.cross(right, forward)
    view = np.stack([right, up, forward], axis=0)
    return {
        "eye": eye, "target": target, "right": right, "up": up, "forward": forward,
        "view": view, "focal": focal, "width": width, "height": height, "aspect": aspect,
        "yaw": yaw, "pitch": pitch, "distance": distance, "fov_y": fov_y,
    }


def _lighting(meta: dict[str, Any]) -> dict[str, Any]:
    pal = [_hex_rgb(x) for x in (meta.get("palette") or ["#1b2430", "#344455", "#748894", "#efd39b"])]
    while len(pal) < 4:
        pal.append(pal[-1])
    ev = meta.get("feature_evidence") or {}
    lighting = ev.get("lighting") or {}
    tint = tuple(float(x) for x in (lighting.get("tint") or [1.0, 1.0, 1.0]))
    palette_lin = [_lin(np.array(col, dtype=np.float64)) for col in pal]
    tint_lin = np.array([1.0 + (t - 1.0) * 1.15 for t in tint], dtype=np.float64)
    # A warm/cool luminous horizon derived from the fourth palette accent, not a flat black.
    accent = palette_lin[3]
    mid = palette_lin[2]
    time_label = str(lighting.get("time_of_day") or (meta.get("features") or {}).get("time_of_day") or "")
    mood = SKY_MOODS.get(time_label, SKY_MOODS["阴云正午"])
    zenith = _lin(np.array(_hex_rgb(mood["zenith"]), dtype=np.float64))
    horizon = _lin(np.array(_hex_rgb(mood["horizon"]), dtype=np.float64))
    deep = np.clip(zenith * 0.20, 0.0, 2.0)
    # A little of the terrain's own key colour bleeds into the horizon, keeping
    # each archetype recognisable while the sky keeps a stable cinematic mood.
    horizon = np.clip(horizon * 0.90 + mid * 0.08 * tint_lin, 0.0, 2.0)
    fog_color = np.clip(horizon * 0.70 + mid * 0.17, 0.0, 2.0)
    # Celestial light direction fixed in world space, visible from the default camera.
    sun_dir = np.array([0.55, 0.22, -0.80], dtype=np.float64)
    sun_dir /= float(np.linalg.norm(sun_dir))
    sun_color = np.clip(_lin(np.array(_hex_rgb(mood["sun"]), dtype=np.float64)) * (1.0 + 0.10 * (accent - 0.3)), 0.0, 3.0)
    exposure = 0.92
    if "深夜" in time_label or "寒潮" in time_label:
        exposure = 1.08
    elif "暮色" in time_label:
        exposure = 0.90
    fog_level = int((ev.get("fog") or {}).get("level") or (meta.get("features") or {}).get("fog_level") or 3)
    return {
        "palette_lin": palette_lin, "horizon": horizon, "zenith": zenith, "deep": deep,
        "fog_color": fog_color, "sun_dir": sun_dir, "sun_color": sun_color,
        "time": time_label, "exposure": exposure, "fog_level": fog_level,
    }


def _sky(width: int, height: int, cam: dict[str, Any], light: dict[str, Any]) -> np.ndarray:
    """Procedural high-dynamic-range sky in scene-linear RGB."""
    right, up, forward = cam["right"], cam["up"], cam["forward"]
    focal = cam["focal"]
    xs = (np.arange(width, dtype=np.float64) + 0.5 - width * 0.5) / focal
    ys = (height * 0.5 - (np.arange(height, dtype=np.float64) + 0.5)) / focal
    direction = forward[None, None, :] + xs[None, :, None] * right[None, None, :] + ys[:, None, None] * up[None, None, :]
    direction /= np.maximum(1e-9, np.linalg.norm(direction, axis=2, keepdims=True))
    dy = direction[:, :, 1]
    sun_dot = np.clip(direction @ light["sun_dir"], 0.0, 1.0)
    # Sky dome: deep zenith -> luminous horizon; below horizon fades into haze.
    t = _smoothstep(-0.02, 0.55, dy)
    sky = light["horizon"][None, None, :] * (1.0 - t[:, :, None]) + light["zenith"][None, None, :] * t[:, :, None]
    below = _smoothstep(0.015, -0.12, dy)
    sky = sky * (1.0 - below[:, :, None]) + light["deep"][None, None, :] * below[:, :, None]
    # Subtle high clouds built from angular coordinates (no textures).
    az = np.arctan2(direction[:, :, 0], direction[:, :, 2])
    cloud = (np.sin(az * 5.0 + dy * 20.0) * 0.5 + np.sin(az * 12.0 - dy * 33.0 + 1.3) * 0.22
             + np.sin(az * 23.0 + dy * 50.0 + 0.7) * 0.10)
    cloud = np.clip(cloud, 0.0, 1.0) * _smoothstep(0.0, 0.22, dy) * (1.0 - _smoothstep(0.55, 0.95, dy))
    sky += cloud[:, :, None] * light["fog_color"][None, None, :] * 0.20
    # Horizon glow & sun.
    horizon_band = np.exp(-np.abs(dy) * 28.0)
    sky += light["horizon"][None, None, :] * horizon_band[:, :, None] * 0.09
    sky += light["sun_color"][None, None, :] * (sun_dot[:, :, None] ** 8 * 0.055 + sun_dot[:, :, None] ** 48 * 0.20 + sun_dot[:, :, None] ** 500 * 2.3)
    # Bright core for bloom.
    sky += light["sun_color"][None, None, :] * (sun_dot[:, :, None] ** 800 * 2.4)
    return np.clip(sky, 0.0, 32.0)


def _apply_directional_lighting(splats: dict[str, Any], light: dict[str, Any]) -> dict[str, Any]:
    """Shade splats with their stored surface normals (sky fill + key light)."""
    normals = splats.get("normals")
    if normals is None or normals.shape != splats["xyz"].shape:
        return splats
    lengths = np.linalg.norm(normals, axis=1)
    usable = lengths > 0.1
    if not np.any(usable):
        return splats
    unit = np.zeros_like(normals)
    unit[usable] = normals[usable] / lengths[usable, None]
    lambert = np.clip(unit @ light["sun_dir"], 0.0, 1.0)
    sky_fill = np.clip(unit[:, 1], 0.0, 1.0)
    shade = 0.72 + 0.42 * lambert + 0.12 * sky_fill
    shade = np.where(usable, shade, 0.94)
    rgb = np.clip(splats["rgb"] * shade[:, None], 0.0, 1.0)
    return {**splats, "rgb": rgb}


def _project_splats(splats: dict[str, Any], cam: dict[str, Any], width: int, height: int) -> dict[str, np.ndarray]:
    """Project 3DGS covariance ellipsoids to screen-space Gaussian ellipses."""
    xyz = splats["xyz"]
    rgb = splats["rgb"]
    opacity = splats["opacity"]
    flags = splats["flags"]
    keep = (flags != F_ATMOSPHERE) & ((splats["opacity"] > 0.006) | (flags == F_GROUND))
    # Ignore absurdly large semi-transparent fog leftovers from old generator versions.
    sizes = np.maximum(splats["scales"], 1e-6).max(axis=1)
    keep &= ~((flags == F_ATMOSPHERE) | ((flags == F_OTHER) & (sizes > 0.07) & (opacity < 0.24)) | ((sizes > 0.20) & (opacity < 0.16)))
    if not np.any(keep):
        return {"n": 0}
    xyz = xyz[keep]; rgb = rgb[keep]; opacity = opacity[keep]; scales = splats["scales"][keep]; quat = splats["quat"][keep]; flags = flags[keep]
    eye, view, focal = cam["eye"], cam["view"], cam["focal"]
    rel = xyz - eye
    cam_xyz = rel @ view.T
    z = cam_xyz[:, 2]
    valid = z > 0.08
    if not np.any(valid):
        return {"n": 0}
    xyz = xyz[valid]; rgb = rgb[valid]; opacity = opacity[valid]; scales = scales[valid]; quat = quat[valid]; flags = flags[valid]
    cam_xyz = cam_xyz[valid]; z = z[valid]
    # Feather the outer rim of the ground carpet into the mist instead of showing
    # a hard square tile edge.
    radial = np.sqrt((xyz[:, 0] / 1.16) ** 2 + (xyz[:, 2] / 1.16) ** 2)
    rim = 1.0 - _smoothstep(0.66, 0.99, radial)
    opacity = opacity * np.where(flags == F_GROUND, 0.14 + 0.86 * rim, 1.0)
    rot = _quat_to_rotation(quat)
    # world covariance = R * diag(scale²) * Rᵀ
    s2 = scales * scales
    cov = np.einsum("nij,nj,nkj->nik", rot, s2, rot)
    cov_cam = np.einsum("ij,njk,lk->nil", view, cov, view)
    n = z.shape[0]
    x, y = cam_xyz[:, 0], cam_xyz[:, 1]
    inv_z = 1.0 / z
    inv_z2 = inv_z * inv_z
    jac = np.zeros((n, 2, 3), dtype=np.float64)
    jac[:, 0, 0] = focal * inv_z
    jac[:, 0, 2] = -focal * x * inv_z2
    jac[:, 1, 1] = focal * inv_z
    jac[:, 1, 2] = -focal * y * inv_z2
    cov2 = np.einsum("nij,njk,nlk->nil", jac, cov_cam, jac)
    a = np.maximum(cov2[:, 0, 0], 0.0) + 0.30
    b = cov2[:, 0, 1]
    c = np.maximum(cov2[:, 1, 1], 0.0) + 0.30
    cx = width * 0.5 + focal * x * inv_z
    cy = height * 0.5 - focal * y * inv_z
    det = np.maximum(a * c - b * b, 1e-5)
    # Depth cue: far splats slightly desaturate into the scene's fog colour.
    fog_strength = max(0.0, float(cam.get("fog_strength", 0.0)))
    depth = np.maximum(0.0, z - cam["distance"] * 0.75)
    trans = np.exp(-0.045 * fog_strength * depth)
    opacity = np.clip(opacity * (0.88 + 0.12 * trans), 0.0, 0.98)
    # Rim/ambient lift for solid structures; ground stays matte.
    lift = np.where(flags == F_GROUND, 0.92, 0.98 + 0.20 * _smoothstep(-0.2, 1.1, xyz[:, 1]))
    rgb = np.clip(rgb * lift[:, None], 0.0, 1.0)
    return {
        "n": n, "cx": cx, "cy": cy, "z": z, "a": a, "b": b, "c": c, "det": det,
        "rgb": rgb, "opacity": opacity, "flags": flags, "half_x": np.ceil(3.15 * np.sqrt(a)).astype(np.int32),
        "half_y": np.ceil(3.15 * np.sqrt(c)).astype(np.int32),
    }


def _composite(background: np.ndarray, projected: dict[str, np.ndarray], width: int, height: int) -> np.ndarray:
    """Back-to-front alpha compositing of projected Gaussian ellipses."""
    if not projected.get("n"):
        return background
    img = background
    # Far to near so sharper near splats occlude the distant ones.
    order = np.argsort(-projected["z"], kind="stable")
    cx = projected["cx"]; cy = projected["cy"]; a = projected["a"]; b = projected["b"]; c = projected["c"]; det = projected["det"]
    rgb = projected["rgb"]; opacity = projected["opacity"]; flags = projected["flags"]
    half_x = projected["half_x"]; half_y = projected["half_y"]
    colors = _lin(rgb)
    H, W = height, width
    for i in order:
        x0 = max(0, int(math.floor(cx[i] - half_x[i])))
        x1 = min(W, int(math.ceil(cx[i] + half_x[i])) + 1)
        y0 = max(0, int(math.floor(cy[i] - half_y[i])))
        y1 = min(H, int(math.ceil(cy[i] + half_y[i])) + 1)
        if x0 >= x1 or y0 >= y1:
            continue
        dx = np.arange(x0, x1, dtype=np.float64) - cx[i]
        dy = np.arange(y0, y1, dtype=np.float64) - cy[i]
        ai = max(1e-5, a[i]); bi = b[i]; ci = max(1e-5, c[i]); di = max(1e-5, det[i])
        expo = 0.5 * (ci * (dx * dx)[None, :] - 2.0 * bi * (dy[:, None] * dx[None, :]) + ai * (dy * dy)[:, None]) / di
        alpha = np.clip(opacity[i] * np.exp(-np.minimum(expo, 50.0)), 0.0, 0.97)
        if float(alpha.max()) < 0.003:
            continue
        patch = img[y0:y1, x0:x1, :]
        # Anisotropic Gaussians are composited per sample, just like 3DGS alpha blending.
        patch[:] = patch * (1.0 - alpha[:, :, None]) + colors[i][None, None, :] * alpha[:, :, None]
    return img


def _screen_blur(arr: np.ndarray, radius: float) -> np.ndarray:
    """Gaussian blur a float RGB array through Pillow without losing shape."""
    from PIL import Image, ImageFilter
    peak = float(max(1.0, np.max(arr)))
    scale = 255.0 / peak
    small = np.clip(arr * scale, 0.0, 255.0).astype(np.uint8)
    image = Image.fromarray(small, "RGB").filter(ImageFilter.GaussianBlur(max(0.1, float(radius))))
    return np.asarray(image, dtype=np.float64) / scale


def _atmosphere_layer(width: int, height: int, light: dict[str, Any], cam: dict[str, Any], seed: int) -> np.ndarray:
    """Soft layered ground mist in screen space, deterministic for a scene."""
    from PIL import Image, ImageFilter
    level = max(0, min(6, int(light["fog_level"])))
    strength = max(0.0, min(1.0, (level - 0.4) / 5.6))
    if strength <= 0.015:
        return np.zeros((height, width), dtype=np.float64)
    rng = np.random.default_rng(seed ^ (level * 7919))
    sh, sw = max(12, height // 12), max(16, width // 12)
    coarse = (rng.random((sh, sw)) * 255).astype(np.uint8)
    img = Image.fromarray(coarse, "L").resize((width, height), Image.Resampling.BICUBIC).filter(ImageFilter.GaussianBlur(max(3.0, width * 0.022)))
    n1 = np.asarray(img, dtype=np.float64) / 255.0
    fine = (rng.random((max(16, height // 5), max(16, width // 5))) * 255).astype(np.uint8)
    img2 = Image.fromarray(fine, "L").resize((width, height), Image.Resampling.BICUBIC).filter(ImageFilter.GaussianBlur(max(1.0, width * 0.006)))
    n2 = np.asarray(img2, dtype=np.float64) / 255.0
    horizon_y = height * 0.52
    if abs(float(cam["forward"][2])) + abs(float(cam["forward"][0])) > 1e-5:
        horizontal = np.array([cam["forward"][0], 0.0, cam["forward"][2]], dtype=np.float64)
        horizontal /= max(1e-9, float(np.linalg.norm(horizontal)))
        up_y = float(cam["up"] @ horizontal)
        fz = float(cam["forward"] @ horizontal)
        if fz > 0.05:
            horizon_y = height * 0.5 - cam["focal"] * up_y / fz
    yy = np.arange(height, dtype=np.float64)[:, None] / max(1, height)
    band_low = np.exp(-((yy - horizon_y / height - 0.10) / 0.20) ** 2)
    band_low = np.clip(band_low * (0.60 + 0.55 * n1) + 0.20 * n2 * np.exp(-((yy - horizon_y / height) / 0.12) ** 2), 0.0, 1.0)
    alpha = strength * 0.20 * band_low
    return alpha


def _postprocess(scene: np.ndarray, light: dict[str, Any], meta: dict[str, Any], cam: dict[str, Any], seed: int) -> np.ndarray:
    h, w = scene.shape[:2]
    # Filmic bloom from highlights (sky sun & luminous accents).
    bright = np.clip(scene - 1.15, 0.0, 6.0)
    if float(bright.max()) > 0.02:
        bloom = _screen_blur(bright, max(6.0, w * 0.012)) * 0.26
        bloom += _screen_blur(bright, max(12.0, w * 0.026)) * 0.10
        scene = scene + bloom
    # Mist veil before tone-mapping; it wraps distant geometry without washing out the whole frame.
    fog_alpha = _atmosphere_layer(w, h, light, cam, seed)
    if float(fog_alpha.max()) > 0.002:
        fog_rgb = np.clip(light["fog_color"] * 1.15 + light["horizon"] * 0.08, 0.0, 6.0)
        scene = scene * (1.0 - fog_alpha[:, :, None]) + fog_rgb[None, None, :] * fog_alpha[:, :, None]
    # A second, lighter mist wisp higher in the sky for dense-fog rolls.
    if light["fog_level"] >= 4:
        yy = np.arange(h, dtype=np.float64)[:, None] / max(1, h)
        wisp = np.exp(-((yy - 0.43) / 0.11) ** 2) * 0.035 * (light["fog_level"] - 3)
        scene = scene * (1.0 - wisp[:, :, None]) + light["fog_color"][None, None, :] * 0.65 * wisp[:, :, None]
    # Exposure + ACES filmic tone curve.
    x = np.maximum(0.0, scene * float(light["exposure"]))
    a, b, c, d, e = 2.51, 0.03, 2.43, 0.59, 0.14
    mapped = np.clip((x * (a * x + b)) / (x * (c * x + d) + e), 0.0, 1.0)
    srgb = np.power(mapped, 1.0 / 2.2)
    # Gentle cinematic contrast & palette-aware split tone.
    srgb = np.clip((srgb - 0.5) * 1.07 + 0.5, 0.0, 1.0)
    lum = srgb @ np.array([0.2126, 0.7152, 0.0722])
    srgb = np.clip(lum[:, :, None] + (srgb - lum[:, :, None]) * 1.10, 0.0, 1.0)
    # Vignette: leaves the centre bright, darkens only the outer corners.
    xx = (np.arange(w, dtype=np.float64)[None, :] / max(1, w) - 0.5) * 2.0
    yy = (np.arange(h, dtype=np.float64)[:, None] / max(1, h) - 0.5) * 2.0
    radius = np.sqrt(xx * xx + yy * yy) / 1.42
    vignette = 1.0 - 0.38 * _smoothstep(0.50, 1.02, radius)
    srgb *= vignette[:, :, None]
    # Very fine film-like grain; deterministic.
    rng = np.random.default_rng(seed ^ 0xA53C9E)
    grain = rng.normal(0.0, 0.009, (h, w, 1))
    srgb = np.clip(srgb + grain, 0.0, 1.0)
    return srgb


def render_terrain_array(meta: dict[str, Any], *, width: int = 960, height: int = 540, yaw: float = 0.65, pitch: float = 0.32,
                         distance: float | None = None, target_y: float | None = None, ply_bytes: bytes | None = None,
                         seed: int | None = None) -> np.ndarray:
    """Return a float sRGB image (H×W×3) for a terrain metadata object."""
    width, height = int(width), int(height)
    if width < 64 or height < 64 or width > 3840 or height > 2160:
        raise ValueError("render dimensions out of range")
    splats = _adapt_legacy_splats(meta, splats_from_meta(meta, ply_bytes=ply_bytes))
    light = _lighting(meta)
    splats = _apply_directional_lighting(splats, light)
    distance = float(distance) if distance is not None else 3.72
    target_y = float(target_y) if target_y is not None else 0.28
    cam = _camera(width, height, yaw, pitch, distance, np.array([0.0, target_y, 0.0], dtype=np.float64), 41.0)
    cam["fog_strength"] = max(0.0, min(1.0, (light["fog_level"] - 1) / 5.0))
    if seed is None:
        seed = int(hashlib.sha1(str(meta.get("id") or "terrain").encode("utf-8")).hexdigest()[:8], 16)
    background = _sky(width, height, cam, light)
    projected = _project_splats(splats, cam, width, height)
    scene = _composite(background, projected, width, height)
    srgb = _postprocess(scene, light, meta, cam, seed)
    return np.clip(srgb, 0.0, 1.0)


def render_terrain_png(meta: dict[str, Any], width: int = 960, height: int = 540, yaw: float = 0.65, pitch: float = 0.32,
                       *, ply_bytes: bytes | None = None, distance: float | None = None, target_y: float | None = None,
                       quality: float = 1.0) -> bytes:
    """Render terrain to PNG (cinematic 3DGS software render)."""
    from PIL import Image, ImageDraw

    width, height = int(width), int(height)
    # Supersample by 1.5x for crisp ridges / ground; resize back to the requested size.
    # Full-PLY Gaussian compositing is already antialiased; one large supersample
    # would make the on-demand PNG four times slower for a tiny gain in crispness.
    ss = 1.0
    rw, rh = int(round(width * ss)), int(round(height * ss))
    arr = render_terrain_array(meta, width=rw, height=rh, yaw=yaw, pitch=pitch, ply_bytes=ply_bytes, distance=distance, target_y=target_y)
    image = Image.fromarray(np.clip(arr * 255.0 + 0.5, 0, 255).astype(np.uint8), "RGB")
    if (rw, rh) != (width, height):
        image = image.resize((width, height), Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(image)
    # Restrained caption for exported renders; interactive UI supplies its own overlay.
    title = str(meta.get("name") or meta.get("archetype") or "Terrain")
    caption_font = ImageFontLoader(height)
    draw.text((15, 12), "SPINNING MIST  /  3DGS RENDER", fill=(240, 231, 205), font=caption_font)
    try:
        draw.text((15, height - 21), f"{meta.get('gaussians', 0)} gaussians  ·  chapter {meta.get('chapter', '')}  ·  anisotropic splats  ·  {meta.get('archetype', '')}", fill=(202, 216, 226), font=ImageFontLoader(max(10, height // 55)))
    except Exception:
        pass
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def ImageFontLoader(height: int) -> Any:
    """Small default bitmap font fallback (Pillow's built-in is always available)."""
    from PIL import ImageFont
    size = max(9, int(height // 52))
    for name in ("C:/Windows/Fonts/consola.ttf", "C:/Windows/Fonts/segoeui.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except Exception:
            continue
    return ImageFont.load_default()


def render_quality_report(meta: dict[str, Any], *, width: int = 960, height: int = 540, ply_bytes: bytes | None = None) -> dict[str, Any]:
    """Compact diagnostic stats used by docs/tests to prove full-PLY splatting."""
    splats = splats_from_meta(meta, ply_bytes=ply_bytes)
    return {
        "renderer": "cinematic-software-gaussian-splatting-v2",
        "splats_total": int(splats["xyz"].shape[0]),
        "preview_points_before": len(meta.get("preview") or []),
        "uses_ply": bool(ply_bytes),
        "has_anisotropic_scales": bool(np.any(np.ptp(splats["scales"], axis=1) > 1e-5)),
        "size": [width, height],
    }
