"""Split/no-tiling decode of a saved x0 prediction, for RGBA audit.

Stage vae: DML float32 SDXL VAE, tiling OFF, decode frame -> pixel (0..1).
Stage rgba: fresh CPU process, TransparentVAE alpha/fg refinement using pixel.
Keeping stages in separate processes avoids hosting f32 VAE + CPU refine at once.
"""
import argparse, os, sys, time
from pathlib import Path
ROOT = Path(r"D:\Users\ASUS\Desktop\新建文件夹")
sys.path.insert(0, str(ROOT / "build"))
sys.path.insert(0, str(ROOT / "build" / "local_st_gguf_dml" / "common"))
os.environ.setdefault("MPLCONFIGDIR", str(ROOT / "build" / "mplconfig"))


def stage_vae(args):
    from dml_gguf_runner import _compat
    _compat()
    import torch, numpy as np
    import torch_directml
    from PIL import Image
    from diffusers import AutoencoderKL
    torch_directml.disable_tiled_resources(False)
    d = torch_directml.device(0)
    import gc, ctypes, psutil
    def trim(tag):
        gc.collect()
        k32 = ctypes.WinDLL('kernel32', use_last_error=True); psapi = ctypes.WinDLL('psapi', use_last_error=True)
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        psapi.EmptyWorkingSet.argtypes = [ctypes.c_void_p]; psapi.EmptyWorkingSet.restype = ctypes.c_bool
        psapi.EmptyWorkingSet(k32.GetCurrentProcess())
        v = psutil.virtual_memory()
        print(f"MEM {tag} avail_GiB={v.available/1024**3:.3f} rss_MiB={psutil.Process().memory_info().rss/1024**2:.1f}", flush=True)
    trim('vae_process_start')
    x0 = torch.load(args.latent, map_location="cpu", weights_only=True)  # [13,4,64,64]
    vae = AutoencoderKL.from_pretrained(r"D:\AI\seethrough_models\layerdiff3d\vae", low_cpu_mem_usage=True).to(device=d, dtype=torch.float32).eval()
    print('vae use_tiling', getattr(vae, 'use_tiling', None), flush=True)
    trim('after_vae_load_before_decode (gc+EmptyWorkingSet)')
    t = time.time()
    with torch.no_grad():
        pix = vae.decode(x0[args.frame:args.frame+1].to(device=d, dtype=torch.float32) / vae.config.scaling_factor).sample
    print("vae no-tile decode sec", round(time.time()-t, 1), "finite", bool(torch.isfinite(pix).all()), flush=True)
    pixel = (pix * 0.5 + 0.5).clamp(0, 1)[0].float().cpu()  # [3,512,512] 0..1, matches TransparentVAE.forward
    torch.save(pixel, args.pixel)
    im = (pixel.permute(1,2,0).numpy() * 255).round().astype("uint8")
    Image.fromarray(im).save(args.rgb_png)
    print("saved", args.pixel, tuple(pixel.shape), args.rgb_png, flush=True)


