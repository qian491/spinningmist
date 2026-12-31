# 高保真 Live2D 本地批量生成尝试报告

- 日期：2026-12-29 至 2026-12-30
- 对象：`spinning_mist_04`（《Spinning Mist 04 · 幻想乡梦隙录》，20 位角色）
- 目标：做成本地可运行的批量生成器，把高分辨率原画自动变成高保真 Live2D（真实 `.moc3`），并接入应用。
- 结论：**批量生成器和应用内高保真展示已完成；真正从原画到高保真模型的本地自动链路只推进到“去噪完成”，没有走完全程。** 本地 Q5_1 + Adreno DirectML 路线的权重问题已解决，剩余瓶颈是 VAE 解码内存。

---

## 1. 最重要的结论

| 项目 | 状态 | 证据 |
|---|---|---|
| 安装版能看到实际项目的高保真 Live2D | 已完成 | 圣白莲 `CUBISM HD`，真实 `.moc3`（6,166,528 字节） |
| 应用内支持 HD 模型自动优先显示 | 已完成 | 前后端集成，226→231 项测试通过 |
| 本地批量生成器（PSD→`.moc3`） | 已完成并实测 | 24 部件 / 31 参数 / 20 动作组 |
| 官方 See-through 权重下载与 SHA256 校验 | 已完成 | missing=0，bad=0 |
| Q5_1 量化（LayerDiff + Marigold） | 已完成 | 13.4GB → 5.26GB，本机转换成功 |
| Adreno DirectML 认出并运行真实 LayerDiff UNet | 部分完成 | 512px、1 步去噪 100% 完成并保存 latent |
| 原画 → 完整 PSD → 新 `.moc3` 的本地闭环 | **未完成** | 卡在 VAE / TransparentVAE 解码 OOM |
| 20 位角色全部升级为高清 HD | **未完成** | 当前 `hd_count=1`；16 位缺高分辨率单角色原画，3 位缺 PSD |

> 不能把“去噪 latent 已保存”说成“本地自动生成高保真 Live2D 已完成”。

---

## 2. 已交付的可用成果

### 2.1 安装版与一个真正的高保真模型

用户实际运行的是安装版：

```
C:\Users\ASUS\AppData\Local\Programs\llama-ccp
```

其项目数据位于：

```
...\llama-ccp\backend\projects\spinning_mist_04
```

已修正的问题：此前只更新了工作区与 GitHub，**没有更新用户正在用的安装版**；而且旧版数据中的 `spinning_mist_04` 不是工作区里的 `spinning_mist_01/02`。

完成后的结果：

- 安装版实际为 v0.11.0 运行时；应用已重启过。
- 项目 `spinning_mist_04` 返回 `live2d_count=20, hd_count=1`。
- 圣白莲模型由 See-through 输出的 PSD（768 分辨率）经 image2live2d 自动绑骨而成：
  - 24 个部件
  - 31 个参数（眼、口、眉、头 XYZ、眼球、头发/裙摆物理、呼吸等）
  - 20 组动作（Idle、Smile、Angry、Sad、Blink、Talk、Head_yaw、Body_bow 等）
  - 真实 `.moc3`，6,166,528 字节
- 应用打开 Live2D 工坊时优先选中 HD 角色；侧栏用 `HD` / `Lite` 标签区分。
- 已用真实 Cubism Web 运行时验证：Idle 呼吸持续变化、微笑 `ParamMouthForm=1`、转头 `ParamAngleX=30`、说话 `ParamMouthOpenY=1`。
- 降级兼容：切到没有 HD 的角色时仍回退到 Lite 草稿，并明确标记，不再冒充高保真。

截图：[应用内高保真 Live2D 工坊](live2d-hd-app.png)。

### 2.2 批量生成器

- 核心：[llama_ccp/live2d_hd_batch.py](../llama_ccp/live2d_hd_batch.py)
- CLI：[tools/live2d_hd_batch.py](../tools/live2d_hd_batch.py)
- 说明：[docs/live2d-hd-batch.md](live2d-hd-batch.md)

功能：

- 自动从项目漫剧的单角色 clean 分镜中发现原画；也支持 `--source-map` 指定。
- 有两种分层输入：
  1. `--psd-root`：读取已有分层 PSD，**纯 CPU、离线**。
  2. `--see-through-dir` + `--see-through-python`：调用本地 See-through 进程，且不会回退在线服务。
