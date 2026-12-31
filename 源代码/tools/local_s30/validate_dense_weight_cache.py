import os, sys, time
from pathlib import Path
ROOT = Path(r"D:\Users\ASUS\Desktop\新建文件夹")
sys.path.insert(0, str(ROOT / "build"))
os.environ.setdefault("SEETHROUGH_COMPILE_DEQUANT", "0")
import torch
from dml_gguf_runner import _compat
_compat()
from utils import inference_utils as iu
from utils import ggml_runtime as gr

p = iu.load_layerdiff_gguf(str(ROOT / "build" / "seethrough_gguf" / "layerdiff3d-Q5_1.gguf"), quantized=True, stream=True, stream_unquantized=False)
mods = [(n, m) for n, m in p.unet.named_modules() if hasattr(m, "_ggml_weight") and hasattr(m, "_st_weight_key")]
cache = ROOT / "build" / "dense_weight_cache" / "layerdiff"
picks = [0, len(mods)//3, 2*len(mods)//3, len(mods)-1]
for idx in picks:
    n, m = mods[idx]; path = cache / (m._st_weight_key + ".pt")
    t=time.perf_counter(); wd=torch.load(path, map_location="cpu", weights_only=True); t_load=time.perf_counter()-t
    t=time.perf_counter(); wq=gr.dequantize_tensor(m._ggml_weight, torch.float16).as_subclass(torch.Tensor); t_dq=time.perf_counter()-t
    print(f"{idx} {n[:70]} shape={tuple(wd.shape)} load={t_load*1000:.1f}ms dequant={t_dq*1000:.1f}ms equal={torch.equal(wd,wq)}")
print("DENSE_CACHE_VALIDATE_OK")
