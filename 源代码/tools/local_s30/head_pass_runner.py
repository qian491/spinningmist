"""Head-only LayerDiff3D pass (group_index=1) using the same Q5_1/DirectML setup
as the 30-step body pass.  Reads a prepared src_head.png; no body pass is run.
Step checkpoints/resume use ST_STEP_CHECKPOINT_DIR/ST_RESUME_STEP handled inside
KDiffusionStableDiffusionXLPipeline.__call__.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(r"D:\Users\ASUS\Desktop\新建文件夹")
COMMON = ROOT / "build" / "local_st_gguf_dml" / "common"
os.environ.setdefault("MPLCONFIGDIR", str(ROOT / "build" / "mplconfig"))
os.environ.setdefault("SEETHROUGH_COMPILE_DEQUANT", "0")
for p in (str(COMMON), str(ROOT / "build")):
    if p not in sys.path:
        sys.path.insert(0, p)

import torch


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--head-src", default=str(ROOT / "build" / "dml_s30_head_input" / "src_head.png"))
    ap.add_argument("--layerdiff", default=str(ROOT / "build" / "seethrough_gguf" / "layerdiff3d-Q5_1.gguf"))
    ap.add_argument("--steps", type=int, default=30)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--resolution", type=int, default=512)
    args = ap.parse_args()

    from dml_gguf_runner import _compat
    _compat()
    import torch_directml
    torch_directml.disable_tiled_resources(False)
    d = torch_directml.device(0)

    from diffusers.hooks.group_offloading import ModuleGroup

    def _dml_group_onload(self, pinned_memory=None, default_stream=None):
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
    from diffusers.models.autoencoders.autoencoder_kl import AutoencoderKL
    _orig_enable_tiling = AutoencoderKL.enable_tiling

    def _small_vae_tiling(self, *targs, **tkwargs):
        result = _orig_enable_tiling(self, *targs, **tkwargs)
        self.tile_sample_min_size = 256
        self.tile_latent_min_size = 32
        return result

    AutoencoderKL.enable_tiling = _small_vae_tiling

    from utils import inference_utils as iu
    from utils.torch_utils import seed_everything
    from PIL import Image
    import numpy as np

    seed_everything(args.seed)
    # Matches dml_gguf_runner's explicit stream=True for the body pass.
    profile, options = iu.resolve_layerdiff_memory_options(
        args.resolution, True, 1, 0, 1, False,
        model_size=os.path.getsize(args.layerdiff),
    )
    stream, spatial_chunk, temporal_chunk, ff_chunk, spill = options
    print(f"head profile={profile} stream={stream} spatial={spatial_chunk} temporal={temporal_chunk} ff={ff_chunk} spill={spill}", flush=True)
    iu.set_dequant_compile(not spill)

    pipeline = iu.load_layerdiff_gguf(
        args.layerdiff, quantized=True, stream=stream, stream_unquantized=spill,
    )
    if os.environ.get("ST_QUANT_GROUP_OFFLOAD") in ("1", "block_level", "leaf_level"):
        _st = os.environ["ST_QUANT_GROUP_OFFLOAD"]
        kwargs = dict(
            onload_device=torch.device("privateuseone:0"), offload_device=torch.device("cpu"),
            offload_type="leaf_level" if _st == "leaf_level" else "block_level",
            non_blocking=False, use_stream=False, record_stream=False,
        )
        if kwargs["offload_type"] == "block_level":
            kwargs["num_blocks_per_group"] = 1
        pipeline.unet.enable_group_offload(**kwargs)
        print("head quant UNet group offload enabled", flush=True)
    else:
        pipeline.unet.to("privateuseone:0")
    pipeline._st_vae_diffusion_offload = True
    pipeline._st_low_vram = spill
    pipeline._st_adaptive_runtime = iu.use_adaptive_weight_residency(profile, True, stream, args.steps)
    pipeline._st_runtime_tuned = False
    pipeline._st_runtime_failed = False
    iu._set_attention_backend(pipeline, "native")
    iu.set_feed_forward_chunk(pipeline, ff_chunk)
    for module in pipeline.unet.modules():
        if hasattr(module, "set_spatial_frame_chunk"):
            module.set_spatial_frame_chunk(spatial_chunk)
        if hasattr(module, "set_temporal_token_chunk"):
            module.set_temporal_token_chunk(temporal_chunk)
        if hasattr(module, "set_frame_residual_spill"):
            module.set_frame_residual_spill(spill)
    pipeline.vae.enable_tiling()
    pipeline.cache_tag_embeds()
    pipeline.set_progress_bar_config(disable=False)
    print("head pipeline ready", flush=True)

    input_head = np.array(Image.open(args.head_src).convert("RGBA"))
    print("head src", tuple(input_head.shape), args.head_src, flush=True)
    rng = torch.Generator(device=pipeline.unet.device).manual_seed(args.seed)
    pipeline(
        strength=1.0,
        num_inference_steps=args.steps,
        batch_size=1,
        generator=rng,
        guidance_scale=1.0,
        prompt=iu.HEAD_PARTS_V3,
        negative_prompt="",
        fullpage=input_head,
        group_index=1,
    )
    print("HEAD_PASS_DONE", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
