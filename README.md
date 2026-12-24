# Spinning Mist

**本地多角色随机推进小说工作台** · Windows ARM64 · Electron + Python + llama.cpp

你写世界观、人设和设定；骰子决定事件、结局、出镜角色与分支；本地或云端模型扮演角色、写正文；每章完成后可切块、嵌入并写入角色长期记忆。当前版本 **v0.6.5**。

## 当前功能

- **VS Code 风格桌面工作台**：资源管理器、多标签页、章节阅读/编辑、设定文件编辑、关系图、长期记忆检索、时间花费、底部流式现场/控制台/输出面板、命令面板与快捷键。
- **小说生成**：事件/结局骰子、每轮候选分支、出镜角色选择、手动指定骰子、流式显示；未写满目标字数时自动剧情分叉续写，写满后开启新章；支持并发编辑时的安全合并与排队生成。
- **角色与关系**：角色卡、初始关系数值（信任/好感/张力）、有向关系与事件、关系矩阵、人物速记表与地形锚点。
- **控制台**（底部面板「控制台」）：`help` / `status` / `projects` / `open` / `get` / `set` / `ls` / `quick` / `generate` / `run` / `export` / `clear`；支持 `quick` 常用设定速览、`ls` 字段发现、28 个中英文别名、Tab 动态补全、原值→新值回显；写入经过与设定编辑器相同的校验。
- **人名缩写表**：每个作品在速记表 `shorthand.json` 与 `settings.shorthand` 自动拥有「人名缩写表规则」；角色在控制台默认使用 `L/S/G/B` 等缩写（如 `set character L role 领航员`、`set relation L S tension 72`），也接受全名与数字索引；新建角色自动同步简称（如「陆遥」加入后得到 `M`）。
- **角色演员模型**：资源管理器「角色与素材」每个角色下方可直接挑选/切换演员模型（跟随默认、本地、第二本地模型或已配置云端接口）；新建角色随人物创建演员模型并自动获得关系对。模型中心只保留 7 个环节路由（含「角色演员（默认）」）；保存环节路由不会覆盖 `routing.actors`。
- **模型中心**：本地 GGUF 自动扫描、按需启动 `llama-server`；云端 API 接口管理（DeepSeek / OpenAI / 硅基流动 / 通义千问 / Kimi / OpenRouter / 自定义）；按环节路由；生成与嵌入模型下载、断点续传、本地模型切换、记忆向量重建。
- **外部文本导入**：TXT / Markdown / HTML / DOCX 自动分章、预览，导入为新项目或追加到已有项目。
- **导出与备份**：Markdown / TXT 导出；项目归档与恢复；项目库收藏、标签、克隆、重命名、删除。

## 目录结构

```text
spinning mist/
├─ README.md                       ← 本说明
├─ 安装包/
│  ├─ SpinningMist-Setup-0.6.5.exe 最新安装包（132.4 MB）
│  └─ SHA256SUMS.txt              安装包校验值
└─ 源代码/
   ├─ README.md                   源代码说明（导航 + 快速运行）
   ├─ docs/                       分篇文档：功能概览 / 运行与使用 / 测试与构建
   ├─ novel.py                    程序入口（CLI / Web 工作台）
   ├─ llama_ccp/                  Python 后端与 IDE 前端（llama_ccp/web/ide）
   ├─ desktop/                    Electron 桌面壳、图标生成脚本与图标资产
   ├─ installer/                  Inno Setup 安装脚本
   ├─ tools/                      模型下载、mock 模型服务、启动器等工具
   ├─ tests/                      104 项 unittest 测试
   ├─ templates/、examples/       空白项目模板与示例作品
   ├─ projects/                   当前工作区的 2 个作品快照（spinning_mist_01、02）
   ├─ logs/                       界面截图存档
   ├─ start-desktop.cmd           源码启动脚本（需先构建 dist）
   └─ 启动 Spinning Mist.bat      源码启动脚本（同上）
```

不包含：`models/`（约 494 MB 本地 GGUF 权重）、`dist/`（Electron 便携构建产物）、`build/`、`__pycache__`、运行日志与安装版作品数据。模型可在应用内下载，或使用外部模型路径；只想直接使用请安装 `安装包/SpinningMist-Setup-0.6.5.exe`。

## 安装包

