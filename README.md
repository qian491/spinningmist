# Spinning Mist 
本地小说创作、长线角色记忆，以及从小说到 AI 漫剧交接包的一体化桌面工具。  
技术栈：Python 后端 + 原生 JavaScript 工作台 + Electron 外壳；支持 Windows ARM64。

**当前最新版：v0.11.1** · [下载安装包](https://github.com/qian491/spinningmist/releases/tag/v0.11.1) · [全部发布](https://github.com/qian491/spinningmist/releases)

> 本仓库是发布仓库：根目录只保留 `README.md`，源码在 `源代码/`，使用与设计文档在 `docs/`，安装包只放在 GitHub Releases。

## v0.11.1 更新重点

- **Live2D HD 高保真模型批量生成**：在 app 里把分层 PSD 自动绑定为真 Cubism `.moc3`，并生成 model3/physics3/motions/textures 与 manifest QA。
- **原画 → 本地 30 步 See-through → PSD → .moc3**：同一个 `/live2d-hd/batch` API/按钮支持 `from_source`，可用原画自动生成 PSD 后继续 HD 绑定。
- **本地 S30 工具链**：可恢复逐步 checkpoint、资源 guard、x0 f32 no-tiling VAE 解码、TransparentVAE 8aug median、v2 帽冠修复与坏鼻去除。
- **资源调优**：内存余量允许时自适应 72MiB 权重缓存；trim 降到每2次量化前向；解码 sidecar 2线程。
- **延续全功能**：Live2D Lite 人物卡、共享模型资源 FIFO、自动推进刹车点、动态漫画、音乐库、配音、地形 3DGS 等 v0.11.0 功能全部保留。

## 最新安装包

- 文件：[SpinningMist-Setup-0.11.1.exe](https://github.com/qian491/spinningmist/releases/download/v0.11.1/SpinningMist-Setup-0.11.1.exe)
- 平台：**Windows ARM64**（x64 Windows 需要另行构建）
- 大小：409,667,626 字节（约 390.7 MiB）
- SHA-256：`28ca2266c919d42f5c5a9a5e1274fb9cdf2b073505accc2fae3b1e40a314885c`
- 校验：[SHA256SUMS.txt](https://github.com/qian491/spinningmist/releases/download/v0.11.1/SHA256SUMS.txt)
- 安装到 `%LOCALAPPDATA%\Programs\llama-ccp`；升级/卸载会保留 `backend\projects` 中的作品数据。
- 安装程序未做商业代码签名，Windows SmartScreen 可能提示；选择“更多信息 → 仍要运行”，或用 `安装包\SHA256SUMS.txt` 核对 SHA-256。
- 安装包不包含大型 GGUF、私人作品或 API Key。首次启动后可在「模型中心 → 模型下载」下载生成/嵌入模型，或配置 OpenAI 兼容的云端 API。

## 仓库结构

```text
.
├─ README.md                         本说明
├─ docs/                             功能设计、实测记录与使用说明
├─ 安装包/SHA256SUMS.txt             最新安装包校验值（exe 在 GitHub Releases）
└─ 源代码/
   ├─ novel.py                       CLI / Web 后端入口
   ├─ llama_ccp/                     Python 后端与原生 JS/CSS 前端
   ├─ desktop/                       Electron 主进程、启动画面、图标
   ├─ installer/                     Inno Setup 6 安装脚本
   ├─ tools/                         模型下载、开发工具
   ├─ tests/                         224 项回归测试
   ├─ templates/、examples/           空白模板与示例
   └─ engine/cpu/                    随附的 llama.cpp CPU 推理引擎
```

## 主要能力

- **小说续写**：事件/结局骰子、导演选角与人物出场顺序表、演员与旁白独立路由、流式生成、章内剧情分叉续写。
- **记忆与审查**：角色单卡、人物速记表、长期记忆向量检索、独立审查模型（预算递增重试、截断检测、容错 JSON、fail-closed）。
- **短剧工坊 2.0**：章节 → 中间剧本 → 分镜/时值 → 英文抽图提示词 → 生图 → 完片质检、字幕、时间轴与交接包。
- **配音与音乐**：Edge TTS 16 路并发、逐句缓存、自动声线、日语翻译配音、原创音效/BGM、项目音乐库。
- **动态漫画**：Canvas 2D 实时播放器与 H.264/AAC 成片导出；v3 极速渲染支持标准与极速两档。
- **剪映与自动拆层**：真实 5 轨分层景深草稿；本地 RMBG-1.4 + SegFormer person 自动拆层，无拆层单轨仅作底层回退。
- **地形与生图**：全量 18,000 高斯 3DGS 2.0 电影渲染与 WebGL2 查看器；本机 SD WebUI / ComfyUI / 元宝网页 / OpenAI 兼容图像 API 路由。
- **Live2D Lite 纸偶**：按人物卡自动建档，四层矢量可动，支持呼吸/眨眼/眼神/口型/六种表情、SVG 与 rig JSON 导出，改卡自动换装。
- **公平任务调度**：共享文本/嵌入模型按真实槽位 FIFO 排队，项目级公平锁，多任务不再争抢或丢失。
- **带刹车的自动推进**：轮次、字数、分钟三重上限，常规刹车点需要确认，暂停/停止/错误/资源礼让都会安全收车。
- **模型与数据**：本地 GGUF 自动扫描、按需启动、嵌入模型预设、云端 API 多预设、项目库归档/恢复/克隆/永久删除、备份与导出。

## 从源代码运行

环境：Python 3.13（Windows ARM64）；桌面壳需 Node.js 与 Electron 45.8.2 ARM64 运行时。Web 工作台主要使用标准库，动态漫画视频渲染需要 OpenCV。

```powershell
cd 源代码
python -X utf8 novel.py ui --port 8781 --no-open
python -X utf8 -m unittest discover -s tests -v
```

没有项目时在项目库点「新建项目」。也可以加 `--project projects\作品目录` 打开指定项目。桌面开发入口为 `start-desktop.cmd` 或 `启动 Spinning Mist.bat`。

当前测试 **224 项**全部通过。本机最近一次完整回归：224 tests in 198.341s，OK。

## 文档

- [短剧工坊 2.0](docs/short-drama-studio-v2.md)
- [软件内自动拆层](docs/auto-layer-split.md)
- [配音引擎 10×](docs/dubbing-engine-10x.md) · [日语自动配音](docs/japanese-dubbing-autopilot.md)
- [音乐库与音视频合成](docs/music-library.md)
- [动态漫画成片渲染 10×](docs/dynamic-comic-render-10x.md)
- [Spinning Mist 的数学结构与动态漫画运动方程](docs/spinningmist-mathematical-structure.md)
- [地形 3DGS 2.0](docs/terrain-3dgs-v2.md) · [速记引擎 3.0](docs/shorthand-engine-v3.md) · [独立审查容错 2.0](docs/review-resilience.md)
- [Live2D Lite：人物卡驱动的分层纸偶](docs/live2d-lite.md)
- [共享资源闸门与公平项目锁](docs/shared-resource-arbiter.md)
- [自动推进的刹车点](docs/auto-run-brakes.md)
- [历史开发记录](docs/archive/workspace-history.md)

模型文件、API Key、私人作品数据和运行日志只保存在本机，不进入源码仓库。

## GitHub

- 仓库：<https://github.com/qian491/spinningmist>
- 最新发布：<https://github.com/qian491/spinningmist/releases/tag/v0.11.1>
- 上一版：<https://github.com/qian491/spinningmist/releases/tag/v0.10.0>
