# 本地 See-through 30 步生成结果（古明地觉 / satori）

日期：2026-12-31

## 结果

- 本地 Q5_1 LayerDiff3D、Adreno DirectML、512px、30步 body + 30步 head，全部在
  1.56GiB available 内存护栏下完成。
- 最终 body/head 的 `latents` 与 x0 逐位一致。
- 正确解码必须使用：
  - 独立只加载 VAE 的进程；float32；无 tiling；VAE 前 `gc.collect()` + `EmptyWorkingSet`
  - TransparentVAE 在 CPU float32 上跑原始 8 次翻转/旋转 + median；
  - 解 `x0`（最后一步 model_outputs），不是解中间带噪 latents。
- 24 层 PSD：`build/s30_psd/direct_semantic_s30.psd`（16 非空层）；
  layer 顺序修复过：neck/topwear 等衣服在 head 下，headwear 在 front hair 下。
- 批量 CLI（staging 项目）：
  `python -m llama_ccp.live2d_hd_batch --project build/spinning_mist_04_stage --only 古明地觉 --psd-root build/s30_psd --force`
  结果 `built`。
- 新模型：`build/spinning_mist_04_stage/live2d_hd/satori/satori.moc3`
  - 4,884,800 bytes；magic `MOC3`
  - 26 parts / 31 parameters / 20 motions / physics
  - `qa_warning_count=0`
  - 自动绑定输出：左右眼素材/开合层、pupil_l/r、eye_white_l/r、8_mouth_cavity、blush；
    cdi3 parts 还包含 `00_hair_back`、`01_neck`、`05/06_face_base`。

## 已知 QA 发现

- 原始 v1 的 `headwear` 只剩一条紫色帽檐带；`nose` 偏环状。
- **v2 已修复**：用源图暗紫主连通域 `(208,100,124,62)`（hue110–165/sat>25/V<150）
  自动生成完整帽冠 headwear 层；移除坏 nose 层；mouth 保留（源图本来是小口）。
  修复后重新跑批量CLI仍 QA 0 warnings：parts 26→25（去掉nose），params31/motions20。
  v2 模型：4,821,824 bytes。PSD：`build/s30_psd_v2/direct_semantic_s30_repaired.psd`；
  预览：`build/s30_fixed_composite_preview_checker.png`。
- 右眼缺失/灰眼已由 head pass 的左右独立 iris/white/lash/brow 修复。
- 下脸“肉粉色便利贴”是之前层序错（neck/topwear 在 head 上）；修复后消失。
- v2 修复后自动绑定 QA 0 warning；嘴型小与原图一致。

## 部署阻碍

- 2026-12-31：权限策略变为 danger-full-access 后，venv Python 写安装项目
  `live2d_hd_work` 仍间歇 WinError 5；PowerShell 建目录/写文件成功。最终用
  **PowerShell Copy-Item** 将已 QA 的 staging `live2d_hd/satori` bundle 原样复制到
  实际安装项目。
- 实际项目 `...\spinning_mist_04\live2d_hd\satori\satori.moc3` 已存在（4,821,824 B），
  与 staging 的 SHA256 相同；manifest：25 parts / 31 params / 20 motions / QA0。
- 批量器 `existing_hd_by_name(实际项目)` 返回 `['圣白莲', '古明地觉']`，
  `satori.model3.json` 引用 `satori.moc3`、20 motions。圣白莲未动。
- 测试用的空 `live2d_hd_work` 目录已清理。
- `_batch_report.json` 保持原样（备份在 `build/batch_report_before_s30_install.json`）。

## 可复现文件

- `build/dml_body_x0_512_s30.pt`, `build/dml_head_x0_512_s30.pt`
- `build/x0_s30_decode_notile/` 13 body RGBA
- `build/x0_s30_head_decode_notile/` 11 head RGBA
- `build/s30_full24_composite_notile_v2_checker.png`
- `build/s30_spinningmist_batch_report.json`
- `build/s30_spinningmist_batch_report_real.json`（真实项目失败报告）