- 自动绑骨、生成 `.moc3`、写 `live2d_hd/<id>/manifest.json`，应用自动识别为 HD。
- 支持 `--only`、`--limit`、`--force`、`--dry-run`、断点续跑、失败任务重试和批量报告。
- 已把 image2live2d 0.2.0 和 psd-tools 1.29.0 内置到 `llama_ccp/hd_vendor/`，运行时不需要下载依赖。

实测：临时项目里用现有 768 PSD 通过内置依赖离线生成 24 部件 / 31 参数 / 20 动作 / 6,166,528 字节 `.moc3`，`qa_warning_count=0`。全量 231 项测试通过。

当前项目 `--dry-run` 结果：

- `skipped_existing = 1`（圣白莲）
- `needs_layers = 3`（古明地觉、上白泽慧音、雾雨魔理沙：已有单角色高分辨率 clean 插画，缺 PSD）
- `needs_source = 16`（其余角色缺高分辨率单角色原画）

---

## 3. 本地 Adreno DirectML 路线

### 3.1 硬件与基础环境

| 项目 | 值 |
|---|---|
| CPU | Snapdragon X / X126100 / Qualcomm Oryon，8 核 |
| GPU | Qualcomm Adreno X1-45（共享系统内存） |
| 物理内存 | 15.61GB |
| 原 CPU-only 环境 | Python 3.13，torch 2.15.0+cpu，无 CUDA |
| DirectML 环境 | Python 3.12.14 venv，torch 2.4.1+cpu，torch-directml 0.2.5.dev240914 |
| 可用 DirectML 设备 | `Qualcomm(R) Adreno(TM) X1-45 GPU`，device_count=1 |

### 3.2 为什么选 DirectML，而不是 llama.cpp OpenCL

- See-through 主干是 SDXL 的 UNet、VAE、层分离网络，不是自回归 LLM；它没有可被 llama.cpp KV-cache/FlashAttention 优化利用的 LLM KV cache。
- 社区 `IceFog72/see-through-gguf` 的 `ggml_runtime.py` 实际是 **PyTorch 逐层反量化**运行时，不是 llama.cpp。它的 README 要求 Linux x86-64 + NVIDIA GPU，并声明 stock llama.cpp/stable-diffusion.cpp 还不能执行这些自定义 See-through 图。
- ORT DirectML EP 没有 CUDA 风格的 `gpu_mem_limit` session 选项（ONNX Runtime issue #25149；tiled memory manager 是内部机制，不是用户可配预算）。当前路径也不是 ORT。
- 因此继续使用 torch-directml，并用**自己发明的 block offload、tiled resources 和硬性 CPU/GPU 工作集控制**替代。

### 3.3 权重下载、核对与量化

FP16 原权重从 ModelScope 官方镜像 `ljsabc/seethroughv*` 下载，共 38 个文件、13,435,835,443 字节；下载用自写 16MiB 分块续传器，全部组装后由官方文件 API 返回的 SHA256 校验：

```
missing 0
bad 0
```

本机用官方 `convert_seethrough_to_gguf_v2.py`（Q5_1，conditioning cached，no embed tokenizer）转换得到：

| 文件 | 大小 |
|---|---:|
| [layerdiff3d-Q5_1.gguf](../build/seethrough_gguf/layerdiff3d-Q5_1.gguf) | 3,864,375,744 B ≈3.60GiB |
| [marigold3d-Q5_1.gguf](../build/seethrough_gguf/marigold3d-Q5_1.gguf) | 1,783,538,784 B ≈1.66GiB |

FP16 → Q5_1 的体积下降约 **61%**（13.4GB → 5.26GiB）。这是自定义 GGUF 容器；不能直接交给 stock llama.cpp 执行，需要该项目的 PyTorch GGUF 加载器。

### 3.4 适配 torch-directml 时实际踩过的坑和补丁

工作副本：[build/local_st_gguf_dml](../build/local_st_gguf_dml)（源：IceFog72/see-through-gguf）。

