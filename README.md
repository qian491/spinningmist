# Spinning Mist

**本地多角色随机推进小说工作台** · Windows ARM64 · Electron + Python + 多模型

你写世界观、人设和设定；骰子决定事件、结局和候选分支，导演模型选角并排出人物出场顺序；本地或云端小模型扮演角色、写正文；每章完成后写入角色长期记忆。当前版本 **v0.7.0**。

> 这个仓库是发布目录：`README.md` 只留在根目录，源码在 `源代码/`，安装包在 `安装包/`，使用与构建文档在 `docs/`。源码目录不再混入 README、私人作品、模型权重或运行日志。

## v0.7.0 更新重点

- **上下文按在场角色裁剪**：导演仍拿紧凑全名册用于选角；演员、旁白、审查模型只获得**本轮在场角色**的速记块（关系只保留同场对，锚点只留同场）。当前《幻想乡梦隙录》实测该块从全量 6,445 字符降到 238 字符（-96.3%），审查提示也复用同一块，去掉重复的完整关系描述与大段角色卡原文。
- **独立审查模型（reviewer）**：新增独立路由与 JSON 验收关卡。每位演员输出后，审查模型核对导演走向、事件/结局、同场名单、角色设定与前文，判断是否跑题、替别人说话/行动、让名单外角色入场、出戏、泄密或违背连续性；旁白成稿后也会再审一次。未通过会带着具体违规引用和修改意见退回重写（默认重试 1 次）；仍不通过则本轮不提交。章节记录保存 `independent_review` 审核结果，模型中心可单独指定审查模型。
- **独立路由自动选择**：`routing.reviewer = "auto"` 时，为每位演员选择不同于其演员路由的已配置模型；旁白也选与旁白不同的路由。若只有同一个模型可用，会在记录与界面标明“未执行/跳过的独立审查”，而不会假装通过。可在「模型中心 → 模型分工 → 独立审查模型」指定明确路由。默认开启 `features.independent_review=true`，可用 `generation.review_retries` 调整退回重写次数（0–3）。

- **原生角色单卡**：每个角色一个 `characters/<角色名>/character.json`，配 `characters/index.json`；兼容旧的聚合 `characters.json` 镜像。角色演员只读取自己的完整角色卡。
- **导演选角与人物出场顺序表**：新章节由导演模型从全部候选角色中决定实际出场的 1～`generation.actors_per_round` 人及登场顺序，先输出【人物出场顺序表】，再输出【剧情走向】。事件点名的角色必须入表；演员严格按表依次入戏，剧情分叉沿用本章名单与顺序。旧的缺少顺序表的章节显示为“旧章回填”，非法输出自动回退到加权骰选。
- **永久删除项目**：项目库的普通项目和归档项目均可永久删除；必须输入完整项目标题确认。生成中或存在排队/归档任务时拒绝删除；删除会清理项目目录、元数据、引擎缓存、任务与临时沙盒，不进入归档。
- **无模型引导**：全新安装可以没有项目、没有本地模型直接启动；模型中心显示新手引导，可下载 GGUF 后设为当前模型，或直接配置云端 API。缺失模型时的提示直接指向“模型下载”或“云端 API”。

## 功能


## AI漫剧工坊（v0.7.0）

- 从小说章节一键生成**中间剧本**（场/节拍/动作/台词/旁白/音效/人物定妆），可单独导出 `script.md`、`script.json`，可回存修改。
- 依据定稿剧本自动生成 20–40 镜分镜表和**适用于即梦 / 豆包 / TypeTale 的中文抽图提示词**：每镜含景别、运镜、时长、角色、动作、台词、旁白、音效、image_prompt、negative_prompt。
- 一键全流程「章节→中间剧本→分镜→提示词→交接包」，自动写出 `script.md`、`storyboard.csv`（带 BOM）、`storyboard.json`、`typetale_ai_import.md`、`prompts_jimeng.txt`、`prompts_doubao.txt`、`ai_comic_package.json`；界面可一键下载、复制到剪贴板、打开交接目录。默认交接目录为项目 `comic/inbox`，也可在工坊填写外部导入文件夹。
- 模型中心新增「AI漫剧编导」路由（`routing.comic`，默认 primary，建议改派长上下文/云端强模型；`llm.max_tokens.comic=4096`）。
- 边界：Spinning Mist 自动完成剧本、分镜、提示词与导入包；外部 TypeTale/即梦/豆包仍由对应软件登录和额度控制，出图、配音、TypeTale 排版与剪映成片不在本机后端直接调用范围内。

- **速记效率升级**：运行时提示词的关系表改为（P/H/C、T/D/R 只保留代号+数值），大项目实测上下文 13,804→6,445 字符（-53.3%）；导演指示支持在人物代号前加 at 符号来引用角色，发送前自动展开为全名；模型正文仍写全名。新增速记效率测试 3 项。

- **桌面工作台**：资源管理器、多标签页、章节阅读/编辑、设定文件编辑、人物出场顺序表、关系图、长期记忆、时间花费、底部流式现场/控制台/输出面板、命令面板与快捷键。
- **小说生成**：事件/结局骰子，导演选角并生成候选剧情走向，手动指定骰子，流式显示；未写满目标字数时进行章内剧情分叉续写，写满后开启新章；支持并发编辑安全合并与生成排队。
- **角色与关系**：角色卡、初始关系（信任/好感/张力）、有向关系、关系矩阵、人物速记表、地形锚点与 3DGS 地形。
- **模型中心**：本地 GGUF 自动扫描、小模型下载/断点续传、生成与嵌入模型按需启动、记忆向量重建；DeepSeek、OpenAI、硅基流动、通义千问、Kimi、OpenRouter 和自定义 OpenAI 兼容接口；按环节分工与逐角色演员模型。
- **外部文本导入**：TXT / Markdown / HTML / DOCX 自动分章，导入为新项目或追加。
- **导出与备份**：Markdown / TXT 导出，项目归档/恢复，收藏、标签、克隆、重命名，以及永久删除。

