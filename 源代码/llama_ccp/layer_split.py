"""Automatic local layer splitting for the short-drama Jianying pipeline.

This is an in-app feature, not a manual prep step.  The selected frame for each
shot is passed through the locally vendored RMBG-1.4 background matting model
(plain PyTorch, no cloud calls), then a soft alpha foreground, an inpainted /
defocused background plate, and reusable mist/dust/vignette PNGs are written
under ``comic/episodes/<id>/layers``.  The five-track Jianying exporter consumes
the resulting ``episode["layers"]`` directly.
"""
from __future__ import annotations

import importlib
import os
import sys
import time
from collections import deque
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter


class LayerSplitError(RuntimeError):
    pass


_MODEL_CACHE: dict[str, Any] = {}
_SEG_CACHE: dict[str, Any] = {"loaded": False, "model": None, "error": ""}
ATMOSPHERE_FILES = {"mist": "atmosphere-mist.png", "dust": "atmosphere-dust.png", "vignette": "atmosphere-vignette.png"}


def _model_dir() -> Path:
    override = os.environ.get("SPINNINGMIST_RMBG_MODEL")
    if override:
        return Path(override).expanduser()
    bases = [Path(__file__).resolve().parent.parent]
    meipass = getattr(sys, "_MEIPASS", "")
    if meipass:
        bases.insert(0, Path(meipass))
    for base in bases:
        candidate = base / "models" / "rmbg-1.4"
        if (candidate / "model.safetensors").is_file():
            return candidate
    raise LayerSplitError("自动拆层模型文件缺失：models/rmbg-1.4/model.safetensors")


def _import_torch():
    """Import torch from the local Python installation (kept out of the exe bundle)."""
    try:
        return importlib.import_module("torch")
    except Exception:
        pass
    candidates: list[Path] = []
    override = os.environ.get("SPINNINGMIST_PYTHON_SITE")
    if override:
        candidates.append(Path(override).expanduser())
    for base in (Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Python",
                 Path(os.environ.get("PROGRAMFILES", "")) / "Python",
                 Path.home() / "AppData" / "Local" / "Programs" / "Python"):
        try:
            candidates.extend(p / "Lib" / "site-packages" for p in base.glob("Python3*"))
        except OSError:
            pass
    added = False
    for candidate in candidates:
        if not candidate.is_dir():
            continue
        # In the frozen one-file backend PyInstaller only bundles modules that
        # were statically discovered.  torch is a lazy/system dependency here,
        # so expose its matching stdlib + DLL folders as well (same Python 3.13).
        for extra in (candidate, candidate.parent, candidate.parent.parent / "DLLs"):
            if extra.is_dir() and str(extra) not in sys.path:
                sys.path.append(str(extra)); added = True
    if added:
        importlib.invalidate_caches()
    try:
        return importlib.import_module("torch")
    except Exception as exc:
        raise LayerSplitError(f"自动拆层需要本机 Python 的 torch 运行时：{type(exc).__name__}: {exc}") from exc


def _load_model():
    key = str(_model_dir().resolve())
    cached = _MODEL_CACHE.get(key)
    if cached is not None:
        return cached
    torch = _import_torch()
    try:
        from safetensors.torch import load_file
        from .rmbg_model import BriaRMBG
    except Exception as exc:
        raise LayerSplitError(f"自动拆层模型组件不可用：{type(exc).__name__}: {exc}") from exc
    model = BriaRMBG()
    try:
        state = load_file(str(Path(key) / "model.safetensors"))
        model.load_state_dict(state, strict=True)
    except Exception as exc:
        raise LayerSplitError(f"自动拆层模型权重加载失败：{type(exc).__name__}: {exc}") from exc
    model.eval()
    _MODEL_CACHE[key] = (model, torch)
    return model, torch