| 现象 | 原因 | 改法 |
|---|---|---|
| import diffusers 0.37 失败 | torch 2.4 无法为带 future annotations 的 CUDA custom op 推断 schema | 在 DML runner 导入前把 `torch.library.custom_op/register_fake` 设成 no-op |
| group offload onload 报 `incompatible tensor type` | diffusers 用 `param.data = ...` 跨 DML/CPU；torch-directml/torch 2.4 拒绝 TensorImpl 交换 | 改为 group 内逐模块 `Module.to()`（替换 Parameter），offload 的 `Module.to(cpu)` 保留 |
| `Cannot set version_counter for inference tensor` | DML 上 Parameter + inference_mode tensor `+` 操作不兼容 | runner 中把 `torch.inference_mode` 换为 `torch.no_grad` |
| GGML 反量化直接在 DML 上失败 | DML Tensor 是 OpaqueTensorImpl，无 storage 不能 `view/reshape` | 原始量化字节留在 CPU；在 CPU 上向量化反量化成普通稠密 Tensor，再 `.to(Adreno)` |
| 反量化结果 `.to()` 仍失败 | 反量化结果仍保留 `GGMLTensor` 子类 | 先 `.as_subclass(torch.Tensor)` 再迁移 |
| frame chunk `output[start:end].copy_(chunk)` 失败 | DML 切片 copy_ 不支持/报错 | 改 `torch.cat` 拼接各 chunk 输出 |
| `copy_` 后 next `.to` 仍有时报 UnicodeDecodeError | Windows 上 DML 原生错误是 GBK 字节，PyTorch 解码成 UnicodeDecodeError，掩盖了真实 DML OOM | 查看日志中的 `dml_heap_allocator.cc:120 DML allocator out of memory!` 判定 |
| 512px VAE 解码 OOM | diffusers 0.37 `enable_tiling()` 无参数；`tile_sample_min_size=512` 恰好等于整图，没有实际分块 | 覆写 enable_tiling 后把 `tile_sample_min_size=256`、`tile_latent_min_size=32` |
| tiled_decode 后 `movedim` 报越界 | DML `torch.median` fallback 返回错误形状；实际循环只做一次 | `estimate_augmented` 改为直接 `return result[0]` |

### 3.5 性能与内存实测

**CPU Q5_1 反量化（torch 2.4 CPU 8 线程，ggml_runtime 向量化）**

| 矩阵 | 原始 Q5_1 | 反量化 FP16 | 时间 | 原始字节吞吐 |
|---|---:|---:|---:|---:|
| 1280×5120 | 4.9MB | 13.1MB | 61.7ms | 79.7MB/s |
| 5120×5120 | 19.7MB | 52.4MB | 189.0ms | 104.0MB/s |
| 2560×10240 | 19.7MB | 52.4MB | 167.1ms | 117.7MB/s |

Q8_0 较快：1280×5120 为 46.8ms，5120×5120 为 91.3ms；但这台机器的目标是把权重压进可用空间，所以主选 Q5_1。

**Adreno DML GEMM（同形状参考）**

| 形状 | 时间 | 约 GFLOPS |
|---|---:|---:|
| 1024×1280 @ 1280×5120 | 53.8ms | 249 |
| 2304×1280 @ 1280×5120 | 62.2ms | 486 |
| 9216×1280 @ 1280×5120 | 211.5ms | 571 |
| 2304×5120 @ 5120×1280 | 61.6ms | 490 |

**双缓冲原型**（[bench_q5_double_buffer.py](../build/bench_q5_double_buffer.py)）

- 串行 5 层：403ms
- 后台线程解下一块 + 主线程跑当前 DML GEMM：214ms
- **节省 46.7%**
- 首次 40ms 冷启动，之后下一块反量化基本被 Adreno 当前层计算遮住
- 这只是原型 benchmark；尚未完整集成进 GGUF 加载器；**模型最终推理测试仍使用同步反量化，因此速度不是最终性能**。

**DirectML 显存预算实测**

- 在 DirectML 设备上连续分配 `0.8GB` FP16 块：6 块（5.15GB）成功，第 7 块报 `Could not allocate tensor ... not enough GPU video memory`。
- 这说明 Adreno 可用 DML 预算不足 8–10GB，不能一次放完整 SDXL 权重。
- 曾出现单张量恰好 2.0GB 的 fill/读回异常（边界问题），多块合计 3.4–5.15GB 则正常；不能把“单张量2GB失败”误读成总显存只有2GB。

**小型 UNet（64×64 latent，约512px工作尺度的缩小模型）**

