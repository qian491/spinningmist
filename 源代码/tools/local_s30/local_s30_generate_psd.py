"""Local 30-step See-through -> semantic PSD for Spinning Mist (Adreno DirectML).

This orchestrates the already-validated local tools:
  body 30-step checkpoints (dml_gguf_runner.py)
  -> split f32 no-tiling VAE + CPU 8-aug TransparentVAE decode
  -> official head crop
  -> head 30-step checkpoints (head_pass_runner.py)
  -> head decode
  -> layer assembly + v2 quality profile -> PSD

Run this script with the DirectML venv python. It invokes memory-guarded
subprocesses for each step/frame and is resumable by existing checkpoint files.
"""
from __future__ import annotations

import argparse
import gc
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent
COMMON = TOOLS / "local_st_gguf_dml" / "common"
VENV_PY = TOOLS / "directml_venv" / "Scripts" / "python.exe"
GGUF = TOOLS / "seethrough_gguf" / "layerdiff3d-Q5_1.gguf"
DENSE_CACHE = TOOLS / "dense_weight_cache" / "layerdiff"
MIN_AVAIL = "1.56"

if str(COMMON) not in sys.path:
    sys.path.insert(0, str(COMMON))

GUARD_BASE = [str(VENV_PY), str(TOOLS / "mem_guard_run.py"), "--min-available-gb", MIN_AVAIL, "--poll-seconds", "0.05", "--"]


def log(msg: str) -> None:
    print(time.strftime("[%H:%M:%S] ") + msg, flush=True)


def run_logged(cmd: list[str], log_path: Path, env: dict[str, str]) -> int:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("ab") as f:
        f.write(("\nCMD: " + " ".join(cmd) + "\n").encode("utf-8", "replace")); f.flush()
        rc = subprocess.call(cmd, stdout=f, stderr=subprocess.STDOUT, env=env)
    return rc


def base_env(work: Path) -> dict[str, str]:
    env = os.environ.copy()
    env.update({
        "PYTHONUTF8": "1", "ST_TRIM_WS": "1", "ST_TRIM_ONLOAD": "1",
        "ST_QUANT_GROUP_OFFLOAD": "1", "ST_SKIP_TRANSVAE": "1", "ST_MMAP_WEIGHTS": "1",
        "ST_WEIGHT_CACHE_MB": "0", "ST_TRIM_EACH_QUANT": "1", "ST_TRIM_EACH_QUANT_EVERY": "1",
        "ST_DENSE_WEIGHT_CACHE_DIR": str(DENSE_CACHE),
        "ST_STEP_CHECKPOINT_DIR": str(work / "body_steps"),
    })
    for k in ("ST_MEMLOG", "ST_SCHEDULER_ALGORITHM", "ST_SAVE_LATENTS", "ST_SAVE_X0", "ST_RESUME_STEP"):
        env.pop(k, None)
    return env


def choose_weight_cache_mb() -> str:
    """Use the 72MiB weight cache only when RAM headroom can afford it.

    A/B: Marisa body step5 with cache0 ~345s; same step cache72 ~108s at
    after-load available 6.39GiB. With the app window open, after-load was
    4.69GiB and cache72 hit 1.50GiB before the 1.56GiB guard, so stay at 0.
    """
    override = os.environ.get("SPINNINGMIST_S30_WEIGHT_CACHE_MB")
    if override is not None:
        return override
    try:
        import psutil
        avail = psutil.virtual_memory().available
    except Exception:
        return "0"
    return "72" if avail >= 7.0 * 1024 ** 3 else "0"


def ensure_body(source: str, work: Path, steps: int, resolution: int, force: bool) -> tuple[Path, Path]:
    body_dir = work / "body_out"
    ckpt = work / "body_steps"; ckpt.mkdir(parents=True, exist_ok=True)
    body_dir.mkdir(parents=True, exist_ok=True)
    x0 = work / "body_x0.pt"; latent = work / "body_latent.pt"
    env = base_env(work); env["ST_STOP_AFTER_BODY"] = "1"
    for i in range(steps):
        if i < steps - 1:
            target = ckpt / f"step_{i+1:04d}.pt"; last = False
        else:
            target = x0; last = True
        if not force and target.is_file() and (not last or latent.is_file()):
            continue
        e = dict(env); e["ST_RESUME_STEP"] = str(i)
        e["ST_WEIGHT_CACHE_MB"] = choose_weight_cache_mb()
        if last:
            e["ST_SAVE_LATENTS"] = str(latent); e["ST_SAVE_X0"] = str(x0)
        cmd = GUARD_BASE + [str(VENV_PY), str(TOOLS / "dml_gguf_runner.py"),
            "--srcp", source, "--save-dir", str(body_dir),
            "--resolution", str(resolution), "--depth-resolution", str(resolution),
            "--steps", str(steps), "--depth-steps", "1", "--temporal-token-chunk", "0",
            "--feed-forward-chunk", "1", "--spatial-frame-chunk", "1", "--no-spill-frame-residuals"]
        log(f"body step {i} -> {i+1}/{steps} (weight_cache_mb={e['ST_WEIGHT_CACHE_MB']})")
        rc = run_logged(cmd, work / "logs" / f"body_{i:02d}.log", e)
        if not target.is_file() and e["ST_WEIGHT_CACHE_MB"] != "0":
            log(f"body step {i} cache={e['ST_WEIGHT_CACHE_MB']} failed; retry same step with cache0")
            e2 = dict(e); e2["ST_WEIGHT_CACHE_MB"] = "0"
            rc = run_logged(cmd, work / "logs" / f"body_{i:02d}.log", e2)
        if not target.is_file():
            raise RuntimeError(f"body step {i} failed (exit {rc}) without checkpoint; see {work/'logs'/f'body_{i:02d}.log'}")
    if not x0.is_file() or not latent.is_file():
        raise RuntimeError("body x0/latent missing after 30 steps")
    return x0, work / "body_out"


