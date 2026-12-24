# 运行与使用

[← 返回源代码说明](../README.md)

## 环境

- Windows ARM64，Python 3.13（Web 工作台主要使用标准库）。
- 桌面壳运行需要本机 ARM64 Electron 运行时与已配置的模型；图标/打包可选需要 Pillow、PyInstaller、Inno Setup 6。
- 本地模型可为 GGUF + `llama-server.exe`（CPU 后端）；也可使用云端 OpenAI 兼容 API。

## 运行方式

### Web 工作台

```powershell
python -X utf8 novel.py ui --port 8781 --no-open --project projects\spinning_mist_01
# 浏览器打开 http://127.0.0.1:8781/ide
```

- 项目库与全部作品：不带 `--project` 启动 `python -X utf8 novel.py ui --port 8781 --no-open`。
- 也可以使用已安装的桌面版（`SpinningMist-Setup-0.6.5.exe`）；安装版数据位于 `%LOCALAPPDATA%\Programs\llama-ccp\backend\projects`，升级不会覆盖。
- 源码内的 `start-desktop.cmd` / `启动 Spinning Mist.bat` 依赖已构建的 `dist\llama-ccp-win32-arm64`；构建方式见 [测试与构建](DEVELOPMENT.md)。

### CLI

```powershell
python -X utf8 novel.py --help
```

常用子命令包括配置检查、生成、新建项目、角色描写、导出、进度、记忆检索与时间花费；详见 `--help` 输出。

## 模型配置

- 每个项目的 `settings.json` 保存模型配置：
  - `llm`：主生成模型（mode / base_url / engine_path / model_path / temperature / max_tokens / server 等）
  - `embedding`：长期记忆向量模型（model / engine_path / model_path / pooling / ctx_size 等）
  - `features`：长期记忆、关系评估等开关
  - `routing`：按环节路由（director / actor / narrator / description / summary / relations / inspector / actors）
  - `providers`：云端 OpenAI 兼容接口（label / base_url / model / api_key 等）
- 应用内「模型中心」可可视化配置与下载模型；生成模型与嵌入模型下载预设支持断点续传。
- 真实使用云端接口时，API Key 只保存在本机 `settings.json`（或环境变量）；不要把含真实 Key 的配置提交到公开仓库。
- 使用本地模型前，确认 `llm.engine_path`、`llm.model_path`、`embedding.*` 在本机存在；首次生成/检查时按需加载，关闭应用会释放由应用启动的本地模型。

## 控制台速查

底部面板「控制台」支持以下命令（`help` 查看完整列表）：

```text
quick                       常用设定速览（含当前值、角色/关系、缩写示例）
ls characters               人名缩写表 + 角色列表
ls characters[L]            查看 L 角色的字段（当前值与说明）
ls relations                关系对摘要与可设置字段
ls settings.shorthand       人名缩写表规则与开关
get character L             读取角色（也接受全名）
get characters[L].role      读取单个字段
set character L role 领航员  修改角色字段（显示原值 → 新值）
set relation L S tension 72 修改关系数值（也接受全名；自动规范 L|S 顺序）
set target 2500             常用别名：目标字数
set memory off              长期记忆开关（on/off/开/关）
generate 让主角发现新的线索  启动真实生成（进度/日志显示在控制台）
status / projects / open <目录名> / export [md|txt] / clear
```

- 人名缩写由每个作品的速记表规则自动生成（拼音首字母，冲突时顺延，26 个字母用完后 `AA`、`AB`…，已有角色代号保持稳定）；示例作品为 `L=林雾、S=沈砚、G=顾潮、B=白鹭`。
- Tab 会按当前项目动态补全路径（如 `get characters[L` → `get characters[L]`）；`↑/↓` 翻命令历史。
- 写入经过与设定编辑器相同的校验；正在运行的生成任务继续使用开始时的设置，下一次生成/角色入戏使用新设置。
- 关闭控制台缩写展示：`set settings.shorthand.use_name_abbreviations_in_console false`；恢复设为 `true`。

## 资源管理器与模型中心

- 角色与素材：每个角色下方为演员模型下拉（跟随默认 / 本地 / 第二本地模型 / 云端接口）；动作栏「新建角色」可填写角色名、定位、性别、年龄、性格、目标、说话风格与演员模型。
- 模型中心「模型分工」只包含 7 个环节；角色演员模型在资源管理器设置；保存模型分工不会改动已有角色演员模型。
- 删除云端接口时，使用它的环节与角色路由自动回落 `primary`。

## 数据与边界

- `projects/` 是工作区快照（01 2 章、02 1 章）；安装版用户数据位于 `%LOCALAPPDATA%\Programs\llama-ccp\backend\projects`。
- 模型权重（GGUF）不随源代码分发；`models/`、`dist/`、`build/` 等均为本机运行/构建产物，不在源码包中。
- 第三方模型与 API 服务遵循其各自许可与条款；本项目用于本机个人创作与本地测试。
- 安装版内的 `spinning_mist_03 · 站` 为 0 章空白草稿（占位角色「主角」「角色二」），功能正常；正式生成前建议先完善设定。