def _load_segformer():
    """Optional coarse person mask that completes RMBG (apron, robe etc.)."""
    if _SEG_CACHE.get("loaded"):
        return _SEG_CACHE.get("model")
    _SEG_CACHE["loaded"] = True
    seg_dir = _model_dir().parent / "segformer-b0"
    if not (seg_dir / "config.json").is_file() or not (seg_dir / "model.safetensors").is_file():
        _SEG_CACHE["error"] = f"model files missing: {seg_dir}"
        return None
    try:
        _import_torch()
        from transformers import SegformerForSemanticSegmentation
        model = SegformerForSemanticSegmentation.from_pretrained(str(seg_dir), local_files_only=True)
        model.eval()
        _SEG_CACHE["model"] = model
    except Exception as exc:
        _SEG_CACHE["model"] = None
        _SEG_CACHE["error"] = f"{type(exc).__name__}: {exc}"
    return _SEG_CACHE.get("model")


def _person_probability(image: Image.Image, torch) -> np.ndarray | None:
    model = _load_segformer()
    if model is None:
        return None
    try:
        arr = np.asarray(image.resize((512, 512), Image.Resampling.BILINEAR), dtype=np.float32) / 255.0
        arr = (arr - np.array([0.485, 0.456, 0.406], np.float32)) / np.array([0.229, 0.224, 0.225], np.float32)
        x = torch.from_numpy(arr).permute(2, 0, 1).unsqueeze(0).contiguous()
        with torch.inference_mode():
            logits = model(pixel_values=x).logits
            probs = torch.nn.functional.interpolate(logits, size=(512, 512), mode="bilinear", align_corners=False).softmax(dim=1)
            return probs[0, 12].detach().float().cpu().numpy()  # ADE20K class 12 = person
    except Exception:
        return None


def _selected_image(project_dir: Path, episode: dict[str, Any], shot: dict[str, Any]) -> Path:
    sid = str(shot.get("id") or "")
    entry = (episode.get("generated_images") or {}).get(sid) or {}
    candidates = [x for x in (entry.get("clean_images") or []) if isinstance(x, dict) and x.get("path")]
    if not candidates:
        candidates = [x for x in (entry.get("images") or []) if isinstance(x, dict) and x.get("path")]
    if not candidates:
        raise LayerSplitError(f"{sid} 还没有主图，无法自动拆层")
    selections = (episode.get("gallery") or {}).get("selections") or {}
    try:
        index = int(selections.get(sid, 0) or 0)
    except (TypeError, ValueError):
        index = 0
    path = project_dir / candidates[min(max(0, index), len(candidates) - 1)]["path"]
    if not path.is_file():
        raise LayerSplitError(f"{sid} 的主图文件不存在：{path}")
    return path


def _keep_big_components(binary: np.ndarray, min_area: int) -> np.ndarray:
    """4-neighbour component filter + hole filling, small enough for a hand-written BFS."""
    h, w = binary.shape
    visited = np.zeros((h, w), dtype=bool)
    kept = np.zeros((h, w), dtype=bool)
    for sy, sx in zip(*np.nonzero(binary)):
        if visited[sy, sx]:
            continue
        queue = deque([(int(sy), int(sx))]); visited[sy, sx] = True; comp = []
        while queue:
            y, x = queue.popleft(); comp.append((y, x))
            if y and binary[y - 1, x] and not visited[y - 1, x]: visited[y - 1, x] = True; queue.append((y - 1, x))
            if y + 1 < h and binary[y + 1, x] and not visited[y + 1, x]: visited[y + 1, x] = True; queue.append((y + 1, x))
            if x and binary[y, x - 1] and not visited[y, x - 1]: visited[y, x - 1] = True; queue.append((y, x - 1))
            if x + 1 < w and binary[y, x + 1] and not visited[y, x + 1]: visited[y, x + 1] = True; queue.append((y, x + 1))
        if len(comp) >= min_area:
            for y, x in comp: kept[y, x] = True
    if not kept.any():
        kept = binary.copy()
    # Fill enclosed holes: flood the outside from the frame border, invert that.
    outside = np.zeros((h, w), dtype=bool); queue = deque()
    for y in range(h):
        for x in (0, w - 1):
            if not kept[y, x] and not outside[y, x]: outside[y, x] = True; queue.append((y, x))
    for x in range(w):
        for y in (0, h - 1):
            if not kept[y, x] and not outside[y, x]: outside[y, x] = True; queue.append((y, x))
    while queue:
        y, x = queue.popleft()
        for yy, xx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
            if 0 <= yy < h and 0 <= xx < w and not kept[yy, xx] and not outside[yy, xx]:
                outside[yy, xx] = True; queue.append((yy, xx))
    return kept | (~kept & ~outside)