- block offload 下完整前向成功；
- TorchDispatch 统计：850 次 DML 算子调用，265 次 CPU 调用；
- CPU 侧只有 `aten._to_copy`、`aten.arange.start`、`aten.detach`，没有 conv2d/linear/matmul/softmax/SDPA 回退到 CPU。
- 这是覆盖验证模型，不是完整 SDXL。

---

## 4. 本地真实推理走到哪

实际输入是 `spinning_mist_04` 的单角色原画：

```
comic/episodes/ep-001/images/clean/SH009-clean-1.png
```

命令入口：[build/dml_gguf_runner.py](../build/dml_gguf_runner.py)。

### 成功阶段

1. **Q5_1 LayerDiff UNet 加载成功**  
   日志：`unet: 2658 MiB quantized on pinned RAM (streamed)`。没有再把全部 8GB UNet 装进 Adreno。
2. **512px、1 步去噪成功**  
   进度条：`100%|██████████| 1/1 [05:01<00:00, 301.42s/it]`
3. **latent 已保存**  
   [build/dml_latent_512.pt](../build/dml_latent_512.pt)，427,164 字节，2026-12-29 23:39:43。
4. 运行中已开启 `torch_directml.disable_tiled_resources(False)`，整个流程固定 `batch_size=1`；没有用 CUDA autocast/bfloat16 混合精度省显存。

### 失败阶段（按顺序）

| 阶段 | 结果 |
|---|---|
| 完整 FP16 模型直接加载 | 未进入推理。可用物理内存跌到约 0.3GB，出现严重换页风险，已人工停止 |
| 512px Q5_1 去噪 | 成功（5分01秒–5分35秒，取决于内存配置） |
| 512px 标准 VAE 解码 | 首次 DML OOM；给 VAE 设置 256px tile 后通过 |
| 512px TransparentVAE 透明细化解码 | DML OOM（`dml_heap_allocator.cc:120`），到 upsample block 最后的 cat 也撑不住 |
| 256px 重试 | 扩散可完成，但透明 VAE 细化在 `silu` 处仍 DML OOM；降分辨率没有解决 |
| 把透明 VAE 切 CPU FP32 | 该次进程在 0% 附近无 Python 堆栈退出（exit code -1/4294967295），原因未完全确认；不可视为稳定路径 |
| 加 latent 断点后续跑 | 带 `ST_SAVE_LATENTS` 的 512px 1 步扩散成功并保存 latent；因跳过了解码，后续 postprocess 访问不存在 layers 抛 `TypeError`，属于预期。**尚未解码，没有 PSD** |

### 当前留下的最终状态

- 512px 去噪 latent 文件存在，但**没有**对应的完整 LayerDiff PSD。
- 没有在本轮本地链路中生成新的 `.moc3`；应用里的 1 个 HD 仍是前一日用在线 See-through PSD 绑出来的圣白莲。
- `live2d_hd` 批处理报告仍是 `skipped_existing:1, needs_layers:3, needs_source:16`。

---

## 5. 严重事故与自我检讨

这次不是单纯的“模型跑不动”。过程中多次把系统推到换页边缘：

- 完整 FP16 模型加载时，可用物理内存从数 GB 降到 **0.3GB**；
- 后续 Q5_1 测试期间也一度降到 **0.1–0.6GB**；
- Windows 出现 DML OOM 与进程异常退出；
- 用户手动中止后才发现这是实际的桌面机，不是可随便压榨的试验环境。

### 我做错的地方

1. 把“创造条件/不要放弃”误当成可以无边界压测的许可；优先追求“跑起来”，没有把机器稳定性排在第一位。
2. 已经看到可用内存 0.3GB、0.1GB 的明确警告后，仍修改参数继续重试；一次 OOM 后没有立即停止。
3. 明知 FP16 全量 13.4GB 大于安全余量，仍先尝试直接加载，想依赖页面文件兜底。这是错误的工程判断。
4. 只做临时观察，没有预设硬性止损线（例如低于 3GB 必须终止），没有隔离进程/内存上限。
5. 多次重跑都重新加载权重、反复挤占页面文件，把小问题叠加成接近系统卡死的风险。

### 应该怎么做

- 一开始就走 **Q5_1 量化权重 + CPU 反量化 + 分块/流式**，不加载完整 FP16。
- 在独立进程或隔离环境中运行；给 RAM、commit、DML 设置硬上限，系统保留至少 3–4GB 余量。
- 先小模型/小分辨率验证，再逐级放大；任何一次 OOM/跌破安全线立即停止本轮，不自动重试。
- 暂停其他应用（本次事后才关闭 Electron）并记录运行前后可用内存/提交量。
- 重要：即使目标未完成，也必须先停下报告，而不是继续找“也许这次能跑”的配置。

