# 测试与构建

[← 返回源代码说明](../README.md)

## 模块地图

| 路径 | 作用 |
|---|---|
| `novel.py` | CLI / Web / 桌面后端入口 |
| `llama_ccp/cli.py`、`web.py` | 命令行与 Web API（stdlib HTTP + SSE）；项目库、设定保存校验、模型路由、角色/缩写表/导入/地形/记忆等接口 |
| `llama_ccp/engine.py` | 一轮生成编排：导演、演员、旁白、关系评估、流式事件、计时、记忆入库 |
| `llama_ccp/config.py` | world / characters / relations / settings 读取、默认值与校验 |
| `llama_ccp/llm.py`、`server.py`、`model_hub.py`、`model_scan.py` | OpenAI 兼容请求、本地 llama-server/嵌入服务管理、云端 provider 与模型下载、GGUF 扫描 |
| `llama_ccp/memory.py`、`embedding.py` | 切块、向量库持久化、语义检索、嵌入客户端 |
| `llama_ccp/shorthand.py`、`console.py` | 人物速记/人名缩写表/AR(1)/地形锚点；控制台解析与路径工具 |
| `llama_ccp/text_import.py`、`relation_matrix.py`、`rng.py`、`prompts.py`、`concurrent.py` | 文本导入、关系矩阵、骰子、提示词、并发合并 |
| `llama_ccp/terrain*.py` | 地形 3DGS 摘要、检查与重对齐 |
| `llama_ccp/web/ide/` | 桌面 IDE 前端（`index.html` / `theme.css` / `app.js`，原生 JS/CSS） |
| `desktop/` | Electron 主进程、preload、splash、构建脚本、图标源码与资产 |
| `installer/` | Inno Setup 安装脚本与安装版启动器 |
| `tests/` | 104 项 unittest |

## 测试

```powershell
python -X utf8 -m unittest discover -s tests
```

当前 **104 项**全部通过，覆盖：配置与事件牌堆、骰子与保底、导演约束、演员私有信息隔离、流式事件与计时、关系更新与回退、长期记忆入库/检索/重建、Web API、设定校验、控制台命令与编号、角色演员模型、人名缩写表迁移与同步、文本导入、嵌入模型下载、并发合并与排队、地形与关系矩阵、扫描重命名等。

## 桌面壳构建

需要 ARM64 Electron 运行时（通过环境变量 `ELECTRON_DIST` 指向含 `electron.exe` 的目录，或把 Electron 运行时放在 `node_modules/electron/dist`）：

```powershell
node desktop\build.mjs
```

- 输出：`dist\llama-ccp-win32-arm64`（Electron 运行时 + `resources\app` 桌面应用资源）。
- 需要重新生成图标时：`python -X utf8 desktop\make_icon.py`（Pillow；输出 PNG/ICO/SVG）。
- 快捷方式：`powershell -ExecutionPolicy Bypass -File desktop\create_shortcut.ps1`。
- 启动：`start-desktop.cmd` 或 `启动 Spinning Mist.bat`（依赖已构建的 `dist`）。

## 打包安装包（Inno Setup 6）

1. PyInstaller 打后端单文件：

   ```powershell
   python -m PyInstaller --noconfirm --clean --onefile --name llama-ccp-backend `
     --distpath build\backend-exe --workpath build\backend-pyi-work --specpath build\backend-pyi `
     --add-data "llama_ccp\web;llama_ccp\web" --add-data "templates;templates" --add-data "examples;examples" `
     --collect-submodules llama_ccp novel.py
   ```

2. 准备 `build\installer-stage`：把 `dist\llama-ccp-win32-arm64` 放到 `runtime\`；把后端 exe、源码、`tools/`、`templates/`、`examples/`、起始 `projects/` 与 `llama-ccp.ico` 放到 `backend\` 等 `installer\llama-ccp.iss` 指定的位置。
3. 用 Inno Setup 的 `ISCC.exe` 编译 `installer\llama-ccp.iss`，输出 `SpinningMist-Setup-0.6.5.exe`。

## 界面截图

`logs/` 保存 120 张界面与验收截图（桌面工作台、控制台、模型中心、角色与缩写表、多项目检查等）；它们不参与运行与测试。
