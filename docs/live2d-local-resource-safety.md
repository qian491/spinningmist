# 本地 Live2D 实验 · 资源保护清单

更新：2026-12-30（30步内存压测之后）

## 硬规则

1. **系统可用物理内存不得低于 1.56 GiB**（整机 15.61 GiB 的 10%）。达到或低于该值：
   - `mem_guard_run.py` 自动终止完整进程树；
   - 返回码 **124**，调用者必须停止，不得自动重试、不得调低阈值。
2. **轮询间隔 0.05 秒**；同时记录最低 available、峰值 RSS、总时间。
3. 一次只跑一个重型任务；每步/每帧独立进程；步级 checkpoint 保存
   `latents + scheduler state + generator state`。
4. 所有重型 Python 子进程以 **BELOW_NORMAL_PRIORITY_CLASS** 创建
   （Popen `creationflags=0x4000`；不要在 spawn 后 `.nice()`，Windows 会拒绝）。
   当前可用的是逻辑“低优先级”，不是 CPU 硬上限；任务仍可能让CPU很忙。
5. 不覆盖已确认可用的安装版项目数据；所有实验先写 `build/` 临时项目。
6. 每次有可保留的产物立刻备份到 `backups/`（大权重缓存除外）。

## 标准调用

```powershell
& build\directml_venv\Scripts\python.exe -X utf8 build\mem_guard_run.py `
  --min-available-gb 1.56 --poll-seconds 0.05 -- `
  <python> <experiment.py> ...
```

- 被杀时 guard 输出 `killed_by_guard=True min_available_GiB=...` 并返回 **124**。
- 看到 124：只记录事实，不再重试同一个配置来“赌”内存方差。

## 已经验证有效的内存工程（按顺序保留）

- Q5_1 量化 + GGUF mmap 零拷贝权重；
- `GGUFReader` 加载每32张量后 `EmptyWorkingSet` 回收文件页；
- 量化 UNet block-level group offload，dense 参数一次只入一个block；
- 只加载 `trans_vae.encoder`（18张量），decoder 留空；
- `temporal_token_chunk=128`；
- 反量化权重 LRU：80/96MB；`EmptyWorkingSet` 每次量化前向后调用；
- `ST_TRIM_ONLOAD=1`（onload 后再 trim；省约0.08GiB，但慢一点）；
- 已完成一次 Q5→FP16 磁盘权重缓存（1059个文件、7.43GB、sha1(t.name).pt），
  但**当前loader默认仍会回退反量化**，只有设置 `ST_DENSE_WEIGHT_CACHE_DIR` 才读取。

## 已知失败/不可当作成功

- 5步 SDE body+head 能跑完（512px，磁盘缓存后约60秒/步），但整图仍是块状；
  alpha 几乎全饱和，**不是高保真成品**。
- 30步 SDE：第1步最低1.44~1.60GiB，被护栏终止，未产生checkpoint。
- 30步 SDE、504px：仍被杀（1.44GiB），降分辨率未降低该峰值。
- dpmsolver++ 5步：第1步在1.50GiB被杀，尚无质量证据。
- Hyper-SD/Hyper-SDXL 4步 LoRA：外网下载不可达，本机没有文件，未验证。
- Marigold：已修 Float64/VAE device 边界并通过加载，但未完整跑完（无完整 PSD）。
- 直接语义PSD（不依赖Marigold）曾生成 `satori.moc3`，但layer质量差，QA 4 warnings；
  只能作为管线证明，不能宣称高保真。

## 重要文件 / 备份

- 保护备份：`backups/live2d-local-20261230-s30-research-checkpoint/`
  （348文件、67.1MB；含5步图层、1步moc3、步级checkpoint、脚本、文档）
- 大缓存：`build/dense_weight_cache/layerdiff`（约7.4GB，1059个FP16权重）
- 5步最终latent：`build/dml_body_latent_512_s5.pt`、`build/dml_head_latent_512_s5.pt`
- 5步直接PSD：`build/dml_step5_test/SH009-clean-1/direct_semantic_s5.psd`
- 1步临时新moc3（QA4，不达标）：
  `build/dml_auto_rig_direct/project/live2d_hd/satori/satori.moc3`
- 先前正式可用的安装版圣白莲HD：未改动；安装在
  `C:\Users\ASUS\AppData\Local\Programs\llama-ccp\backend\projects\spinning_mist_04\live2d_hd`

## 资源事件摘要（必须铭记）

曾因加载完整 FP16 权重、反复重试，把可用物理内存压到 **0.3GB→0.1GB**，系统开始严重换页，
用户手动中止；另一次逐帧解码峰值让任务管理器显示内存>90%、CPU>90%。之后引入
guard/0.05s轮询、Q5_1+mmap、步级隔离。**资源风险优先于任务进度。**
