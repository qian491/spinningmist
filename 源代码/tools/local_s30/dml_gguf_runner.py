"""Run the local Q5_1 See-through GGUF on Adreno DirectML (torch-directml).

Hybrid memory strategy:
  * Q5_1 weights live on CPU (mmap-friendly GGUF reader data; never all FP16).
  * A Linear/Conv forward dequantizes only its own block on CPU, transfers that
    dense FP16 block to Adreno, runs the op on DML, and drops the temporary.
  * Small resident params are managed by diffusers group offload (one block).
  * batch_size stays 1; tiled resources remain enabled.
"""
from __future__ import annotations

import argparse
import gc
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(r"D:\Users\ASUS\Desktop\新建文件夹")
REPO = ROOT / "build" / "local_st_gguf_dml"
COMMON = REPO / "common"
GGUF_DIR = ROOT / "build" / "seethrough_gguf"
os.environ.setdefault("MPLCONFIGDIR", str(ROOT / "build" / "mplconfig"))
os.environ.setdefault("SEETHROUGH_COMPILE_DEQUANT", "0")
for p in (str(COMMON), str(ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

import torch


def _compat() -> None:
    def no_op(name, fn=None, /, *, mutates_args, device_types=None, schema=None):
        def wrap(func):
            return func
        return wrap if fn is None else fn

    def no_op_fake(op, fn=None, /, *, lib=None, _stacklevel=1):
        def wrap(func):
            return func
        return wrap if fn is None else fn

    torch.library.custom_op = no_op
    torch.library.register_fake = no_op_fake
    # torch-directml 0.2.5 on torch 2.4 cannot add a Parameter to an
    # inference-mode DML tensor ("Cannot set version_counter for inference
    # tensor"). no_grad gives the same semantics for this inference-only run.
    torch.inference_mode = lambda *args, **kwargs: torch.no_grad()

    # See-through's GGUF loader queries CUDA device metadata only to pick dtype and
    # memory profile. Give it an Adreno-sized profile: 4 GiB, pre-Ampere -> fp16.
    def cap(*args, **kwargs):
        return (7, 5)

    def props(*args, **kwargs):
        return SimpleNamespace(total_memory=2 * 1024**3, name="Adreno X1-45", major=7, minor=5,
                               multi_processor_count=1)

    torch.cuda.get_device_capability = cap
    torch.cuda.get_device_properties = props


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--srcp", required=True)
    ap.add_argument("--save-dir", default=str(ROOT / "build" / "dml_seethrough_out"))
    ap.add_argument("--resolution", type=int, default=512)
    ap.add_argument("--depth-resolution", type=int, default=512)
    ap.add_argument("--steps", type=int, default=1)
    ap.add_argument("--depth-steps", type=int, default=1)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--layerdiff", default=str(GGUF_DIR / "layerdiff3d-Q5_1.gguf"))
    ap.add_argument("--marigold", default=str(GGUF_DIR / "marigold3d-Q5_1.gguf"))
    ap.add_argument("--spatial-frame-chunk", type=int, default=1)
    ap.add_argument("--temporal-token-chunk", type=int, default=256)
    ap.add_argument("--feed-forward-chunk", type=int, default=1)
    ap.add_argument("--spill-frame-residuals", action=argparse.BooleanOptionalAction, default=True)
    args = ap.parse_args()

    target_dir = Path(args.save_dir) / Path(args.srcp).stem
    target_dir.mkdir(parents=True, exist_ok=True)
    logpath = target_dir / "dml_gguf_run.log"
    lf = logpath.open("w", encoding="utf-8", buffering=1)

    def say(msg):
        stamp = time.strftime("%H:%M:%S")
        line = f"[{stamp}] {msg}"
        print(line, flush=True)
        print(line, flush=True, file=lf)

    try:
        _compat()
        import torch_directml
        torch_directml.disable_tiled_resources(False)
        d = torch_directml.device(0)
        say(f"torch={torch.__version__} dml={torch_directml.device_name(0)!r}")
        from diffusers.hooks.group_offloading import ModuleGroup

        def _dml_group_onload(self, pinned_memory=None, default_stream=None):
            # torch-directml/torch 2.4 can't swap TensorImpl via .data. Module.to
            # replaces the Parameter and works; offload already uses Module.to(cpu).
            for module in self.modules:
                module.to(self.onload_device, non_blocking=False)
            if os.environ.get("ST_TRIM_ONLOAD") == "1":
                import ctypes
                k32 = ctypes.WinDLL("kernel32", use_last_error=True)
                psapi = ctypes.WinDLL("psapi", use_last_error=True)
                k32.GetCurrentProcess.restype = ctypes.c_void_p
                psapi.EmptyWorkingSet.argtypes = [ctypes.c_void_p]
                psapi.EmptyWorkingSet.restype = ctypes.c_bool
                psapi.EmptyWorkingSet(k32.GetCurrentProcess())

        ModuleGroup._process_tensors_from_modules = _dml_group_onload
        # diffusers' default VAE tile is 512px, which is exactly our whole image
        # and therefore does not tile at all. Use 256px/32-latent tiles so
        # AutoencoderKL.decode allocations fit the Adreno budget at 512px.
        from diffusers.models.autoencoders.autoencoder_kl import AutoencoderKL
        _orig_enable_tiling = AutoencoderKL.enable_tiling

        def _small_vae_tiling(self, *targs, **tkwargs):
            result = _orig_enable_tiling(self, *targs, **tkwargs)
            # diffusers 0.37's enable_tiling() takes no size args; these are
            # instance attributes set in __init__ to config.sample_size (512).
            self.tile_sample_min_size = 256
            self.tile_latent_min_size = 32
            return result

        AutoencoderKL.enable_tiling = _small_vae_tiling
        from utils import inference_utils as iu
        from utils.torch_utils import seed_everything
        say("imported local_st_gguf_dml.inference_utils")
        seed_everything(args.seed)

        say(f"LayerDiff Q5_1 start {args.layerdiff} res={args.resolution} steps={args.steps}")
        iu.apply_layerdiff(
            args.srcp, args.layerdiff,
            num_inference_steps=args.steps, seed=args.seed, save_dir=args.save_dir,
            resolution=args.resolution, disable_progressbar=False, cache_tag_embeds=True,
            group_offload=False, quantized=True, stream=True,
            spatial_frame_chunk=args.spatial_frame_chunk,
            temporal_token_chunk=args.temporal_token_chunk,
            feed_forward_chunk=args.feed_forward_chunk,
            spill_frame_residuals=args.spill_frame_residuals, attention_backend="native",
        )
        say("LayerDiff done; releasing pipeline")
        if os.environ.get("ST_SAVE_LATENTS") or os.environ.get("ST_STEP_CHECKPOINT_DIR"):
            say("latents saved; stopping before decode for fresh-process decode")
            return 0
        iu.layerdiff_pipeline = None
        gc.collect()
        try:
            torch.cuda.empty_cache()
        except Exception:
            pass

        seed_everything(args.seed)
        say("Marigold Q5_1 start")
        iu.apply_marigold(
            args.srcp, args.marigold, num_inference_steps=args.depth_steps, seed=args.seed,
            save_dir=args.save_dir, resolution=args.depth_resolution,
            disable_progressbar=False, cache_tag_embeds=True, group_offload=False,
            attention_backend="native",
        )
        say("Marigold done; PSD assembly")
        iu.further_extr(str(target_dir), rotate=False, save_to_psd=True, tblr_split=False)
        say("PSD DONE " + str(target_dir))
        return 0
    except Exception:
        import traceback
        traceback.print_exc(file=lf)
        traceback.print_exc()
        return 1
    finally:
        lf.close()


if __name__ == "__main__":
    raise SystemExit(main())
