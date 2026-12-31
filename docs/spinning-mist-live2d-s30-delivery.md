# Spinning Mist 本地 See-through 30步 Live2D — 本次交付清单

日期：2026-12-31

## 1. 最终结果（已写入实际 spinning_mist_04 项目）

- 角色：古明地觉 / **satori**
- 原画：`backend/projects/spinning_mist_04/comic/episodes/ep-001/images/clean/SH009-clean-1.png`
- `.moc3`：
  `C:\Users\ASUS\AppData\Local\Programs\llama-ccp\backend\projects\spinning_mist_04\live2d_hd\satori\satori.moc3`
  - **4,821,824 bytes**
  - **25 parts / 31 parameters / 20 motions / physics**
  - **qa_warning_count = 0**
  - magic `MOC3`
- PSD：
  `...\spinning_mist_04\live2d_hd_psd\古明地觉.psd`（1,937,402 B）
- `/api/projects/spinning_mist_04/live2d` → `hd_count=2`
  （圣白莲 + 古明地觉；圣白莲未改动）
- 预览：`build/s30_fixed_composite_preview_checker.png`
- 24层（实际有效层15）与接触表：
  `build/s30_x0_contact_sheet_notile.png`
  `build/s30_head_contact_sheet_notile.png`

## 2. 本地 See-through 30 步（512px）

- Q5_1 GGUF：`build/seethrough_gguf/layerdiff3d-Q5_1.gguf`
- 权重缓存：`build/dense_weight_cache/layerdiff`
- 配置：
  - stream=True, spatial_frame_chunk=1, temporal_token_chunk=0, feed_forward_chunk=1, spill=False
  - weight cache 0（因72MiB在body step13会到1.54GiB被1.56GiB护栏终止）
  - 内存护栏 available >= 1.56GiB，poll 0.05s
- body 30步 + head 30步均完成；最终 latents == x0
- 关键文件：
  - `build/dml_body_x0_512_s30.pt` / `dml_body_latent_512_s30.pt`
  - `build/dml_head_x0_512_s30.pt` / `dml_head_latent_512_s30.pt`
  - body checkpoints：`build/dml_s30_body_steps_v3/step_0001..0029.pt`
  - head checkpoints：`build/dml_s30_head_steps_v1/step_0001..0029.pt`
  - body decode：`build/x0_s30_decode_notile/`（13层）
  - head decode：`build/x0_s30_head_decode_notile/`（11层）

### 解码重要固定结论

- 不能解中间带噪 latents；要解 scheduler 的 **x0**（`model_outputs[-1]`）。
- SDXL VAE 在 Adreno DML FP16 下 round-trip 坏（corr -0.20）；**必须 float32**。
- 只加载 VAE 的独立进程 + no-tiling f32 512：min available约1.8–2.4GiB，无接缝。
- TransparentVAE 用 CPU float32，**8次旋转/翻转+median**；1线程避免CPU冲100%。
- 解 body 13帧、head 11帧，全程按内存guard。

## 3. QA/质量修复（v2）

- 下脸“肉粉便利贴”：是合成顺序错，neck/topwear不应压head；修复后消失。
- 右眼/左右眼：head pass生成独立 irides/eyewhite/eyelash/eyebrow；与body合成后眼正常。
- 自动绑定还会补 `8_mouth_cavity.png`（口腔）、左右眼开合层、blush。
- 帽冠：原始 headwear 仅剩紫色帽檐带 → v2 用源图暗紫主连通域
  `(208,100,124,62)` 自动生成完整贝雷帽 headwear 层。
- 环状鼻子：v2 PSD 移除 nose 层；mouth 保留（源图本来小口）。
- v2 PSD：`build/s30_psd_v2/direct_semantic_s30_repaired.psd`
- 仍属自动生成，不是人工级精修；v2修复启发式针对这张暗紫贝雷帽图；无自信区域时会回退原headwear。

## 4. 集成到 Spinning Mist（已完成）

### 安装版后端新增/更新

`C:\Users\ASUS\AppData\Local\Programs\llama-ccp\backend\llama_ccp\`

- `live2d_hd_batch.py`（从工作区部署）
- `hd_vendor/`（391文件，约8.1MB，原先缺失）
- `local_s30_bridge.py`（原画→本地30步编排桥）
- `web.py`（新增批量API/后台任务）
- `web/ide/live2d-ui.js`（新增按钮/轮询）

### 同一按钮/API（原画→30步见通→PSD→moc3）

`POST /api/projects/spinning_mist_04/live2d-hd/batch`

```json
{"names":["古明地觉"],"from_source":true,"regenerate_psd":true,
 "force":true,"steps":30,"resolution":512}
```

- GET 同一路径返回 `idle/running/done/failed` + tasks。
- from_source：读 `live2d_hd_psd/source_map.json` → `local_s30_bridge.generate_psd`
  → `build/local_s30_generate_psd.py`（body/head 30步并复用checkpoint、decode、
  自动crop、自动修复、PSD）→ `live2d_hd_psd/<name>.psd` → 同一个 `run_batch` 绑定。
- 中间workdir在 `build/spinning_mist_work/<slug>/s30`（directml venv Python写
  Program Files会WinError5，所以中间产物放工作区，再由server Python复制PSD回项目）。
- UI：
  - 侧栏：**高保真HD批量生成（原画→PSD→moc3）**
  - HD详情：**从原画重建当前HD**

### App运行方式

- 旧 `llama-ccp-backend.exe` 已改名备份为 `llama-ccp-backend.exe.bundled-backup`。
- Electron 现在用源码Python后端：8765由
  `C:\Users\ASUS\AppData\Local\Programs\Python\Python313\python.exe` 监听。
- 为什么之前批量器没集成：先前只做了工作区独立CLI，且安装版有exe优先启动，
  导致改源码也不生效；现在 API/UI/源码后端的链路已打通。

## 5. 已通过的集成测试

- GET 8765 `/live2d-hd/batch` → 200 idle
- dry-run：`would_build=1`
- 真实 force（已有PSD）：`built=1`
- **from_source 真实API测试**：`status=done`，`counts={"built":1}`，
  `task.source` 正确为 SH009，`part_count=25`。
- UI的HTTP返回包含 from_source 与「原画→PSD→moc3」按钮。

### 说明

from_source 测试复用了已完成的body/head checkpoints与decode产物（所以只花几十秒完成
PSD装配+重新绑定）；冷启动从零跑需要约数小时。单个30步推理链条此前已经实际完整跑通，
编排器在没有checkpoint的workdir时会从step0开始。

## 6. 保护/备份/回滚

- 原文备份：`build/install_integration_backup/`（web.py、live2d-ui.js）
- 旧batch report备份：`build/batch_report_before_s30_install.json`
- 旧exe：`...\backend\llama-ccp-backend.exe.bundled-backup`
- 工作区备份：`backups/live2d-local-20261230-s30-research-checkpoint`
- 资源保护：`build/mem_guard_run.py`（已有内存CPU guard，可选CPU guard）
- `docs/live2d-local-resource-safety.md`
- 未改圣白莲模型。 

## 7. 继续前需注意

- 工作区 `build/`、DirectML venv、GGUF和权重缓存是本机路径依赖；移动路径会失效。
- 如果app更新/重装，可能恢复 `llama-ccp-backend.exe` 并覆盖源码补丁，需要重新应用集成。
- `live2d_hd_psd/source_map.json` 目前只指定古明地觉→SH009；其他角色需向source_map补源或依赖自动发现。
- 当前from_source的v2修复是针对性启发式（暗紫贝雷帽），换角色可能需要调整/关掉profile。
