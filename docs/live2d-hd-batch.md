# 本地高保真 Live2D 批量生成器

入口：`tools/live2d_hd_batch.py`（也可以用 `python -m llama_ccp.live2d_hd_batch`）。它把「本地分层 PSD → 自动绑骨 → 真 `.moc3` → 写入项目的 `live2d_hd/`」做成可恢复的批处理，应用无需另外导入。

## 它处理什么

每个角色按以下状态机运行：

```
source-discovery
  ├─ 项目 comic 的单角色高分辨率 clean 插画 / --source-map
  └─ 缺失 → needs_source
        ↓
local decomposition
  ├─ --psd-root 的 <角色>.psd / <id>.psd / 缓存 live2d_hd_work/<id>/layers.psd
  ├─ 或本地 See-through：--see-through-dir + --see-through-python
  └─ 缺失 → needs_layers / needs_gpu_decomposer
        ↓
image2live2d auto-rig（CPU；依赖内置在 llama_ccp/hd_vendor）
  ├─ 面部/眼睛/嘴/发束/衣装/物理/动作/纹理
  └─ native_moc_writer → 真 .moc3 + model3/cdi3/physics3/motion3
        ↓
项目 live2d_hd/<id>/manifest.json → 应用 Live2D 工坊优先把它当 HD 模型
```

`live2d_hd_work/<id>/layers.psd` 会缓存分层结果。再次运行会自动跳过已完整的 HD 模型（`--force` 重建），因此中断后可以续跑。每个角色输出：

- 24 个左右的语义部件（来自 PSD 和 image2live2d 的补绘；具体数量以报告为准）
- 31 个参数、20 组动作、物理、24 张纹理
- `*.moc3`（原生 Cubism 5-r.5 文件）
- `manifest.json`，记录源图、部件/参数/动作数量、QA 警告、生成时间

## 先看计划（不消耗算力）

```powershell
python tools\live2d_hd_batch.py --project "C:\Users\ASUS\AppData\Local\Programs\llama-ccp\backend\projects\spinning_mist_04" --dry-run
```

报告写进 `live2d_hd/_batch_report.json`。当前这台机器上，这个项目会显示：

- `圣白莲`：`skipped_existing`（已有真实 HD 模型）
- `古明地觉`、`上白泽慧音`、`雾雨魔理沙`：`needs_layers`（已有单角色高清原画，等本地分层）
- 其他 16 位：`needs_source`（项目目前还没有该角色的单角色高分辨率 clean 插画）

## 有本地 PSD 时：纯 CPU，离线即可跑

`psd-root` 里放 `<角色名>.psd` 或 `<id>.psd`，例如 `古明地觉.psd`。然后：

```powershell
python tools\live2d_hd_batch.py --project "C:\Users\ASUS\AppData\Local\Programs\llama-ccp\backend\projects\spinning_mist_04" --psd-root "D:\layers_psd" --only "古明地觉,上白泽慧音"
```

已经实测：临时项目中用现有 768 PSD 通过**内置依赖**完整生成 24 部件、31 参数、20 组动作、6,166,528 字节 `.moc3` 和 24 张纹理（`qa_warning_count=0`），没有联网、没有使用公共 Space。写入后应用侧 `hd_count` 会增加，工坊直接显示为 CUBISM HD。

## 有本地 See-through 时：从原画一步到底（需要本地 NVIDIA GPU）

生成器**只调用本机的 See-through 进程，不会回退到在线演示**：

```powershell
python tools\live2d_hd_batch.py --project "C:\Users\ASUS\AppData\Local\Programs\llama-ccp\backend\projects\spinning_mist_04" --see-through-dir "D:\see-through" --see-through-python "D:\see-through\.venv\Scripts\python.exe" --resolution 1024 --group-offload
```

它调用官方 `inference/scripts/inference_psd.py --srcp <原画> --save_to_psd --save_dir <项目>/live2d_hd_work/<id>/see_through`。已安装的 See-through 环境需要按官方 README 准备（PyTorch、diffusers、权重）。官方要求 NVIDIA CUDA：1280 分辨率约 12–16 GB 显存；8 GB 卡请用 `--group-offload` 或 See-through 的量化/block-swap 脚本。

**当前这台设备是 Snapdragon X Elite、Adreno 核显、15.6 GB 内存，torch 是 CPU-only、没有 CUDA**。所以“原画 → 本地 See-through 分层”这一步在这台机器上无法实际跑完；批处理会把这类任务标记为 `needs_gpu_decomposer`，不会偷偷上传。PSD → `.moc3` 已经能纯 CPU 本地运行。

## 人物卡 → 高保真原画还缺什么

当前项目 20 个人物卡都有，但只有 4 位在漫剧中有单角色高分辨率 clean 插画（圣白莲、古明地觉、上白泽慧音、雾雨魔理沙）。其余 16 位没有高分辨率单角色图；生成器不会把低清矢量图放大冒充高保真原画，会如实报 `needs_source`。可以用 `--source-map FILE` 手工指定：

```json
{
  "博丽灵梦": "C:\\art\\reimu.png",
  "八云紫": "D:\\art\\yukari.png"
}
```

规则是：**单角色、正面/接近正面、高分辨率、不要有文字/多人重叠**。源图上限决定最终观感；自动绑骨的转头、大动作极限仍需逐角色 QA 精修。

## 其它参数

- `--only "古明地觉,上白泽慧音"`、`--limit 1`：分批、控制规模
- `--force`：已有模型也重建
- `--source-map`：指定原画映射
- `--report PATH`：自定批量报告路径
- `--seed`、`--resolution`、`--group-offload`、`--tblr-split`：本地 See-through 参数

恢复/续跑直接重跑同一条命令即可（完整 bundle 用 `skipped_existing` 跳过；失败任务下次会重试）。

## 第三方代码与本地依赖

- `llama_ccp/hd_vendor/image2live2d_src`：image2live2d 0.2.0，Apache-2.0，commit `875cb0bf36834e0459f176ebe3fee6d81919ce11`，自带 `native_moc_writer`。
- `llama_ccp/hd_vendor/site/psd_tools`：psd-tools 1.29.0，MIT（带 Windows x64 Python 3.13 轮子）。
- See-through：Apache-2.0，本身不随包内置；它作为可选的本地 GPU 分层后端通过 `--see-through-dir` 指定。
- 详细版第三方法见 `llama_ccp/hd_vendor/THIRD_PARTY_NOTICES.md`。

应用侧高保真播放与路由见 `docs/live2d-hd.md`。
