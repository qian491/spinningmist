"""Rebuild step30 PSD with quality repairs: repaired full-beret headwear, nose omitted."""
from pathlib import Path
import json, shutil
import numpy as np
from PIL import Image
from psd_tools import PSDImage

ROOT = Path(r"D:\Users\ASUS\Desktop\新建文件夹")
src_layers = ROOT / "build" / "s30_psd" / "layers"
out = ROOT / "build" / "s30_psd_v2"
(out / "layers").mkdir(parents=True, exist_ok=True)

ORDER = ["wings","tail","back hair","neck","topwear","bottomwear","legwear","footwear","neckwear",
         "ears","head","face","mouth","eyewhite","irides","eyelash","eyebrow","eyewear","earwear",
         "headwear","front hair","objects","handwear"]  # nose deliberately excluded
overrides = {"headwear": ROOT / "build" / "s30_headwear_repaired_final2.png"}
skipped = []
psd = PSDImage.new(mode="RGBA", size=(512, 512), depth=8)
manifest = []
for tag in ORDER:
    p = overrides.get(tag, src_layers / f"{tag}.png")
    if not p.is_file():
        skipped.append(tag); continue
    arr = np.array(Image.open(p).convert("RGBA"))
    al = arr[..., 3]
    if al.max() == 0:
        skipped.append(tag); continue
    ys, xs = np.where(al > 0)
    y0, y1, x0, x1 = int(ys.min()), int(ys.max()) + 1, int(xs.min()), int(xs.max()) + 1
    crop = Image.fromarray(arr[y0:y1, x0:x1]).convert("RGBA")
    crop.save(out / "layers" / f"{tag}.png")
    psd.create_pixel_layer(crop, name=tag, top=y0, left=x0, opacity=255)
    manifest.append({"tag": tag, "bbox": [x0, y0, x1, y1], "alpha_gt0": int((al > 0).sum())})
psd.save(out / "direct_semantic_s30_repaired.psd")
shutil.copy2(out / "direct_semantic_s30_repaired.psd", out / "古明地觉.psd")
shutil.copy2(out / "direct_semantic_s30_repaired.psd", out / "satori.psd")
json.dump({"order": ORDER, "overrides": {"headwear": "build/s30_headwear_repaired_final2.png"},
           "removed": ["nose"], "skipped_empty": skipped, "layers": manifest},
          open(out / "layers_manifest.json", "w"), indent=2)
print("WROTE", out, "layers", len(list(psd)), "skipped", skipped)
