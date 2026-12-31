# Live2D 高保真（Cubism .moc3）接入说明

从 2026-12-29 的本地热更新起，`spinning_mist_04` 的 Live2D 工坊会**优先加载真实 Cubism `.moc3`**，而不是先展示矢量草稿。

## 数据目录

高保真模型放在项目内：

```
<project>/live2d_hd/<id>/
  manifest.json
  <id>.model3.json
  <id>.moc3
  <id>.cdi3.json
  <id>.physics3.json
  <id>.*.motion3.json
  textures/*.png
```

`manifest.json` 记录角色显示名、模型/moc 文件名、部件数、参数数、动作组、QA 警告和来源。只有 manifest、model3.json 与 `.moc3` 都存在时才会在工坊中标记 HD。项目内旧的 `live2d/`（Live2D Lite）继续保留作为缺 HD 角色的草稿回退，UI 用 `HD` / `Lite` 标签区分。

## 后端接口

- `GET /api/projects/<pid>/live2d`：原有模型列表；每个模型新增 `hd` 字段，payload 增加 `hd_count`。
- `GET /api/projects/<pid>/live2d-hd?name=<角色名>`：只返回高保真模型描述与 `model_url`。
- `GET /api/projects/<pid>/live2d-hd-file/<id>/<相对文件>`：读取 `live2d_hd/` 内的 `.moc3`、JSON 或纹理，带路径逃逸防护。
- `/hd/player.html`、`/hd/player.js`、`/hd/vendor/*`：应用内置的 Cubism Web 播放器与运行时。

## 前端

- 打开 Live2D 工坊时优先选中有 HD 的角色，侧栏按 HD 在前排列；`Lite` 角色明确标为草稿。
- HD 舞台是同源 iframe 中的 `pixi-live2d-display` + 官方 `live2dcubismcore.min.js`。
- 表情/动作/说话/眼神跟随通过 `postMessage` 发给 player；player 使用 `model.motion(...)` 驱动真实动作，`StopAllMotions` + Idle 优先级 1 做复位，避免高优先级动作卡住后续切换。
- `ParamEyeLOpen`、`ParamMouthForm`、`ParamAngleX`、`ParamMouthOpenY` 等是由 `.moc3` 的 Cubism 核心实际计算的，不是 CSS/SVG 模拟。

## 当前数据

- `spinning_mist_04`：20 个角色，`hd_count=1`（圣白莲，24 部件 / 31 参数 / 20 动作组 / 6.17MB `.moc3`）。
- 其余 19 位仍是明确标记的 `Lite` 草稿，等本地批量生成器产出 HD 后自动升级。
- 批量生成器见 `docs/live2d-hd-batch.md`。

## 验证记录

- 全量单测：231 passed（含 HD API、HD 模型扫描和批量生成器测试）。
- 真实 IDE headless 验收（1480×1040，Edge）：自动选中圣白莲 HD；`#l2d-hd-frame` 加载 31 参数、20 动作组，Idle 呼吸参数持续变化；点“微笑”后 `ParamMouthForm=1`；`Head_yaw` 后 `ParamAngleX=30`；说话按钮后 `ParamMouthOpenY=1`；切到博丽灵梦时显示带 Lite 标签的 SVG 回退；`window.__uiErrors=[]`。

截图：`docs/live2d-hd-app.png`（即 `build/v0.11-hd-live2d-studio.png`）。