## 目录结构

```text
.
├─ README.md                         本说明（只在仓库根目录保留 README）
├─ docs/
│  ├─ FEATURES.md                    功能说明
│  ├─ USAGE.md                       运行、模型配置与操作说明
│  └─ DEVELOPMENT.md                 模块地图、测试与打包
├─ 源代码/
│  ├─ novel.py                       CLI / Web 后端入口
│  ├─ llama_ccp/                     Python 后端与原生 JS/CSS 前端
│  │  ├─ engine.py / prompts.py / staging.py
│  │  ├─ config.py / web.py / server.py / model_hub.py
│  │  └─ web/ide/                    Electron 中的原生工作台
│  ├─ desktop/                       Electron 主进程、启动画面、图标
│  ├─ installer/                     Inno Setup 6 安装脚本
│  ├─ tools/                         模型下载、mock 模型服务等
│  ├─ tests/                         136 项 unittest
│  ├─ templates/、examples/           空白模板与示例
│  └─ engine/cpu/                    随附的 llama.cpp CPU 推理引擎
└─ 安装包/
   ├─ SpinningMist-Setup-0.7.0.exe   最新安装包（Windows ARM64，约 140.4 MiB）
   └─ SHA256SUMS.txt                 安装包校验值
```

不包含在源码快照里的内容：`models/` 中的大型 GGUF、开发时的 `build/`、`dist/`、运行日志、缓存、API Key、安装版用户项目数据。

## 安装包

- 文件：`安装包/SpinningMist-Setup-0.7.0.exe`
- 平台：**Windows ARM64**（普通 Intel/AMD 的 x64 Windows 需要另行构建 x64 版）
- 大小：147,286,428 字节
- SHA-256：`204b660610f553d05bd9710586bed53b0a06b3de0a4b85be893cb5222e34738b`
- 校验：`Get-FileHash '.\安装包\SpinningMist-Setup-0.7.0.exe' -Algorithm SHA256`
- 安装：双击后按提示完成；当前安装程序未做商业代码签名，Windows SmartScreen 可能提示，选择“更多信息 → 仍要运行”。
- 安装到 `%LOCALAPPDATA%\Programs\llama-ccp`；升级/卸载不会删除 `backend\projects` 中的作品数据。
- GitHub Release：<https://github.com/qian491/spinningmist/releases/tag/v0.7.0>

安装包不含大型 GGUF、私人项目或 API Key。它已带本地推理引擎，新电脑可以：

1. 打开项目后进入「模型中心 → 模型下载」，下载一个生成模型（首个预设 Qwen2.5 0.5B 约 469 MB，适合试跑）；需要本地长期记忆再下载嵌入模型。
2. 点模型旁边的「设为生成模型 / 设为向量模型」，引擎路径和模型路径会自动配置好。
3. 或者在「模型中心 → 云端 API 接口」添加自己的 DeepSeek / OpenAI 兼容接口并填写 Key，再通过「模型分工」把环节改派给云端。只走云端时不需要本地 GGUF。

首次打开项目库可以是空的，直接「新建项目」选择空白模板即可。模型扫描会识别配置目录、项目 `models/`、应用 `models/` 与 `LLAMA_CCP_MODEL_DIRS` 中的 GGUF。

## 从源代码运行

环境：Python 3.13（Windows ARM64）；Web 工作台主要依赖标准库，无需安装第三方 Python 包即可运行测试与多数页面功能。

```powershell
cd 源代码
python -X utf8 novel.py ui --port 8781 --no-open
```

浏览器打开 `http://127.0.0.1:8781/ide`。没有项目时在项目库点「新建项目」。也可以在后面加 `--project projects\<作品目录>` 直接打开指定作品。

```powershell
python -X utf8 novel.py --help
python -X utf8 -m unittest discover -s tests
```

当前测试 **136 项**全部通过。更多说明见 [功能说明](docs/FEATURES.md)、[运行与使用](docs/USAGE.md)、[开发与构建](docs/DEVELOPMENT.md)。

## 关于本地模型与云端 API

- 随附引擎位于 `源代码/engine/cpu/`（安装版为 `backend/engine/cpu/`）；默认新项目设置用 `../../engine/cpu/llama-server.exe` 相对路径。
- 新项目空白模板默认模型指向 `../../models/qwen2.5-0.5b-instruct-q4_k_m.gguf` 与 `../../models/bge-small-zh-v1.5-q8_0.gguf`，与下载中心的预设文件名一致。还没下载时启动本地模型会提示去下载，不会崩溃。
- 旧项目仍保留自己的模型配置。若配置的引擎路径在另一台电脑不存在，会自动使用应用随附引擎；通过扫描设为当前模型时也会把路径修复为实际随附引擎。
- 模型文件、Key 和个人作品数据都只应保存在本机，不要提交到仓库。`examples/` 是测试/演示示例，不代表当前用户作品。

## GitHub

- 仓库：<https://github.com/qian491/spinningmist>
- 最新发布：<https://github.com/qian491/spinningmist/releases/tag/v0.7.0>