def decode_split(latent: Path, work: Path, tag: str, frames: int, force: bool) -> Path:
    out = work / f"{tag}_decode"; out.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update({"PYTHONUTF8": "1", "OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1", "NUMEXPR_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1"})
    for i in range(frames):
        pre = out / f"frame_{i:02d}"
        rgba = Path(str(pre) + "_rgba.png")
        if not force and rgba.is_file(): continue
        cmds = [
            ["vae", "--latent", str(latent), "--frame", str(i), "--pixel", str(pre) + "_pixel_f32.pt", "--rgb-png", str(pre) + "_rgb.png"],
            ["rgba", "--latent", str(latent), "--frame", str(i), "--pixel", str(pre) + "_pixel_f32.pt",
        "--rgba-png", str(rgba), "--alpha-png", str(pre) + "_alpha.png", "--vis-png", str(pre) + "_vis.png", "--threads", "2"],
        ]
        for k, a in enumerate(cmds):
            cmd = GUARD_BASE + [str(VENV_PY), str(TOOLS / "decode_x0_f32_split_notile.py")] + a
            log(f"{tag} decode frame {i}/{frames} stage {k}")
            rc = run_logged(cmd, work / "logs" / f"{tag}_decode_{i:02d}_{k}.log", env)
            if rc != 0:
                raise RuntimeError(f"{tag} decode frame {i} stage {k} failed exit {rc}")
    return out