- 文件：`安装包/SpinningMist-Setup-0.6.5.exe`（132.4 MB，Windows ARM64）
- SHA256：`9eec4229c3e05e59adb5787bf87d745c7b8c5bfc5ca7c7ce47803febbfdd9c28`（见 `安装包/SHA256SUMS.txt`）
- 校验：`Get-FileHash '.\安装包\SpinningMist-Setup-0.6.5.exe' -Algorithm SHA256`
- 安装：双击 exe；SmartScreen 提示时选择“更多信息 → 仍要运行”。安装到 `%LOCALAPPDATA%\Programs\llama-ccp`，创建桌面/开始菜单快捷方式。
- 升级/卸载保留 `backend\projects` 作品数据；应用名/发布者/快捷方式/图标统一为 Spinning Mist（单颗切面五角星）。

## 从源代码运行

环境：Python 3.13（Windows ARM64）；Web 工作台主要使用标准库。

```powershell
cd 源代码
python -X utf8 novel.py ui --port 8781 --no-open --project projects\spinning_mist_01
# 浏览器打开 http://127.0.0.1:8781/ide
```

- `python -X utf8 novel.py --help` 查看 CLI 子命令。
- 源码目录自带 `projects/` 两个作品快照（01 2 章、02 1 章）；直接启动即可浏览。
- 模型：在「模型中心」配置本地模型路径/下载模型，或填写云端 API；`.env` 非必需。

## 测试

```powershell
cd 源代码
python -X utf8 -m unittest discover -s tests
```

当前 **104 项**全部通过；重点覆盖控制台（设置/生成/缩写/具名角色与关系）、角色演员模型、人名缩写表迁移与同步、外部文本导入、嵌入模型下载与记忆重建、并发编辑/排队、地形与关系矩阵等。

## 构建桌面版 / 安装包（可选）

桌面壳需要本机已有 **ARM64 Electron 运行时**；安装器需要 **Inno Setup 6**；后端单文件打包需要 **PyInstaller**。

1. 桌面壳（生成 `dist\llama-ccp-win32-arm64`）：

   ```powershell
   node desktop\build.mjs
   ```

   默认从本机已安装的 Electron 运行时复制；也可用环境变量 `ELECTRON_DIST` 指向包含 `electron.exe` 的 ARM64 `dist` 目录。图标需要时：`python -X utf8 desktop\make_icon.py`。生成后可用 `start-desktop.cmd` / `启动 Spinning Mist.bat` 启动，或运行 `desktop\create_shortcut.ps1`。

2. 打包后端单文件：

   ```powershell
   python -m PyInstaller --noconfirm --clean --onefile --name llama-ccp-backend `
     --add-data "llama_ccp\web;llama_ccp\web" --add-data "templates;templates" --add-data "examples;examples" `
     --collect-submodules llama_ccp novel.py
   ```

3. 按 `installer\llama-ccp.iss` 的清单准备 staging 目录（Electron 运行时、桌面 app 文件、后端 exe、源码/工具/模板/示例/起始项目与图标），用 Inno Setup 的 `ISCC.exe` 编译生成 `SpinningMist-Setup-0.6.5.exe`。

## 数据与说明

- `源代码/projects/` 是工作区作品快照（01、02），已去掉运行日志与临时 trace。安装版另有用户数据（含空白草稿 `spinning_mist_03 · 站`），升级保留。
- 使用本地大模型时，请确认 `settings.json` 里的模型路径与 `llama-server.exe` 路径在本机存在；首次生成按需加载，关闭应用会释放由本应用启动的本地模型。
- 使用云端接口时，API Key 仅保存在本机项目 `settings.json` 的 provider 配置中（不在界面回显）；建议不要提交含真实 Key 的 `settings.json`。
- 界面截图存档位于 `源代码/logs/`；更多开发与构建说明见 `源代码/README.md` 与 `源代码/docs/`。

## GitHub

- 仓库：<https://github.com/qian491/spinningmist>
- 发布页：<https://github.com/qian491/spinningmist/releases/tag/v0.6.5>
- 最新安装包：<https://github.com/qian491/spinningmist/releases/download/v0.6.5/SpinningMist-Setup-0.6.5.exe>

当前仓库为私有仓库（内容包含作品正文快照与本地路径）；如需公开可在仓库 Settings 中调整可见性。
