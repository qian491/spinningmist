"""One-time: dequantize LayerDiff Q5_1 UNet weights to per-weight FP16 disk files.

Matches ggml_runtime._st_dense_load_from_disk: filename = sha1(GGUF tensor name)+.pt.
Run under mem_guard_run. No diffusion forward, no DML compute.
"""
import gc, hashlib, json, os, sys, time
from pathlib import Path

ROOT = Path(r"D:\Users\ASUS\Desktop\新建文件夹")
BUILD = ROOT / "build"
if str(BUILD) not in sys.path: sys.path.insert(0, str(BUILD))
os.environ.setdefault("SEETHROUGH_COMPILE_DEQUANT", "0")
import torch
from dml_gguf_runner import _compat
_compat()
torch.set_num_threads(4)

CACHE = ROOT / "build" / "dense_weight_cache" / "layerdiff"
CACHE.mkdir(parents=True, exist_ok=True)
GGUF = ROOT / "build" / "seethrough_gguf" / "layerdiff3d-Q5_1.gguf"
from utils import inference_utils as iu
from utils import ggml_runtime as gr

t0 = time.time()
print("loading pipeline metadata/mmap ...", flush=True)
p = iu.load_layerdiff_gguf(str(GGUF), quantized=True, stream=True, stream_unquantized=False)
print(f"loaded in {time.time()-t0:.1f}s; walking unet quant weights", flush=True)

mods = [(name, m) for name, m in p.unet.named_modules() if hasattr(m, "_ggml_weight") and hasattr(m, "_st_weight_key")]
print("quant modules:", len(mods), flush=True)
total_bytes = 0; made = 0; skipped = 0
for i, (name, m) in enumerate(mods):
    key = m._st_weight_key
    fp = CACHE / (key + ".pt")
    if fp.exists():
        skipped += 1
        continue
    w = gr.dequantize_tensor(m._ggml_weight, torch.float16)
    w = w.as_subclass(torch.Tensor).detach().contiguous().cpu()
    torch.save(w, fp)
    total_bytes += w.numel() * w.element_size()
    made += 1
    del w
    if i % 100 == 0 or i + 1 == len(mods):
        print(f"[{i+1}/{len(mods)}] made={made} skipped={skipped} bytes={total_bytes/1024**3:.2f}GiB elapsed={time.time()-t0:.1f}s", flush=True)
    if i % 64 == 0:
        gc.collect()

manifest = {"model": "layerdiff3d-Q5_1", "next": len(mods), "made": made, "skipped": skipped,
            "bytes": total_bytes, "files": len(list(CACHE.glob("*.pt")))}
(CACHE / "_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
print("DENSE_CACHE_DONE", manifest, flush=True)
