"""Local, self-hosted removal of Yuanbao's bottom-right generated-image mark.

No network call and no third-party service is used. The raw generated image is
preserved; a repaired copy is written under images/clean/. OpenCV Telea
inpainting is used when available, with a NumPy/SciPy diffusion fallback.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image


def _mask(rgb: np.ndarray) -> np.ndarray:
    h, w = rgb.shape[:2]
    x0, x1 = max(0, w - 145), max(0, w - 6)
    y0, y1 = max(0, h - 112), max(0, h - 10)
    roi = rgb[y0:y1, x0:x1].astype(np.int16)
    mn = roi.min(axis=2); sat = roi.max(axis=2) - mn
    core = (mn > 170) & (sat < 62)
    # Keep actual glyph-sized components; discard isolated bright specks.
    # Remove isolated bright pixels using a 3x3 neighbor count (pure NumPy).
    padded = np.pad(core.astype(np.uint8), 1)
    neighbors = sum(padded[dy:dy + core.shape[0], dx:dx + core.shape[1]] for dy in range(3) for dx in range(3))
    cleaned = core & (neighbors >= 3)
    if int(cleaned.sum()) < 80:
        return np.zeros((h, w), dtype=np.uint8)
    # Include anti-aliased outline and slightly bright edge pixels.
    full = np.zeros((h, w), dtype=bool); full[y0:y1, x0:x1] = cleaned
    for _ in range(2):
        p = np.pad(full.astype(np.uint8), 1)
        full = sum(p[dy:dy + h, dx:dx + w] for dy in range(3) for dx in range(3)) > 0
    return full.astype(np.uint8) * 255


def _fallback(rgb: np.ndarray, mask: np.ndarray) -> np.ndarray:
    ys, xs = np.where(mask > 0)
    if len(xs) == 0: return rgb.copy()
    y0, y1 = max(0, int(ys.min()) - 12), min(rgb.shape[0], int(ys.max()) + 13)
    x0, x1 = max(0, int(xs.min()) - 12), min(rgb.shape[1], int(xs.max()) + 13)
    work = rgb[y0:y1, x0:x1].astype(np.float32).copy()
    unknown = mask[y0:y1, x0:x1] > 0
    # Initialize with a local mean of known pixels, then diffuse.
    known_mean = work[~unknown].mean(axis=0)
    for c in range(3):
        work[:, :, c][unknown] = known_mean[c]
    for _ in range(600):
        pad = np.pad(work, ((1, 1), (1, 1), (0, 0)), mode="edge")
        average = (pad[:-2, 1:-1] + pad[2:, 1:-1] + pad[1:-1, :-2] + pad[1:-1, 2:]) * .25
        work[unknown] = average[unknown]
    result = rgb.copy(); result[y0:y1, x0:x1] = np.clip(work, 0, 255).astype(np.uint8)
    return result


def clean_image(source: Path, destination: Path) -> dict[str, Any]:
    source = Path(source); destination = Path(destination)
    with Image.open(source) as im:
        mode = im.mode; rgb = np.array(im.convert("RGB"))
    mask = _mask(rgb)
    if mask.any():
        cleaned = _fallback(rgb, mask); method = "numpy-diffusion"
    else:
        cleaned = rgb; method = "none-no-watermark-detected"
    destination.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(cleaned).save(destination, format="PNG")
    return {"source": str(source), "output": str(destination), "mask_pixels": int((mask > 0).sum()), "method": method}


def clean_episode(project_dir: Path) -> dict[str, Any]:
    from . import comic
    project_dir = Path(project_dir); ep = comic.load_episode(project_dir)
    if not ep: return {"ok": False, "error": "没有剧集"}
    image_dir = project_dir / "comic" / "episodes" / ep["id"] / "images"
    results = []; total = 0
    for shot_id, entry in (ep.get("generated_images") or {}).items():
        cleaned_entries = []
        for idx, item in enumerate(entry.get("images") or [], 1):
            raw = Path(item["path"] if isinstance(item, dict) else item)
            dest = image_dir / "clean" / f"{shot_id}-clean-{idx}.png"
            info = clean_image(raw, dest)
            with Image.open(dest) as im: width, height = im.size
            cleaned_entries.append({"path": str(dest), "width": width, "height": height, "bytes": dest.stat().st_size, "method": info["method"], "mask_pixels": info["mask_pixels"]})
            results.append({"shot_id": shot_id, **info}); total += 1
        entry["clean_images"] = cleaned_entries
    comic.save_episode(project_dir, ep)
    return {"ok": True, "episode_id": ep["id"], "count": total, "results": results}


def main():
    import sys
    if len(sys.argv) < 2:
        print("用法: python -m llama_ccp.watermark clean <作品目录> | clean-image <输入> <输出>"); return
    command = sys.argv[1]
    if command == "clean-image" and len(sys.argv) == 4:
        print(clean_image(Path(sys.argv[2]), Path(sys.argv[3])))
    elif command == "clean" and len(sys.argv) == 3:
        print(clean_episode(Path(sys.argv[2])))
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