def _alpha_from_probability(prob: np.ndarray, size: tuple[int, int], person_prob: np.ndarray | None = None) -> Image.Image:
    """Combine fine RMBG edges with SegFormer person regions, then clean/feather alpha."""
    sw = sh = 320
    small = Image.fromarray(np.uint8(np.clip(prob, 0, 1) * 255)).resize((sw, sh), Image.Resampling.BILINEAR)
    binary = (np.asarray(small, dtype=np.float32) / 255.0) > 0.5
    if person_prob is not None:
        pp = np.asarray(Image.fromarray(np.uint8(np.clip(person_prob, 0, 1) * 255)).resize((sw, sh), Image.Resampling.BILINEAR), dtype=np.float32) / 255.0
        person_mask = pp > 0.3
        # RMBG supplies hair/hat/broom detail; person adds robe/apron regions it
        # dropped.  On very wide shots (tiny figures among trees) RMBG can paint
        # the whole forest as foreground; in that case trust person-only.
        if binary.mean() > max(0.25, float(person_mask.mean()) * 2.8):
            binary = person_mask
        else:
            binary = binary | person_mask
    binary = np.asarray(Image.fromarray(np.uint8(binary) * 255).filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.MinFilter(5))) > 127
    binary = _keep_big_components(binary, max(48, int(binary.size * 0.0008)))
    alpha = Image.fromarray(np.uint8(binary) * 255).resize(size, Image.Resampling.BICUBIC)
    alpha = alpha.filter(ImageFilter.GaussianBlur(1.35))
    return alpha


def _build_plate(image: Image.Image, alpha: Image.Image) -> tuple[Image.Image, Image.Image]:
    """Return (background plate, RGBA actors layer) from the image + soft alpha."""
    w, h = image.size
    sw, sh = 288, 512
    small = np.asarray(image.resize((sw, sh), Image.Resampling.BILINEAR), dtype=np.float32) / 255.0
    sa = np.asarray(alpha.resize((sw, sh), Image.Resampling.BILINEAR), dtype=np.float32) / 255.0
    keep = np.clip(1.0 - sa, 0.0, 1.0)
    # Normalized convolution fills the subject area from surrounding background.
    den = np.asarray(Image.fromarray(np.uint8(keep * 255)).filter(ImageFilter.GaussianBlur(36)), dtype=np.float32) / 255.0
    fill = np.zeros_like(small)
    for c in range(3):
        num = np.asarray(Image.fromarray(np.uint8(np.clip(small[:, :, c] * keep, 0, 1) * 255)).filter(ImageFilter.GaussianBlur(36)), dtype=np.float32) / 255.0
        fill[:, :, c] = num / np.maximum(den, 0.018)
    fill = np.clip(fill, 0, 1)
    blended = small * keep[:, :, None] + fill * (1.0 - keep[:, :, None])
    plate = Image.fromarray(np.uint8(np.clip(blended, 0, 1) * 255)).resize((w, h), Image.Resampling.BICUBIC).filter(ImageFilter.GaussianBlur(4.5))
    rgba = np.dstack([np.asarray(image.convert("RGB"), dtype=np.uint8), np.asarray(alpha, dtype=np.uint8)])
    actors = Image.fromarray(rgba, "RGBA")
    return plate, actors