已采取的态度：**不再自行启动全量 FP16 加载或高风险内存试验；后续任何重型运行都要先声明预算、自动止损，并得到明确允许。** 此次事故由我的判断负责，不能归咎于硬件或用户的坚持。

---

## 6. 资产与复现路径

| 内容 | 路径 |
|---|---|
| Q5_1 权重 | [build/seethrough_gguf](../build/seethrough_gguf) |
| 512px latent | [build/dml_latent_512.pt](../build/dml_latent_512.pt) |
| GGUF 推理 runner（实验性） | [build/dml_gguf_runner.py](../build/dml_gguf_runner.py) |
| DirectML+GGUF 适配副本 | [build/local_st_gguf_dml](../build/local_st_gguf_dml) |
| 双缓冲原型 | [build/bench_q5_double_buffer.py](../build/bench_q5_double_buffer.py) |
| 原始 FP16 权重（已校验） | `D:\AI\seethrough_models\{layerdiff3d,marigold}` |
| 官方 SHA 清单与验证结果 | `D:\AI\seethrough_models\expected_sha256.json`、`verification_report.json` |
| 下载器 | [build/download_see_through_models.py](../build/download_see_through_models.py) |
| 下载/校验日志 | `build/seethrough-models-download.log`、[build/seethrough-model-verify.log](../build/seethrough-model-verify.log) |
| DirectML 量化尝试日志 | [build/dml-gguf-savelatent.log](../build/dml-gguf-savelatent.log)、[build/dml-gguf-test.log](../build/dml-gguf-test.log)、[build/dml-gguf-test256.log](../build/dml-gguf-test256.log) |
| 规范接入说明 | [docs/live2d-hd.md](live2d-hd.md) |
| 批处理说明 | [docs/live2d-hd-batch.md](live2d-hd-batch.md) |

> `build/local_st_gguf_dml` 是为本次实验打的补丁副本，包含临时兼容改动和 latent 断点开关；不是经过完整回归的正式发行版。

关键环境变量（只记录，不建议在未设资源上限时直接运行）：

```powershell
# 保存去噪 latent 后提前结束，供新进程解码
$env:ST_SAVE_LATENTS = '...\build\dml_latent_512.pt'
# 从保存的 latent 跳过扩散继续 decode
$env:ST_SAVED_LATENTS = '...\build\dml_latent_512.pt'
# 透明 VAE 细化网络放 CPU FP32（上次测试异常退出，未验证稳定）
$env:ST_TRANSVAE_CPU = '1'
```

---

## 7. 后续工作（必须先满足安全前置）

1. **在独立新进程里只做解码**：从 427KB 的 latent 开始，不再重跑扩散。
2. 对 TransparentVAE 采用显式分块（按 pixel tile + 对应 latent crop，带 overlap 融合）或独立的小内存服务；不能整张 512 透明细化直接塞入 DML。
3. 验证完整 LayerDiff PSD（层数、透明边缘、绘制顺序），再用 `live2d_hd_batch` 生成新 `.moc3`。
4. 至少完成一位新角色的原画→PSD→HD `.moc3`→应用内可加载，再扩大 3 位已有原画的角色。
5. 其余 16 位需要先补高分辨率单角色、正面/近正面原画；不能把低清矢量放大冒充高保真。
6. 后续重型运行必须：
   - 启动前记录并锁定内存/提交量阈值；
   - 进程级内存上限；
   - 单次运行、失败即停、不自动重试；
   - 实时记录可用物理内存，跌破 3GB 立即中止。

---

## 8. 一句话总结

**批量生成器和应用内真实 `.moc3` HD 展示已交付，Q5_1 量化也确实让本地 DirectML 跑完了 512px 的去噪并保存了 latent；但在透明 VAE 解码阶段因激活内存和 DirectML 内存管理失败，未产出完整 PSD 和新 `.moc3`。更严重的是，我在这一过程中忽视了多轮 OOM/0.1–0.3GB 可用内存的警告，给用户的机器带来了接近卡死的风险；这属于我的工程判断和责任，已停止高负载试验。**