def stage_rgba(args):
    from dml_gguf_runner import _compat
    _compat()
    import torch, numpy as np
    from PIL import Image
    from modules.layerdiffuse.vae import TransparentVAE
    from utils.cv import checkerboard
    import cv2
    # Sidecar override: lets an already-running orchestrator switch to the
    # user-approved 2-thread decode without restarting the parent process.
    _threads = args.threads
    try:
        _tf = Path(__file__).with_name("decode_threads.txt")
        if _tf.is_file():
            for _line in _tf.read_text(encoding="utf-8").splitlines():
                _line = _line.split("#", 1)[0].strip()
                if _line:
                    _threads = int(_line)
    except Exception as _exc:
        print("decode_threads sidecar note:", _exc, flush=True)
    torch.set_num_threads(_threads)
    try:
        torch.set_num_interop_threads(1)
    except Exception as e:
        print("set_num_interop_threads note:", e, flush=True)
    print("torch threads", torch.get_num_threads(), flush=True)
    pixel = torch.load(args.pixel, map_location="cpu", weights_only=True).float()  # 3,H,W 0..1
    x0 = torch.load(args.latent, map_location="cpu", weights_only=True)[args.frame]
    scaling = 0.13025
    latent = (x0.float() / scaling)[None]  # 1,4,64,64 (same as pipeline passes to TransparentVAE)
    tv = TransparentVAE.from_pretrained(r"D:\AI\seethrough_models\layerdiff3d\trans_vae").eval()
    tv.decoder.to(dtype=torch.float32)
    print("trans_vae loaded; n_aug currently", 1, flush=True)
    t = time.time()
    with torch.no_grad():
        y = tv.decoder.estimate_augmented(pixel[None], latent)  # 1,4,H,W 0..1
    print("estimate_augmented sec", round(time.time()-t, 1), "y finite", bool(torch.isfinite(y).all()), "range", float(y.min()), float(y.max()), flush=True)

    src = np.array(Image.open(args.src).convert("RGBA"))
    mask = torch.from_numpy(src[..., 3].astype("float32") / 255.0)[None, ..., None]
    y = y.clip(0, 1).movedim(1, -1)[0]  # H,W,4
    alpha = y[..., :1] * mask[0]
    fg = y[..., 1:]
    fg_np = (fg.clamp(0,1).numpy() * 255).round().astype("uint8")
    alpha_np = (alpha.clamp(0,1).numpy() * 255).round().astype("uint8")[..., 0]
    rgba = np.concatenate([fg_np, alpha_np[..., None]], axis=-1)
    Image.fromarray(rgba, "RGBA").save(args.rgba_png)
    Image.fromarray(alpha_np).save(args.alpha_png)
    H, W = alpha_np.shape
    cb = checkerboard(shape=(H // 64, W // 64)); cb = cv2.resize(cb, (W, H), interpolation=cv2.INTER_NEAREST)
    cb = (0.5 + (cb - 0.5) * 0.1)[..., None]
    vis = fg.numpy() * (alpha_np[..., None] / 255.0) + cb * (1.0 - alpha_np[..., None] / 255.0)
    Image.fromarray((vis * 255).clip(0,255).round().astype("uint8")).save(args.vis_png)
    print("saved", args.rgba_png, "alpha>0", int((alpha_np > 0).sum()), "alpha>128", int((alpha_np > 128).sum()), "alpha max", int(alpha_np.max()), flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=["vae", "rgba"])
    ap.add_argument("--latent", default=str(ROOT/"build/dml_body_x0_512_s12.pt"))
    ap.add_argument("--frame", type=int, default=0)
    ap.add_argument("--pixel", default=str(ROOT/"build/x0_s12_frame00_pixel_f32.pt"))
    ap.add_argument("--rgb-png", default=str(ROOT/"build/x0_s12_frame00_rgb_noTile_f32.png"))
    ap.add_argument("--rgba-png", default=str(ROOT/"build/x0_s12_frame00_rgba_noTile_f32.png"))
    ap.add_argument("--alpha-png", default=str(ROOT/"build/x0_s12_frame00_alpha_noTile_f32.png"))
    ap.add_argument("--vis-png", default=str(ROOT/"build/x0_s12_frame00_vis_noTile_f32.png"))
    ap.add_argument("--src", default=str(ROOT/"build/dml_step30_test/SH009-clean-1/src_img.png"))
    ap.add_argument("--threads", type=int, default=8)
    ap.add_argument("--cpu-affinity", type=int, default=0, help="pin process to N logical CPUs (0=off)")
    a = ap.parse_args()
    if a.cpu_affinity > 0:
        # psutil opens the current process via OpenProcess and can be denied by
        # the sandbox on Windows. Use the self-handle hash instead.
        import ctypes
        k32 = ctypes.WinDLL('kernel32', use_last_error=True)
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        k32.SetProcessAffinityMask.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
        k32.SetProcessAffinityMask.restype = ctypes.c_int
        mask = (1 << a.cpu_affinity) - 1
        ok = k32.SetProcessAffinityMask(k32.GetCurrentProcess(), ctypes.c_size_t(mask))
        print(f"CPU_AFFINITY set mask={mask} ok={bool(ok)} err={ctypes.get_last_error()}", flush=True)
        if not ok:
            raise SystemExit("SetProcessAffinityMask failed")
    (stage_vae(a) if a.stage == "vae" else stage_rgba(a))