def _write_atmosphere(layer_dir: Path) -> dict[str, str]:
    w, h = 1080, 1920
    rng = np.random.default_rng(20261227)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    # Soft low-frequency mist: two octaves of smooth noise, horizontally stretched.
    n1 = np.asarray(Image.fromarray(np.uint8(rng.random((36, 64)) * 255)).resize((w, h), Image.Resampling.BICUBIC), dtype=np.float32) / 255.0
    n2 = np.asarray(Image.fromarray(np.uint8(rng.random((18, 32)) * 255)).resize((w, h), Image.Resampling.BICUBIC), dtype=np.float32) / 255.0
    band = np.exp(-((yy / h - 0.48) / 0.34) ** 2)
    mist_a = np.clip((n1 * 0.65 + n2 * 0.35 - 0.30) * 1.7, 0, 1) * band * 0.22
    mist = Image.fromarray(np.dstack([np.full((h, w), 232, np.uint8), np.full((h, w), 247, np.uint8), np.full((h, w), 255, np.uint8), np.uint8(mist_a * 255)]), "RGBA")
    dust = Image.new("RGBA", (w, h), (0, 0, 0, 0)); draw = ImageDraw.Draw(dust)
    for _ in range(170):
        cx = int(rng.integers(0, w)); cy = int(rng.integers(0, h)); r = int(rng.integers(1, 4))
        alpha = int(rng.integers(28, 125)); color = (238, 247, 255, alpha)
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=color)
    # Dark radial vignette; alpha grows toward edges.
    rr = ((xx / w - 0.5) * 2) ** 2 + ((yy / h - 0.5) * 2) ** 2
    vig_a = np.clip((rr - 0.52) / 0.9, 0, 1) ** 1.6 * 0.46
    vig = Image.fromarray(np.dstack([np.zeros((h, w), np.uint8), np.zeros((h, w), np.uint8), np.zeros((h, w), np.uint8), np.uint8(vig_a * 255)]), "RGBA")
    result: dict[str, str] = {}
    for name, im in (("mist", mist), ("dust", dust), ("vignette", vig)):
        filename = ATMOSPHERE_FILES[name]; path = layer_dir / filename
        im.save(path, optimize=False)
        result[name] = path.as_posix()
    return result


def layers_ready(project_dir: Path, episode: dict[str, Any]) -> bool:
    shots = episode.get("layers", {}).get("shots") if isinstance(episode.get("layers"), dict) else {}
    atmosphere = episode.get("layers", {}).get("atmosphere") if isinstance(episode.get("layers"), dict) else {}
    if not isinstance(shots, dict) or not isinstance(atmosphere, dict):
        return False
    for shot in (episode.get("storyboard") or {}).get("shots") or []:
        sid = str(shot.get("id") or ""); rec = shots.get(sid) or {}
        if not rec or not all(rec.get(k) and (project_dir / str(rec[k])).is_file() for k in ("plate", "actors")):
            return False
    if not all(atmosphere.get(k) and (project_dir / str(atmosphere[k])).is_file() for k in ATMOSPHERE_FILES):
        return False
    return bool(shots)


