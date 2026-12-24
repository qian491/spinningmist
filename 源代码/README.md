# Spinning Mist · 源代码说明

**本地多角色随机推进小说工作台** · Windows ARM64 · Python + Electron + llama.cpp · 当前版本 **v0.6.5**

这是 Spinning Mist 的完整源代码目录：Python 后端、原生 JS/CSS IDE 前端、Electron 桌面壳、Inno Setup 安装脚本、测试与示例。

## 文档导航

- [功能概览](docs/FEATURES.md) — 小说生成、设定与角色、演员模型、控制台与缩写表、模型中心、导入导出
- [运行与使用](docs/USAGE.md) — 环境、Web/桌面/CLI 运行、模型配置、控制台速查、数据与边界
- [测试与构建](docs/DEVELOPMENT.md) — 模块地图、104 项测试、桌面壳构建、安装包打包

## 目录

```text
源代码/
├─ README.md                本说明（导航 + 快速运行）
├─ docs/
│  ├─ FEATURES.md           功能概览
│  ├─ USAGE.md              运行与使用
│  └─ DEVELOPMENT.md        测试与构建
├─ novel.py                 CLI / Web 工作台入口
├─ llama_ccp/               Python 后端；web/ide/ 为桌面 IDE 前端（原生 JS/CSS）
├─ desktop/                 Electron 壳（main.js / preload.js / splash.html）、build.mjs、图标源码与资产
├─ installer/               llama-ccp.iss（Inno Setup 6）与 launch-installed.cmd
├─ tools/                   mock llama server、模型下载、启动器等
├─ tests/                   104 项 unittest
├─ templates/、examples/    空白模板与 mist_harbor 示例
├─ projects/                工作区 2 个作品快照（spinning_mist_01、02）
├─ logs/                    界面截图存档
└─ start-desktop.cmd、启动 Spinning Mist.bat   桌面版启动脚本（需先构建 dist）
```

## 快速运行

```powershell
python -X utf8 novel.py ui --port 8781 --no-open --project projects\spinning_mist_01
# 浏览器打开 http://127.0.0.1:8781/ide
```

- 项目库与全部作品：不带 `--project` 启动 `python -X utf8 novel.py ui --port 8781 --no-open`。
- CLI 子命令：`python -X utf8 novel.py --help`。
- 测试：`python -X utf8 -m unittest discover -s tests`（104 项）。
- 模型、控制台、构建与安装说明见上方三个文档。

## GitHub

- 仓库：<https://github.com/qian491/spinningmist>
- 发布页：<https://github.com/qian491/spinningmist/releases/tag/v0.6.5>
- 安装包：<https://github.com/qian491/spinningmist/releases/download/v0.6.5/SpinningMist-Setup-0.6.5.exe>