def make_head_crop(source: str, body_dec: Path, work: Path, resolution: int) -> tuple[Path, dict]:
    import numpy as np, cv2
    from PIL import Image
    from utils.cv import center_square_pad_resize
    out = work / "head_input"; out.mkdir(parents=True, exist_ok=True)
    input_img = np.array(Image.open(source).convert("RGBA"))
    fullpage, pad_size, pad_pos = center_square_pad_resize(input_img, resolution, return_pad_info=True)
    scale = pad_size[0] / resolution
    head = np.array(Image.open(body_dec / "frame_02_rgba.png").convert("RGBA"))
    hx0, hy0, hw, hh = cv2.boundingRect(cv2.findNonZero((head[..., -1] > 15).astype(np.uint8)))
    hx = int(hx0 * scale) - pad_pos[0]; hy = int(hy0 * scale) - pad_pos[1]
    hw = int(hw * scale); hh = int(hh * scale)
    x, y, w, h = hx, hy, hw, hh; ih0, iw0 = input_img.shape[:2]
    x1, y1, x2, y2 = x, y, x + w, y + h
    if w < iw0 // 2:
        px = min(iw0 - x - w, x, w // 5); x1 = min(max(x - px, 0), iw0); x2 = min(max(x + w + px, 0), iw0)
    if h < ih0 // 2:
        py = min(ih0 - y - h, y, h // 5); y2 = min(max(y + h + py, 0), ih0); y1 = min(max(y - py, 0), ih0)
    input_head = input_img[y1:y2, x1:x2]
    hx1 = int(x1 / scale + pad_pos[0] / scale); hy1 = int(y1 / scale + pad_pos[1] / scale)
    ih, iw = input_head.shape[:2]
    input_head2, pad_size2, pad_pos2 = center_square_pad_resize(input_head, resolution, return_pad_info=True)
    Image.fromarray(input_head2).save(out / "src_head.png")
    # crop_xyxy_orig is in 512-body-canvas coordinates (matching the existing inference_utils metadata).
    meta = {"scale": float(scale), "head_pad_pos": [int(pad_pos2[0]), int(pad_pos2[1])],
            "head_pad_size": [int(pad_size2[0]), int(pad_size2[1])],
            "crop_xyxy_orig": [int(hx1), int(hy1), int(x2 / scale + pad_pos[0] / scale), int(y2 / scale + pad_pos[1] / scale)],
            "crop_hw": [int(iw), int(ih)], "bbox_xywh_512": [int(hx0), int(hy0), int(hw), int(hh)]}
    (out / "crop_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return out / "src_head.png", meta


def ensure_head(head_src: Path, work: Path, steps: int, force: bool) -> Path:
    ckpt = work / "head_steps"; ckpt.mkdir(parents=True, exist_ok=True)
    x0 = work / "head_x0.pt"; latent = work / "head_latent.pt"
    env = base_env(work); env["ST_STEP_CHECKPOINT_DIR"] = str(ckpt)
    for i in range(steps):
        target = (ckpt / f"step_{i+1:04d}.pt") if i < steps - 1 else x0
        if not force and target.is_file() and (i < steps - 1 or latent.is_file()): continue
        e = dict(env); e["ST_RESUME_STEP"] = str(i)
        e["ST_WEIGHT_CACHE_MB"] = choose_weight_cache_mb()
        if i == steps - 1:
            e["ST_SAVE_LATENTS"] = str(latent); e["ST_SAVE_X0"] = str(x0)
        cmd = GUARD_BASE + [str(VENV_PY), str(TOOLS / "head_pass_runner.py"), "--steps", str(steps), "--head-src", str(head_src)]
        log(f"head step {i} -> {i+1}/{steps} (weight_cache_mb={e['ST_WEIGHT_CACHE_MB']})")
        rc = run_logged(cmd, work / "logs" / f"head_{i:02d}.log", e)
        if not target.is_file() and e["ST_WEIGHT_CACHE_MB"] != "0":
            log(f"head step {i} cache={e['ST_WEIGHT_CACHE_MB']} failed; retry same step with cache0")
            e2 = dict(e); e2["ST_WEIGHT_CACHE_MB"] = "0"
            rc = run_logged(cmd, work / "logs" / f"head_{i:02d}.log", e2)
        if not target.is_file():
            raise RuntimeError(f"head step {i} failed (exit {rc}) without checkpoint; see {work/'logs'/f'head_{i:02d}.log'}")
    return x0


def repair_headwear(source512: Path, headwear: Image.Image, bbox: list[int]):
    """Heuristic v2 profile: recover a beret/hood from the source using a dark-purple connected region
    that overlaps the generated headwear layer. Returns repaired RGBA image, or the original."""
    import numpy as np, cv2
    from PIL import Image
    src = np.array(Image.open(source512).convert("RGB"))
    hsv = cv2.cvtColor(src, cv2.COLOR_RGB2HSV)
    hw = np.array(headwear)
    cur = hw[..., 3] > 128
    x0, y0, x1, y1 = bbox
    w, h = x1 - x0, y1 - y0
    rx0 = max(0, x0 - max(25, int(w * 0.8))); rx1 = min(512, x1 + max(25, int(w * 0.8)))
    ry0 = max(0, y0 - max(30, int(h * 1.5))); ry1 = min(512, y1 + max(25, int(h * 0.5)))
    roi = np.zeros((512, 512), np.uint8); roi[ry0:ry1, rx0:rx1] = 1
    # Tuned for the dark lavender beret. If no confident connected region is
    # found, leave the raw headwear untouched (never damage an arbitrary hat).
    raw = ((hsv[..., 0] > 110) & (hsv[..., 0] < 165) & (hsv[..., 1] > 25) & (hsv[..., 2] < 150) & (roi > 0)).astype("uint8") * 255
    num, lab, stats, _ = cv2.connectedComponentsWithStats(raw, 8)
    if num <= 1: return headwear, False
    overlap = np.bincount(lab[cur].ravel(), minlength=num)
    if overlap[1:].max() <= 0: return headwear, False
    idx = int(overlap[1:].argmax() + 1)
    if stats[idx, cv2.CC_STAT_AREA] < max(1.1 * cur.sum(), 1500):
        return headwear, False
    mask = (lab == idx).astype("uint8") * 255
    cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    fill = np.zeros_like(mask); cv2.drawContours(fill, cnts, -1, 255, -1)
    alpha = cv2.GaussianBlur(fill, (3, 3), 0.6).astype("float32") / 255.0
    rgba = np.dstack([src, (alpha * 255).astype("uint8")])
    return Image.fromarray(rgba, "RGBA"), True


def build_psd(work: Path, body_dec: Path, head_dec: Path, src_head_meta: dict, out_psd: Path, source512: Path, profile: str) -> dict:
    import numpy as np
    from PIL import Image
    from psd_tools import PSDImage
    from utils.cv import smart_resize
    BTAGS = ['front hair','back hair','head','neck','neckwear','topwear','handwear','bottomwear','legwear','footwear','tail','wings','objects']
    HTAGS = ['headwear','face','irides','eyebrow','eyewhite','eyelash','eyewear','ears','earwear','nose','mouth']
    ORDER = ['wings','tail','back hair','neck','topwear','bottomwear','legwear','footwear','neckwear','ears','head','face','mouth','eyewhite','irides','eyelash','eyebrow','eyewear','earwear','headwear','front hair','objects','handwear']
    if profile == 'v2':
        ORDER = [t for t in ORDER if t != 'nose']
    m = src_head_meta; scale = m['scale']; pad = m['head_pad_pos']; ih, iw = m['crop_hw'][1], m['crop_hw'][0]
    hx1, hy1 = m['crop_xyxy_orig'][:2]
    py1, py2, px1, px2 = [int(v / scale) for v in [pad[1], pad[1] + ih, pad[0], pad[0] + iw]]
    sw, sh = int(m['head_pad_size'][0] / scale), int(m['head_pad_size'][1] / scale)
    layers = {}
    for t in BTAGS:
        layers[t] = Image.open(body_dec / f"frame_{BTAGS.index(t):02d}_rgba.png").convert("RGBA")
    for i, t in enumerate(HTAGS):
        arr = np.array(Image.open(head_dec / f"frame_{i:02d}_rgba.png").convert("RGBA"))
        arr = smart_resize(arr, (sh, sw))[py1:py2, px1:px2]
        cv = np.zeros((512, 512, 4), dtype=np.uint8); cv[hy1:hy1 + arr.shape[0], hx1:hx1 + arr.shape[1]] = arr
        layers[t] = Image.fromarray(cv, "RGBA")
    repaired = False
    if profile == 'v2':
        a = np.array(layers['headwear'])[..., 3]; ys, xs = np.where(a > 16)
        if len(xs):
            bbox = [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1]
            layers['headwear'], repaired = repair_headwear(source512, layers['headwear'], bbox)
    out_psd.parent.mkdir(parents=True, exist_ok=True)
    psd = PSDImage.new(mode="RGBA", size=(512, 512), depth=8)
    manifest = []
    for t in ORDER:
        a = np.array(layers[t]); al = a[..., 3]
        if al.max() == 0: continue
        ys, xs = np.where(al > 0); y0, y1, x0, x1 = int(ys.min()), int(ys.max()) + 1, int(xs.min()), int(xs.max()) + 1
        psd.create_pixel_layer(Image.fromarray(a[y0:y1, x0:x1]), name=t, top=y0, left=x0, opacity=255)
        manifest.append({"tag": t, "bbox": [x0, y0, x1, y1], "alpha_gt0": int((al > 0).sum())})
    psd.save(out_psd)
    (out_psd.parent / (out_psd.stem + ".layers.json")).write_text(json.dumps({"profile": profile, "repaired_headwear": repaired, "layers": manifest}, indent=2), encoding="utf-8")
    return {"psd": str(out_psd), "layers": len(list(psd)), "repaired_headwear": repaired, "profile": profile}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--source', required=True)
    ap.add_argument('--name', required=True)
    ap.add_argument('--out-psd', required=True)
    ap.add_argument('--work-dir', required=True)
    ap.add_argument('--steps', type=int, default=30)
    ap.add_argument('--resolution', type=int, default=512)
    ap.add_argument('--force', action='store_true')
    ap.add_argument('--profile', default='v2', choices=['v2', 'raw'])
    args = ap.parse_args()
    src = str(Path(args.source).resolve()); work = Path(args.work_dir).resolve(); out_psd = Path(args.out_psd).resolve()
    work.mkdir(parents=True, exist_ok=True)
    log(f"LOCAL_S30 begin name={args.name} source={src} work={work}")
    x0, body_dir = ensure_body(src, work, args.steps, args.resolution, args.force)
    log("body x0 ready")
    body_dec = decode_split(x0, work, 'body_x0', 13, args.force)
    log("body decode ready")
    src_head, meta = make_head_crop(src, body_dec, work, args.resolution)
    headx = ensure_head(src_head, work, args.steps, args.force)
    log("head x0 ready")
    head_dec = decode_split(headx, work, 'head_x0', 11, args.force)
    log("head decode ready")
    # source512 is what the body pass used (fullpage from center-square pad).
    from PIL import Image
    from utils.cv import center_square_pad_resize
    import numpy as np
    fp, _, _ = center_square_pad_resize(np.array(Image.open(src).convert('RGBA')), args.resolution, return_pad_info=True)
    s512 = work / 'source_512_rgba.png'; Image.fromarray(fp).save(s512)
    info = build_psd(work, body_dec, head_dec, meta, out_psd, s512, args.profile)
    log("PSD_DONE " + json.dumps(info, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