def split_episode(project_dir: Path, episode: dict[str, Any], *, force: bool = False, progress=None) -> dict[str, Any]:
    """Generate real RGBA actors, an inpainted plate per shot and atmosphere layers."""
    from . import comic

    project_dir = Path(project_dir).resolve()
    shots = (episode.get("storyboard") or {}).get("shots") or []
    if not shots:
        raise LayerSplitError("还没有分镜，无法自动拆层")
    episode_id = str(episode.get("id") or "")
    if not episode_id:
        raise LayerSplitError("剧集缺少 id，无法自动拆层")
    layer_dir = project_dir / "comic" / "episodes" / episode_id / "layers"
    layer_dir.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    previous = episode.get("layers") if isinstance(episode.get("layers"), dict) else {}
    old_shots = previous.get("shots") if isinstance(previous.get("shots"), dict) else {}
    new_shots: dict[str, dict[str, Any]] = {}
    todo: list[tuple[dict[str, Any], Path, str]] = []
    for shot in shots:
        sid = str(shot.get("id") or ""); source = _selected_image(project_dir, episode, shot)
        rel_source = source.relative_to(project_dir).as_posix()
        stat = source.stat()
        old = old_shots.get(sid) or {}
        cached = (not force and old.get("source") == rel_source and int(old.get("source_mtime_ns") or 0) == stat.st_mtime_ns
                  and int(old.get("source_size") or 0) == stat.st_size and old.get("plate") and old.get("actors")
                  and (project_dir / str(old["plate"])).is_file() and (project_dir / str(old["actors"])).is_file())
        if cached:
            new_shots[sid] = dict(old)
        else:
            todo.append((shot, source, rel_source))

    atmosphere = previous.get("atmosphere") if isinstance(previous.get("atmosphere"), dict) else {}
    if force or not all(atmosphere.get(k) and (project_dir / str(atmosphere[k])).is_file() for k in ATMOSPHERE_FILES):
        atmosphere = _write_atmosphere(layer_dir)
        atmosphere = {k: Path(project_dir / str(v)).relative_to(project_dir).as_posix() if Path(str(v)).is_absolute() else str(v) for k, v in atmosphere.items()}
    else:
        atmosphere = {k: str(atmosphere[k]) for k in ATMOSPHERE_FILES}

    if todo:
        model, torch = _load_model()
        for index, (shot, source, rel_source) in enumerate(todo):
            sid = str(shot.get("id") or "")
            if progress: progress({"done": index, "total": len(todo), "shot": sid, "stage": "infer"})
            image = Image.open(source).convert("RGB")
            small = image.resize((1024, 1024), Image.Resampling.BILINEAR)
            x = torch.from_numpy(np.asarray(small, dtype=np.float32) / 255.0).permute(2, 0, 1).unsqueeze(0).contiguous()
            with torch.inference_mode():
                out = model(x)
            # The first side head is full-resolution and retains the complete
            # costume/broom silhouette; later heads are coarse auxiliary masks.
            prob = out[0][0].detach().float().cpu().squeeze().numpy()
            person_prob = _person_probability(image, torch)
            alpha = _alpha_from_probability(prob, image.size, person_prob)
            plate, actors = _build_plate(image, alpha)
            plate_name = f"{sid}-plate.jpg"; actors_name = f"{sid}-actors.png"
            plate_path = layer_dir / plate_name; actors_path = layer_dir / actors_name
            plate.save(plate_path, quality=90, subsampling=1)
            actors.save(actors_path, optimize=False)
            stat = source.stat()
            new_shots[sid] = {"plate": (layer_dir / plate_name).relative_to(project_dir).as_posix(),
                              "actors": (layer_dir / actors_name).relative_to(project_dir).as_posix(),
                              "source": rel_source, "source_mtime_ns": stat.st_mtime_ns, "source_size": stat.st_size,
                              "alpha_coverage": round(float((np.asarray(alpha, dtype=np.float32) / 255.0 > 0.5).mean()), 4)}
            if progress: progress({"done": index + 1, "total": len(todo), "shot": sid, "stage": "done"})

    layers = {"engine": "RMBG-1.4 local matting + inpainted plate + procedural atmosphere",
              "version": 2, "shots": {str(s.get("id")): new_shots[str(s.get("id"))] for s in shots if str(s.get("id")) in new_shots},
              "atmosphere": atmosphere, "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
              "seconds": round(time.monotonic() - started, 1)}
    episode["layers"] = layers
    comic.save_episode(project_dir, episode)
    return {"ok": True, "shots": len(layers["shots"]), "generated": len(todo), "seconds": layers["seconds"], "engine": layers["engine"],
            "segformer_available": _SEG_CACHE.get("model") is not None, "segformer_error": _SEG_CACHE.get("error") or ""}


def ensure_layers(project_dir: Path, episode: dict[str, Any], *, force: bool = False) -> dict[str, Any]:
    """Used by the export endpoint: split only cache-miss shots, never ask the user."""
    return split_episode(project_dir, episode, force=force)
