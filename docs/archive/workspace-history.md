# Spinning Mist（llama-ccp）· 本地多角色随机推进小说工坊

> **Spinning Mist 系列**：你写世界观和人设；骰子决定事件、结局、出镜角色与分支；本地 llama.cpp 扮演角色、写正文；**每章生成完成后自动切块、嵌入并写入角色长期记忆向量库**。v0.4.8 起项目标题与目录使用 Spinning Mist 系列命名并自动扫描本机 GGUF 模型；v0.4.9 起软件标题统一为 **Spinning Mist** 并使用无字母科技风旋雾图标；**v0.5.0 起支持从外部导入已经写好的文本（TXT / Markdown / HTML / DOCX，自动分章，导入为新项目或追加到现有项目）**；模型中心新增 **4 个嵌入模型下载预设**（bge-small-zh / nomic / bge-m3 / Qwen3-Embedding），可下载并设为当前项目向量模型，切换后旧记忆向量自动按新模型重建；**v0.6.0 新增应用内控制台**：底部面板“控制台”可用命令读取/修改世界、角色、关系、设置，并直接运行小说生成；**v0.6.1 专门优化了改设定的便利性**（常用设定速览 `quick`、字段发现 `ls`、28 个别名、按角色名/关系对修改、动态 Tab 补全、原值→新值反馈与更明确的报错）；**v0.6.2：UI 去冗余（精简状态栏/控制台/欢迎页），图标换成单颗切面五角星。** **v0.6.3：角色演员模型进入资源管理器——新建角色时一并创建演员模型，并可在角色下方直接挑选/切换模型。** **v0.6.4：每个作品的人名缩写表规则写入速记表与设定，控制台角色/关系默认使用 L / S / G / B 等简写。** **v0.6.5：删除模型中心里重复的角色演员模型列表——角色演员模型只在资源管理器角色下方设置，保存模型分工不再覆盖它。**
>
> 当前版本：**Windows ARM64 桌面版（VS Code 风格工作台）** + CLI；逐 token 流式显示、多人关系数值图、手动指定骰子点数、角色长期记忆向量库、分阶段耗时表。浏览器版与项目库全部保留。

相关报告：[硬件实测与时间花费报告](TIME_REPORT.md) · [真实桌面窗口截图](logs/desktop-ide-actual.png) · [桌面版欢迎页](logs/desktop-ide-welcome.png) · [桌面版真实流式生成](logs/desktop-ide-generating.png) · [浏览器版科技风项目库](logs/library-grid.png) · 真实试跑样章 [novel.md](projects/spinning_mist_02/novel.md) · [characters.md](projects/spinning_mist_02/characters.md)

---

## 1. 硬件实测结论（先看这一节）

2026-12-24 在本机（Snapdragon X X126100，8 核 ARM64，Adreno X1-45，16GB 统一内存 / 15.61GB 可见，约 7.3GB 空闲，9GB 页面文件）实测：

| 项目 | 结果 | 证据 / 说明 |
|---|---|---|
| 本机已有模型 | `D:\DeepSeek\models\Llama-3.1-8B-Instruct-Q4_K_M.gguf`（4.69GB）用于生成；`D:\DeepSeek\models\bge-m3-Q8_0.gguf`（605MB）用于向量嵌入 | 全盘搜索 `.gguf/.safetensors/.ggml`，只有这两个；8081 上原有 bge-m3 embedding 服务没有被本框架改动 |
| GPU 后端（Vulkan）跑 Llama 3.1 8B | **不可用** | `D:\DeepSeek\engine\vulkan\llama-server.exe` 能加载模型并 `health ok`，但用默认参数以及 `--flash-attn off --parallel 1 --ctx-size 2048` 复测都异常：输出乱码（`imers wonderôme間…`），prompt eval 59 tokens 用了 57.995 秒（约 1.02 tok/s）。这是 Adreno Vulkan 后端问题，与 Alice 桌宠文档记录一致 |
| 下载 Qwen2.5-14B-Instruct Q4_K_M | **没有完成，未验证** | 单文件约 8.99GB（Ollama registry blob，SHA-256 `2049f567…`）；`hf-mirror.com` 与 ModelScope 均可达但带宽受限，最快时总计约 1.5–1.6MB/s；实际下载到 96MB / 8.99GB（3/268 块，1.1%）后外网速度降到约 0.28MB/s，预计还需 8 小时以上，已停止并清理临时文件，不在本机留下半成品 |
| Qwen2.5-14B 与 Llama 3.1 8B 同时使用 | **按内存容量判断不可行，且未实测通过** | 两个权重文件本身约 8.99 + 4.69 = 13.68GB，而本机可见内存 15.61GB、实测空闲 7.32GB，另有系统、Llama KV cache、bge-m3（约 0.6GB）。Adreno Vulkan 报告 12GB 可用显存但属于统一内存，GPU 后端本身也不可用。CPU 用页面文件勉强加载 14B 单模型能否成功、速度多少，因为没有下载完成而无法验证 |

**因此“把模型移到 GPU 并同时使用 Qwen2.5-14B + Llama 3.1 8B”这个前提在本机没有达成。** 当前实际可用并完成验收的运行方式是：

- 生成模型：**Llama 3.1 8B Instruct Q4_K_M，CPU 后端**，自动启动，端口 `18090`；
- 向量模型：**bge-m3 Q8_0，CPU 后端**，自动启动，端口 `18092`；
- 其余全部新功能都基于这两者实现并测试，没有把尚未验证的 Qwen 或 GPU 写成已生效。

以后如果想继续尝试 Qwen2.5-14B：保留的 [tools/download_qwen.py](tools/download_qwen.py) 支持断点续传，建议从 ModelScope 官方分片（`Qwen/Qwen2.5-14B-Instruct-GGUF`，q4_k_m 三个分片，指向 `...-00001-of-00003.gguf`）或网络恢复到 >1.5MB/s 时再下；下载完整后只改 `settings.json` 的 `llm.model_path`、`llm.model` 与 `llm.server.ctx_size`（14B 建议 4096 或按内存调低），先在 CPU 单独验证，再考虑多模型并发。即使它单独能跑，这台 16GB 机器也放不下 8B + 14B 两份权重同时常驻，届时需要改为顺序加载或使用更小量化/更大内存的机器。

---

## 2. 这个框架能做什么（已实现并测试）

1. **Windows 桌面版（VS Code 风格，默认入口）**：独立的 Windows ARM64 原生桌面程序（Electron 45.8.2，PE machine `0xAA64`），不是浏览器页面。有 VS Code 式标题栏菜单、活动栏、资源管理器、可关闭标签页与面包屑、行号代码编辑器、SVG 关系图、长期记忆检索、时间花费表、底部“流式现场 / 输出 / 问题”面板、状态栏、命令面板、原生保存对话框。启动入口是根目录 **[Spinning Mist.lnk](Spinning Mist.lnk)**（带 LC 自定义图标）或 [启动 Spinning Mist.bat](启动 Spinning Mist.bat)；后端与模型仍是本机 Python + CPU Llama 3.1 8B + bge-m3，项目数据仍在本工作区 `projects/`。详见[第 3 节](#3-windows-桌面版vs-code-风格默认入口)，截图：[欢迎页](logs/desktop-ide-welcome.png)、[章节阅读](logs/desktop-ide-chapter.png)、[创作控制](logs/desktop-ide-write-ready.png)、[流式生成中](logs/desktop-ide-generating.png)、[关系图](logs/desktop-ide-relations.png)、[长期记忆语义检索](logs/desktop-ide-memory-search.png)、[项目库侧栏](logs/desktop-ide-library-managed.png)、[命令面板](logs/desktop-ide-command.png)。
2. **浏览器版创作台与项目库（保留入口）**：`python novel.py ui`（或 `启动 Spinning Mist.bat --web`）仍提供深空青蓝科技风的 Web 界面与六页签（项目库、创作台、关系图、长期记忆、时间花费、设定）。**项目库**提供：
   - 项目总量、累计章节/字数、向量片段、收藏/归档、生成引擎与向量引擎状态的实时统计面板；
   - 每个项目一张“项目卡”：按标题自动配色的网格封面、状态徽标（连载中 / 待开篇 / 生成中 / 已归档）、一句话简介、标签、章节/字数/记忆片段/角色数指标、更新时间、事件卡数量与随机种子识别码；
   - 搜索（标题、简介、角色名、标签、目录名）、筛选（全部/连载中/待开篇/收藏/归档）、排序（最近更新/创建时间/章节数/字数/标题）、网格/列表两种视图切换；
   - **新建项目**：选择完整示例或空白模板，填写标题、目录名、简介、标签、随机种子，带完整前后端校验；
   - **克隆项目**：只复制世界观/角色/关系/设置四个设定文件，不复制旧章节与向量库，得到干净的新作；
   - **安全归档/恢复**：归档移动到 `projects/_archive/<原名>-时间戳/`，完整保留章节、关系、向量库、收藏标签；恢复时如果原名被占用自动加 `-restoredN`；
   - **收藏与标签**：卡片星标收藏、自由编辑标签（最多 8 个）；元数据持久化在 `projects/.library_meta.json`；
   - 卡片操作：进入创作台、克隆、归档、恢复；归档中的项目不出现在默认列表，可从“归档”筛选查看和恢复。
   对应后端 API：`GET /api/library`、`POST /api/library/create`、`POST /api/library/clone`、`POST /api/library/restore`、`POST /api/projects/<id>/archive`、`PUT /api/projects/<id>/meta`；中文/空格项目目录名已支持 URL 解码。
   浏览器版界面为 `http://127.0.0.1:8765/`，深色科技主题，阅读器显示章节、骰子记录和角色排练素材；桌面版与浏览器版共享后端 API 与全部项目数据。
3. **逐 token 流式显示**：`LlamaClient.chat` 支持 llama.cpp 的 SSE 流式接口（`chat` 模式的 `/v1/chat/completions` 与原生 `/completion` 模式），引擎在每个阶段把 `phase_start / token / phase_end` 事件推给界面；浏览器实时看到导演构思、每个角色入戏、旁白成文、关系评估逐字出现。CLI 也支持 `run --stream` 在终端逐 token 打印。
4. **多人关系数值图**：每个人物对有三个维度：`trust` 信任、`affinity` 好感/亲近、`tension` 张力/对抗，范围 −100 到 100。初始值写在 `relations.json`；每章完成后由模型评估正文中的互动并给出变化量（失败或关闭 `features.relations_llm` 时退回确定性规则）。SVG 关系图可按维度查看，线条粗细/亮度表示绝对值大小，下方表格列出当前值、最近变化、原因与备注。
5. **手动指定骰子点数**：界面“手动指定骰子点数”开关打开后可指定事件类别、事件卡第几张、结局骰 1–6、剧情分支 1–N；CLI 用 `run --dice "event_category=1,event_card=2,outcome=6,branch=2"` 或交互模式 `/dice outcome=6 branch=2`。未指定的骰子仍自动掷；全部手动点数都记录 `manual: true`，界面/CLI 汇总标记“手动”。越界或非法值直接报错，不生成、不保存半成品。
6. **角色长期记忆向量库（自动建库）**：**不需要手动点按钮**。每次 `step()` 提交新章节后，引擎自动：
   - 把本章正文按段落/句子切成约 240 字的片段，记录见证者 = 本章出镜角色；
   - 把每个出镜角色的即兴表演也切成片段，见证者只有该角色本人（“角色表演/心声”）；
   - 调用本地 bge-m3 生成 1024 维向量，写入项目目录的 `memory_vectors.json`；
   - 若某次嵌入失败，章节仍会保存，下一次生成/索引时会自动补建未入库章节（幂等，按章节替换）；
   - 下一章当较早章节已进入前情摘要后，每个角色入戏前用自己的场景查询做余弦相似度检索，**只取自己见证过的旧事**，作为“你记得的往事”注入演员提示词；不把别的角色私下表演或没在场的旧事泄露给他。
   界面“长期记忆”页签可查看自动写入的片段，并按全作者或指定角色视角做语义检索；“给旧章节补建索引”按钮与 `novel.py memory --index` 只是兼容旧项目/首次升级时的补建入口。`projects/spinning_mist_02` 的有效索引已用真实 bge-m3 建立。
7. **时间花费表**：每个 LLM/向量调用按阶段记录墙钟耗时、输入/输出 tokens、llama.cpp 返回的 `prompt_ms`（提示处理）、`predicted_ms`（生成）与本地开销；每章记录实际墙钟耗时与模型调用耗时。界面“时间花费”页签和 `python novel.py report` 输出同源表格；静态汇总见 [TIME_REPORT.md](TIME_REPORT.md)。
8. 原有功能保留：事件牌堆、结局骰、出镜角色加权抽取（事件点名的角色必定出镜）、导演给分支并由骰子选、角色只知道自己秘密、出镜名单校验与重写、前情提要压缩、状态/正文/trace 原子保存、`reset` 归档而非删除、离线 mock 服务。

### 关于“两个模型同时使用”

代码里保留了可选 `utility_llm` 参数与 `routing` 配置（可把 `summary` / `relations` 交给第二个客户端），便于以后在内存足够且有可用 GPU 的机器上把关系评估/摘要分流到第二个模型。**但本机这次没有完成 Qwen 部署与双模型并发实测，当前 `projects/spinning_mist_02/settings.json` 的实际路由是单个 Llama 3.1 8B（`primary`）+ bge-m3 向量模型**，没有谎称 Qwen 参与。

---

## 3. Windows 桌面版（VS Code 风格，默认入口）

> 截图：[**真实桌面版窗口（1920×1128）**](logs/desktop-ide-actual.png) · [欢迎页](logs/desktop-ide-welcome.png) · [章节阅读](logs/desktop-ide-chapter.png) · [创作控制就绪](logs/desktop-ide-write-ready.png) · [真实流式生成中](logs/desktop-ide-generating.png) · [生成完成的新章节](logs/desktop-ide-generated.png) · [关系图](logs/desktop-ide-relations.png) · [长期记忆语义检索](logs/desktop-ide-memory-search.png) · [项目库侧栏](logs/desktop-ide-library-managed.png) · [项目归档](logs/desktop-ide-archive.png) · [命令面板](logs/desktop-ide-command.png) · [设置编辑器](logs/desktop-ide-world.png)

这不是把旧网页换个皮：`dist/llama-ccp-win32-arm64/` 是一个**离线打包的 Windows ARM64 原生桌面程序**（Electron 45.8.2 + 本机 Python 3.13 后端 + 本机 CPU Llama 3.1 8B / bge-m3），有独立窗口、没有地址栏、不调用浏览器。界面与交互按 VS Code 工作台重做：左边活动栏 + 资源管理器，中间多标签编辑器，底部流式现场/输出/问题面板，最下方状态栏，顶部菜单与 `Ctrl+Shift+P` 命令面板。

### 启动方式

- 双击根目录 **[Spinning Mist.lnk](Spinning Mist.lnk)**（v0.4.9 无字母旋雾科技图标，指向本机已安装的 Electron 45.8.2 ARM64 运行时并加载本应用打包好的 `dist\llama-ccp-win32-arm64\resources\app`）。**因为这是本机离线打包、没有代码签名证书的程序，第一次从资源管理器启动时 Windows SmartScreen 可能弹出“已保护你的电脑”：点“更多信息 → 仍要运行”一次即可**（之后通常会记住该程序；不要点成“不运行”）。
- **不想看到 SmartScreen**：在任意终端（PowerShell / cmd，工作区目录）里运行 `.\start-desktop.cmd` 或 `.\启动 Spinning Mist.bat`——它们通过 `CreateProcess` 直接启动 Electron，实测不触发该提示，而且同样会自动复用已加载的模型、关闭应用时释放模型。也可以直接双击 **[启动 Spinning Mist.bat](启动 Spinning Mist.bat)**：无参数时走桌面版；`.\启动 Spinning Mist.bat --web`（或任何旧 launcher 参数如 `--project ... --no-browser`）走浏览器版。
- 独立后备：`dist\llama-ccp-win32-arm64\electron.exe resources\app`。`dist` 内含完整的 Electron 45.8.2 ARM64 运行时，是脱离 Alice桌宠 文件夹时的后备；`desktop\create_shortcut.ps1` 会在存在 `Alice*` 兄弟目录时优先使用它的 Electron，不存在时自动指向 `dist` 的运行时。
- 启动先显示深色启动屏（bge-m3 → Llama 3.1 8B 加载进度与日志），就绪后自动进入 IDE 窗口。模型约 10–15 秒就绪。
- 单实例运行；关闭窗口时先调用 `POST /api/shutdown` 让后端优雅关闭自己启动的模型，5.5 秒未退出才用 `taskkill /T /F` 兜底。有未保存的文件修改或章节正在生成时会先弹确认框。
- 后端端口自动在 `8765–8795` 中找空闲端口；如果本机已有模型服务在 `18090 / 18092` 运行会直接复用，不重复加载、也不会在退出时误杀别人的服务。
- 可执行文件保留上游名字 `electron.exe`：把 Electron 运行时改名会触发 Windows SmartScreen 当作陌生新程序拦截；保留原名并传入应用目录可以正常启动，快捷方式为 Spinning Mist 并使用 v0.4.9 起的无字母旋雾科技图标。若之后移动工作区位置，重新执行 `node desktop\build.mjs` 与 `desktop\create_shortcut.ps1` 更新路径。实测的打包应用信息：`win32 / arm64`、Electron `45.8.2`、Chrome `156.0.8078.159`、Node `24.24.0`、`backendDir = D:\Users\ASUS\Desktop\新建文件夹`。

### 像 VS Code 的工作台

- **标题栏与菜单**：`文件 / 编辑 / 查看 / 运行 / 终端 / 帮助` 菜单；Windows 原生最小化/最大化/关闭按钮叠加在右上角（`titleBarOverlay`）。标题居中显示当前文件、项目与未保存圆点。
- **活动栏 + 资源管理器**：当前项目横幅、章节列表、`world.json / characters.json / relations.json / settings.json`、角色与素材、关系图/长期记忆/时间花费入口；分组可折叠，侧栏宽度可拖拽。
- **编辑器标签页**：可关闭/中键关闭、活跃标签高亮、未保存圆点、面包屑；`Ctrl+W` 关闭当前标签。
  - **章节阅读**：事件/结局/出镜/分支/手动骰子徽章，衬线正文排版，折叠查看骰子记录、候选走向与角色排练素材；按钮直达创作控制。
  - **设定文件编辑**：行号、等宽字体、`Tab` 缩进、脏标记、`保存 / 还原`、只读预览；`Ctrl+S` 保存并走完整后端校验，校验失败不覆盖原文件；标题修改会同步到窗口标题、资源管理器、欢迎页与项目库。
  - **关系图**：SVG 网络图 + 信任 / 好感 / 张力 / 三值总览切换 + 当前数值与最近变化表 + 变化原因。
  - **长期记忆**：片段统计、全部片段列表、自然语言语义检索（真实 bge-m3）、全部角色/指定角色视角过滤、给旧章节补建索引。
  - **时间花费**：阶段耗时表、占比条、tokens、服务端 prefill/decode、每章实际墙钟耗时统计卡片。
- **创作控制侧栏**：导演指示、手动骰子开关（事件类别/事件卡/结局骰 d6/剧情分支）、按阶段进度提示、生成按钮、导出 Markdown/TXT。生成期间可自由切换标签页和面板。
- **底部面板**：`流式现场`（按阶段展示 token，每阶段带耗时/tokens/速度）、`输出`（时间戳日志）、`问题`（错误汇总与计数）；可拖拽高度，`Ctrl+`` 或菜单/按钮开关。
- **状态栏**：本地模型、记忆引擎、当前项目、下一章、累计章节墙钟、编码、文件类型、未保存指示。
- **命令面板**：`Ctrl+Shift+P` / `F1`，输入即筛选；可用命令包括新建项目、生成下一章、打开各设定文件、关系图、长期记忆、时间花费、切换侧栏/面板、保存、导出、退出等。
- **项目库侧栏**：搜索、全部/连载中/待开篇/收藏/归档筛选、星标收藏、编辑标签、打开、克隆、归档、恢复；新建项目弹窗可选“雾港钟声示例 / 空白模板”，支持中文目录名、简介、标签、种子。
- **底部原生体验**：导出走 Windows 保存对话框（默认“文档”目录）；状态栏/诊断错误进“问题”面板；窗口/任务栏使用 v0.4.9 起的无字母旋雾科技图标（旋涡 / 轨道 / 粒子）；启动屏显示真实后端日志，失败时给出错误面板与退出按钮。

### 快捷键

| 快捷键 | 功能 |
|---|---|
| `Ctrl+Shift+P` / `F1` | 命令面板 |
| `Ctrl+S` | 保存当前设定文件 |
| `Ctrl+W` | 关闭当前编辑器标签 |
| `Ctrl+B` | 切换侧边栏 |
| ``Ctrl+` `` | 切换底部面板 |
| `Ctrl+Shift+G` | 创作控制 |
| `Ctrl+Shift+F` | 项目内搜索 |
| `Ctrl+Shift+R` | 关系图 |
| `Ctrl+Shift+E` | 项目库 |
| `Ctrl+Enter` | 生成下一章 |
| `Ctrl+N` | 新建项目 |

### 桌面版实现与重新构建

| 路径 | 作用 |
|---|---|
| `llama_ccp/web/ide/index.html`、`style.css`、`app.js` | VS Code 风格 IDE 渲染端（原生 JS/CSS，无外部 CDN/字体/框架），由后端 `/ide`、`/ide/app.js`、`/ide/style.css` 提供 |
| `desktop/main.js` | Electron 主进程：启动屏、查找 Python 后端、启动 `novel.py ui --port <空闲端口> --no-open`、等待 `/api/library`、加载 `/ide`、单实例、未保存退出确认、`/api/shutdown` 清理、导出保存对话框、日志 `logs/desktop.log` |
| `desktop/preload.js` | 最小 contextBridge：应用信息、退出、脏状态上报；`contextIsolation: true`、`nodeIntegration: false` |
| `desktop/splash.html` | 深色启动屏（后端真实日志、错误面板、退出） |
| `desktop/build.mjs` | 离线打包脚本：从本机 Electron 运行时复制出 `dist/llama-ccp-win32-arm64/`（保留 ARM64 `electron.exe`，剪掉不需要的语言包，写入 `resources/app` 与 `runtime-config.json`）；不下载任何东西 |
| `desktop/make_icon.py`、`desktop/assets/icon.ico`、`icon.png`、`icon.svg` | 生成 Spinning Mist 图标（v0.6.2 起为无字母单颗切面五角星；Pillow 输出 1024 PNG / 512 / 128 / 多尺寸 ICO / SVG；v0.4.9–0.6.1 为旋雾图标） |
| `desktop/create_shortcut.ps1` | 创建根目录 `Spinning Mist.lnk`（v0.4.9 旋雾图标；优先本机已安装的 Electron 运行时，缺失时指向 `dist` 运行时） |
| `start-desktop.cmd` | 终端 / 批处理用桌面版启动器：直接启动 Electron 并加载 `dist/.../resources/app`，不经过 ShellExecute，实测不弹 SmartScreen；关闭应用后退出 |
| `dist/llama-ccp-win32-arm64/` | 可直接运行的便携目录（约 310MB，内含 ARM64 Electron、应用资源；`resources/app/runtime-config.json` 的 `backendDir` 指向本工作区） |

重新构建（在工作区根目录）：

```powershell
python -X utf8 desktop\make_icon.py          # 仅图标变化时需要
node desktop\build.mjs
powershell -ExecutionPolicy Bypass -File desktop\create_shortcut.ps1
```

桌面版新增的后端接口/能力：`GET /ide`、`/ide/app.js`、`/ide/style.css`；`GET /api/projects/<id>/file?name=characters.md|novel.md` 只读预览；`POST /api/shutdown` 优雅停止后端（仅供本机主进程在关闭窗口时调用）。不依赖 Node/联网；运行时只需要本工作区、Python 3.13 与已配置的本地模型。

> 浏览器版仍保留，见第 4 节；两个入口共享同一个后端、项目库与所有 `projects/` 数据。

---

## 4. 快速上手（浏览器版 / CLI）

> 桌面版启动见第 3 节。若要使用原来的浏览器版，执行 `.\启动 Spinning Mist.bat --web`，或按下面的命令用 `python novel.py ui`。

### 浏览器版：启动

在项目根目录执行 **`.\启动 Spinning Mist.bat --web`**（或直接运行 [tools/launch_workbench.py](tools/launch_workbench.py)）：

1. 自动定位本机 Python 3.13（找不到 PATH 中的 `python` 时会回退到用户安装目录）；
2. 默认以 `projects/spinning_mist_01` 作为工作区当前项目；自动启动本机 CPU 的 **bge-m3**（18092）与 **Llama 3.1 8B**（18090），约 10–15 秒；
3. 就绪后自动打开浏览器 `http://127.0.0.1:8765/`，默认进入科技风 **项目库** 页签（顶部“项目”下拉框仍可切换当前项目，点击任意卡片的“进入创作台”即可开始写作）；
4. 会保留一个标题为 `llama-ccp Workbench` 的控制台窗口，显示加载进度并保持模型常驻。**使用期间请不要关闭它；按 Ctrl+C 或直接关闭该窗口，会停止界面并释放它启动的两个模型进程。**

如果浏览器版已经在运行，再次启动不会重复拉起服务，只会识别已有实例并打开浏览器；如果 8765 被别的程序占用，会自动换用后面的空闲端口并在控制台显示新地址。命令行等价写法（批处理只有在带 `--web` 或其他旧启动参数时才走浏览器/launcher；无参数时启动桌面版）：

```powershell
.\启动 Spinning Mist.bat --web
# 想指定项目或临时不弹浏览器（会自动走浏览器版 launcher）：
.\启动 Spinning Mist.bat --web --project projects/spinning_mist_02 --no-browser
```

启动器本体在 [tools/launch_workbench.py](tools/launch_workbench.py)，批处理只负责定位 Python 并调用它。

### 或者手动用命令启动

在项目根目录（`D:\Users\ASUS\Desktop\新建文件夹`）打开终端：

```powershell
cd "D:\Users\ASUS\Desktop\新建文件夹"

# 检查配置、模型、向量服务、功能开关
python novel.py check --project projects/spinning_mist_02

# 启动图形界面创作台（自动启动本机 CPU 的 Llama 3.1 8B 与 bge-m3，按 Ctrl+C 关闭并释放）
python novel.py ui --project projects/spinning_mist_02
# 浏览器打开终端打印的地址，默认 http://127.0.0.1:8765/
```

界面里：

- **项目库**：默认首页。实时统计面板 + 项目卡片；支持搜索、按状态筛选（全部/连载中/待开篇/收藏/归档）、排序、网格/列表切换；右上角星标收藏、卡片上“＋ 标签”编辑分类；“+ 新建项目”选择示例/空白模板并填写标题/目录名/简介/标签/种子；“克隆”建立干净副本；“归档”安全移入归档区并可从“归档”筛选恢复。
- **创作台**：右边写导演指示（可选）→ 可打开“手动指定骰子点数”→ 点击“生成下一章”；上方阅读器显示全部章节；“逐 token 流式现场”按阶段实时出现 token，阶段完成后替换成清理后的最终文本并显示耗时/tokens 速度。
- **关系图**：切“信任 / 好感 / 张力 / 三值总览”；每章结束后回到该页刷新即可看到变化（生成完成时界面会自动刷新数据）。
- **长期记忆**：每章生成完成会自动入库，无需操作；输入问题、选择全部或某个角色视角做语义检索。
- **时间花费**：查看每次生成各阶段时间、tokens、服务端提示处理与生成耗时，以及每章实际总耗时。
- **设定**：直接编辑 `world.json / characters.json / relations.json / settings.json`，保存前自动完整校验；关系初始值改动后会立即反映到数值图。

### CLI 常用命令

```powershell
# 继续写（自动启动本机模型；--stream 在终端逐 token 显示；--dice 手动指定骰子）
python novel.py run --project projects/spinning_mist_02
python novel.py run --project projects/spinning_mist_02 --stream
python novel.py run --project projects/spinning_mist_01 --rounds 1 --stream --dice "event_category=1,event_card=2,outcome=6,branch=2"

# 新建项目
python novel.py new my_novel --from examples/mist_harbor
python novel.py new my_blank

# 角色描写、导出、进度、重置归档
python novel.py describe --project projects/my_novel [--only 林雾] [--force]
python novel.py status --project projects/my_novel
python novel.py export --project projects/my_novel --format txt --out my_novel.txt
python novel.py reset --project projects/my_novel --yes

# 长期记忆检索（索引已在每次生成后自动建立；--index 只用于给旧章节补建）
python novel.py memory --project projects/spinning_mist_02 --query "钟楼大火的旧报纸线索" --top-k 5
python novel.py memory --project projects/spinning_mist_02 --query "旧报纸和铁管声" --character 林雾
python novel.py memory --project projects/spinning_mist_02 --index

# 分阶段时间花费表
python novel.py report --project projects/spinning_mist_02
```

交互模式除原有 `Enter`、文字导演指示、`/auto N`、`/status`、`/describe`、`/export`、`/help`、`/quit` 外，新增：

| 输入 | 动作 |
|---|---|
| `/dice` | 查看当前手动骰子 |
| `/dice outcome=6 branch=2` | 设置本轮/后续轮手动点数（`category/card/outcome/branch`，也支持中文键：类别/事件卡/结局骰/分支；值写 `auto` 恢复自动） |
| `/dice clear` | 清除全部手动骰子 |

`run` 通用参数：`--project`、`--rounds N`、`--seed`、`--base-url`、`--no-auto-start`、`--stream`、`--dice "key=value,..."`。`ui` 参数：`--project P`、`--host 127.0.0.1`、`--port 8765`、`--base-url URL`、`--no-auto-start`、`--no-open`。

---

## 5. 世界观、人设与初始关系怎么写

### `world.json`

核心字段：`title`、`premise`、`era`、`setting`（必填，舞台与当前危机）、`tone`、`locations[]`、`factions[]`、`rules[]`、`themes[]`、`opening`、`style.{pov,prose,avoid[]}`、`rng.{seed,deck[],outcomes[]}`。

- 事件牌堆 `rng.deck`：`[{"name":"类别","events":["事件卡…"]}]`，类别间等概率，类别内事件等概率。
- 结局骰默认 `d6`：1–2 得手留痕 / 3–4 意外岔路 / 5–6 局势升温；可在 `rng.outcomes` 自定义，必须覆盖 1–6 且不重叠。
- **私人秘密不要写进 `rules[]`**：世界规则所有角色都看得到；私人内容放到角色卡的 `secret`。
- 事件卡尽量不点名具体角色；如果点名了，框架会强制该角色本轮出镜。

### `characters.json`

数组，每个角色：`name`（唯一）、`role`（必填）、`gender`（建议，代词更准）、`age`、`appearance`、`personality`、`voice`、`goal`、`fear`、`secret`、`relationships`（对象：`{"对方":"态度"}`）、`spotlight`（聚光权重正数）。

角色只在自己的提示词里看到自己的完整角色卡；同场其他角色只给姓名与身份。`secret / goal / relationships` 不会进入别人的提示词。

### `relations.json`（新增，人数对关系初始数值）

```json
{
  "pairs": [
    {"a": "林雾", "b": "沈砚", "trust": -15, "affinity": 25, "tension": 65, "note": "互相需要又彼此提防。"}
  ]
}
```

- 每个无序角色对最多一项；三项数值为 −100 到 100 的整数；缺省角色对自动补 0；引用了不存在的角色会报错。
- 每章完成后关系评估输出形如 `{"林雾|沈砚":{"trust":-3,"affinity":0,"tension":6,"reason":"..."}}` 的增量，被裁剪到 `features.relationship_max_delta` 范围内并累加到状态；失败时用确定性规则（同场角色的信任/好感/张力按事件类别与结局强度小幅变化），保证数值图仍会随剧情推进。
- 想完全关闭模型关系评估只走规则：`features.relations_llm: false`（更快、离线）。

---

## 6. 一轮的完整流程（含自动向量入库与计时）

第 N 章的 RNG 流由 `random.Random(f"{seed}:{N}")` 派生。每章：

1. `1d类别数` 抽事件类别 → `1d卡数` 抽事件卡 → `1d6` 掷结局骰（任意一步可被手动点数覆盖，覆盖后不消耗对应随机数并在日志标 `manual:true`）。
2. 事件卡点名的角色保底入镜，其余席位按 `spotlight` 无放回加权抽取，记录每席票值与权重。
3. 导演根据世界、出镜者资料、前情与随机结果提出 `options_count` 个分支；引擎过滤让不在场角色行动的分支，合规不足两个时带纠正提示重写一次。`1d合规分支数` 掷分支骰（可手动）。
4. 每个出镜角色依次入戏：提示词含自己的角色卡、同场角色、前情/最近正文、事件/结局/走向、前面角色已经说出的内容；若较早章节已进入前情摘要，则额外检索该角色见证过的旧事（长期记忆，自动注入）。
5. 旁白把随机结果、走向、角色表演改写成第三人称正文。
6. 提交：`state.json`（轮次、关系、计时、前情等）、`novel.md`、`trace.jsonl` 原子保存/追加。
7. 后处理（非致命，逐项计入计时）：
   - 关系评估：模型或规则更新 `state.relations` 与 `relation_history`；
   - 前情摘要：未摘要章节超过 `recent_rounds` 时把最旧一章并入摘要；
   - **自动向量入库**：对所有尚未入库章节执行切块 → bge-m3 嵌入 → 写 `memory_vectors.json`；新章节默认在同一次 `step()` 内自动完成，通常只需不到 1 秒嵌入；
   - 写入第 N 章实际墙钟耗时（总耗时、模型/向量调用耗时、本地其他开销）。

计时实现：`LlamaClient` 读取服务端响应里的 `timings`（prompt_n / prompt_ms / predicted_n / predicted_ms / predicted_per_second）与 `usage`；`EmbeddingClient` 记录向量调用 token 与墙钟；引擎在 `state.timings[]` 按阶段保存并在 `round_wall[]` 保存每章总耗时。没有服务端计时的调用（mock/fake）仍记录墙钟，表里服务端拆分列显示 `—` 或 0。

---

## 7. 配置说明（`settings.json`）

### `llm`（主生成模型）

默认（本机 CPU 实测配置）：

- `base_url`: `http://127.0.0.1:18090/v1`；`model`: `llama31-8b`；`mode`: `chat`（另有 `completion` 原生接口，仅内置 ChatML 提示格式）。
- `auto_start`: `true`；`engine_path`: `D:\DeepSeek\engine\cpu\llama-server.exe`；`model_path`: `D:\DeepSeek\models\Llama-3.1-8B-Instruct-Q4_K_M.gguf`。
- `server`: `threads: 8`、`ctx_size: 8192`、`parallel: 1`、`startup_timeout_seconds: 150`、`extra_args: ["--no-webui","--no-warmup","--log-colors","off"]`。
- `temperature: 0.7`、`top_p: 0.9`、`top_k: 40`、`min_p: 0.05`、`repeat_penalty: 1.12`、`timeout_seconds: 420`、`max_retries: 1`。
- `max_tokens`: `director: 420`、`actor: 400`、`narrator: 950`、`summary: 320`、`description: 300`、`relations: 360`。8B 经常写超要求长度，上限太紧会截断句子；可继续按需调大。
- `extra_body`: 追加到请求体。换 Qwen3 等默认思考模型且只返回思考内容时，可加 `{"chat_template_kwargs":{"enable_thinking":false}}`。
- `api_key` / `api_key_env`: 若服务设置了 `--api-key`。

### `embedding`（长期记忆向量库，新增；默认开启并自动启动）

```json
{
  "enabled": true,
  "base_url": "http://127.0.0.1:18092/v1",
  "model": "bge-m3",
  "engine_path": "D:\\DeepSeek\\engine\\cpu\\llama-server.exe",
  "model_path": "D:\\DeepSeek\\models\\bge-m3-Q8_0.gguf",
  "auto_start": true,
  "timeout_seconds": 120,
  "batch_size": 16,
  "startup_timeout_seconds": 90,
  "threads": 8
}
```

自动启动参数：`--embedding --pooling cls --batch-size 2048 --ubatch-size 2048 --ctx-size 8192 --threads 8 --parallel 1 --no-webui --no-warmup`，日志 `embedding-server.log`，使用 18092 端口，不动 8081 原有服务。若想复用已有 8081 embedding 服务：把 `base_url` 设为 `http://127.0.0.1:8081/v1`、`api_key_env` 设成持有对应 key 的环境变量（或 `api_key`），`auto_start:false`。

### `features`（新增）

```json
{
  "relations": true,
  "relations_llm": true,
  "memory": true,
  "memory_top_k": 3,
  "relationship_max_delta": 12
}
```

- `relations`: 是否启用关系数值更新；`relations_llm`: 是否调用模型评估（`false` 只用确定性规则，省一次 LLM 调用）；`memory`: 是否启用长期记忆（自动入库 + 角色检索）；`memory_top_k`: 每个角色入戏前最多注入几条相关旧事；`relationship_max_delta`: 单章每维最大变化。

### `routing`（可选多模型分流）

```json
{"director":"primary","actor":"primary","narrator":"primary","description":"primary","summary":"primary","relations":"primary"}
```

值可以是 `primary` 或 `utility`。`NovelEngine(..., utility_llm=客户端)` 支持注入第二个客户端；本机由于 Qwen 未完成与双模型常驻不可行，**实际运行没有启用第二个生成模型**。

### `generation`

`options_count: 3`、`actors_per_round: 2`、`recent_rounds: 2`、`words_per_round: 360`、`dialogue_per_actor: 130`、`description_chars: 90`、`summary_max_chars: 220`、`history_chars: 2200`。更强模型/GPU 可把字数与 `recent_rounds` 逐步加大。

---

## 8. 项目文件

用户编辑：`world.json`、`characters.json`、`relations.json`、`settings.json`。

框架生成/更新：

| 文件 | 说明 |
|---|---|
| `state.json` | 种子、全部章节、角色描写、前情摘要、`relations`、`relation_history`、`timings`、`round_wall` 等 |
| `novel.md` / `novel.txt` | 正文；每章完成自动更新 `novel.md` |
| `characters.md` | `describe` 生成的角色描写 |
| `trace.jsonl` | 每章一行：骰子（含 manual 标记）、事件、结局、候选分支、选中走向、角色表演、正文 |
| `memory_vectors.json` | **自动维护的长期记忆向量库**：片段文本、见证者、章节、kind、模型名、维度、向量；每章完成自动更新 |
| `llama-server.log` / `embedding-server.log` | 自动启动的生成/向量服务日志 |
| `archive/run-时间戳/` | `reset` 归档的历史运行时文件（含向量库） |
| `projects/.library_meta.json` | 项目库元数据：各项目收藏状态与标签（自动维护） |
| `projects/_archive/<原名>-时间戳/` | 项目库“归档”操作移动到此；保留全部文件，可随时恢复 |

`reset` 归档的运行时文件包括 `state.json / novel.md / novel.txt / characters.md / trace.jsonl / llama-server.log / embedding-server.log / memory_vectors.json`；设定文件不动。

---

## 9. 当前目录里的示例与实测项目

- [examples/mist_harbor/](examples/mist_harbor/)：《雾港钟声》模板：4 个角色、4 类 24 张事件卡、6 对初始关系数值；`settings.json` 为本机实测配置。
- [templates/blank/](templates/blank/)：空白模板，含 `relations.json`。
- [projects/spinning_mist_02/](projects/spinning_mist_02/)：真实本地 Llama 3.1 8B 生成的 4 个角色描写 + 第 1 章原始草稿；已用真实 bge-m3 为第 1 章建立 5 个记忆片段（正文场景 3、角色表演 2）。原章节是上一轮较短上限生成，存在八股重复、代词偶错，属于**未润色原始草稿**。
- [projects/spinning_mist_01/](projects/spinning_mist_01/)：本轮真实短篇设置试跑项目，用于验证手动骰子 + 终端逐 token 流式 + 生成后自动向量入库（详见 [TIME_REPORT.md](TIME_REPORT.md)）。

---

## 10. 测试与已知限制

```powershell
python -m unittest discover -s tests -v
```

当前共 **104 项**测试全部通过，覆盖：配置/事件牌堆/关系/新设置校验；随机与事件点名保底；导演违规重写；演员私有信息隔离；手动骰子精确生效与越界不提交；流式 phase/token/phase_end 事件；计时表；关系模型更新与规则回退；长期记忆切块、余弦检索、见证者过滤、自动入库、角色私有回忆注入；Web 静态资源与 API、SSE 流式生成、设定文件校验保存；CLI 的 new/check/describe/run/status/report/memory/export/reset；mock 下的自动向量入库与旧章节补建；**项目库 API**——实时统计、模板列表、创建/克隆/归档/恢复/收藏/标签、路径与保留名校验、归档中拒绝操作、中文目录名生成与搜索、克隆不复制旧状态、编辑标题同步等；**桌面 IDE 静态资源**——`/ide` 页面、IDE JS/CSS 关键模块、`Cache-Control: no-store`、`characters.md/novel.md` 只读预览与写入拒绝、静态白名单路径穿越拒绝。**v0.4.0 新增测试**：2000 字目标与章内剧情分叉（字数只计当前章、续写追加、分叉手动骰子、SSE fork_done）；多模型 API 预设/路由校验、mock OpenAI 兼容服务下的导演/角色/旁白分流与流式、`/models` 脱敏（Key 不回显）、连接测试、删除回退；应用内改章节正文（重写 novel.md / state / 字数 / 记忆重建、空正文与越界拒绝）；模型下载器（本地 Range 服务器分块下载、GGUF 校验、完成、use-local 写入）；人工关系变化（提示词注入、强制叠加 delta、越界拒绝、source=manual 记录）；关系矩阵解析（方阵上三角/标签/单维矩阵/长表/JSON/错误）；地形 3DGS（确定性、上章关键词候选、骰子变化、标准 3DGS PLY 字段、持久化与重掷、注入导演/演员/旁白、分叉复用）；**文字摘要 ↔ 3DGS 几何对齐（v0.4.1）**——逐条声明对照实际结构高斯数/包围盒/角色计数，独立 `verify_alignment` 可从序列化元数据复算 15/15 检查；6 种地标修饰各有真实几何变化证据（倾斜位移、残毁碎屑、藤蔓、冷光、埋雾、新界环）；上章文本锚点超出场景种类时继承生成新几何，超出上限则显式跳过；**模型审查 3DGS（v0.4.2）**——mock 检查模型走 `inspector` 路由的文本+证据审查与视觉（PNG data URI）审查、请求不含自检分数、报告落盘/读取/未解析回退与重试，渲染 PNG 尺寸/签名；**按模型结论重新对齐（v0.4.3）**——unsupported/missing 分类处理（几何存在→补充核对依据并保留；特征有证据→保留；无承载→移除；缺失结构已在文字→noop；缺失几何实际存在→确认）、重检请求携带 `realignment_context/resolved_checks`、对齐历史/轮次/复核报告落盘、二轮迭代；**复制/粘贴**——桌面预加载 clipboard IPC、原生菜单角色与右键菜单、Electron 端到端 Ctrl+C/Ctrl+V 单次粘贴/菜单复制粘贴/取消编辑不改数据、章节与文件工具栏复制粘贴按钮、地形摘要/提示词/对齐 JSON/模型报告复制按钮；**人物速记（v0.4.4）**——拼音首字母代号、重名顺延与 AA/AB 多字母耗尽回退、代号稳定性、对称 ↔P/H/C、有向 -T/-D/-K/-R 解析与校验、一次性 K、累计 D/R 与 0–100 截断、速记表规范文本往返、事件待发生与提交后生效、字数 AR(1) 公式/ρ/守恒（D/K 不受 AR 衰减）、地形锚点自动/手动绑定与提示词注入、作品创建/克隆自动建表、GET/PUT/事件/掷骰/自动绑定 API 与真实生成/分叉闭环、UI 资源与符号；**VS Code Dark Modern 简约主题（v0.4.5）**——`theme.css` 独立引入、统一色板/中性状态栏/单色活动栏与标签/扁平分隔卡片、所有特殊页与文件编辑器/弹窗/命令面板/通知/欢迎页选择器覆盖、无渐变与发光、侧栏与按钮减量文案；**并发工作台补丁（v0.4.6）**——隔离沙箱生成 + 三方合并（章节手工改写/分叉追加、关系增量、速记手工值优先并叠加 AR/事件、记忆 chunk、trace、地形等辅助文件）、生成期间编辑正文/设定/速记/记忆索引、同项目排队下一轮、跨项目并行生成、生成期间切换作品、归档排队至全部生成结束后执行、`GET /generation` 重连与前端按项目后台任务管理；**本地模型按需启动（v0.4.7）**——桌面/浏览器启动默认不加载 llama.cpp/bge-m3，`/api/runtime/models` 状态与手动启动/停止、首次生成/检查时按需加载、`--auto-start` 旧行为可选、桌面传 `--no-auto-start` 与 splash/CLI 文案更新、状态栏/模型中心运行状态卡、停止时生成中保护；**本地模型自动扫描 + Spinning Mist 命名（v0.4.8）**——`model_scan.py` 扫描配置目录/项目 models/LLAMA_CCP_MODEL_DIRS/用户模型目录并读取 GGUF 头部元数据（架构、名称、上下文、嵌入维度、量化、参数规模），`/api/local-models` 与 `/api/models/scan/apply`、`/api/projects/<pid>/rename` 重命名标题+目录、库/归档/记忆/速记/地形保留、新建/克隆默认按 `spinning_mist_NN` 与 `Spinning Mist NN` 编号、应用/安装器/splash/关于标题统一 Spinning Mist。；**外部已写文本导入（v0.5.0）**——TXT/Markdown/HTML/DOCX 解码（UTF-8/UTF-16/GB18030）、DOCX/HTML 正文与标题抽取、自动分章（Markdown/第X章/Chapter/序章/分隔线）与整篇一章、导入为新项目/追加到现有项目、章节预览、`/api/import/preview` 与 `/api/import/apply`、导入原稿标记与阅读器显示、导入章节视为完成（下次生成新章）、补索引可写入记忆、新项目导入失败回滚与忙时保护。；**嵌入模型下载与切换（v0.5.0）**——4 个嵌入 GGUF 预设（bge-small-zh / nomic-embed-v15 / bge-m3 / Qwen3-Embedding 0.6B）的 hf-mirror 断点续传下载与分组 UI、写入 embedding.*（不改 llm.*）、llama-server `--embedding --pooling/--ctx-size` 参数、`/api/models` 与 `/api/runtime/models` 的 embedding 状态、切换模型后按新 `model_name` 自动 pending 并重建旧章节向量（维度/模型过滤）。；**应用内控制台（v0.6.0）**——`/api/console/exec` 白名单命令、`console.py` 路径/值解析、`get/set` 修改四类设定并复用设定编辑器校验、`generate/run` 启动真实后台生成并复用任务 SSE、`status/projects/open/export/clear`、控制台面板标签/输入历史/Tab 补全/命令与菜单/快捷键、`consoleOrigin` 任务保持控制台并记录 `[生成]/[保存]/[分叉]/[完成]/[失败]` 日志。；**控制台改设定便利性（v0.6.1）**——`quick`/`ls` 字段发现、28 个中英文快捷别名、`set character 林雾 role …` / `set relation A B tension …` 自然语言写入、`characters[林雾]` / `relations.pairs[林雾|沈砚]` 命名路径、动态 `/api/console/schema` 与 Tab 最长公共前缀补全、快捷按钮 chips、`原值 → 新值` / `值未变化` 回显、可用字段/角色/关系提示。；**UI 去冗余 + 星星图标（v0.6.2）**——状态栏删 UTF-8/文件类型/通知铃铛/控制台重复按钮、项目标题去模型重复、章节文案缩短；控制台欢迎 4→2 行、chips 6→4、quick 14→9 行；欢迎页 8→5 入口；图标换成单颗切面五角星（PNG/ICO/SVG，标题栏/splash/favicon/安装器/快捷方式）。；**角色演员模型进资源管理器（v0.6.3）**——`POST /api/projects/<pid>/characters` 新建角色并同时写入演员模型、`POST /api/projects/<pid>/characters/actor-model` 在资源管理器角色下方直接挑选/清空模型（跟随默认）；新角色自动获得关系对、进入模型中心角色分工、逐角色 `routing.actors` 校验与 `route_for` 生效；`tests/test_cast_models.py` 3 项。；**人名缩写表 + 控制台简写（v0.6.4）**——每个作品（含老项目自动迁移/新建角色同步）在速记表与 `settings.shorthand` 拥有规则与对照表；控制台 `quick`/`ls`/`get`/`set`/Tab/错误提示默认使用 L / S / G / B 等缩写（也接受全名与数字索引）；新增 `tests/test_name_abbreviations.py` 5 项。

## 11. v0.4.0 新增：2000 字章节目标与章内剧情分叉

- 新项目默认 `generation.chapter_target_chars = 2000`（可改，范围 50–50000，按去除空白后的字数统计）。
- 最新章未写满目标时，“生成”不再开新章，而是在**本章内做剧情分叉**：沿用本章已抽好的事件类别、事件卡、结局骰与出镜角色；导演重新设计 `options_count` 个新走向，只允许手动指定“剧情分支”骰，其余骰子固定不可改；角色与旁白续写的新段落追加到本章末尾（`\n\n` 分隔），`word_count` 只累加到当前章。写满后才开启下一章。
- 每次分叉保存在章节记录 `forks[]`：`index / seed / rolls / options / chosen_index / direction / user_note / manual_dice / dialogue / prose / words_added / words_total / target_chars`，并保留 `trace` 的 `fork` 类型事件；关系更新与记忆索引都带 `fork_index`，只重嵌入当前章。
- UI：侧栏/章节页显示 `本章 x/2000 字` 进度、还差多少字、分叉次数；未满时主按钮为“生成剧情分叉 · 续入第 N 章”，满后恢复“生成下一章”；分叉模式禁用事件类别/事件卡/结局骰下拉并显示原因。浏览器版同样支持。
- 旧项目/旧测试兼容：`engine.step()` 仍强制新章；`engine.advance()` 才按目标自动 fork。

## 12. 多模型 API 与角色分工（模型中心）

IDE 左侧活动栏新增 **模型中心**（芯片图标）：VS Code 深色科技简约卡片风，管理云端接口、分配每个环节使用哪个模型、下载本地小模型。（v0.6.5 起角色演员模型改到资源管理器「角色与素材」每个角色下方设置；模型中心只保留“角色演员（默认）”环节。）

- 预置供应商：DeepSeek（`https://api.deepseek.com/v1`，`deepseek-chat` / `deepseek-reasoner`，环境变量 `DEEPSEEK_API_KEY`）、OpenAI、硅基流动 SiliconFlow、阿里云百炼 DashScope、Kimi Moonshot、OpenRouter、任意 OpenAI 兼容自定义接口。
- API Key 直接保存在当前项目 `settings.json` 的 `providers.<name>.api_key`（仅本机），或只填 `api_key_env` 环境变量名；`GET /api/projects/<pid>/models` 永不回显 Key，只返回 `has_api_key / key_stored_locally`；界面 Key 输入框为密码框，编辑时留空保持不变，可勾选清除。
- `routing` 支持 `director / actor / narrator / relations / summary / description` 六类路由，值可为 `primary`、`utility` 或已配置 provider 名称；`routing.actors` 按角色名单独指定演员模型（空 = 跟随 `routing.actor`）。例如：导演/旁白用 DeepSeek，林雾用 DeepSeek，其余角色仍用本地 Llama。保存后下一次导演构思、角色入戏、旁白写作、关系评估、摘要生成立即按新路由调用，计时表 `model` 字段记录实际模型。
- 示例 `settings.json` 片段：

```json
{
  "providers": {
    "deepseek": {
      "label": "DeepSeek 官方",
      "base_url": "https://api.deepseek.com/v1",
      "model": "deepseek-chat",
      "mode": "chat",
      "api_key_env": "DEEPSEEK_API_KEY",
      "timeout_seconds": 240
    }
  },
  "routing": {
    "director": "deepseek",
    "actor": "primary",
    "narrator": "deepseek",
    "relations": "primary",
    "summary": "primary",
    "description": "primary",
    "actors": { "林雾": "deepseek" }
  }
}
```

- 端点：`GET /api/projects/<pid>/models`、`PUT /api/projects/<pid>/models`（`providers` / `routing` 部分更新，先经完整配置校验再写盘）、`POST /api/projects/<pid>/models/test`（向该接口发一条最小请求，返回 `model / reply / latency_ms` 或明确失败原因）。界面支持“测试连接”、编辑、删除（删除接口自动把相关路由回退 primary）。
- 兼容流式：云端接口同样走 LlamaClient 的 SSE 增量解析，IDE 流式日志正常；未配置 Key 会得到明确错误，不会静默回退本地。
- 验证方式：测试里启动本地 mock OpenAI 兼容服务（非流式 + SSE），验证 director / 林雾 actor / narrator 的请求发往 mock 并携带 Bearer Key 与 `deepseek-chat`，其他角色仍走本地 FakeLLM；未联网调用真实 DeepSeek（无 Key）。填入真实 Key 后点“测试连接”即可实测。

## 13. 应用内模型下载（生成模型 / 嵌入模型）

- 活动栏模型中心 → **“模型下载（本地 GGUF · 生成 / 嵌入）”**：共 7 个 GGUF 预设（hf-mirror 镜像，可断点续传，4 连接分块，`.part` 预分配 + 每 8MB 校验块，下载完成校验 GGUF magic 与精确字节数后原子改名），按用途分两组渲染：
  - **生成模型（LLM / Chat）**：`qwen25-05b` Qwen2.5-0.5B-Instruct Q4_K_M（约 468.6 MiB，491,400,032 字节）；`qwen25-15b` Qwen2.5-1.5B-Instruct Q4_K_M（约 1.04 GiB）；`llama32-1b` Llama-3.2-1B-Instruct Q4_K_M（约 770.3 MiB）。
  - **嵌入模型（Embedding / 长期记忆）**（v0.5.0 新增）：
    - `bge-small-zh-q8` — **BGE Small 中文 v1.5（Q8_0）**：26,472,640 字节（25.2 MiB），512 维，上下文 512，pooling `cls`，MIT；最快下载、低配首选；文件 `bge-small-zh-v1.5-q8_0.gguf`；来源 `CompendiumLabs/bge-small-zh-v1.5-gguf`（BAAI 原模型）。
    - `nomic-embed-v15-q4` — **Nomic Embed Text v1.5（Q4_K_M）**：84,106,624 字节（80.2 MiB），768 维，上下文 8192，pooling `mean`，Apache-2.0；英文作品/英文资料性价比高；文件 `nomic-embed-text-v1.5.Q4_K_M.gguf`；来源 `nomic-ai/nomic-embed-text-v1.5-GGUF`。
    - `bge-m3-q8` — **BGE-M3（Q8_0）**：634,553,760 字节（605.2 MiB），1024 维，上下文 8192，pooling `cls`，MIT；本项目默认中文/多语言向量模型，与 `D:\DeepSeek\models\bge-m3-Q8_0.gguf` 为同一文件；文件 `bge-m3-Q8_0.gguf`；来源 `gpustack/bge-m3-GGUF`（BAAI 原模型）。
    - `qwen3-embed-06b-q8` — **Qwen3 Embedding 0.6B（Q8_0）**：639,150,592 字节（609.5 MiB），1024 维，上下文 32768（运行时用 8192），pooling `last`，Apache-2.0；多语言/跨语言语义检索更强；文件 `Qwen3-Embedding-0.6B-Q8_0.gguf`；来源 `Qwen/Qwen3-Embedding-0.6B-GGUF`。
- 下载 UI：每组标题 + 说明；每个预设显示用途徽标（生成 / LLM 或 嵌入 / 向量）、大小、维数、上下文、池化方式、许可证；下载按钮区分“下载模型 / 下载嵌入模型”；下载中显示进度条、百分比、速度、ETA、“暂停/继续下载”；任务在后台线程运行，离开页面仍继续；已下载后按钮变为 **“设为当前项目本地模型”**（生成）或 **“设为当前项目向量模型”**（嵌入）。任务快照包含 `role`，`local_models` 包含 `role/ctx_size/pooling/embedding_dim`。
- **下载完成后应用**：
  - 生成模型：写入 `llm.model_path = <下载文件绝对路径>`、`llm.model = alias`、`llm.mode = "chat"`、`llm.server.ctx_size = 4096`、`llm.auto_start = true`；返回 `role:"llm"`；不热切正在运行的 llama-server，点击“启动本地模型”或下次生成按需加载。
  - 嵌入模型：写入 `embedding.model_path`、`embedding.model = alias`（bge-m3 → `bge-m3`、bge-small-zh → `bge-small-zh-v15`、nomic → `nomic-embed-v15`、qwen3 → `qwen3-embedding-06b`）、`embedding.enabled=true`、`embedding.auto_start=true`、`embedding.ctx_size = preset.ctx_size`、`embedding.pooling = preset.pooling`；**不改动 `llm.*` 设置**；只停止本应用启动的旧向量服务，不停止生成模型；返回 `role:"embedding"`；提示中说明旧向量将在下次生成/补索引时按新模型重建。
  - `settings.json` 校验新增 `embedding.ctx_size`（128–131072）与 `embedding.pooling`（mean / cls / last / rank / none）；旧项目自动补默认 8192 / cls（`config.py` 默认值）。
  - `server.py ensure_embedding_server` 改为按配置启动：`--embedding --pooling <cfg.pooling> --batch-size <min(2048,max(256,ctx))> --ubatch-size 同 --ctx-size <cfg.ctx_size>`；旧 bge-m3 配置仍默认 8192 / cls，行为不变。`/api/runtime/models` 的 `embedding` 状态新增 `role/model_path/ctx_size/pooling`；`/api/projects/<pid>/models` 新增 `embedding` 块（model/model_path/base_url/enabled/ctx_size/pooling）。
  - **切换嵌入模型的记忆重建**：`MemoryStore.pending_rounds(rounds, model=…)` 会把“旧模型生成的章节”视为待索引；`engine._index_memory` 传入当前 `embedding_client.model_name`；检索仍按当前模型名与向量维度过滤，所以不会把旧维度与查询混算。切换后下一次生成或长期记忆面板点“补索引”即用新模型重建全部章节向量；重建前旧向量不参与检索。旧 `memory_vectors.json` 不会被立刻删除（重建时按章节替换）。
- **真实下载与运行验证**：
  - 用新预设 `python tools/download_small_model.py --preset bge-small-zh-q8` 实际从 hf-mirror 下载成功：`models/bge-small-zh-v1.5-q8_0.gguf`，25.2 MiB，下载器校验 GGUF magic 与精确字节数通过，退出码 0；`--list` 显示 3 个 `[生成/对话]` + 4 个 `[嵌入/向量]`。
  - 临时项目把向量模型切到该下载文件（`ctx_size=512, pooling=cls`）并启动：`/api/runtime/models/start {target:"embedding"}` → 18092 就绪、`managed:true`、`model:bge-small-zh-v15`、`ctx_size:512`、`pooling:cls`；`embedding-server.log` 参数实测 `--embedding --pooling cls --batch-size 512 --ubatch-size 512 --ctx-size 512 --threads 8`；停止后 18092 释放。
  - 该临时项目原记忆为 bge-m3 的 8 个 chunk / 1024 维；切换后 `POST /api/projects/spinning_mist_01/memory/index` → `indexed_rounds=2`、`chunks=8`、`chapters=[1,2]`、`models=["bge-small-zh-v15"]`、`dim=512`；真实完成向量模型切换后的记忆重建。
- 工作区 `models/` 现有 `qwen2.5-0.5b-instruct-q4_k_m.gguf`（生成）与 `bge-small-zh-v1.5-q8_0.gguf`（嵌入，新下载）；模型中心自动扫描均可发现并可设为对应角色。
- 命令行同样可用：`python tools/download_small_model.py --list`、`python tools/download_small_model.py --preset qwen25-05b`、`python tools/download_small_model.py --preset bge-small-zh-q8`。
- **测试**：`tests/test_model_hub.py` 新增 2 项（总 **88 项全通过**）：用本地 Range 服务器提供假 GGUF 端到端下载 `role:"embedding"` 预设 → 轮询完成 → `local_models` 带 role/pooling/dim → `use-local` 写 `embedding.*` 且 `llm.*` 不变 → `/models` 与 `/runtime/models` 字段验证、未知预设 400；以及切换 `embedding_client.model_name` 后旧章节重新 pending、`memory_index()` 全量重建为 `fake-embed-v2` 且再次调用幂等。原下载/应用生成模型测试保持通过。
## 14. 应用内直接编辑文档

- **章节正文可直接手改**：IDE 章节页点“编辑正文”，进入 VS Code 风格深色等宽/衬线文本编辑区；实时“● 有未保存修改”标记、字数统计；`Ctrl+S` 保存，或点“保存正文”；“取消”有未保存确认；关闭标签/切换项目也会提示。保存调用 `PUT /api/projects/<pid>/chapters/<number>` `{prose}`：
  - 校验非空、字符串、章节存在、当前无生成锁（生成中拒绝）；写入 `state.json` 的 `rounds[n-1].prose`、重算 `word_count`、记录 `manual_edit / edited_at / edit_history`；
  - 重写 `novel.md`，把本章重新切块并向量入库（force 重索引，保证改后的文字可被检索；`source=manual`），关系数值不自动重算（界面有提示）；
  - 该章若是最新章，改后字数立即影响下一次生成是继续分叉还是开新章；章节含分叉时直接编辑整章最终正文。
- 其余设定文件（`world.json / characters.json / relations.json / settings.json`）原本即可在 IDE 中带行号编辑、`Ctrl+S` 校验保存；浏览器版“设定”也可编辑 4 个 JSON，浏览器版章节阅读区通过 API 可手改（桌面 IDE 为完整编辑入口）。
- 改动后侧栏、欢迎页、状态栏、资源管理器字数/进度、项目库统计同步刷新；导出与 `novel.md` 使用手改后的正文。

## 15. 人工指定关系变化（辅助文本生成）+ 矩阵导入

- IDE 创作控制侧栏新增“手动关系变化（辅助生成）”：列出全部关系对 × 信任/好感/张力三个变化量输入框（-100..100，正=增加、负=减少、留空/0=不指定）。
- 生成请求体增加 `relation_overrides`（如 `{"林雾|沈砚": {"trust": 20, "affinity": -7, "tension": 9}}`，也接受 `[{a,b,trust,affinity,tension}]` 列表）；`POST /api/projects/<pid>/generate` 也可直接传 `relation_matrix`。
- 作用机制：
  1. **进提示词**：变化被写成“【作者指定的人物关系变化——必须在本次剧情中通过具体互动体现】”注入导演、每个入戏角色、旁白（普通章节和剧情分叉都注入），要求用台词/动作/态度/冲突自然体现，不要罗列数值。
  2. **强制落账**：生成完成后，在模型/规则关系评估之后按变化量强制叠加（clamp 到 -100..100），并追加 `relation_history` 记录：`{round,key,deltas,after,reason:"作者手动指定关系变化（辅助文本生成，已强制写入）",source:"manual",manual:true, fork_index?}`；记录写入章节 `manual_relation_changes`，分叉段同样记录。若关系功能关闭，人工变化仍会写入。
  3. 生成成功后侧栏表清空（只作用于一次生成）；失败/中止不清空。未知关系对、未知维度、非整数、|delta|>100 在提交前拒绝，不产生半成品章节。
- **矩阵导入**：点“矩阵导入…”打开模态框粘贴矩阵，支持：
  - 方阵（表头为角色名，如 `角色,林雾,沈砚,顾潮,白鹭`）：单元格 `+10/-5/+8` 表示信任/好感/张力；也可带标签 `信任+10 好感-5 张力+8` 或 `trust+10 affinity-5 tension+8`；只读取上三角（行→列），下三角可留空；对角线忽略；
  - 单值方阵：在矩阵前加 `# 维度：信任`（或 `# trust`），每个单元格一个数字；
  - 长表 CSV/TSV：`from,to,trust,affinity,tension`（如 `林雾,沈砚,20,-7,9`），或 `from,to,dimension,delta`；
  - JSON：`{"characters":["林雾","沈砚"],"matrix":[["0","+6/-2/+3"],["","0"]]}` 或直接传 pair 字典。
  - `POST /api/projects/<pid>/relations/parse-matrix` `{text}` 解析并校验为规范 overrides；界面导入后自动回填输入框，可再微调；模板来自 `/models` 的 `relation_matrix_template`。错误格式返回 400 与具体行/列说明。

## 16. 地形 3DGS：骰子 + 上一章文本决定可能的地形

- 活动栏新增 **地形 3DGS**（山峰图标）：对每一章，在生成前用 `(项目种子, 章号, 重掷次数)` 的骰子 + **上一章正文关键词**决定地形，生成程序化 3D Gaussian Splatting 场景并持久化：
  - `terrain/chapter-<n>.json`：候选地形、选中索引、全部骰子（候选 1dN、地势 d6、湿度 d6、能见度 d6、危险 d6、天时 d6、地标 d6）、特征、摘要、注入提示词、360 个预览高斯点；`terrain/chapter-<n>.ply`：**标准 3DGS 字段二进制 PLY**（`x,y,z,nx,ny,nz,f_dc_0..2,opacity(Logit),scale_0..2(log),rot_0..3(四元数 w,x,y,z)`，默认 3600 个高斯；颜色用 SH DC 逆变换；可直接导入支持 3DGS PLY 的查看器）。
  - 9 种地形原型：钟楼石阶广场、雾港潮汐码头、旧仓库与暗道、轨道图书馆、雾林秘径、雾岭山道、雾港旧街、霜雪荒原、未定之境。上一章文本关键词决定候选首位（“可能出现的地形”列表），骰子从候选中抽一个作为本章地形，并抽取高度/湿度/能见度/危险/天时/地标。
- **决定可能的地形**：`engine.step()` 在导演构思前 `ensure_terrain(...)`，把该章“可能地形”全文（地形名、候选、地貌摘要、地标、天气、危险）注入导演、每个演员、旁白提示词（与角色/关系提示并列）；`step_fork()` 复用本章已持久化地形（若用户重掷过则用新地形）并再次注入。`state.json` 章节记录保存 `terrain` 精简元数据；失败只提示不阻塞正文。
- IDE 地形页：Canvas 实时渲染程序化高斯点云（深浅雾蓝背景 + 加色高斯，可**拖动旋转视角**），展示“骰子怎么决定”候选与全部骰子、被选中地形、摘要/地标/提示词、下载 3DGS PLY；按钮“重新掷地形”调用 `POST /api/projects/<pid>/terrain/<n>/roll`，新地形写盘并被下一次生成采用；GET `/api/projects/<pid>/terrain/<n>` 返回预览元数据，`.../ply` 下载二进制。下一章页面用上一章全文生成；本章未满时显示当前章地形。
- 说明：这是**程序化 3DGS 场景数据**（由骰子与文本驱动生成高斯并导出 3DGS PLY），不是用照片训练出的 3DGS 重建；用途是让地形可视化并约束文本中的空间/地标/天气一致性。

## 17. 安装包与成熟化交付（v0.6.5 · Spinning Mist）

- `dist-installer/SpinningMist-Setup-0.6.5.exe`（约 132.4 MB）：Inno Setup 6.7.3 编译，Windows ARM64；应用名/发布者/开始菜单组/桌面快捷方式/卸载器为 **Spinning Mist / Spinning Mist**；安装目录 `%LOCALAPPDATA%\Programs\llama-ccp`；Electron 45.8.2 运行时 + PyInstaller 独立后端（含 `console.py`、`shorthand.py` 人名缩写表、角色演员模型、文本导入、嵌入下载/记忆重建等）。**图标：无字母单颗切面五角星**（v0.6.2 起）。
- SHA256（`dist-installer\SHA256SUMS.txt`）：`bd94ec78eda38aeec4b8b43310ab55b833f81a01cabf9e9b54f54ce80b41efae`。**v0.6.4→v0.6.5 升级实测**：`runtime\resources\app\package.json` version=0.6.5 / productName=Spinning Mist；后端 exe 与新 build 哈希一致；3 个作品目录共 40 文件完整保留；`backend/models` 保留 qwen2.5-0.5B 与 bge-small-zh-v1.5；窗口正常（`Spinning Mist 02 · 潮汐回声 · Spinning Mist`）。安装版 `/ide/app.js`（274,560 字节）审计：无 `actorsDraft`、无 `model-actor-`、无 `角色单独指定：`；保留 `routing.actors = { ...((data.routing || {}).actors || {}) }` 与 `角色演员模型已移到资源管理器` 提示；`/api/projects/spinning_mist_01`：chars=4、relations=6、`routing.actors` 空、`name_abbreviations.by_code.L=林雾`；`/api/projects/spinning_mist_01/models`：purposes=7、providers=1（DeepSeek 官方）、`routing.actors` 空；`/api/runtime/models` 仍 `llm.ready:false, embedding.ready:false`，18090/18092 空闲，8081 原有 bge-m3（PID 26172）未动。
- **安装版 v0.6.5 UI 实测（Edge headless 8765，只读）**：资源管理器仍有 4 个角色演员模型下拉（值均跟随默认）；打开模型中心：`#model-actor-*` 数量 **0**、路由下拉仅 7 个 `model-route-*`（导演构思 / 角色演员（默认）/ 旁白正文 / 人物关系评估 / 前情摘要 / 角色描写 / 3DGS 检查模型），DOM 无 `model-actor-`、无角色人名出现在路由行；侧栏无 `角色单独指定：`，显示 `角色演员模型在资源管理器角色下方设置`；模型分工区显示 `角色演员模型已移到资源管理器…` 与 `保存本页不会改动已设置的角色演员模型`；浏览器异常 0；只读后 runtime 仍 idle。截图 `logs/vscode-72-installed-model-center-no-actor-list.png`、`vscode-73-installed-model-center-routing-section.png`。
- **模型中心去重 E2E（v0.6.5，临时工作区 8781，Edge headless，预置 cloud_a）**：资源管理器把「沈砚」设为 `测试云端 · mock-chat` → `routing.actors={"沈砚":"cloud_a"}`；打开模型中心：actor 下拉 0、路由下拉 7、无残留文案、指引存在；把「旁白正文」改为 `测试云端 · mock-chat` 并点“保存模型分工” → toast `模型分工已保存：…角色演员模型仍按资源管理器设置`；`IDE.detail` 与 `/models` API 均 `narrator=cloud_a`、`actors={"沈砚":"cloud_a"}`；回资源管理器下拉仍为“测试云端 · mock-chat”；改回“跟随默认”→ `actors={}` 且 `narrator=cloud_a` 保持；浏览器异常 0。截图 `logs/vscode-69-model-center-no-actor-list.png`、`vscode-70-model-center-routing-saved.png`、`vscode-71-model-center-routing-section.png`；详见第 34 节。**测试 104 项全通过**（`tests/test_cast_models.py` 更新去重 UI 审计并新增保存环节路由不覆盖 `routing.actors` 的 HTTP 验证）。
- **v0.6.4 已交付**：每作品人名缩写表规则（速记表 `name_abbreviations` + `settings.shorthand`，老项目启动迁移、新角色同步如陆遥→M）；控制台 `quick`/`ls`/`get`/`set`/Tab/错误默认使用 L/S/G/B 等缩写（也接受全名/数字）；新增 `tests/test_name_abbreviations.py` 5 项；截图 `logs/vscode-62`…`vscode-68`。**v0.6.3**：资源管理器每角色下方演员模型下拉 + 新建角色随人物创建演员模型；截图 `logs/vscode-56`…`vscode-61`。**v0.6.2**：UI 去冗余（状态栏/控制台/欢迎页）+ 单颗切面五角星星标；截图 `logs/vscode-52`…`vscode-55`。**v0.6.1**：改设定便利性（`quick`/`ls`/别名/具名路径/动态 Tab/原值→新值）；截图 `logs/vscode-48`…`vscode-51`。**v0.6.0**：应用内控制台；截图 `logs/vscode-43`…`vscode-47`。**v0.5.0**：外部文本导入 + 嵌入模型下载/切换/记忆重建。**更早**：v0.4.9 去“创作台”后缀（旋雾图标）、v0.4.8 GGUF 自动扫描/重命名、v0.4.7 懒启动。
- 首次启动 SmartScreen 若拦截（未签名程序），点“更多信息 → 仍要运行”；之后正常。也可用安装目录内 `launch-installed.cmd` 或终端启动。
- 卸载通过“应用和功能”或开始菜单“卸载 Spinning Mist”；卸载器会移除运行时、后端程序、快捷方式与注册表项，但会**保留 `backend\projects` 里的作品数据**；`models` 若下载/放入过模型也会保留，确认不再需要可手动删除整个安装目录。安装版为快照安装，不会自动同步工作区之后的新章节。
- 版本统一 `0.6.5`（desktop/package.json、安装器、README）；工作区 `start-desktop.cmd` / `启动 Spinning Mist.bat` / `Spinning Mist.lnk` 可直接开发运行。安装器 `projects` 源使用 `onlyifdoesntexist + uninsneveruninstall`，升级/卸载均不覆盖、不删除用户作品数据；当前机器已安装并运行 **v0.6.5**（18090/18092 空闲）。
### 界面风格：VS Code 深色科技简约

IDE 采用 VS Code 式布局：左侧活动栏（资源管理器/创作控制/项目库/搜索/关系图/长期记忆/时间花费/**模型中心**/**地形 3DGS**/设定）、可折叠侧栏、标签页与面包屑、底部状态栏；深色 `#1e1e1e` 底、`#252526` 面板、`#007acc/#4fc1ff` 焦点蓝、等宽数字、1px 细边框、扁平卡片与克制的高亮色，无大面积渐变/拟物装饰。截图见 `logs/desktop-ide-models.png`、`logs/desktop-ide-terrain.png`、`logs/desktop-ide-relation-manual.png`、`logs/desktop-ide-chapter-edit.png`、`logs/desktop-ide-chapter-edited.png`、`logs/desktop-ide-terrain-rerolled.png`。

## 18. v0.4.1：文字摘要与 3DGS 几何对齐（尝试与结果）

针对“文字摘要与 3DGS 几何各说各话”的问题，v0.4.1 把地形生成改成 **单一场景计划 → 几何 → 实测证据 → 文字** 的闭环：

1. **同一份实体计划**：骰子一次决定地形原型、环境物件种类/数量、地标（基础地标 + 6 种修饰）、地形危险、雾/湿度/天时；每个实体在生成高斯时带上 `role` 与 `sid`（结构 id）。3DGS PLY、预览点云、`structures[]`、`summary`、`prompt` 全部来自同一批点。
2. **文字只写已经生成的东西**：`summary` 改为由实际结构拼装，例如“实际生成的场景：2堆货箱、2道拱形砖梁、1扇生锈的铁门、1片潮湿的地砖。地标「埋在雾里的货箱堆」…危险「遮蔽视线的浓雾」…”；摘要中的数量 = 结构 `count`，名称 = 结构 `label`，不再出现没有几何承载的形容词/景物。同时修正了旧版修饰叠加（“倾斜的歪斜的系船桩”），现在地标统一为 `修饰 + 基础名词`（如「倾斜的系船桩」）。
3. **修饰真的改几何**（不只是改文案）：`倾斜的` 对所有地标点施加整体倾斜/剪切并实测最大水平位移 `measured_x_shift`；`半毁的` 只生成约 66% 地标点并补碎屑高斯（`rubble_gaussians`）；`被藤蔓缠住的` 追加藤蔓点（`vines_gaussians`，绿色）；`泛着冷光的` 追加冷色光晕点（`glow_gaussians`）；`埋在雾里的` 追加局部雾团（`buried_fog_gaussians`）；`新近出现的` 追加基座亮色界环（`fresh_ring_gaussians`）。这些计数都写入 `feature_evidence.landmark.modifier_effects`。
4. **上一章文本 → 几何锚点**：从上一章正文提取 `钟楼/渡船/木箱/铁门/书架/路灯/藤蔓/石阶/石柱/界碑/巨树/枯木/栈道/招牌…` 等锚点；若当前场景已有同 `kind` 的环境/地标/危险几何，则标为 `satisfied_by_kind`（不重复生成）；若没有，则最多继承生成 2 个 `role=inherited` 的新实体（如“前文提到的渡船”“前文提到的钟楼”，各约 132 高斯），写进摘要与提示词；超出上限的锚点显式标 `skipped` 并说明“未生成几何（不写入场景要求）”，不会假装存在。
5. **对齐报告（实测证据）**：每份 `terrain/chapter-N.json` 新增 `structures[]`（id/role/kind/label/count/unit/claim/gaussians/bbox/centroid/evidence）、`anchors[]`、`feature_evidence` 与 `alignment`。`alignment.checks` 目前 16 项：总高斯数、地标几何/文本、修饰几何、危险几何/文本、环境声明与数量、雾骰子↔雾/浓雾高斯、**雾层标签「低空雾层」显式出现在摘要/提示词（`fog_layer_text`，v0.4.2 依据模型审查意见新增）**、湿度↔地面高斯平均尺度、天时↔颜色 tint、上章锚点、继承锚点、摘要↔提示词一致性；`score = passed / total`，全过才 `aligned: true`。
6. **独立复算**：`terrain.verify_alignment(meta)` 不依赖生成时内存，仅从序列化 `structures / feature_evidence / summary / prompt` 重新核对；测试要求 `verify_alignment(meta) == meta["alignment"]`、9 种原型 × 6 种修饰 × 多种重掷全部 `aligned` 且 `score=1.0`。对齐检查曾真实抓出旧实现的 3 类不一致（修饰重复、继承锚点只入文案未建几何、摘要写“anchor-0”而没写实体标签），均已修复。
7. **界面**：地形页右侧新增“文字摘要 ↔ 3DGS 几何对齐”卡片（`全部对齐 16/16` + 进度条 + 可展开的逐条声明/证据），下方“实际生成的几何结构”列出每个结构的角色、声明、高斯数、bbox，以及“上一章文本 → 几何锚点”徽标（如 `钟楼 → anchor-0`、`石阶 → kind:stairs`）；重掷后对齐报告随新几何重新计算。截图：`logs/desktop-ide-terrain-aligned.png`、`logs/desktop-ide-terrain-alignment-evidence.png`、`logs/desktop-ide-terrain-aligned-rerolled.png`。

边界说明：这是**由同一计划驱动的一致性对齐**（text-to-geometry 锚点 + geometry-to-text 实测证据），不是用 CLIP/LLM 对图片或 3DGS 渲染做语义相似度训练；3DGS 仍为程序化高斯点云而非照片重建。它保证“文字中关于场景的每条声明，都能在该章 PLY 的对应结构里找到高斯与包围盒”，从而让地形真正约束剧情而不是各写各的。

## 19. v0.4.2：接入模型独立检查 3DGS（已实测本地 Llama 3.1 8B）

自检之外，再加一层**另一个模型的独立审查**（“用模型检查 3DGS”）：

- **检查模型路由**：`routing.inspector`（模型中心 → 模型分工新增“3DGS 检查模型”），默认 `primary` 本地 Llama 3.1 8B；可在模型中心改成任意已配置的 OpenAI 兼容 API 模型（例如 DeepSeek，或支持图片输入的多模态模型）。删除该 provider 时界面自动把 inspector 路由回退 primary。
- **输入**：`POST /api/projects/<pid>/terrain/<n>/inspect` `{mode:"text"|"vision"}`。证据包 `build_inspection_packet(meta, previous_text)` 包含摘要、提示词、特征/实测证据 `feature_evidence`、`structures[]`、`anchors[]`、`claims_index`（claim→structure id/gaussians/count/evidence）与上一章节选；**刻意不包含 `alignment` 自检分数/检查项**，避免诱导模型照抄自检结论。
- **输出**：要求模型只返回 JSON：`verdict`（aligned/partial/mismatch）、`score`（0–100）、`findings[{claim,status,evidence}]`、`missing_in_text[]`、`missing_in_geometry[]`、`summary`。服务端解析（容忍代码块/前后缀）并归一化，保存 `terrain/chapter-N.inspect.json`（含 model、route、mode、latency_ms、inspected_at、packet_sha1、`self_alignment_*` 仅作事后对照、raw_reply）；无法解析时 `parsed=false`、`verdict=unparsed`，保留 raw 以便换更强模型重试。
- **视觉模式**：服务端用 Pillow 把 3DGS 预览点云投影渲染为 960×540 PNG（`GET .../terrain/<n>/render.png`，并保存 `terrain/chapter-n.png`），把 `image_url`（data URI）与证据文字一起发给多模态 OpenAI 兼容接口。需要 inspector 路由配置支持图片输入的模型；本地文本 Llama 3.1 8B 不适用视觉模式，会自动得到明确错误提示。UI 有“查看渲染 PNG / 渲染图 PNG”可直接看投影图。
- **界面**：对齐卡片下方新增“接入模型独立检查 3DGS”区：按钮“用模型检查 3DGS”（文本+几何证据）、“视觉模型检查”、“查看渲染 PNG”；运行中显示检查中；报告展示模型结论徽标（通过/部分对齐/不一致/未解析）、0–100 分、模型/模式/延迟、模型结论摘要、逐条 `findings`（✓ supported / ✕ unsupported / ? unclear + evidence）、文字有几何缺 / 几何有文字缺、原始回复（可展开）与证据包指纹；侧栏同步显示“模型检查：…分”。检查报告会随页面重新加载预取；重掷地形后旧报告自动清空，避免张冠李戴。
- **实测（真实本地模型，非 mock）**：在本机默认 `primary`（Llama-3.1-8B-Instruct Q4_K_M CPU）上对第 2 章「钟楼石阶广场」运行文本+证据审查：耗时 **166.0 s**，返回合法 JSON，`verdict=partial, score=85`，11 条 findings，并指出“几何有、文字缺：低空雾层”。据此又给摘要/提示词补上“低空雾层由 N 个半透明雾高斯铺开”并新增第 16 项检查 `fog_layer_text`；同时把 `claims_index` 加入证据包方便模型核对数量/结构。模型仍把 `6级石阶` 与 `倾斜的钟楼尖顶` 标为 unsupported（实际 structures/ambient-stairs 与 role=landmark + measured_x_shift 均存在），说明 8B 审查并不完美——它作为**独立第二意见**展示，自检与逐条证据仍以实测为准；换用更强 API 模型可在模型中心配置 inspector 路由。截图：`logs/desktop-ide-terrain-model-inspect.png`、`logs/desktop-ide-terrain-model-inspect-checks.png`。
- 模型检查 API：`POST /api/projects/<pid>/terrain/<n>/inspect`、`GET /api/projects/<pid>/terrain/<n>/inspect`（读取上次报告）、`GET /api/projects/<pid>/terrain/<n>/render.png`。

## 20. v0.4.3：根据模型检查结论重新对齐（真实本地模型闭环，partial 85 → aligned 100）

“根据其结论重新对齐”不是直接改数字，而是按模型 findings 的分类逐条对文字/证据/声明做可追溯的处理，再让**同一个模型独立复核**：

- **API/按钮**：`POST /api/projects/<pid>/terrain/<n>/realign` `{recheck:true}`；地形页对齐卡片新增“按模型结论重新对齐并复核”。要求已有可解析的模型检查报告；运行中显示“重新对齐并复核中…”。返回 `actions / terrain / report / before_summary / after_summary / rechecked / recheck_error`。新 `terrain/chapter-n.json` 记录 `alignment_iteration`、`realignment_history[]`、`claim_evidence[]`、`claim_evidence_notes[]`、`realignment.source_report / actions / resolved_checks / recheck`；`alignment 16/16` 在修改后重新计算并必须保持。
- **处理规则**（`llama_ccp/terrain_realign.py::apply_realignment`）：
  1. `missing_in_text` 且对应结构**已在摘要/提示词中** → `missing_text_already_present`（noop，不重复追加；避免“模型没看到就当缺失”造成文本膨胀）。
  2. `missing_in_text` 且文字确实没有 → `added_missing_structure_to_text`：把结构标签/claim/高斯数/bbox 追加到摘要与提示词。
  3. `unsupported` finding 但 `structures` 中存在对应几何（claim/label 模糊匹配 + 成分匹配）→ `reaffirmed_geometry_evidence`：**保留正确声明**，在提示词追加“几何核对依据”（结构 id、role/kind、count、gaussians、bbox、modifier_effects 实测值），并记入 `claim_evidence`。
  4. `unsupported` 但由 `feature_evidence`（天时/能见度/湿度）支撑 → `feature_evidence_exists`，同样保留并附实测值。
  5. `unsupported` 且无几何/特征承载 → `removed_unsupported_claims`：从摘要/提示词移除该声明（若存在）。
  6. `missing_in_geometry` 但结构或特征实际存在 → `missing_geometry_found (reaffirmed)`；不存在才 `dropped_claim_without_geometry`。
- **重检上下文**：复核请求带 `realignment_context`（上一轮 verdict/score/unsupported 列表、`actions_applied`、`resolved_checks`、`recheck_instruction`）与升级后的 `claims_index.verification_hint`（claim→structure id/count/gaussians/bbox/modifier evidence），要求模型逐条复核 resolved_checks，只有能指出具体数值/bbox 矛盾时才保留 unsupported/mismatch。自检分数仍**不**放进证据包。
- **真实本地模型两轮实测**（Llama 3.1 8B CPU，非 mock；日志 `logs/realinspect_round2.json`、`logs/realign_round3.json`）：
  - 第 2 轮检查（已含 `claims_index`、低空雾层文字）：69.8 s，`partial / 85`，6 条 findings：钟楼/6级石阶/3根灯柱/旧梁 supported；3个石墩、地标「倾斜的钟楼尖顶」unsupported；同时误报 `missing_in_text=[3个石墩, 倾斜的钟楼尖顶]`、`missing_in_geometry=[旧梁]`（实际摘要/提示词都有石墩与尖顶，stair/spire/hazard 几何与 bbox 均存在）。
  - 执行重新对齐（含复核共 249.6 s）：4 个动作——`missing_text_already_present`×2（noop，摘要未重复）；`reaffirmed_geometry_evidence`（3个石墩→ambient-posts 138 高斯 bbox [-0.05,0.04,-0.05,0.05,0.34,0.04]；倾斜的钟楼尖顶→landmark 387 高斯 bbox [0.13,0.90,-0.08,0.57,1.48,0.09]，modifier=倾斜的、tilt=0.26、measured_x_shift=0.375）；`missing_geometry_found`（旧梁→hazard，reaffirmed）。摘要保持原文，提示词追加两条几何核对依据；自检仍 16/16；`alignment_iteration=1`。
  - 同模型复核：**`verdict=aligned, score=100`**（249.5 s），`missing_in_text=[]`、`missing_in_geometry=[]`，findings 中 3个石墩、倾斜的钟楼尖顶 已改判 supported（evidence 引用 `structures.ambient-posts.gaussians` / `structures.landmark.gaussians`），`3个石墩`/`倾斜的钟楼尖顶` 的假缺失被撤回。剩余瑕疵：模型把 `旧梁` 单条标成 unsupported（证据却写 `structures.hazard.gaussians`）但总 verdict 仍 aligned/100——属于 8B 自相矛盾；UI 如实展示该 finding，不篡改模型输出；自检与几何证据（hazard 145 高斯）证明旧梁存在。这条真实案例说明“模型结论 → 重新对齐 → 同模型复核”能把 85 分假缺失纠正到 100 分，但小模型审查仍只作第二意见。
  - 截图：`logs/desktop-ide-terrain-realigned.png`、`logs/desktop-ide-terrain-realign-actions.png`、`logs/desktop-ide-terrain-realigned-evidence.png`；模型设置仍可换成 DeepSeek 等更强 API 模型再点按钮重跑。
  - 测试（mock 检查模型）：无报告时 realign 返回 400；混合 findings 下验证四类动作、摘要不误删/不重复、提示词附证据、`claim_evidence_notes`、自检 16/16、复核请求含 realignment_context/resolved_checks、报告与 `is_recheck` 落盘、第二轮迭代 `alignment_iteration=2` 等。

## 21. v0.4.3：复制、粘贴与直接人工改文本

- **复制**：任意章节/设定文件/审阅文本可鼠标选中后 `Ctrl+C` 或右键 → 复制；章节页“复制正文”；章节编辑态“复制全文”；设定文件工具栏“复制”；地形页“复制摘要 / 复制提示词 / 复制对齐 JSON”；模型审查“复制模型审查报告”；所有 `<input>/<textarea>` 支持原生选择/复制/撤销/重做。
- **粘贴**：章节编辑态“粘贴”（插入光标处，支持先选中再替换）、“复制全文”；设定文件工具栏“粘贴”；`Ctrl+V` 与右键 → 粘贴在 `chapter-edit-area`、`code-area`、搜索/重命名/表单输入框均可用；自定义顶部“编辑(E)”菜单新增 剪切/复制/粘贴/全选。浏览器版依赖浏览器原生剪贴板。
- **直接修改文本**：章节页“编辑正文”→ 真正 `<textarea>`（等宽/衬线、实时字数、未保存标记、`Ctrl+S`/保存按钮、取消/关闭/切换项目提示；保存走 `PUT /chapters/<n>` 重建 `novel.md`/字数/记忆）；把鼠标/光标放在任意位置人工输入或粘贴长文本；`world.json / characters.json / relations.json / settings.json` 原本就可直接在 IDE `code-area` 修改保存；模型配置、关系矩阵等表单也支持粘贴。
- **Electron 接线**（`desktop/main.js`、`desktop/preload.js`）：
  - 恢复隐藏原生编辑菜单（undo/redo/cut/copy/paste/selectAll 角色，`autoHideMenuBar` + `setMenuBarVisibility(false)`；替换原先 `Menu.setApplicationMenu(null)`，否则 Windows Electron 的复制粘贴快捷键失效）。
  - `before-input-event` 拦截 Ctrl+C/X/V/A/Z/Y 并调用 `webContents.copy/cut/paste/selectAll/undo/redo`（`preventDefault` 避免与角色快捷键双重触发）；`context-menu` 事件按 `isEditable / selectionText` 弹出剪切/复制/粘贴/全选菜单；`ipcMain.handle("clipboard:read"/"clipboard:write")` + `preload` 的 `window.desktop.clipboard.readText/writeText`；渲染层 `writeClipboardText/readClipboardText` 优先走 preload，浏览器回退 `navigator.clipboard` / `execCommand`。
  - 自定义菜单 `data-cmd="cut|copy|paste|select-all"` 接入 `commandCut/commandCopy/commandPaste/commandSelectAll`：有焦点输入框时作用于选区；无焦点时在章节页复制整章/当前编辑全文，在文件页复制文件全文；“粘贴”在章节页若未进入编辑会先自动进入编辑并插入光标处。
- **Electron CDP 端到端实测**（开发实例，独立 userData；取消编辑不落盘）：`window.desktop.clipboard` IPC 往返 true；点击“粘贴”把标记文本插入末尾且 `IDE.chapterEdit.draft` 同步 true；点击“复制全文”剪贴板 == 编辑器全文 true；原生 `Ctrl+C` 复制选区 `"沈砚站在钟楼广"` true；原生 `Ctrl+V` 仅粘贴一次（长度增量 7）true；自定义菜单 `executeCommand("paste")` 追加“菜单粘贴” true、`executeCommand("copy")` 复制选区 true；取消后章节 prose 与保存前完全相同 true；浏览器错误 0。截图 `logs/desktop-ide-chapter-edit-clipboard.png`（章节编辑态：粘贴 / 复制全文 / 保存正文 / 取消）。

## 22. v0.4.4：人物速记法、关系事件表、字数 AR(1) 与地形锚点

每个作品（新建/克隆/旧项目自动补建）都有项目根目录的 **`shorthand.json`**（机器状态）与 **`relations_short.md`**（可读速记表）；IDE 活动栏新增 **人物速记**（`#` 图标），可看表、改表、掷事件、绑定地形锚点。

### 22.1 人物代号（首字母 → 顺延 → 多字母）

- 代号 = 姓名第一个可识别字符的拼音首字母（GB2312 一级汉字内置首字母区间，不依赖第三方拼音库；英文名取首字母；生僻字/符号用确定性哈希回退）。示例：林雾 `L`、沈砚 `S`、顾潮 `G`、白鹭 `B`。
- 首字母已被占用 → 从该首字母起向后找**下一个未占用字母**（循环 A–Z）。例：`[林雾, 李默, 林岚, 沈砚]` → `L, M, N, S`。
- 26 个单字母全用完 → 多字母双射序列 `AA, AB, AC …`（27 人得 `AA`、28 人 `AB`；若新来者首字母相同也自动用多字母）。已有角色代号稳定保存到 `code_by_name`；即使调整花名册顺序也不变；移除后重新加入若旧代号已被占则重新分配。测试覆盖 28 个同首字母人物。
- 代号只在速记表/提示词/事件中使用；正文要求写人物名，不写代号。

### 22.2 关系与事件语法（0–100，对称/有向分开）

| 类别 | 字母 | 含义 | 语法示例 | 语义 |
|---|---|---|---|---|
| 对称 | **P** | 同行 | `A ↔P B(70)` | 两人的并肩/同行程度，设值 0–100 |
| 对称 | **H** | 敌对 | `A ↔H B(30)` | 敌对程度 |
| 对称 | **C** | 冷淡/疏远 | `A ↔C B(50)` | 疏远程度（越高越冷） |
| 有向 | **T** | 信任/好感 | `A -T(60)-> B` | A 对 B 的有向当前值，设值 0–100 |
| 有向 | **D** | 伤害 | `A -D(15)-> B` | A 对 B 的伤害，**累计**（事件 +15，上限 100） |
| 有向 | **K** | 击杀 | `A -K-> B` | **一次性**：置 killed=true、K=100、记击杀轮次；重复 K 忽略（noop，已死亡不复活）；省略数值=100 |
| 有向 | **R** | 救助 | `B -R-> A` / `B -R(40)-> A` | A 对 B 的救助，**累计**；省略数值默认 +50；另记 `R_count` 与逐次事件 |

- 对称值在初始建表时由既有 `relations.json` 的 trust/affinity/tension 映射：`P=round((trust+affinity)/2)`、`H=tension`、`C=100-affinity`、`T=(trust+affinity)/2`（均 clamp 0–100）；每个无序对都有 P/H/C，每个有序对都有 T/D/K/R（D/K/R 初始 0）。
- **完整速记表**：`shorthand.json` 保存 `roster / code_by_name / symmetric / directed（含 killed、kill_round、R_count、D_events、R_events）/ bindings / pending_events / events_log / ar / history`；`relations_short.md` 是同一状态的 Markdown 表。`render_notation()` 输出可编辑的规范文本（**每条关系独占一行**，人物行为只读）；`parse_state_notation()` 支持多语句一行（`、` `；` `,` 分隔，如 `A ↔P B(70)、A ↔H B(30)`），并对未知代号、自关系、越界数值（>100）、非法行、未知锚点给出带行号的明确错误（回滚不保存、不半写入）。
- **状态编辑 vs 待发生事件**：速记表全文保存的是“当前累计状态”（`-D(15)->` 把 D 设为 15，`-T(60)->` 把 T 设为 60，`-K->` 标记击杀，`↔P/H/C` 设为给定值）；一次性增减/本轮事件写进“本轮待发生事件”，在**下一次生成成功提交后**才应用（失败保留）：D 加 value 并 clamp 100；R 加 value 并计次；T 设为 value；对称事件设为 value；K 一次性。事件记录进 `events_log`（round、fork_index、before/after/delta、source、dice、status applied/capped/noop）。
- **骰子加伤害/事件**：面板“掷骰子抽事件”或 `POST /api/projects/<pid>/shorthand/events/roll` 掷 1d6：1–2 伤害 D（数值 1d6×3）、3 击杀 K（优先未死目标，目标均已死改判伤害）、4 救助 R（10+1d6×5）、5 信任 T（30+1d6×10）、6 对称 P/H（在旧值上加 10+1d6×5，clamp 100）；同时从当前章出镜人物中选 from→to，返回骰子明细与解释，并写入 pending_events。用户可编辑/清空后保存（`POST .../shorthand/events`）。
- **API**：`GET /api/projects/<pid>/shorthand`（roster/symmetric/directed/bindings/pending/ar/notation/markdown/available_anchors/next_round）；`PUT .../shorthand` `{notation}`；`POST .../shorthand/events` `{text}`；`POST .../shorthand/events/roll`；`POST .../shorthand/bindings/auto`。

### 22.3 字数 AR(1)：用字数代替时间，结合小说文本

- 每章提交/每次剧情分叉成功后：`Δ字数` = 本次新增正文的非空白字符数；`τ=800` 字；`ρ = exp(-Δ字数 / τ)`。
- 观测 `obs_t` 来自更新后的正文关系评估（trust/affinity/tension）：`P_obs=(trust+affinity)/2`、`H_obs=tension`、`C_obs=100-affinity`、`T_obs=(trust+affinity)/2`。
- **AR(1)**：`x_t = ρ·x_{t-1} + (1-ρ)·obs_t`（`x` = 每对 P/H/C 与每个有向 T；Δ=0 → ρ=1 状态不变；Δ 越大旧状态保留越少，越贴近当前正文观测）。实现为按字数指数遗忘的记忆：`ar_update` 记录 `Δ字数、ρ、tau、words_before/after、obs、before/after` 到 `ar.history[]`；`ar.last_total_words` 累积；`ar.last_round` 记录轮次；历史保留 120 条。
- **D/R/K 不受 AR 衰减**：伤害/救助累计、击杀一次性；待发生事件在 AR 之后叠加（显式剧情事件优先）。同一次生成中既有角色关系数值更新（旧 trust/affinity/tension）→ AR 观测；又有手工关系变化（`relation_overrides`）与速记事件；三者都写入 state/速记表。
- 速记块注入导演、每个入戏角色、旁白提示词：人物代号图例 + 全部对称/有向当前值 + 本轮必发生事件（含 K 一次性提醒）+ 地形锚点绑定；要求剧情按事件发生、正文用人物名。

### 22.4 人物 ↔ 地形锚点（`A @ structures/landmark/modifier`）

- 生成章节/分叉时，按该章地形 `structures` 为**所有人物**分配锚点（可手动覆盖）：`structures/landmark/modifier`（地标题材修饰/状态，如「倾斜的钟楼尖顶」的倾斜、藤蔓、冷光、雾埋、残毁、新界环）、`structures/landmark`（地标本体）、`structures/hazard`（地形危险）、`structures/ambient-<kind>` 与 `structures/anchor-<i>`（继承自上章文本的生成结构）。按人物顺序：第 1 位→landmark/modifier，第 2 位→hazard，第 3 位→landmark，其余→ambient/inherited（按 `(seed, chapter, fork)` 骰子偏移轮换，保证每次可复现）；同章分叉复用该章绑定，新章按新地形重新绑定。
- 速记表 `[地形锚点]` 行即可编辑绑定：`L @ structures/landmark/modifier`；保存时若当前地形已知，锚点必须在 `available_anchors` 中，否则 400 带可用列表；保存后 `manual_override=true`，下次生成时使用（只手写部分人物时其余自动补齐，锚点可用性校验不过的手工值会被自动忽略并补齐）。也可点“按地形重新绑定”（`POST .../shorthand/bindings/auto`）立即重算。
- 绑定写入 `bindings.by_chapter[章]`（terrain_id、terrain_name、source manual/auto、每个 code 的 anchor 与 description），并写入章节 `record["shorthand"]["bindings"]`；提示词明确要求“人物行动/受阻/观察/记忆与所绑锚点具体关联”，例如 `L(林雾) @ structures/landmark/modifier ［倾斜的钟楼尖顶（地标修饰/状态：倾斜的，387 高斯）］`。实测示例：`L @ structures/landmark/modifier`、`S @ structures/hazard`、`G @ structures/landmark`、`B @ structures/ambient-lamp`。

### 22.5 UI 与实测

- **人物速记**页（VS Code 深色简约风）：人物代号卡（代号/姓名/首字母/身份）、对称关系 6 对 × P/H/C 数值条、有向 12 行 T/D/K/R 徽标、地形锚点绑定与可用锚点列表、AR 统计（累计字数/已更新轮次/最近 ρ/Δ字数）、本轮待发生事件编辑区（保存/掷骰子/清空/骰子明细）、速记表全文编辑区（保存/复制/重新载入）。侧栏显示代号、待发生事件、AR 字数、绑定；生成完成后自动失效重载。
- 自动创建：`POST /api/library/create` 与 clone 后立即生成 `shorthand.json`/`relations_short.md`；`NovelEngine.__init__` 对旧项目自动补建并同步花名册；修改 characters 后自动重建缺失关系对，保留既有数值与手改绑定。
- 测试（8 项，总 63 项全通过）：代号生成/冲突顺延/26 字母耗尽 AA/AB、稳定保留；初始表数值对应 relations；全部语法与 round-trip（规范文本逐行可解析、`A ↔P B(70)、A ↔H B(30)` 多语句行）、非法输入报错；D/R 累计与截断、K 一次性重复 noop、T/对称设值、骰子合法性；AR 公式/ρ/Δ=0/大小 Δ 对比/D/K 守恒；锚点有效性/自动绑定/分叉复用/手动覆盖补全/提示词内容；作品创建/克隆建表；API 全链路（notation→events→generate→fork→K 重复→bindings/auto→非法绑定 400）；真实生成中提示词包含速记表/待发生事件/绑定，state 记录 events_applied 与 AR，fork 复用绑定并累计 AR；桌面 UI 资源断言。
- 端到端 UI（Edge headless，临时项目）：初始 6 对称行/12 有向行/4 人物；掷骰得 `G -T(60)-> S`（1d6=5，30+1d6×10=60）；手动追加 `L -D(15)-> S` 保存为 2 个待发生事件；改 `L ↔P S(70)` 保存生效 2 项修改；按地形重绑得 4 个有效锚点（含 landmark/modifier）；清空待发生事件；浏览器错误 0。截图：`logs/desktop-ide-shorthand.png`、`logs/desktop-ide-shorthand-bindings.png`。

## 23. v0.4.5：整套界面重做为 VS Code Dark Modern 简约风

### 23.1 统一设计语言

新增独立主题层 **`llama_ccp/web/ide/theme.css`**（在 `style.css` 之后加载，`web.py` 静态白名单已加入并测试），把 0.4.4 之前各功能页各自为政的“卡片 + 彩色徽章 + 渐变/发光 + 圆角”统一收拢成一套 VS Code Dark Modern 视觉：

- **色板**：编辑器 `#1f1f1f`；标题栏 / 活动栏 / 侧栏 / 标签栏 / 面板 / 状态栏 `#181818`；分隔线 `#2b2b2b` / `#3c3c3c`；正文 `#cccccc`；弱化 `#9d9d9d` / `#8a8a8a`；唯一强调蓝 `#0078d4`（悬停 `#026ec1`、链接 `#4daafc`）。语义色只保留小而克制的文字色（绿 `#4ec9b0`、黄 `#dcdcaa`、红 `#f48771`）。
- **标题栏**：32px 高、`#181818`、无字母旋雾图标（v0.4.9 起；v0.4.5 时期为扁平蓝色 LC 方标）、菜单 `12px` 紧凑、下拉菜单/快捷键提示与 VS Code 一致的低对比度。
- **活动栏 & 标签栏**：48px 宽单色 22px 线性图标（自定义功能页不再分别染成青/紫/黄）；选中项左侧 **2px 蓝条**（无阴影）；标签矩形、`#181818` 底、活动标签 `#1f1f1f` 底 + 顶部 1px 蓝色激活线；欢迎页/功能页自定义标签图标改为继承前景色，文件 `{}`/文档保持低调。
- **状态栏**：从整条高饱和蓝改为 Dark Modern 的中性 `#181818` + 顶部 1px 分隔线，文字 `#cccccc`、悬停 `#2a2d2e`，只保留数据本身。
- **侧栏**：标题 10.5px 大写小字；统计块由“有底色卡片”改为无底色四宫格 + 细分割线；顶部项目卡改 2px 蓝左边线；树/项目库/搜索行高统一 23px、选中 `#37373d`、悬停 `#2a2d2e`；树与项目库图标统一单色；项目库状态/标签去底色改细边框；输入框 `#313131` + 1px `#3c3c3c`、聚焦 1px `#0078d4`。
- **按钮**：主按钮 `#0078d4` 实心、次按钮透明 + 1px 边、无渐变无圆角（2px）；工具栏图标按钮低对比、悬停才显底；侧栏次要动作改纯文字/细边按钮；欢迎页“当前工作区”主操作为蓝色按钮，其余 4 个快捷入口为蓝色内联链接（`ww-quick`，不再挤成一排带框按钮）。
- **卡片 → 扁平分区**：`.vsc-card` 全局改为透明底、无左右下边框、无圆角、**仅 1px 顶部分隔线**；模型、地形、速记、关系、记忆、时间等页面侧栏统一 `gap:0` 由分区线组织；不再使用整块 `#252526` 底板。
- **特殊页统一版式**：`.special-pane` 22/32px 内边距；`h2` 22px/400；标题下一行简述 + 细线；每页只保留一个主操作按钮加若干透明次按钮；长说明压到 1–2 行（模型中心、地形 3DGS、人物速记的页头与侧栏、模型路由/API/检查说明均有精简），细节留在 README。
- **表单/表格**：模型中心由“供应商大卡片”改为每行一个供应商 + 1px 底线的设置页列表；预设按钮变描边小 chip；路由/角色网格用扁平行；状态徽标只保留 1px 边框 + 语义文字；进度条统一 2–3px 细条（蓝，完成才变绿）；表格头透明、10.5px 大写小字、行线 `#2b2b2b`、悬停 `#242424`。
- **地形 3DGS**：3D 视口保留（深色中性底 + 1px 边框）；候选地形、16 项对齐检查、模型复核报告、重新对齐结果、结构列表全部由彩色底卡片改为**左 2px 语义色竖线 + 透明底**的证据清单；得分/数量只留文字色；按钮低对比。
- **人物速记**：对称关系、有向事件、人物代号、锚点绑定、AR 统计全部改为行式表格 + 细分割线；P/H/C 条为 2px 细线；T/D/K/R 徽标去底色；两个 textarea 为编辑器式 `#1a1a1a` + 1px 边 + 等宽小字（聚焦蓝边）；待发生事件左 2px 线；右侧全文编辑器仍是一处，去掉厚重卡片感。
- **小说正文/章节编辑**：`h1` 与正文从衬线改为 VS Code 风格的 UI 无衬线（25px / 15px / 1.95 行高），正文最大宽 780px；工具栏彩色 `meta-chip`（事件/结局/出镜/分支/手动骰子等）改纯文字 `·` 分隔；编辑区 `#1f1f1f` + 1px 边 + 蓝色焦点，无发光；`details`/骰子记录用透明底 + 左竖线。
- **欢迎页/项目库/关系图/长期记忆/时间花费/搜索/设定**：欢迎页大标题 24px/400、分区标题大写小字 + 细线、当前工作区去卡片底、统计数字等宽；关系图边框/分段按钮/表格；记忆条目去卡片改行 + 底线；时间表头/细条；项目库列表单色图标 + 扁平标签；这些均在 `theme.css` 统一覆盖。
- **底部面板/终端式输出**：阶段块改左竖线 + 透明、等宽小字、滚动条更细；状态类仅用左边线颜色；输出时间戳弱化。
- **弹窗 / 命令面板 / Toast**：2px 圆角、`#252526` 底 + 1px `#454545` 边、轻阴影；弹窗 kicker 由大写等宽改中性小字；输入框扁平；模板选中态 `#04395e` 蓝底；命令面板选中 `#04395e`；成功/错误 Toast 为左 2px 色线，不再整块红/绿底。

### 23.2 验证与截图

- 新增测试 `test_vscode_dark_modern_minimal_theme_assets`（总 **64 项全部通过**）：`/ide/theme.css` 可访问且包含 Dark Modern 色板、覆盖标题栏/活动栏/标签/状态栏/欢迎/章节/模型/地形/速记/弹窗/命令面板/Toast/侧栏等选择器；确认主题层无 `linear-gradient`、无 `text-shadow`、大量 `background: transparent` / `border-radius: 0` / `box-shadow: none`；HTML 引入 theme.css，`app.js` 含 `ww-quick` 与精简标题；原有 63 项功能测试无回归。
- 用 Edge headless（1520×960，缓存禁用，临时项目）逐屏点击并截图 **13 个界面**，浏览器异常/console error **0**：`logs/vscode-01-welcome.png`（欢迎 + 单色资源管理器 + 内联快捷入口）、`vscode-02-chapter.png`（精简元信息 + 无衬线正文）、`vscode-03-write.png`（创作控制）、`vscode-04-models.png`（设置页式模型中心）、`vscode-05-terrain.png`（扁平证据清单）、`vscode-06-shorthand.png`（行式速记表）、`vscode-07-relations.png`、`vscode-08-memory.png`、`vscode-09-timing.png`、`vscode-10-library.png`（项目库侧栏）、`vscode-11-editor.png`（world.json 文件编辑器）、`vscode-12-modal.png`（新建项目弹窗）、`vscode-13-command.png`（命令面板）。脚本同时断言 `theme.css` 已加载、状态栏计算色为 `rgb(24,24,24)`、13 屏关键 DOM 均存在且无 JS 错误。
- 安装版 v0.4.5 同样内置该主题（后端 exe 打包 `llama_ccp/web` 含 `theme.css`），启动后 `/ide/theme.css` 与窗口正常。

## 24. v0.4.6：并发工作台补丁（原本互斥的功能可同时使用）

### 24.1 之前哪些功能不能同时用 → 现在怎么用

| 原互斥行为（v0.4.5 及以前） | v0.4.6 行为 |
|---|---|
| 生成章节时编辑正文 → `400 正在生成章节，请等本轮完成后再编辑正文` | **可直接编辑保存**；生成完成后按三方合并保留手工正文，并继续追加生成的章节/分叉 |
| 生成章节时修改设定文件（world/characters/relations/settings.json）→ `正在生成…再修改设定文件` | **可直接保存**；本轮生成使用启动时快照，设定立即落盘；下一次生成使用新设定；关系文件的手改与生成的增量合并 |
| 生成章节时归档 → `正在生成章节，等本轮完成后再归档` | **可点归档**：返回 `{queued:true}` 加入归档队列；本轮及排队生成全部结束后自动归档；最终 `done` 事件带 `deferred.archive`，前端刷新库并切换其他作品 |
| 生成章节时“给旧章节补建索引” → 409 `请稍候再补建索引` | **可直接补索引**；索引与生成记忆向量按 chunk 三方合并（新章片段来自生成沙箱，手工索引片段保留） |
| 同项目再次生成 → `该项目已有章节正在生成，请稍候` | **可再点一次排队**：当前任务结束后自动按最新状态决定是分叉还是下一章并开始；界面显示“排队 1”与队列按钮；后端 FIFO 队列 |
| 生成时切换项目 → `请等待本轮结束再切换项目`；全局只能有一个生成任务 | **可自由切换作品**；生成在后台继续，事件与进度按项目记录；切回/刷新页面时 `GET /generation` + SSE 重放恢复流式面板；不同项目可同时各自生成 |
| 生成时无法再点“生成”按钮（禁用） | 生成中按钮变为“排队下一次剧情分叉 / 排队下一轮生成”（可排队一次）；排队后按钮显示“已排队 1 次 · 等待开始”；状态栏显示 `· 生成中 · 排队 1` |
| 速记/地形/模型中心在生成期间虽能点，但正式生成会覆盖速记/地形改动 | 速记改为**手工值优先 + 生成效果叠加**；地形等辅助文件按 base/live/sandbox 三方合并，生成与手工改动互不覆盖（同一路径都被改时保留 live 并记入 `merge_report.files.kept_live`） |

核心实现：**生成在隔离快照中运行，提交时三方合并**。`start_generation` 不再直接拿 live 引擎跑，而是把项目复制到 `root/.generation-sandboxes/<pid>/<job>/`（跳过日志/缓存），在沙箱内构造 `NovelEngine` 并把进度事件绑定到该任务；实时项目整个生成期间可继续读写（仅用很短的 `state_lock` 串行化落盘，生成 LLM 调用不持有该锁）。成功后由新增的 `llama_ccp/concurrent.py` 合并到 live 项目；失败不提交任何部分结果（沙箱清理，live 不受影响）；合并异常时把沙箱复制到 `logs/unmerged-<pid>-<job>/` 以便恢复。

### 24.2 合并规则（`llama_ccp/concurrent.py`）

- **章节 `state.rounds`**：按章号三方合并。live 未改的既有章 → 取生成结果；live 手改的既有章 → 保留 live 的正文/`word_count`/`manual_edit`/`edited_at`，同时把生成新增的 `timings`、`shorthand`、`terrain` 等字段补上；生成新增的章节直接追加。
- **分叉与手工正文撞在一起**：若生成期间作者改了正在被分叉的那一章，合并结果为 **live 手工正文 + 生成的 fork 正文**（`\n\n` 连接），fork 条目追加并按 live 现有 forks 顺延 `index`，重算 `words_total`/`word_count`，保留 `manual_edit`；未手改则原样采用生成的分叉结果。实测：阻塞中的第 2 章分叉期间手工在第 2 章末尾写入标记，提交后标记与生成分叉正文同时存在，随后排队分叉 2 也完整追加。
- **关系 `state.relations`**：生成值 - 基线 = 生成增量；把增量加到 live 值（trust/affinity/tension clamp −100..100）。手工改关系文件/关系值不会被生成覆盖；新角色/被移除角色按 live `characters.json` 过滤；`relation_history` 追加生成新条目，手工条目保留。
- **设定/世界/角色文件**：生成不写这些文件，live 修改原样保留；当前生成使用启动快照，所以改设定不会影响正在跑的这一轮，下一次生效。
- **速记 `shorthand.json` / `relations_short.md`**：
  - live 未改 → 直接采用生成后的速记表；
  - live 改过 → 以 live 为基础：手动改过的 P/H/C/T 保留 live 值；未手动改的值采用生成 AR/设值结果；D/R 把生成增量（sandbox−base）累加到 live 值；K 的 killed/kill_round 应用；`events_log` 追加生成新条目；pending 中“基线已被生成消费”的条目移除，**生成期间新排队的事件保留给下一轮**；手工锚点覆盖保留，沙箱新章节的 `by_chapter` 条目并入；`history`/`ar.history` 追加；`ar.last_total_words` 按生成新增字数前进。
  - AR 字数钟只按生成正文推进；手工改正文增加的字数不额外推 AR（这是设计边界，非丢数据；正文与 `word_count` 会更新）。
- **记忆 `memory_vectors.json`**：按 chunk id 三方合并——live 未改的 chunk 取生成结果（新章片段、重嵌入的分叉/章节、删除）；live 新索引/修改的 chunk 保留；两边都改则 live 优先；`memory.stats.chapters` 实测 `[1,2]` 且新章片段可检索。
- **`trace.jsonl`**：生成新增的行追加到 live；live 手写/保留的行不丢（`merge_trace`）。
- **地形与其他辅助文件**：逐路径比较 base/sandbox/live 哈希。生成改了且 live 没改 → 复制（新章 terrain JSON/PLY/渲染图、`characters.md` 等）；live 也改了同一路径 → 保留 live 并在 `merge_report.files.kept_live` 记录；sandbox 删除且 live 未改 → 删除。`novel.md` 在合并后由 live 引擎按合并 state 重新生成。
- 每次 `done` 事件附 `merge_report`（`state.rounds_live_edits/rounds_generated/relations_delta`、`memory`、`shorthand.mode/events_applied/live_values_kept`、`files.copied/kept_live`、`novel`）。UI 在流式面板提示“已合并生成期间的手工修改”。

### 24.3 队列、后台任务与归档

- 后端：`job_queues[pid]` FIFO；`start_generation` 在 busy 时创建 `queued=True` 任务并立即返回 `{job_id, queued:true, events_url}`；当前 worker 正常/异常结束后，`_after_job_finished` 自动启动下一个排队任务（保持项目锁）；`_finish_job_event` 在任务真正是最后一个时**先释放锁/清理再推 done**，避免客户端看到残留 `running:true`。排队任务的数字/是否分叉在真正启动时按最新 live 状态重新计算（响应里的 `number` 只是预估；SSE `start` 事件给真实值）。
- `GET /api/projects/<pid>/generation`：`{running, active:{id,number,fork,chars_before,target_chars,events_url,…}, queued:[…], deferred:["archive"], lock}`；`/api/jobs/<id>/events` SSE 仍从第 0 个事件重放，页面重载/切回项目可恢复流式面板；`/api/jobs/<id>` 查询仍可用。
- 前端：`IDE.jobs` 按 `jobId` 记录 `{pid, queued, started, lastProgress, es,…}`；`triggerGenerate` 不再因当前任务运行而拒绝，而是排队一次；`handleJobEvent(ev, job)` 仅对当前项目改流式面板/标签，后台项目只更新任务与稍后 toast；完成后 `refreshAfterDone` 只刷新当前项目，后台项目刷新库/树。切项目/刷新后 `restoreGenerationJobs(pid)` 调 `/generation` 并重连 SSE。侧栏提示、按钮文案、状态栏均显示生成/排队；完成后恢复“生成剧情分叉…”/“生成下一章…”。
- 归档：忙碌时 `archive_project` 把它放入 `deferred_actions[pid]`，返回 `queued:true`（不改目录）；当最后一个任务完成前 `_run_deferred_if_idle` 在无排队任务时执行归档；最终 `done` 带 `deferred.archive`（+ library）。前端 `handleDeferredArchive` 刷新库、切换另一个作品/无项目视图并 toast；归档后 `state.json` 保留全部 3 章、速记/关系均合并完成。

### 24.4 测试与实测

- **新增 `tests/test_concurrent.py` 7 项，总 71 项全通过**：
  - 单元 4 项：`merge_state` 章节/关系增量/摘要/历史；手工改章节 + 生成 fork 的正文合并、words 重算、未改时原样采用；`merge_shorthand` 手工 P 保留、H/C/T 取 AR、D/R 增量叠加、K/事件日志/新 pending 保留/手工绑定保留/AR 字数；`merge_memory` chunk 三方 + trace 追加。
  - API/集成 3 项（`GatedLLM` 在 director 阻塞）：①阻塞期间 PUT 第 1 章正文、PUT world.json、PUT 速记 P=77、POST 3 个 pending 事件、POST 记忆索引全部成功；放行后第 2 章生成并合并，手工正文/标题/P=77/3 个 pending/记忆两章均保留，`merge_report` 正确，AR 字数=生成字数；②阻塞时再 POST generate 得 `queued:true`、POST archive 得 `queued:true`；放行后活动任务 done 无 deferred→排队第 3 章自动开始并 done 带 `deferred.archive`；归档目录含 3 章、pending 被第 3 章消费、D=15/R=20、无残留锁/任务；③两个项目同时在 director 阻塞后同时完成，各自 2 章、running 归零。
  - 原有 64 项（含 archive 忙时旧行为测试、分叉循环、模型矩阵、速记等）全部通过无回归。
- **真实 UI E2E（Edge headless 1520×960，gated FakeLLM 阻塞真实生成线程，非仅 API）**：
  1. 点生成，后端在 director 阻塞；侧栏显示“生成中：可同时编辑正文/设定、使用速记/地形/模型中心、打开其他作品，或再排队一次…”；按钮变“排队下一次剧情分叉”。
  2. 切到第 2 章点“编辑正文”，写入 `【UI并发手工编辑】…` 并点“保存正文”成功（toast 294 字）；切到人物速记改 `L ↔P S(88)` 保存成功；切到长期记忆点“给旧章节补建索引”成功（toast 记忆索引完成）。
  3. 切到项目库打开 `spinning_mist_02`：后台任务仍在（`IDE.jobs` 保留 spinning_mist_01 生成中、当前 `IDE.generating=false`）；再切回自动恢复“生成中”、流式面板重放 start；点“排队下一次剧情分叉”成功显示“已排队 1 次 · 等待开始”、按钮禁用、状态栏“生成中 · 排队 1”。
  4. 放行：第 1 个分叉合并（手工正文保留、forks 0→1），排队第 2 个分叉自动开始并完成（forks 1→2）；最终章数仍 2、手工标记存在、`manual_edit=true`、速记已被两轮 AR 正常推进（P=88→83）、`ar.last_total_words=636`、无 running/任务残留；浏览器异常/console error **0**。
  - 截图：`logs/vscode-16-concurrent-generating.png`（生成中提示）、`vscode-17-concurrent-edit.png`（生成中手工编辑并保存）、`vscode-18-concurrent-shorthand.png`（生成中改速记）、`vscode-19-concurrent-queue.png`（生成中排队 + 后台切回）、`vscode-20-concurrent-done.png`（两轮分叉合并完成）。
- 说明：E2E 用阻塞 FakeLLM 精确卡住生成线程验证真实 HTTP/SSE/UI；未额外用真实本地 8B 模型重复跑两轮分叉（耗时数分钟，且会改安装版作品数据）。真实模型与 FakeLLM 走同一 `NovelEngine`/沙箱/合并路径；模型客户端从 live 引擎复用，生成期间改模型路由只影响下一次生成。

### 24.5 边界（如实）

- “同时使用”指**功能可同时操作且结果合并**，不是同一作品并行跑两个生成：同项目始终只有一个活动生成，其余按 FIFO 排队（UI 最多排队 1 个，后端支持多条）。不同项目可并行（受本机模型服务并发能力限制，模型服务忙时请求排队）。
- 本轮生成使用启动时快照：生成期间改的设定/关系/速记不会改变正在生成的正文，只影响合并结果与下一次生成；角色增删不会改写当前生成提示词。
- 同路径地形/辅助文件同时被 live 与生成修改时保留 live（`kept_live`），不自动语义合并；`novel.md` 由合并 state 重建。
- 任务队列在内存中，不跨后端进程重启持久化；重启后已提交的章节/速记/状态仍在，未开始的排队任务需重新点生成。未新增“取消排队/取消生成”按钮（本轮不做）。
- 手工改正文不推进 AR 字数钟；AR 仍只按生成新增字数计算（`ar.history` 的 Δ字数=生成正文字数）。手工改速记值保留优先级高于 AR/设值事件；D/R 增量与 K 仍应用。

## 25. v0.4.7：软件启动时不直接启动 llama.cpp（本地模型按需加载）

### 25.1 启动行为变化

- **之前**：Electron 启动 → 后端 `ui` 启动 → `ensure_embedding_server` + `ensure_server` 立刻加载 bge-m3（18092）与 Llama 3.1 8B（18090），splash 显示“正在启动本地模型服务”，等 10–15 秒模型就绪后才打开窗口。
- **现在（默认）**：启动只拉起 **Electron + 本地创作台后端**，**不加载任何 llama.cpp 进程/模型权重**；`/api/library` 就绪后立刻打开窗口，splash 显示“正在启动创作台…”。状态栏与模型中心显示“本地模型未启动（按需加载）”。
- **何时才启动**：
  1. 模型中心/侧栏/状态栏点击 **“启动本地模型”**（手动，后台线程启动、界面不卡死，700ms 轮询状态）；
  2. 第一次真正需要本地路由的操作：**生成章节**（先生成任务推送 start 事件，再按需加载；流式面板/侧栏显示“正在启动本机模型…”进度，加载完继续生成）；**用模型检查 3DGS / 重新对齐复核**（检查路由为 primary/utility 本地时）；**测试本地 primary/utility 连接**。
  3. 嵌入/向量（bge-m3）随首次生成按需启动；失败不阻塞正文（提示“向量模型未就绪，正文仍可生成，长期记忆稍后补建”）。
- **不启动的情况**：当前项目 `llm.auto_start=false`、`base_url` 为云端/外部地址、或所有环节（导演/演员/旁白/描述/摘要/关系 + 角色路由）都改派到云端 provider 时，生成不会启动本地 llama.cpp；`--base-url` 外部覆盖同样跳过。
- **旧行为保留**：`novel.py ui --auto-start` 启动时立即加载（与旧版相同）；`--no-auto-start` 兼容保留（桌面 app 传入）。`run`/`describe` 等 CLI 命令的自动启动逻辑不变（本次只改图形界面启动）。`tools/launch_workbench.py`（浏览器版启动器）也默认按需启动。
- 桌面 `desktop/main.js`：后端参数追加 `--no-auto-start`；splash 文案改“正在启动创作台（内置/Python 后端）…”“创作台已就绪（本地模型按需启动）”；超时提示改“等待创作台服务就绪超时”；启动等待仍以 `/api/library` 为准（不再等模型）。

### 25.2 后端本地模型生命周期（按需、可停、可复用外部服务）

- **不修改项目 settings 的 `auto_start`**：懒加载只是不在启动时调用 `ensure_*`；配置仍为“允许按需启动”。`--no-auto-start` 参数在 run_ui_server 中不再强制把磁盘配置改 false。
- 新增 `WorkbenchServer` 运行态：`managed_servers`（共享给 run_ui_server 的清理列表与 console close handler，退出时统一 `stop()`）、`_runtime_servers{llm,embedding}`、`starting/errors/started_at/log`、`runtime_model_lock`（串行 ensure/stop，避免重复拉起）、`runtime_model_status_lock`（状态读取不阻塞轮询）。
- **API**：
  - `GET /api/runtime/models?pid=<pid>` → `{lazy:true,on_demand:true,project_id,starting,running,llm:{key,label,model,base_url,ready,managed,starting,local,configured,auto_start,error,started_at,pid,injected},embedding:{…,enabled},progress:[最近 8 条启动日志],busy_generating,can_stop,routes_use_local_llm}`。`ready` 由 `probe_server`（0.35s 超时）探测；`managed` 表示本应用启动且仍存活；外部已在运行的同端口服务会显示 ready=true、managed=false。
  - `POST /api/runtime/models/start` `{pid,target:"all"|"llm"|"embedding"}` → 在后台线程 `ensure_local_models`（同步版被生成 worker 调用），立即返回状态（`starting:true`）；前端轮询至就绪/报错。
  - `POST /api/runtime/models/stop` `{pid,target}` → 只 `stop()` 本应用启动的 `_runtime_servers`（不杀外部进程）；**正在生成/排队时拒绝**（`正在生成章节，等本轮完成后才能停止本地模型`）。
- **手动/按需 ensure 逻辑**：`ensure_local_models` 先 `probe_server`（在 `ensure_server` 内部）判断是否已有运行中的服务，有则复用不重复拉起；LLM 失败抛出并记录 `llm.error`；embedding 失败只记录+提示；两个服务都追加进 `managed_servers`/`_runtime_servers`。`apply_local_model`（小模型设为当前本地模型）若旧 LLM 由本应用启动且未在生成，会自动停止旧进程，并提示“点击启动本地模型或下次生成时按需加载新模型”（`requires_restart:true` 字段保留兼容，实际不必须重启整个应用）。
- **生成 worker**：推 start 事件后调用 `_ensure_models_for_generation(pid, progress=→SSE)`；需要时启动服务并把“正在启动本机模型…/正在加载模型…”作为 progress 推给流式面板；若本地路由需要 LLM 但启动失败/未启用自动启动且无外部服务，`error` 事件给出可操作提示“本地生成模型未就绪：请在模型中心点击启动本地模型，并检查 auto_start/engine_path/model_path”。之后仍走 v0.4.6 隔离沙箱 + 三方合并，不互相影响。
- **退出清理**：Electron 关闭 → `/api/shutdown` → `run_ui_server finally` 停止 `servers`（含按需追加的 ManagedServer）+ console close handler；不再残留 llama-server。若你手动单独启动的 llama-server 则不会被杀。

### 25.3 界面

- **状态栏模型项**（点击打开模型中心）：`本地模型未启动`（按需）→ `本地模型启动中…` → `LOCAL · <模型>`（本应用启动）或 `外部模型 · <模型>`（外部进程）；云端/未启用时 `本地模型未启用`。启动/生成/停止过程中自动轮询刷新。
- **模型中心顶部“本地模型运行状态（按需启动）”卡**：状态徽标、模型名、base_url/PID、向量/记忆模型状态、最近启动日志、错误；按钮按状态显示“启动本地模型”“正在启动本地模型…”“停止本地模型”（生成中禁用并提示）、“刷新状态”。下面的本地生成模型、云 API、路由、下载布局不变。
- **模型中心侧栏**：新增“本地模型”状态行与启动/停止按钮；点击“打开模型中心”仍可用。
- **启动页**：`desktop/splash.html` 标题改“正在启动创作台…”，步骤改“打开项目库与工作台 / 本地模型按需启动（不阻塞启动） / 无需联网”，去掉“加载 bge-m3 / Llama 3.1 8B”的启动步骤描述。
- 本地模型设为当前项目小模型后的确认/提示改为“若本地模型正在运行会先停止；点击启动本地模型或下次生成时按需加载新模型”。

### 25.4 测试与实测

- **新增 `tests/test_lazy_models.py` 4 项，总 75 项全通过**：
  1. `test_default_launch_does_not_start_local_models_then_manual_start_and_stop`：真实启动 `run_ui_server`（mock 掉 ensure/probe）；启动后 `ensure_server`/`ensure_embedding_server` 调用数 **0**、`/api/runtime/models` 显示 lazy、llm/embedding 未启动且 configured；POST start → 启动线程就绪、managed=true、各调用一次；POST stop → 两个 FakeServer stop 各 1 次、未就绪；再次只 start llm → llm 调用 +1、embedding 不再调用。`/api/shutdown` 后线程正常退出。
  2. `test_eager_opt_in_still_starts_models_at_boot`：`auto_start=True` 时启动即调用两个 ensure 并 ready/managed，旧行为可选保留。
  3. `test_generation_helper_skips_when_clients_injected_and_reports_local_route`：注入 FakeLLM/FakeEmbedding 的测试/自定义客户端不触发真实进程；无注入时 `_ensure_models_for_generation` 按需 ensure 两个服务、progress 收到启动消息、二次调用不重复拉起；生成中 `stop_local_models` 被拒并带“正在生成”提示，清空后可停；纯云端路由 `_routing_uses_local_llm=false`；`auto_start=false` 且无外部服务时 error 含“本地生成模型未就绪 / 启动本地模型”。
  4. `test_lazy_launch_assets_in_desktop_splash_cli_ui`：`desktop/main.js` 含 `--no-auto-start` 与“正在启动创作台”，不含旧的“正在启动本地模型服务”；splash 含“本地模型按需启动”；CLI 含 `--auto-start`；浏览器启动器 `no_auto_start=True`；`app.js` 含 runtime 状态卡/启动/停止/轮询/文案；`theme.css` 含运行态样式。
- 原有 71 项（并发合并、队列/归档、速记、地形、模型中心等）全部通过；其中利用 FakeLLM 的测试因 `llm_factory` 注入自动跳过真实进程 ensure，不依赖本机端口。
- **真实 UI/模型实测**（Edge headless + 源码后端 + 本机真实 llama.cpp/8B/bge-m3，模型端口启动前已确认为空闲）：
  - 启动后 `/api/library` 就绪用时 **388 ms**，18090/18092 **保持空闲**；`/api/runtime/models` 返回 `lazy:true, starting:false, llm.ready:false, llm.configured:true, managed:false, embedding.ready:false`；状态栏显示“本地模型未启动”，模型中心卡片显示“未启动（按需加载）”，按钮为“启动本地模型 / 刷新状态”（截图 `logs/vscode-24-lazy-models-idle.png`）。
  - 点“启动本地模型”→ 状态栏“本地模型启动中…”，模型中心“启动中…”，后台启动真实 llama-server 与 bge-m3；约 12.7s + 2.5s 后就绪，状态栏 `LOCAL · llama31-8b`，卡片显示本应用管理 PID 与“停止本地模型”（`logs/vscode-25-lazy-models-started.png`）。
  - 点“停止本地模型”→ 两个真实子进程被停止、18090/18092 端口释放，状态栏回到“本地模型未启动”，按钮回到“启动本地模型”（`logs/vscode-26-lazy-models-stopped.png`）。
  - 停止状态下点“生成剧情分叉”：第 2 章分叉任务立即开始，流式面板出现“正在启动本机模型（Llama-3.1-8B-Instruct-Q4_K_M.gguf，CPU 后端）…”；1.86s 时状态为“本地模型启动中…”，约 17.2s 时模型就绪并继续生成（`logs/vscode-27-lazy-generation-starts-model.png`）；本机 CPU 8B 实测数分钟后完成：第 2 章剧情分叉 1 新增 **+578 字**、本章 843/2000 字，正文/关系/记忆/速记合并完成，模型保持由本应用管理（`logs/vscode-28-lazy-generation-done.png`）；随后在模型中心点“停止本地模型”，再次释放 18090/18092（`logs/vscode-29-lazy-models-stopped-again.png`）。全程浏览器异常/console error **0**。
  - 安装版 v0.4.7 升级后同样实测：见第 17 节（启动后 18090/18092 空闲、`/api/runtime/models` 未启动、UI 正常；手动启动/停止真实模型后端口释放；作品 38 文件保留）。

### 25.5 边界

- “启动时不直接启动 llama.cpp”指**应用启动阶段不加载模型/不占 18090/18092**；本地路由第一次被需要时仍会自动按需加载（约 10–15 秒），这样生成/检查不会因为忘点按钮而失败。若不希望任何自动加载，可保持应用启动后不点生成/检查，或在项目 settings 设 `llm.auto_start=false`、路由改云端。
- 外部已经运行的 llama-server（非本应用启动）会被探测并复用，状态显示“外部运行中”，本应用不会停止它；因此若你之前手工启动了模型，状态栏会显示外部模型，属正常。
- 懒启动/运行状态管理只覆盖桌面与浏览器 `ui`；CLI `run`/`describe`/`memory` 仍按原逻辑自动启动本地模型。
- “停止本地模型”会同时停止本应用启动的 LLM 与 bge-m3（target=all），生成/排队中拒绝停止；停止后正在等待的上下文/缓存不受影响；重新生成会自动再启动。
- 启动页仍是原视觉（仅更新文案与步骤），未重做 splash 的视觉风格。

## 26. v0.4.8：自动扫描本地模型 + Spinning Mist 系列标题/目录命名

### 26.1 自动扫描本机有哪些本地模型（`llama_ccp/model_scan.py`）

- **扫描目录**（去重、只扫存在目录、递归最多 3 层、跳过 `.git/node_modules/__pycache__/dist/build` 等）：
  1. 所有已注册项目 `settings.json` 中 `llm.model_path` / `embedding.model_path` 所在目录（含当前配置与其它项目配置）；
  2. 项目 `models/` 目录（工作区或安装版 `backend/models/`，如 qwen2.5-0.5b 小模型）；
  3. 环境变量 **`LLAMA_CCP_MODEL_DIRS`**（多个目录用 `;` 分隔）；
  4. 用户模型目录兜底：`~/models`、`~/.cache/llama.cpp`、`~/llama.cpp/models`（存在才扫）；
  5. 之前发现过的模型目录自动记住（写入 `projects/.library_meta.json` 的 `model_dirs`，最多 16 个），切换模型后旧目录里的模型不会从列表消失。
- **GGUF 头部解析**（不加载权重、不联网）：读取文件前 3MB 的 GGUF 元数据，取 `general.name`、`general.architecture`、`general.file_type`、`<arch>.context_length`、`<arch>.embedding_length`、`<arch>.block_count`；损坏/空文件回退文件名解析。文件名/元数据推断 **量化**（Q4_K_M、Q8_0、Q5_K_M、F16…）、**参数规模**（8B、14B、0.5B…）、**用途**（含 bge/embed/bert → 向量/嵌入；含 llama/qwen/instruct/chat… → 生成/对话）、别名 slug、大小、修改时间、来源目录标签、是否当前生成/向量模型、是否匹配内置小模型下载预设。
- **本机真实扫描结果**（`GET /api/local-models?pid=spinning_mist_01`，3 个）：
  - `Llama-3.1-8B-Instruct-Q4_K_M.gguf`：4.58 GB，`llama`，8B，Q4_K_M，ctx 131072，emb 4096 → 生成/对话，`已配置模型目录`，`configured_for=["llm"]`；
  - `bge-m3-Q8_0.gguf`：605.2 MB，`bert`，Q8_0，ctx 8192，emb 1024 → 向量/嵌入，`已配置模型目录`，`configured_for=["embedding"]`；
  - `qwen2.5-0.5b-instruct-q4_k_m.gguf`：468.6 MB，`qwen2`，0.5B，Q4_K_M，ctx 32768，emb 896 → 生成/对话，项目 `models/`，可一键设为生成模型。
- **API**：`GET /api/local-models?pid=…` → `{models:[…], roots, counts:{total,llm,embedding}, configured:{llm,embedding,llm_model,embedding_model}, scanned_at, scan_dirs}`；`POST /api/models/scan/apply` `{pid,path,role:"llm"|"embedding"}`：
  - 只允许扫描列表内、`suffix=.gguf` 且存在的文件；校验角色（bge 等嵌入模型不能设为生成模型，对话模型不能设为向量模型）；生成/排队中拒绝切换；
  - 写 `settings.json`：生成模型 = `llm.model_path/model/mode=chat/auto_start=true`，`server.ctx_size` 取 GGUF context 并 clamp 2048–8192（无元数据沿用旧值）；向量模型 = `embedding.model_path/model/enabled=true/auto_start=true`；写入前用临时目录 `load_settings` 校验；
  - 自动停止本应用启动的旧本地服务（仅对应角色）；`invalidate_engine`，返回新 runtime/local_models 状态与提示；若端口上是外部启动的旧服务无法停止，会明确提示自行重启外部服务，不会假装已切换成功；不自动拉起新模型（保持 v0.4.7 按需启动）。
- **模型中心 UI**：顶部“本地模型运行状态”之下新增 **“本地模型（自动扫描）”** 卡：发现数量（生成/向量）、扫描目录、每行名称/用途徽标/量化/参数/大小/架构/ctx/来源、是否当前生成/向量模型、路径；“设为生成模型”“设为向量模型”“重新扫描本地模型”按钮；打开模型中心/切换项目自动扫描；应用切换后刷新模型中心、运行状态与侧栏“扫描到本地模型 N 个”。`confirm` 后提交；生成中按钮禁用并提示。
- **实测**：Edge headless 打开模型中心显示 3 个模型及上述元数据（`logs/vscode-30-local-model-scan.png`）；点 qwen2.5 的“设为生成模型”并确认 → 本临时项目 `settings.json` 的 `llm.model_path` 指向 qwen、alias `qwen2-5-0-5b-instruct-q4-k-m`、ctx 8192、`auto_start=true`，当前项目扫描列表标记移到 qwen，`runtime.llm.configured=true` 且 `ready=false`（不自动加载），`embedding` 路径未动（`logs/vscode-31-local-model-applied.png`）；原 Llama/bge 仍在扫描列表中（记住目录）。

### 26.2 Spinning Mist 系列：软件标题、作品标题与项目目录

- **软件标题统一**：`desktop/main.js` `APP_TITLE = "Spinning Mist"`；`package.json productName = "Spinning Mist"`；splash/IDE `title`、标题栏默认、欢迎页标题、document.title、关于/帮助/命令面板；图标：v0.4.8 曾用 `LC → SM` 字标，v0.4.9 换成无字母旋雾图标；v0.6.2 再换成单颗切面五角星（见第 31 节）；安装器 `MyAppName = "Spinning Mist"`、`MyAppPublisher = "Spinning Mist"`、输出 **`SpinningMist-Setup-0.4.8.exe`**、快捷方式/组名用新名字；安装目录仍为 `%LOCALAPPDATA%\Programs\llama-ccp`、后端 exe 仍 `llama-ccp-backend.exe`（兼容升级/工具链）。窗口标题示例：`Spinning Mist 01 · 雾港钟声 — Spinning Mist`。
- **系列命名规则**：
  - 作品标题：`Spinning Mist NN · 副标题`；
  - 项目目录：`spinning_mist_NN`（`NN` 两位数字）；
  - 新建默认：`nextSpinningMistDefaults()` 按现有 `spinning_mist_NN` 最大编号 +1 → 默认目录 `spinning_mist_03`、标题占位“例如：Spinning Mist 03 · 雾港钟声”、标题帮助“Spinning Mist 系列命名建议：Spinning Mist 03 · 副标题”（实测创建弹窗默认如此）；
  - 克隆默认：下一个编号目录 `spinning_mist_NN`，标题 `Spinning Mist NN · <原副标题> · 副本`；
  - 示例模板 `examples/mist_harbor` 标题改 `Spinning Mist 01 · 雾港钟声`（项目库卡片名 `Spinning Mist 01 · 雾港钟声（悬疑示例）`）；空白模板标题改 `Spinning Mist · 新作`（`Spinning Mist · 空白新作`）。
- **实际重命名（标题 + 文件夹）**：
  - 工作区项目（直接迁移，保留全部章节/关系/记忆/速记/地形）：`projects/auto_vector_demo → projects/spinning_mist_01` 标题 `Spinning Mist 01 · 雾港钟声`（2 章，528 字）；`projects/mist_harbor_demo → projects/spinning_mist_02` 标题 `Spinning Mist 02 · 潮汐回声`（1 章，502 字）；`world.json / shorthand.json / novel.md / relations_short.md` 标题同步；`desktop/main.js`、`tools/launch_workbench.py` 默认项目改 `spinning_mist_01`（无则回退旧目录名）。
  - 安装版数据在升级 v0.4.8 后通过新 API 重命名：`auto_vector_demo → spinning_mist_01`（`Spinning Mist 01 · 雾港钟声`）、`mist_harbor_demo → spinning_mist_02`（`Spinning Mist 02 · 潮汐回声`）、`new_novel → spinning_mist_03`（`Spinning Mist 03 · 站`）；所有 `state.json / memory_vectors.json / terrain / shorthand / .library_meta.json` 随目录移动并保留。
- **重命名 API**：`POST /api/projects/<pid>/rename` `{title?, name?}`：
  - `title` 走 `_validate_project_title`（1–80 字），写 `world.json`、`shorthand.json`、用引擎重建 `novel.md` 与 `relations_short.md`；`name` 走 `_validate_project_folder_name`（1–48 字、不得以点/下划线开头、不得特殊字符/Windows 保留名、大小写不敏感冲突检查、仅大小写变更拒绝）；至少一项变化，否则 no-op 返回；
  - 生成中/排队中或项目锁被占用时拒绝；`shutil.move` 移动整个文件夹；迁移 `_library_meta.json` 中的收藏/标签键、`project_locks/state_locks`、`_default_project_path`、registry；invalidates 引擎缓存后按新目录重建；返回 `{id,old_id,renamed,title,detail,library,message}`。原 pid 返回 404。
- **重命名 UI**：项目库条目新增“重命名”按钮 → `openRenameModal`（标题 + 目录名 + 命名建议）；提交后刷新库；若改的是当前项目，`loadProject(new_id)` 重开标签页；否则刷新库列表；实测把 `spinning_mist_02` 改为标题 `Spinning Mist 02 · 潮汐回声·修订`、目录 `spinning_mist_08`：库立即显示新标题/新 id、旧路径 404、1 章 502 字/5 记忆保留（`logs/vscode-32-spinning-mist-rename-modal.png`、`vscode-33-spinning-mist-renamed.png`）；浏览器错误 0。

### 26.3 测试与边界

- **新增 `tests/test_scan_rename.py` 6 项，总 81 项全通过**：①扫描真实 GGUF 头元数据/角色/来源/配置标记/嵌套与忽略非 gguf；②扫描模型设为生成/向量模型、ctx clamp、别名、旧配置保留、路径不在扫描目录/角色不符/生成中拒绝；③坏文件回退；④重命名标题+目录保留章节/记忆/地形/速记/收藏标签、重写书名、旧 id 失效、仅改标题、重命名后继续生成；⑤非法名/标题/冲突/忙/no-op 校验；⑥Spinning Mist 标题/系列命名/模板/安装器/UI 资源审计。原 75 项全部无回归。
- **边界**：扫描仅识别 `*.gguf`（不识别分片 `-00001-of-0000N.gguf` 合并、不识别 `.ggml/.bin/.safetensors`、不主动下载/不联网）；元数据为头部尽力读取，损坏/无元数据时仅按文件名推断；用途/多模态能力靠名称与架构启发式，不保证 100% 准确，用户可自行选择（只做生成/向量两类校验）；扫描不启动模型；`apply` 只停本应用启动的旧服务，外部进程需用户自行重启；`model_dirs` 记忆上限 16 个目录。
- 重命名不会迁移旧归档记录里的 `original_id` 字符串、历史文档/截图中的旧名称（README 当前命令与引用已同步为 `spinning_mist_01/02`，旧 `auto_vector_demo/mist_harbor_demo` 仅保留为启动器回退与测试兼容）；旧的桌面/开始菜单快捷方式（llama-ccp 创作台）升级后建议清理，安装器会创建新的“Spinning Mist”快捷方式。

实测但不受我们控制的部分（如实说明）：

- **GPU / Qwen2.5-14B / 双模型同时使用未达成**，原因见第 1 节；所有“已通过”的新功能验收都是基于 Llama 3.1 8B CPU + bge-m3 CPU + 自动化测试，界面用真实 Chromium/Electron 渲染并实际截图检查。
  - **桌面版**：用 ARM64 Electron 45.8.2 启动真实 Windows 桌面应用（本机自建离线包，PE machine `0xAA64`），在真实应用中验证启动屏加载模型、从启动屏切换到 IDE、Sidebar/Tab/面包屑/命令面板/面板等交互；IDE 渲染端在真实 Chromium（Edge 无头 CDP）里跑通完整 E2E：打开章节/欢迎页、编辑 `world.json` 并保存同步标题、四维度关系图、真实 bge-m3 语义检索与白鹭角色视角过滤、时间花费表、项目内搜索、命令面板、新建项目、收藏、标签、搜索、克隆、归档、恢复、菜单打开底部面板；并在真实 Llama 3.1 8B 上从 IDE 点击“生成下一章”，带导演指示与手动骰子，通过 `/api/events` SSE 逐 token 显示，完成后自动打开新章节、更新关系与自动向量记忆（截图：[desktop-ide-generating.png](logs/desktop-ide-generating.png)、[desktop-ide-generated.png](logs/desktop-ide-generated.png) 等，见第 3 节）。整条链无 JS 异常。
  - **浏览器版**：Edge 无头渲染并截图检查项目库与科技风各页签（[library-grid.png](logs/library-grid.png)、[library-list.png](logs/library-list.png)、[workbench-tech.png](logs/workbench-tech.png)、[relations-tech.png](logs/relations-tech.png)、[memory-tech.png](logs/memory-tech.png)、[timing-tech.png](logs/timing-tech.png)），项目库创建/收藏/标签/搜索/克隆/归档/恢复/打开创作台整条链路同样由真实浏览器自动化交互验收。
- 本机 CPU 生成慢：长章节 6–9 分钟；短设置实测见 [TIME_REPORT.md](TIME_REPORT.md)。界面会保持模型常驻（只在关闭服务时释放），避免每条命令重复加载模型（CPU 加载约 8–15 秒）；bge-m3 加载约 2 秒。
- Llama 3.1 8B 的中文文笔有限：重复台词、个别代词错乱、文不对题仍会发生；关系评估/摘要的小模型输出可能解析失败，此时自动回退规则或保留旧摘要，不阻断正文保存。角色长期记忆检索到的旧事只按见证者过滤，但演员模型仍可能不自然引用或忽略它——这是 8B 能力边界，不是向量库没生效。
- 长期记忆按角色“见证过”的章节筛选（场景对全体出镜角色可见，角色表演只对自己可见）；作者在界面检索时可以看全部片段。向量检索是暴力余弦相似度（纯 Python），对本地小说几十到几百个片段足够快；大规模语料需换 ANN 索引。
- 如 embedding 服务不可用，章节与关系等仍会保存，长期记忆会在后续运行自动重试补建；`memory --index` 可即时补建旧章节。若 embedding 被禁用，自动入库关闭。

---

## 27. v0.4.9：去掉“创作台”后缀 + 无字母科技风旋雾图标

### 27.1 标题统一为 Spinning Mist（不再带“创作台”）

- `desktop/main.js` `APP_TITLE = "Spinning Mist"`；窗口/任务栏、`document.title`、标题栏默认、欢迎页、关于/帮助、命令面板、legacy 浏览器页 `<title>/<h1>` 全部改为 **Spinning Mist**（窗口标题例：`Spinning Mist 01 · 雾港钟声 — Spinning Mist`；`document.title`：`Spinning Mist 01 · 雾港钟声 · Spinning Mist`）。
- splash：`<title>/<h1>` = `Spinning Mist`，启动文案“正在启动 **Spinning Mist**…”“Spinning Mist 已就绪（本地模型按需启动），正在打开…”，超时“等待 Spinning Mist 服务就绪超时”；`web.py` 启动/关闭/运行提示、`tools/launch_workbench.py` 提示、CLI `ui` 帮助同步。
- 安装器 `MyAppName = "Spinning Mist"`（原“Spinning Mist 创作台”）、发布者 `Spinning Mist`；开始菜单/桌面/卸载项名称均为 **Spinning Mist**；输出 `SpinningMist-Setup-0.4.9.exe`；安装器注释/向导文案不再带“创作台”。
- 工作区入口：根快捷方式 `启动创作台.lnk` → **`Spinning Mist.lnk`**（重建并指向新旋雾图标）；`启动创作台.bat` → **`启动 Spinning Mist.bat`**（窗口标题 `Spinning Mist`）；`desktop/create_shortcut.ps1` 生成新名称；README 命令同步。
- 浏览器版：标题/品牌 `Spinning Mist`；页签“创作台”改为“写作”，按钮“进入创作台 →”改为“进入写作 →”，连接提示改为“正在连接 Spinning Mist…”；顶栏圆形 `LC` 印章改为旋雾图标；IDE 内实测 `document.body.innerText.includes("创作台") === false`，legacy 页面同样为 false。
- 保留说明：通用名词“创作台”仍出现在 README 历史章节/部分 CLI 帮助的叙述中（如“启动图形界面创作台”），不再作为任何窗口标题、安装器名称或快捷方式名称；项目标题 `Spinning Mist 01 · 雾港钟声` 等保持不变。

### 27.2 新图标：旋雾科技风，没有 SM / LC 字母

- **设计**：深海军蓝圆角方形科技底板（对角渐变 + 青/紫环境光），中央是三条发光旋臂的“旋雾 / 旋涡”（青白核心 → 青绿 → 电光蓝 → 紫外缘），外加分段轨道环、三颗轨道节点、刻度、角标、星尘粒子与高光核心；**完全不画文字或字母**（原 `LC` 图标与 `SM` 字标全部移除）。
- **生成脚本** `desktop/make_icon.py`（Pillow，无字体/ImageFont）：在 2048px 上绘制并超采样，输出
  - `desktop/assets/icon.png`（1024×1024，RGBA，554.9 KB）
  - `desktop/assets/icon-512.png`（512）
  - `desktop/assets/icon-128.png`（128，供页面/favicon）
  - `desktop/assets/icon.ico`（多尺寸 ICO：16/24/32/48/64/128/256，118,326 bytes）
  - `desktop/assets/icon.svg` + `llama_ccp/web/ide/icon.svg`（同一旋臂参数生成的矢量版，无 `<text>`、无 SM/LC）
- **应用位置**：Electron 窗口/任务栏/桌面/开始菜单/卸载器图标（`icon.ico` → 安装器 `llama-ccp.ico`）；IDE 标题栏左上 `<img src="/ide/icon.svg" width="22" height="22">`（替代 `<span>SM</span>`）；favicon `link[rel=icon]`；splash 66px 圆角图标；legacy 浏览器顶栏印章与 favicon；根快捷方式 `Spinning Mist.lnk` 与工作区 bat 标题。
- **静态服务**：`/ide/icon.svg`（`image/svg+xml`）与 `/ide/icon-128.png`（`image/png`）加入 `IDE_STATIC_FILES` 白名单。
- **实测**（Edge headless，dev 8781）：`icon.svg` 返回 200 `image/svg+xml; charset=utf-8`、11,305 字符、无 `<text>`；`.title-logo img` 加载成功（natural 150×150，SVG 自适应）；标题栏 `第 2 章 — Spinning Mist 01 · 雾港钟声 — Spinning Mist`；`document.title` 以 `· Spinning Mist` 结尾；无“创作台”；legacy 页 `h1=Spinning Mist`、印章图标加载成功、页签=“写作”、body 无“创作台”；浏览器异常 0。截图：`logs/vscode-34-spinning-mist-icon-title.png`、`logs/vscode-35-spinning-mist-web.png`、图标母版 `desktop/assets/icon-512.png`。

### 27.3 测试与版本

- 总测试仍 **81 项全部通过**；`tests/test_scan_rename.py` 品牌审计更新：`APP_TITLE = "Spinning Mist"`、splash/IDE `<h1>`/`<title>` 不含“创作台”、标题栏/splash 使用 `<img>` 旋雾图标、无 `SM`/`LC` 标记、`icon.svg` 无 `<text>`、`icon.ico` 含 256 尺寸、`make_icon.py` 不使用字体/不写字；`test_lazy_models.py` splash 文案断言改为“正在启动 Spinning Mist”；`test_new_features.py` legacy 标题断言改为“Spinning Mist”。
- 版本统一 **0.4.9**（`desktop/package.json`、`installer/llama-ccp.iss`、README）；安装包 `dist-installer/SpinningMist-Setup-0.4.9.exe`、SHA256 与升级实测见第 17 节。
- **边界**：图标为程序化矢量/位图（无外部素材、无版权字体）；Windows 资源管理器/任务栏可能缓存旧图标，若未立即刷新可重新固定快捷方式或重启资源管理器；旧根快捷方式 `启动创作台.lnk` 与旧 bat 已改名清理；`dist`/已安装运行时已同步新 `icon.ico` 与 splash。

## 28. v0.5.0：支持从外部导入已经写好的文本

### 28.1 入口与操作

- **入口**：欢迎页“开始 → 导入已有文本…”；项目库/资源管理器侧栏顶部的导入按钮；命令面板 `项目库: 导入已有文本…`；创作控制侧栏“导入文本”按钮（默认追加到当前项目）；欢迎页当前项目快捷按钮“导入文本”。
- **弹窗流程**：选择导入目标（**导入为新项目（Spinning Mist 系列）** 或 **追加到当前项目《…》**）→ 选择文件（点击/拖拽，`accept=".txt,.md,.markdown,.text,.html,.htm,.docx"`）或直接在文本框粘贴正文 → 选择分章方式 → **实时预览识别到的章数、字数、建议书名、每章标题/字数/开头摘录** → 开始导入。
- **新项目默认**：目录沿用 Spinning Mist 系列下一个编号（如 `spinning_mist_03`）；书名自动按原稿标题组成 `Spinning Mist 03 · 长夜行`（可在弹窗里改成任意书名）；模板默认“Spinning Mist · 空白新作（2 个占位角色）”，也可选“Spinning Mist 01 · 雾港钟声（悬疑示例）”模板；只导入正文，不覆盖模板的角色与设定。
- **分章方式**：`自动识别章节`（默认）或 `整篇作为一章`；输入变化自动预览（粘贴防抖 420ms）。预览警告会提示“未识别到章节标题，整篇将作为第 1 章导入”。
- **追加**：从当前项目最后一章之后继续编号；已有章节、正文、关系、记忆、速记、地形、设定**完全不动**；生成中/排队中或项目锁被占用时拒绝；新项目导入失败自动回滚（删除目录与库元数据）。
- **实测 UI（Edge headless，临时工作区 8781）**：上传 `sample_长夜行.md` → 预览 `识别到 3 章 · 共 112 字`、建议书名《长夜行》、自动书名 `Spinning Mist 03 · 长夜行`、默认目录 `spinning_mist_03`、模板空白；导入后自动打开《Spinning Mist 03 · 长夜行》第 3 章“灯下”，左侧资源管理器显示 3 行“导入原稿 · 55/28/29 字”，阅读器工具栏“导入原稿 | 来源：sample_长夜行.md | 字数：29”，副标题“外部导入原稿 · … · 非骰子/模型生成，已视为完成章节；下次生成从第 4 章开始”。随后打开追加弹窗（目标字段自动隐藏），粘贴 `第一章 雨夜 / 第二章 归途` → 预览 2 章 25 字 → 导入后 5 章，前 3 章完全不变，自动打开第 5 章“归途”，来源显示“粘贴文本”。切到创作控制：按钮为“生成下一章（第 6 章）”、`chapterProgress={needsFork:false, complete:true, imported:true}`、无“剧情分叉”横幅；浏览器异常 0、confirm 0。截图：`logs/vscode-36-import-modal-preview.png`、`vscode-37-imported-project-reader.png`、`vscode-38-import-append-preview.png`、`vscode-39-imported-appended-reader.png`、`vscode-40-import-complete-next-chapter.png`。

### 28.2 解析、分章规则与边界

- 新增 [`llama_ccp/text_import.py`](llama_ccp/text_import.py)（纯标准库，无新依赖、不调用模型/不联网）：
  - **TXT / Markdown**：编码按 UTF-8 BOM / UTF-8 / UTF-16 BOM / GB18030 / Big5 依次尝试；纯二进制/空文件拒绝；**HTML** 用 `HTMLParser` 取正文（跳过 `script/style/head`，`h1–h6`→`#` 标记，块级标签→段落）；**DOCX** 用 `zipfile` + `ElementTree` 读 `word/document.xml`，支持 `Heading 1–6` / `Title` / `outlineLvl` 标题样式、`w:br`/`w:tab`/表格内段落。
  - **Markdown 分章**：统计 `#`–`######` 级别，优先取“出现 ≥2 次的最小级别”作章节；单个 H1 若是书名则作为书名、正文作第 1 章；`## 第 1 章 雾起` → 标题“雾起”；短于 120 字的卷首语/题记并入第 1 章，≥120 字的独立前言生成“前言”章；正文中的 `###` 小节标题去 `#` 保留为普通行。
  - **纯文本分章**：行首 `第X章/回/卷/部/篇/集`（阿拉伯/中文数字，可带标题）、`序章/楔子/引子/序言/前言/后记/尾声/终章/番外`、`Chapter/Part/Volume/Book N`；无标题标记时识别 `***`/`---`/`___` 等分隔线分章；都没有则整篇 1 章（warn）。
  - **书名推断**：首个 `《…》` 行 → Markdown 非章节标题的 H1 → 文件名（去掉 `(1)` 后缀）；粘贴文本且无标题时候选为空，新项目需手动填书名（或让标题字段先填）。
  - **限制**：单文件 ≤ 12 MB；正文 ≤ 4,000,000 字符；单次 ≤ 500 章；文件读取与章节识别均在上限内保护；`.pdf`、`.epub`、旧 `.doc`、`.exe` 等给出明确提示（PDF/EPUB 需先导出文本、.doc 另存 .docx）。`POST /api/import/preview` 与 `/api/import/apply` 的请求体上限提升到 24 MB（base64 约 16 MB + JSON），其它接口仍 4 MB。
  - **不支持/不保留**：DOCX 的粗体/斜体/颜色/图片/脚注/页眉页脚/批注/编号样式不保留（只抽纯文本与标题层级）；不做 PDF OCR；不自动翻译/改写正文；不自动重算关系、不生成地形、不创建骰子/候选分支/角色排练；导入章节不自动写入长期记忆（到“长期记忆”面板点“补索引”即可索引，测试中 2 章导入稿成功 indexed_rounds=2）；导入文本可通过“编辑正文”再修改（保持 imported 标记）。
- **导入后的章节语义**：
  - `state.rounds` 每条导入记录：`number` 续编号、`seed = "<seed>:<章号>"`、`imported:true`、`imported_from`、`imported_at`、`chapter_title`、`prose`（原样正文）、`event:{category:"导入原稿",…}`、`outcome:{roll:0,name:"导入原稿"}`、`options:[]`、`rolls:[]`、`dialogue:[]`、`forks:[]`、`chosen_index:0`；`cast` 取当前项目角色名（便于“补索引”时作为见证者）；直接写 `state.json` 并重写 `novel.md`（`## 第 N 章 标题`），随后 invalidate 引擎缓存。
  - `chapter_progress`：导入章节 `needs_fork=false / complete=true / remaining_chars=0 / progress_pct=100 / imported=true`；`advance()` 遇到最新导入章节直接 `step()` 开新章而不是 `step_fork()`（实测导入 3 章后 `advance` 得到第 4 章；追加后 UI 为“生成下一章（第 6 章）”）。
  - 阅读器：工具栏显示“导入原稿 / 来源 / 字数”，标题 `第 N 章 · 标题`，副标题注明来源/导入时间/非骰子生成与“下次生成从第 N+1 章开始”；详情折叠区为“导入原稿信息（无骰子记录 / 无候选分支）”；资源管理器章节行与标签页显示章节标题与“导入原稿”；欢迎页统计改“章节总数”、最近一章显示“导入原稿”；`chapterProgress` 不再触发剧情分叉。
  - 原有章节（含骰子记录、forks、正文）保持字节级不变；`novel.md` 重写保留全部章节并加入导入标题；项目重命名/归档/导出/记忆检索继续可用。
- **API**：`POST /api/import/preview` `{file_name, file_base64?, text?, split:"auto"|"single"}` → `{ok,file_name,suggested_title,split,count,total_chars,warnings,chapters:[{index,title,chars,preview}]}`（只读预览）；`POST /api/import/apply` `{mode:"new"|"append", pid?（append）, title?, name?, template?, file_name?, file_base64?, text?, split}` → `{ok,mode,id,is_new,title,imported:{file_name,chapters,total_chars,first_round,last_round,titles},message,detail,library}`。new 模式缺省 name 自动取下一个 `spinning_mist_NN`、缺省 title 用原稿推断书名；append 模式遇到生成中/排队/项目锁返回“正在生成章节，等本轮完成后再导入外部文本”；new 模式创建后导入失败会删除新项目目录/元数据/引擎缓存；旧 `pid` 不存在/非法 split/空内容/不支持格式等均 400 且不改数据。
- **测试**：新增 [`tests/test_import_text.py`](tests/test_import_text.py) 5 项（随后加入 2 项嵌入模型下载/记忆重建测试，当前总 88 项全通过，见第 29 节）：①Markdown/纯文本/第X章/Chapter/序章/番外/分隔线/整篇一章/超 500 章；②DOCX 标题样式、HTML 去脚本样式与 H3、UTF-16/GB18030、base64、PDF/.doc/EPUB/空/二进制/超大/坏 zip 拒绝；③导入为新项目（3 章 112 字）→ state/novel.md/库/记忆索引（2 章）/advance 开第 4 章；④追加到已有生成项目→ 4 章、原第 1 章不变、新章编号与标题、继续生成第 5 章、忙时/非法/重名拒绝且状态不变；⑤DOCX base64 省略 title/name 自动取名 `spinning_mist_01` + H1 书名“潮汐回声”、预览、前端/后端静态审计。
- **版本**：统一 **0.5.0**（desktop/package.json、installer、README）；安装包 `SpinningMist-Setup-0.5.0.exe`、哈希与安装版实测见第 17 节。
## 29. v0.5.0：嵌入模型（Embedding）下载与切换

- **预设（共 4 个，位于 `SMALL_MODEL_PRESETS`，`role:"embedding"`）**：`bge-small-zh-q8`（BGE Small 中文 v1.5 Q8_0，26,472,640 B，512 维 / ctx 512 / cls / MIT）；`nomic-embed-v15-q4`（Nomic Embed Text v1.5 Q4_K_M，84,106,624 B，768 维 / ctx 8192 / mean / Apache-2.0）；`bge-m3-q8`（BGE-M3 Q8_0，634,553,760 B，1024 维 / ctx 8192 / cls / MIT，与默认 bge-m3 同文件）；`qwen3-embed-06b-q8`（Qwen3 Embedding 0.6B Q8_0，639,150,592 B，1024 维 / ctx 8192（模型 32768）/ last / Apache-2.0）。全部为 hf-mirror 直链，已用 HEAD 核对 Content-Length 与字节数（2026-12-25）；来源与镜像 URL 写在预设里。
- **UI**：模型中心下载区改名“模型下载（本地 GGUF · 生成 / 嵌入）”，分“生成模型（LLM / Chat）”与“嵌入模型（Embedding / 长期记忆）”两组；嵌入预设显示 `嵌入 / 向量`、大小、维数、上下文、池化方式、许可证；按钮“下载嵌入模型”/“设为当前项目向量模型”；下载任务与本地列表带 `role`。`applySmallModel(preset)` 按 `preset.role` 采用不同确认文案与 API（同一 `/api/projects/<pid>/models/use-local`），应用后刷新 runtime、本地扫描、模型中心与当前项目。
- **API/设置**：`apply_local_model` 支持 `role:"embedding"`：写 `embedding.model_path/model/enabled=true/auto_start=true/ctx_size/pooling`（保留 base_url），**不修改 `llm.*`**；只停本应用启动的旧 embedding 服务；返回 `role` 与新的提示（含旧记忆将重建说明）。`models_payload` 增 `embedding` 块；`runtime_models_payload` 的 `embedding` 增 `role/model_path/ctx_size/pooling`；`config.py` 增 `embedding.ctx_size`（128–131072）与 `embedding.pooling`（mean/cls/last/rank/none）默认与校验；`server.py ensure_embedding_server` 改用配置的 `ctx_size/pooling`，`--batch-size/--ubatch-size = clamp(ctx,256,2048)`，其它服务参数不变。`apply_scanned_model` 把扫描到的嵌入 GGUF 设为向量模型时也写入从 GGUF 推断的 ctx（clamp 128–8192）与 pooling（qwen3→last、nomic→mean、其余 cls）。
- **切换后的长期记忆**：`MemoryStore.pending_rounds(rounds, model=…)` 将“已有 chunk 但都来自其它 embedding model”的章节重新标为待索引；`engine._index_memory` 传当前 `embedding_client.model_name`；检索按当前 model 名与向量长度过滤，因此不同维度（如 1024 → 512）不会混算，也不会报维度错。下一次生成后自动索引或长期记忆面板“补索引”即会用新模型重建全部章节向量；重建前旧向量保留在 `memory_vectors.json` 但不参与检索，重建后按章节替换。
- **实测**：①`python tools/download_small_model.py --preset bge-small-zh-q8` 从 hf-mirror 真实下载成功（25.2 MiB、GGUF 校验通过、退出码 0），`--list` 显示 3 个 `[生成/对话]` + 4 个 `[嵌入/向量]`；②临时项目切到该文件后启动 embedding：18092 就绪、`managed:true`、`model=bge-small-zh-v15, ctx=512, pooling=cls`；日志参数 `--embedding --pooling cls --batch-size 512 --ubatch-size 512 --ctx-size 512`；停止后端口释放；③该项目原记忆为 bge-m3 的 8 chunk / 1024 维，切换后 `POST /api/projects/spinning_mist_01/memory/index` → `indexed_rounds=2, chunks=8, chapters=[1,2], models=["bge-small-zh-v15"], dim=512`，真实完成重建。
- **测试**：`tests/test_model_hub.py` 新增 2 项，总 **88 项全通过**：`test_embedding_model_download_and_apply`（4 个真实嵌入预设字段审计 + 本地 Range 假 GGUF 端到端下载 → 轮询完成 → role/pooling/dim → `use-local` 写 `embedding.*` 且 `llm.*` 严格不变 → `/models`、`/runtime/models` 字段 → 未知预设 400）；`test_switching_embedding_model_reindexes_old_vectors`（先索引为 fake-embed，切到 fake-embed-v2 后全部章节 pending，`memory_index()` 重建旧向量，新模型查询可用，重复调用幂等）。原 81+5 项全部无回归。
- **边界**：嵌入预设的维数/池化来自对应模型官方说明与 llama.cpp 约定；Qwen3-Embedding 0.6B 的上下文在预设中保守使用 8192（模型本身 32768）；bge-small-zh 上下文 512，适合短章/快速补索引，长文召回可能不如 bge-m3；下载只写 `models/` 不自动应用、不自动启动模型；不会自动删除旧向量，需下次生成/“补索引”重建；若旧向量从未用当前模型重建，检索会暂时查不到旧章节（这是为了不混用不同模型的向量）；`bge-m3-q8` 与 `D:\DeepSeek\models\bge-m3-Q8_0.gguf` 内容相同，本机已配置者无需重复下载；镜像 URL/大小可能随上游更新，若失效可手动下载合法 GGUF 放到 `models/` 并用“本地模型（自动扫描）→ 设为向量模型”。
## 30. v0.6.0–0.6.1：应用内控制台（修改设定 + 运行小说生成 + 改设定便利性优化）

- **入口**：底部面板新增 **“控制台”** 标签（`data-panel="console"`，`#panel-console`）；菜单 **终端 → 显示控制台**（`Ctrl+Shift+``；v0.6.2 起状态栏的重复“控制台”按钮与其它冗余项已移除，见第 31 节）；命令面板 `面板: 显示控制台（改设定 / 运行生成）`；欢迎页“开始 → 打开控制台…”（`consoleFocus`）；面板右上角清空按钮可清空控制台输出。面板默认高度可用拖动条调整（实测拉到 360px 更舒适）。
- **界面**：`#console-log` 等宽字体日志区（输入行青色、系统行黄色、成功绿色、错误红色、进度灰色、长输出自动换行与滚动到底），`#console-form` 输入行 + “运行”按钮；`↑/↓` 浏览命令历史（localStorage `llama-ccp-console-history`，最多 80 条）；`Tab` 补全命令与常见设定路径（`get/set`）；打开标签自动聚焦输入框；`clear/cls` 清空输出但保留历史。新输出在面板未打开时也会保留（最多 900 行）。
- **后端 API**：`POST /api/console/exec` `{pid, command}` → `{ok, kind:"output|success|system|error", output:[行…], refresh:bool, action?:{type:"generation"|"open_project"|"export"|"clear", …}}`；纯解析/路径工具在 [`llama_ccp/console.py`](llama_ccp/console.py)（`split_command / parse_target / parse_value / resolve_path / set_path / format_target / HELP_LINES`），服务端方法 `WorkbenchServer.console_exec` 与 `_console_status_lines`。**不提供 shell**：仅白名单命令，不能修改 `state.json`、`novel.md` 或任意文件。
- **命令表**：
  - `help`（`?`）— 命令帮助；`status` — 项目/章节字数/最新章进度/生成与排队状态/生成模型与向量模型（含就绪、ctx、pooling）/种子/角色/关系/目标字数/记忆 stats；
  - `projects` — 当前项目标 `*`；`open <项目目录>` — 通过前端 action 切换项目（`loadProject`）；`clear`/`cls` — 清空；
  - `get <路径>` — 读取：`world.title`、`world.premise`、`characters[0].name`、`characters.1.role`、`settings.generation.chapter_target_chars`、`settings`（整文件/合并默认值）；`get world`/`get characters`/`get relations` 输出 JSON；settings 读取用 `load_settings` 合并默认值（因此 `chapter_target_chars=2000`、`embedding.ctx_size=8192` 等默认可读）；
  - `set <路径> <值>` — 修改并校验保存：仅允许 `world.json / characters.json / relations.json / settings.json`；值支持双引号字符串（含空格/转义）、单引号字符串、未加引号文本、整数/小数、`true/false/null`、JSON 数组/对象；路径字段必须存在（`settings` 中属于默认值但磁盘未写的字段如 `generation.chapter_target_chars`、`embedding.ctx_size/pooling` 允许补写；其它拼错路径报“字段不存在”）；写入复用 `save_project_file`（先写临时目录，经 `load_project / load_settings / load_relations` 校验后再原子写入并 invalidate 引擎）与 `rename_project`（`world.title` 走重命名：world/shorthand/novel.md/库/标题栏同步）；失败不改任何文件；保存后返回 `refresh:true`，前端刷新当前项目/项目库/模型中心；
  - `generate [导演指示]` / `run [导演指示]` / `next` — 调用 `start_generation(pid, note, {}, None, None)`，返回 `action:{type:"generation", job_id, url, queued, number, fork}`；与按钮相同：当前章未满目标字→剧情分叉，否则新章；最多 1 个排队（与 UI 一致，超出报错）；`generate "带 空格 的指示"` 自动去外层引号；排队任务当前生成结束后自动开始；
  - `export [md|txt]` — 前端调用现有导出下载；`clear` 清空；
  - 非法/未知命令统一返回 `ok:false, kind:"error"` 并在控制台显示“错误：…”，不会抛 HTTP 500。
- **与生成任务整合**：控制台发起的任务以 `registerJob({..., consoleOrigin:true})` 接入现有任务表/SSE/刷新/排队/后台恢复；`handleJobEvent` 在 `start` 时若 `consoleOrigin` 不强制切到“流式现场”，保持控制台可见；同时在控制台记录 `[生成] 第 N 章开始`、每次 `progress`（`· 消息`）、`[保存]`、`[分叉]`、`[完成]`、`[失败]` 日志。任务仍会照常更新“流式现场”、侧栏、状态栏、标签页与正文；完成后自动打开最新章节，控制台保持输入焦点。按钮发起的生成也会写入控制台日志，便于回看。
- **实测（Edge headless 8781，临时工作区 + `tools/mock_llama_server.py` 18080 离线 mock，避免真实 8B 长耗时）**：
  1. 点击“控制台”入口（v0.6.0 当时为状态栏按钮；v0.6.2 移除该重复入口，改用菜单/命令面板/快捷键/欢迎页）→ 面板显示、标签 `流式现场 / 控制台 / 输出 / 问题`，“控制台”激活、`#console-input` 自动聚焦、欢迎语正常（`logs/vscode-43-console-welcome.png`）。
  2. `help` → 输出完整帮助；`status` → 2 章 / 528 字 / 目标 2000 / 生成模型 llama31-8b / 向量 bge-m3 / 8 记忆片段等。
  3. `get world.title` → `Spinning Mist 01 · 雾港钟声`；`set world.premise 控制台改写的雾港简介`、`set settings.generation.chapter_target_chars 200`、`set settings.features.memory false`、`set settings.embedding.enabled false`、`set characters[0].role 领航员`、`set world.tone 冷峻` → 每条均显示已保存；随后 `IDE.detail` 同步为 premise=`控制台改写的雾港简介`、target=200、characters[0].role=`领航员`、tone=`冷峻`，面板仍停留控制台且输入框保持焦点；`status` 显示“目标字数 200”（`logs/vscode-44-console-settings-status.png`）。
  4. `generate 让主角在钟楼发现密道` → 输出“已开始生成：第 3 章 · 新章（目标 200 字）”，控制台实时显示 `[生成]`、导演/演员/旁白 progress、`[保存] 第 3 章正文（297 字）`、`[完成] 第 3 章已保存（本章 297/200 字）`；任务完成后 `IDE.detail.rounds.length=3`、第 3 章 `user_note="让主角在钟楼发现密道"`、`prose=297 字`，当前标签自动切到第 3 章，面板仍为控制台、焦点仍在输入框；toast“第 3 章已保存：297/200 字；关系与长期记忆已自动更新”（`logs/vscode-45-console-generation-done.png`）。
  5. `status` → 3 章 825 字、下一章第 4 章、最新第 3 章已写满；`projects` 列出 2 个项目；`clear` 清空输出（行数 0，历史 14 条保留）；浏览器异常 0、无 confirm（`logs/vscode-46-console-after-generation.png`）。
- **测试**：新增 [`tests/test_console.py`](tests/test_console.py) 6 项，总 **94 项全通过**：①路径/值解析、非法路径与引号/JSON 错误；②resolve/set_path（嵌套、数组、缺失字段与 allow_create）；③help/status/projects/get/open 与错误；④set 修改 settings 默认字段/features/embedding、world premise/tone、characters 角色、world.title 重命名及校验失败不改文件；⑤generate 新章 → 再次 generate 剧情分叉 → 排队上限保护 → export md/txt/pdf → clear；⑥前端/后端/主题/版本静态审计。原 88 项全部无回归。
- **边界**：控制台不是 shell，不能运行任意系统命令或修改非设定文件；`set` 不支持新增未知字段/新增角色（仍可用设定编辑器或 JSON）；`set` 修改 `settings` 不影响正在运行的生成任务（任务使用启动时快照），下一次生成生效；`world.title` 修改在生成中会被拒绝（走 rename_project），其他设定可在生成中修改并由合并机制保留；`generate` 仅支持导演指示文本，不支持在控制台手工指定骰子/关系矩阵（用创作控制面板）；控制台日志最多保留 900 行；历史记录保存在浏览器/Electron localStorage。
### 30.1 改设定的操作便不便利？——v0.6.1 的评估与改进

**评估结论**：v0.6.0 初版“能用但不够顺手”。`set <完整 JSON 路径> <值>` 对熟悉 JSON 的用户很快，但普通使用时存在几个明确摩擦点：① 不知道有哪些字段可改、当前值是什么；② 角色/关系要按数字索引猜（`characters[0]`、`relations.pairs[0]`），先 `get` 才能确认是谁；③ 常用设置路径太长（`settings.generation.chapter_target_chars`、`settings.features.memory`）；④ Tab 只补全 20 条静态路径，不随项目/当前角色变化；⑤ 保存后只说“已保存”，看不到原值/是否真的变了；⑥ 写错字段只报“字段不存在”，不告诉哪里写错/可用名字。v0.6.1 针对这 6 点逐项改造，让**常用改设定变成 1 条短命令，探索性改设定可以边看边补全**；仍然保持 `set` 的校验与不安全文件隔离不变。

| 场景 | v0.6.0（旧） | v0.6.1（现在） |
|---|---|---|
| 看有哪些可改、当前值 | 自己打开 JSON / 记路径 | `quick`（常用设定+当前值+可复制命令；v0.6.2 起输出精简为 9 行）、`ls world` / `ls characters` / `ls relations` / `ls settings` / `ls settings.generation`；面板上方快捷按钮“常用设定/可改字段/角色/关系/状态/帮助” |
| 改每章目标字数 | `set settings.generation.chapter_target_chars 2500` | `set target 2500`（也支持 `目标字数`） |
| 改角色身份 | 先查索引，再 `set characters[0].role 领航员` | `set character 林雾 role 领航员`（也支持 `set characters[林雾].role …` / `characters.林雾.role`） |
| 改关系张力 | 找 `relations.pairs[0].tension` | `set relation 林雾 沈砚 tension 72`（也支持 `relations.pairs[林雾|沈砚].tension`；保存后 state 关系同步） |
| 关/开长期记忆 | `set settings.features.memory false` | `set memory off` / `set memory on` |
| 改书名 / 简介 / 基调 | `set world.title "…"` 等 | `set title "…"` / `set premise …` / `set tone …`（也支持中文别名 `书名`/`简介`/`基调`/`温度`/`目标字数`/`记忆`） |
| Tab 补全 | 固定 20 条静态提示 | 动态 `/api/console/schema?pid=`：当前项目 347 条路径 + 55 个容器 + 28 个别名；`get characters[林` + Tab → 补到 `get characters[林雾]` 并列出该角色全部字段；`set tar` + Tab → `set target`；`ls settings.` 可补全所有设置路径 |
| 保存结果反馈 | “已保存 path = value” | `已保存 target (settings.generation.chapter_target_chars) = 200 → settings.json（原 2000）`；值相同显示“（值未变化）”；`world.title` 显示原书名；改名仍同步 shorthand/novel/项目库 |
| 写错时 | 字段不存在 / 索引越界 | 列出可用字段：`字段不存在：nope；可用字段：title、premise、era…`；角色/关系写错：`找不到「不存在」；可用：[林雾]、[沈砚]、[顾潮]、[白鹭]`；`ls`、`get`/`set` 都支持具名寻址并给出用法 |
| 发现常用字段含义 | 需读 README | `ls world` / `ls settings.generation` / `ls characters[林雾]` / `ls relations[林雾|沈砚]` 每行显示当前值与说明/范围（如“每章目标字数（50–50000）”“信任值（0–100）”“关系备注”），并附 `set …` 用法 |

**实现要点**

- `console.py`：`QUICK_ALIASES`（28 个：`title/premise/tone/era/style/target/target_chars/words/options/actors/history/temperature/temp/memory/relations` 及 `书名/简介/基调/时代/文风/目标字数/每轮字数/候选分支/出镜角色/历史字数/温度/记忆/关系评估`）、`FIELD_HINTS` + `CHARACTER_FIELD_HINTS` + `RELATION_FIELD_HINTS`；地址解析支持 `[林雾]`、`[林雾|沈砚]`、`characters.林雾.role`、`relations.pairs.林雾|沈砚.tension`；`resolve_path/set_path` 在数组上按角色名或关系对（无序）定位；`_list_index` 报错列出全部可用名字。
- `web.py`：`_console_quick_lines`（常用设定速览：目标/字数/候选/出镜/历史/温度/记忆/书名/简介/基调 + 角色/关系目录 + 可直接照抄的命令）、`_console_ls_lines`（按范围列现有字段/当前值/说明；`relations[林雾|沈砚]` 自动映射 pairs；角色/关系支持自然语言范围）、`console_schema(pid)`（从真实 world/characters/relations/settings 合并默认值生成 347 路径、55 容器、别名、字段说明）/ `GET /api/console/schema?pid=`；`get/set` 支持别名、角色/关系简写、`on/off/开/关` 转 bool、`原值→新值`、无变化提示；错误信息带可用字段/名字；`ls/quick/settings` 命令；保存仍走 `save_project_file` / `rename_project` 同一校验。
- 前端：控制台顶部新增 `.console-chips` 快捷按钮（常用设定、可改字段、角色、关系、状态、帮助）；`ensureConsoleSchema` 在打开控制台、切换项目、set 成功后刷新 schema；`consoleComplete` 使用动态 `paths + containers + aliases`，多候选时显示列表并补到最长公共前缀；`LS`/`quick` 同步支持 Tab；输入框 placeholder 改为 `quick 看常用设定；ls 看可改字段；Tab 动态补全`。

**实测（Edge headless，临时工作区 8781；新增截图）**

- 打开控制台，schema 加载成功：`paths=347, containers=55, aliases=28, hasNamed=true, hasRelation=true`；快捷 chips 6 个；点击“常用设定” → 显示 `目标字数 target = 2000 / 每轮字数 words = 110 / 候选分支 options = 3 / 出镜角色 actors = 2 / 历史字数 history = 1200 / 生成温度 temperature = 0.7 / 长期记忆 memory = true / 书名 title / 简介 premise / 基调 tone` 及角色 `林雾[0]…`、关系 `林雾↔沈砚[0]…` 和可直接复制命令（`logs/vscode-48-console-quick-settings.png`）。
- `ls characters` → 4 个角色带索引/定位/用法；`ls settings.generation` → `chapter_target_chars = 2000` 带“每章目标字数（50–50000）”等说明；`ls relations[林雾|沈砚]` → `trust = -15 · 信任值（0–100）`、`affinity = 25`、`tension = 65 · 张力值（0–100）`、备注与用法。
- 动态补全：输入 `get characters[林` + Tab → 输入框变为 `get characters[林雾]`，控制台显示 `可补全：characters[林雾] characters[林雾].age … characters[林雾].voice`（13 个候选）。
- 短命令实测：`set target 200` → `已保存 target (settings.generation.chapter_target_chars) = 200 → settings.json（原 2000）`，`IDE.detail.chapter_target_chars` 立即变 200；`set character 林雾 role 领航员` → `已保存 characters[林雾].role = "领航员" → characters.json（原 "钟表行会学徒，故事的主线人物"）`；`set relation 林雾 沈砚 tension 72` → `已保存 relations.pairs[林雾|沈砚].tension = 72 → relations.json（原 65）` 且 `IDE.detail.relations` 中 tension=72；`set memory off` → `已保存 memory (settings.features.memory) = false → settings.json（原 true）`；`ls characters` 立即显示 `[0] 林雾 · 领航员`；面板保持控制台、输入框保持焦点（`logs/vscode-49-console-convenience-edits.png`）。
- 错误示例：`set character 不存在 role X` → `错误：找不到「不存在」；可用：[林雾]、[沈砚]、[顾潮]、[白鹭]`；`set relation 林雾 沈砚`（漏字段/值）→ 用法 + 示例（`logs/vscode-50-console-helpful-errors.png`）；浏览器异常 0。
- **仍不够便利/后续可做**：① 新增角色、增删世界数组嵌套项仍需设定编辑器的 JSON 或 `set world.locations [...]` 整组替换；`set` 刻意只改已存在字段；② `generate` 仍只接收导演指示，不能控制台指定骰子/关系矩阵；③ 别名覆盖常用项，不是每个字段都有中文别名（用 `ls`/动态 Tab 兜底）；④ 目前仍以命令行为主，没有给每一个字段做表单控件；⑤ 关系图拖拽/可视化调整仍走关系图页面。**总体判断：常用改设定（目标字数/记忆开关/温度/书名/简介/基调/角色定位/关系数值）现在 1 条短命令 + `quick`/`ls` 可查，便利性已从“需要记 JSON 路径”提升到日常可用；复杂结构编辑仍适合用设定编辑器。**
## 31. v0.6.2：UI 去冗余 + 单颗星星图标

### 31.1 去冗余（只删重复入口/文案，不减功能）

- **状态栏**：删除 `UTF-8`、文件类型、通知铃铛、控制台按钮 4 个重复项；从 8–9 项精简为 4–6 项：左 `本地模型未启动` / `记忆 · bge-m3` / `《书名》`（+未保存按需）；右 `第 2 章 265/2000 字 · 可续写`（或 `下一章 第 N 章`） / `⏱ 耗时`。项目标题不再重复模型名（旧 `《书名》 · llama31-8b`）；下一章长文案压短，完整进度放进 tooltip。控制台入口仍保留：面板“控制台”标签、终端菜单“显示控制台”、`Ctrl+Shift+``、命令面板、欢迎页“打开控制台…”；帮助在帮助菜单/命令面板；重新扫描在项目库/资源管理器刷新按钮；项目库在活动栏。
- **控制台**：欢迎语 4 行→2 行（`控制台就绪 · 改设定 / 运行生成` + `输入 help 或 quick 查看用法；示例：set target 2500 · generate 让主角做出意外选择`）；快捷 chips 6→4（**常用设定 / 可改字段 / 角色 / 关系**）；输入框 placeholder 长串→`输入命令，回车执行；help 查看全部命令（↑↓ 历史 / Tab 补全）`；空状态文案 2 句→`输入 help 查看命令，或点上方快捷命令。`；`quick` 输出 14 行→9 行（目标/字数/候选/出镜/历史合一行；温度/记忆合一行；书名/简介/基调各一行；角色/关系/更多各一行）。`help`、`ls`、别名、Tab 动态补全全部保留。
- **欢迎页**：开始区 8 个入口→5 个核心入口（新建项目…、导入已有文本…、打开控制台…、生成下一章/剧情分叉、打开创作控制）；去掉与活动栏/帮助菜单/项目库重复的“打开项目库”“查看使用说明与快捷键”“重新扫描本地项目”。
- **实测（Edge headless 8781）**：`#statusbar .status-item` 仅 6 个：`status-local / status-embedding / status-project / status-dirty(hidden) / status-chapters / status-timing`，可聚焦按钮仅 4 个，无 `status-console / status-bell / status-filetype`，无 `UTF-8`；`status-project`=`《Spinning Mist 01 · 雾港钟声》`（无模型重复）；`status-next`=`第 2 章 265/2000 字 · 可续写`；用 `executeCommand("show-console")` 打开控制台 → chips `常用设定,可改字段,角色,关系`（4 个）、欢迎 2 行、placeholder 新文案、schema 正常、输入框聚焦；点“常用设定”→ `quick` 输出 9 行（加欢迎 2 行+命令回显共 12 行）；`show-welcome` → `.welcome-action` 5 个：`新建项目… / 导入已有文本… / 打开控制台… / 生成剧情分叉（续入第 2 章）/ 打开创作控制`，不含被删 3 项；浏览器异常 0。截图：`logs/vscode-52-ui-clean-statusbar-star.png`、`vscode-53-ui-clean-console.png`、`vscode-54-ui-clean-welcome.png`。
- **边界**：入口减少但功能仍在其他位置；可用 `F1` 命令面板搜索“控制台 / 使用说明 / 项目库”；后端 API 无变化，仅前端结构/文案与 `quick` 输出格式变化；旧 `vscode-43…51` 截图保留为历史版本记录。

### 31.2 图标换成一颗星星

- **设计**：深海军蓝圆角科技底板 + **单颗立体切面五角星**（冰白→青→电光蓝→紫的渐变，中心高光与切面明暗，细明亮边），柔和星辉、极简轨道弧线与少量星尘。没有旋涡、没有 SM/LC 字母。
- **生成**：重写 `desktop/make_icon.py`：`star_vertices`（`STAR_POINTS=5`、`STAR_OUTER=628`、`STAR_INNER=258`，2048 超采样）输出 `icon.png`（1024，335 KB）、`icon-512.png`（135 KB）、`icon-128.png`（18 KB）、`icon.ico`（16–256 多尺寸，84.5 KB）；桌面与 `llama_ccp/web/ide/icon.svg`（3.8 KB：`id="star-mark"` 单颗星 + 10 个切面多边形 + 极简轨道/星尘，无 `<text>`、无旧旋涡）。
- **应用位置不变**：标题栏左上 `<img src="/ide/icon.svg">`、favicon、splash 66px、Electron 窗口/任务栏/桌面/开始菜单/卸载器、安装器 `llama-ccp.ico`、根快捷方式。若桌面/任务栏仍旧图标，属 Windows 图标缓存：重新固定快捷方式或重启资源管理器。
- **实测**：`/ide/icon.svg` 200（3816 字符），`id="star-mark"` 恰好 1 个、`<polygon>` 11 个（1 主星 + 10 切面）、无 `<text>`、无旧 `arm`；标题栏 logo `loaded=true`、`src=/ide/icon.svg`、favicon 正确；截图中星标清晰可见（`vscode-52/53/54`）。
- **测试**：`test_scan_rename.py` 图标审计改为单星（`star_vertices` / `STAR_POINTS` / `star-mark` 唯一 / 无 `arm_points`）；`test_console.py` UI 审计更新为去冗余后的结构（无 status-console/bell/filetype、无 UTF-8、无 chips 标签、欢迎 5 个入口等）；**96 项全通过**。
- **边界**：星标为程序化几何图形（非 emoji/字体），16px 小尺寸保留高对比星形；无新增依赖。
## 32. v0.6.3：角色演员模型进入资源管理器（随人物创建 + 自行挑选）

### 32.1 使用方式

- **资源管理器「角色与素材」**：每个角色行下方新增 **演员模型** 下拉（`select.cast-model-select`），直接显示/切换该角色的演员模型，无需再进模型中心或改 JSON。选项：
  - `跟随默认 · 本地 · llama31-8b`（留空，跟随 `routing.actor` 默认演员模型；不写 `routing.actors` 条目）
  - `本地 · llama31-8b`（明确绑定 `primary`）
  - `utility（第二本地模型）`（配置了 utility 时出现）
  - 每个已配置云端接口 `标签 · 模型`（如 `测试云端 · mock-chat`）
- **随人物创建演员模型**：资源管理器标题栏新增 **新建角色** 按钮（人形图标；也可 `F1 → 角色: 新建角色…`）。弹窗包含：角色名*、定位/身份*、性别、年龄、性格、目标/动机、说话风格、**演员模型**；默认“跟随默认”，也可以创建时直接挑选云端/本地模型。提交后一次请求同时：
  1. 追加角色卡到 `characters.json`（`relationships: {}`、`spotlight: 1.0`，其余可选字段留空）；
  2. 若选了具体模型，写入 `settings.json` 的 `routing.actors[角色名]`；若保持“跟随默认”则角色仍拥有自己的演员模型下拉，只是不写死路由；
  3. `relations.json` 无需改：`load_relations` 会自动为新角色补齐与所有既有角色的关系对（4 人 → 6 对，5 人 → 10 对，6 人 → 15 对，初始 0/0/0，备注空）；
  4. 资源管理器立即出现新角色及其模型下拉；模型中心不再维护角色演员模型列表（v0.6.5 已删除）；模型中心的“角色演员（默认）”仍是未单独指定角色的默认模型。
- **换模型**：在角色下方下拉里改选即保存（`POST /api/projects/<pid>/characters/actor-model`）；保存后提示 `角色「陆遥」的演员模型 → 本地 · llama31-8b；下一次生成生效`；清空为“跟随默认”会移除显式 `routing.actors` 条目，回到默认演员路由。正在进行的生成沿用开始时的路由，下一次生成/该角色入戏时用新模型。
- **其他字段**：弹窗只收集常用字段；外貌、恐惧、秘密、关系、聚光权重等仍可点角色行打开 `characters.json` 编辑（既有保存校验不变）。

### 32.2 实现

- `llama_ccp/web.py`：
  - `project_detail.models` 新增 `providers`（`name/label/model/mode`）、`utility_configured`；原有 `routing` 已含 `actors`。资源管理器无需额外请求即可渲染模型选项，切换后直接回填 `detail` 与 `models`。
  - `create_character(pid, payload)`（`POST /api/projects/<pid>/characters`）：角色名 1–24 字符、去首尾空白、禁止 `| [ ]` 与换行/制表符；角色定位必填 ≤120；可选文本字段 ≤4000 字符；重名/非法字段/未知模型路由返回 400；先校验再写，若写演员路由失败会回滚 `characters.json`；返回 `detail`、`models`、`library`、`message`。
  - `set_character_actor_model(pid, payload)`（`POST /api/projects/<pid>/characters/actor-model`，`{name, route}`）：校验角色存在与路由在 `primary / utility / 已配置 providers` 集合内；`route=""` 清除显式绑定；复用 `save_models`（完整 `load_settings` 校验 + engine 失效 + 下一轮生效），不影响导演/旁白/关系评估等其它路由；返回 `detail`、`models`、`message`、`route/label`。
  - `_actor_route_display` / `_allowed_actor_routes`：统一生成 “本地 · 模型 / 测试云端 · mock-chat / utility（第二本地模型）” 文案与可用路由集合；`engine.route_for("actor", 角色名)` 继续使用既有 `routing.actors` 逻辑。
- `llama_ccp/web/ide/app.js`：资源管理器动作栏 `新建角色`（`person` 图标）、`openCharacterModal()`（弹窗表单 + 即时的演员模型下拉 + 后端错误回显）、`actorModelOptionList(detail)`（跟随默认 / primary / utility(按配置) / providers）、`changeCharacterActorModel(name, select)`（失败回滚选项并 toast、成功后刷新资源管理器/详情/控制台 schema）、命令面板 `角色: 新建角色…`；角色行保留点击打开 `characters.json`，模型下拉阻止事件冒泡。
- `llama_ccp/web/ide/theme.css`：`.cast-item / .cast-model-line / .cast-model-label / .cast-model-select`（紧凑的 22px 下拉，适配资源管理器宽度，禁用态与 hover/focus 态）。
- 版本 `0.6.3`（desktop/package.json、installer iss、测试断言）。

### 32.3 实测与测试

- **HTTP/引擎测试（新增 `tests/test_cast_models.py` 3 项，总 99 项全通过）**：
  - `test_explorer_payload_and_create_character_with_actor_model`：PUT 添加 `cloud_a` → GET 详情含 providers；POST 新建「陆遥」并选 `cloud_a` → 角色追加到 `characters.json`、`routing.actors.陆遥=cloud_a`、关系自动扩为 10 对、`route_for("actor","陆遥")=="cloud_a"`、模型中心 `characters` 含陆遥；不选模型新建「阿澜」→ 跟随默认且不写 actors；重名/空名/空定位/超长名/非法符号/未知路由/非字符串字段均 400，且失败后 `characters.json` 与 `settings.json` 字节不变。
  - `test_set_character_actor_model_and_clear`：创建 → 选 `primary` → 选 `cloud_a` → 清空回默认；每步校验 `routing.actors`、磁盘 settings、`route_for`；清空后其它 routing 键（director/actor/narrator/description/summary/relations）与 provider 配置不变；未知角色/未知路由/缺角色名均 400 且设置不变。
  - `test_cast_models_ui_assets_and_version`：前端交互函数/下拉类/入口文案、后端路由/方法/详情字段、版本 0.6.3。
- **UI E2E（Edge headless 8781，临时工作区；预置云端 routing provider `cloud_a` = 测试云端 · mock-chat）**：
  - 初始 4 个角色下方均有演员模型下拉，值均为“跟随默认 · 本地 · llama31-8b”，选项 3 个（跟随默认 / 本地 / 测试云端 · mock-chat）；`vscode-56-explorer-actor-models.png`。
  - 点“新建角色” → 弹窗填「陆遥 / 港务厅气象观测员 / 女 / 27岁 / 性格 / 目标 / 说话风格」，演员模型选 `测试云端 · mock-chat` → 创建成功 toast `已创建角色「陆遥」，演员模型：测试云端 · mock-chat；可在资源管理器角色下方随时更换`；新角色行出现，下拉自动选中“测试云端 · mock-chat”，`routing.actors={"陆遥":"cloud_a"}`，关系 10 对；`vscode-57-new-character-modal.png`、`vscode-58-character-created-cloud-actor.png`。
  - 直接在资源管理器把「陆遥」改为 `本地 · llama31-8b` → `actors={"陆遥":"primary"}`；再改回“跟随默认” → `actors={}`，下拉显示“跟随默认 · 本地 · llama31-8b”。
  - 新建「阿澜 / 渡鸦社信使」保持“跟随默认” → 角色 6 个、关系 15 对、`actors` 仍为空，阿澜下拉显示跟随默认；模型中心已不再显示角色演员模型列表（v0.6.5 移除）；浏览器异常 0；`vscode-59-explorer-actor-models-updated.png`。
- **边界**：① 新建弹窗提交后角色即写入；尚未提供角色删除/改名/可视化编辑全部字段（角色行点击可编辑 `characters.json`）；② 新角色关系对初始值为 0，需后续生成/关系图/控制台调整；③ 演员模型必须来自 `primary`、`utility` 或已配置的云端接口；未配置 utility 时下拉不显示该项；④ 在角色创建时选模型走 `actor_model` 字段，切换时走 `actor-model` 端点，两者都落到同一个 `settings.routing.actors`；⑤ 若之后在模型中心删除某 provider，既有代码会把使用它的 `routing.actors` 回落到 `primary`（沿用既有逻辑）；⑥ 角色演员模型只保留资源管理器入口（v0.6.5 起模型中心列表已删除）。
## 33. v0.6.4：每个作品的人名缩写表规则（速记表）+ 控制台人名简写

### 33.1 使用方式与行为

- **每个作品自动创建人名缩写表规则**：
  - `shorthand.json`（速记表）新增 `name_abbreviations` 块：`rule`（规则原文）、`source: "shorthand.json"`、`table`（`code / name / role / initial`）、`by_code`、`by_name`；原 `roster` / `code_by_name` 保持兼容。
  - `settings.json` 新增 `shorthand` 块（每个作品的设定里）：`name_abbreviation_rule`（规则）、`name_abbreviation_source: "shorthand.json"`、`use_name_abbreviations_in_console: true`。打开设定文件即可看到；`ls settings.shorthand` / `get settings.shorthand.name_abbreviation_rule` 可读。
  - 规则：**姓名拼音首字母；首字母冲突顺延到下一个未用字母；26 个单字母用完后用 AA、AB、AC…；已有角色代号保持稳定**。当前示例：`L = 林雾、S = 沈砚、G = 顾潮、B = 白鹭`；新建「陆遥」→ 自动得到 `M`（L 已被占）。
  - 覆盖：老项目（缺 `shorthand.json` 或缺 `settings.shorthand`）在服务器启动/项目注册时自动补齐；新建、克隆、导入项目自动拥有；新建角色后立即同步速记表、缩写表和 `relations.json` 关系对；重命名/编辑角色定位后速记表角色描述同步。
- **速记表页面**顶部显示 **“人名缩写表规则（N）”** 卡片：规则原文、`控制台人名：使用简写（L / S / G / B） · 例：set character L role 领航员，set relation L S tension 72`、下方 `L 林雾 / S 沈砚 / …` 对照；当控制台关闭缩写时显示“控制台人名：使用全名（settings.shorthand.use_name_abbreviations_in_console = false…）”。
- **控制台默认用简写**（`use_name_abbreviations_in_console: true`）：
  - `quick`：`角色：L 林雾[0]、S 沈砚[1]、G 顾潮[2]、B 白鹭[3]  ·  set character L role 领航员`、`关系：L↔S[0]…  ·  set relation L S tension 72`、`更多：… ls characters[L] …`。
  - `ls characters`：首行 `人名缩写表：L = 林雾 · S = 沈砚 · G = 顾潮 · B = 白鹭`；每行 `L 林雾 · 钟表行会学徒… → set character L <字段> <值>`；用法 `set character L role 领航员；也可 set characters[L].role`。
  - `ls characters[L]` / `ls characters[林雾]` / `ls characters.L` / `ls character L`：`人名缩写：L = 林雾（人名缩写表规则见速记表 / settings.shorthand）`，字段列表，用法 `set character L <字段> <值>`、`set characters[L].<字段> <值>`。
  - `get character L` / `get character 林雾` → `characters[L]（林雾） = {…}`；`get characters[L].role` → `characters[L].role（林雾） = 钟表行会学徒…`。全名仍可输入；数字索引（`characters[0].role`）仍可用。
  - `set character L role 领航员` → `已保存 characters[L].role（林雾） = "领航员" → characters.json（原 …）`，并追加 `人名缩写表已随角色同步（速记表 / settings.shorthand）。`
  - `ls relations`：`L↔S 林雾↔沈砚 · 信任 -15 / 好感 25 / 张力 65 → set relation L S tension 72`；`ls relations[L|S]` / `[林雾|沈砚]` / `relation L S` 显示 `人名缩写：L ↔ S = 林雾 ↔ 沈砚` 与字段；`set relation L S tension 72` → `已保存 relations.pairs[L|S].tension（林雾↔沈砚） = 72 → relations.json（原 65）`；A/B 支持缩写或全名、顺序可反（自动按角色表顺序规范为 `L|S`）；保存后 state 关系同步。
  - **Tab / schema 动态补全**按简写：`characters[L].role`、`characters.L.role`、`characters[L].name`、`relations.pairs[L|S].tension`、`relations.pairs.L|S.tension` 等；启用时不再列出 `characters[0]`/全名路径（但输入仍接受）；`get characters[L` + Tab → `get characters[L]` 并列出候选；新建「陆遥」后 schema 立即含 `characters[M].role`、`relations.pairs[L|M].tension`，`get characters[M` + Tab → `get characters[M]`。
  - 错误提示：`get character 不存在` → `找不到「不存在」；可用：L 林雾、S 沈砚、G 顾潮、B 白鹭（见速记表人名缩写表）`；`get characters[不存在].role` → `可用：[L 林雾]…`；关系 `找不到「L|不存在」…`；参数不足给用法（`用法：set character <角色名> <字段> <值>（可写速记表缩写，如 set character L role 领航员；全名也可）`）。
  - `help` 末尾动态追加：`当前项目人名缩写表：L=林雾、S=沈砚、G=顾潮、B=白鹭（来源：速记表 shorthand.json；规则同步在 settings.shorthand）`；控制台欢迎语第二行改为 `角色/关系人名用速记表缩写（先 ls characters），如 set character L role 领航员`。
- **关闭/恢复**：`set settings.shorthand.use_name_abbreviations_in_console false` → `quick`/`ls`/`schema` 回到全名/数字展示（输入仍接受 `L` 等代号，输出用全名）；`ls settings.shorthand` 仍显示规则；设回 `true` 恢复缩写展示。校验：`name_abbreviation_rule` 非空字符串、`name_abbreviation_source` 必须为 `shorthand.json`、`use_name_abbreviations_in_console` 必须布尔值；非法值被设定保存校验拒绝且不改文件。

### 33.2 实现要点

- `llama_ccp/config.py`：`SHORTHAND_NAME_ABBREVIATION_RULE` / `SHORTHAND_NAME_ABBREVIATION_SOURCE` 常量；`DEFAULT_SETTINGS["shorthand"]`；`load_settings` 校验 shorthand 三项。
- `llama_ccp/shorthand.py`：`name_abbreviation_block(roster)` 生成规则/表/双向映射；`_fresh_ledger`、`ensure_shorthand`、`ledger_for_api` 始终带 `name_abbreviations`；旧 ledger 在打开时补上。
- `llama_ccp/web.py`：
  - `_abbreviation_rule_defaults` / `_write_name_abbreviation_rule`（幂等写入 `settings.shorthand`）/ `_migrate_project_abbreviations`（启动全新/新注册项目迁移）/ `_ensure_name_abbreviation_table`（控制台/详情/速记/新建角色时同步）；`refresh_registry` 对新项目调用迁移。
  - `project_detail.name_abbreviations`（rule/source/table/by_code/by_name/console_uses_abbreviations）；`shorthand_payload` 增 `console_uses_abbreviations`；`create_character` 现在同时持久化 `relations.json` 新角色的零值关系对（C(n,2) 行）并同步速记表/缩写表（失败回滚 characters/relations）。
  - 控制台：`_console_name_context`、`_console_character_name`、`_console_pair_token`、`_console_relation_names`、`_console_list_label`、`_console_normalize_tokens`（输入缩写/全名→内部全名；展示→缩写；关闭时展示全名）、`_console_display_target`、`_console_target_annotation`；重写 `_console_quick_lines` / `_console_ls_lines` 及 `get` / `set` / `console_schema` / `help` 的缩写分支；`console.py` 的 `_list_index` / `resolve_path` / `set_path` 增加 `display` 回调（错误列表显示 `[L 林雾]` / `[L|S 林雾↔沈砚]`），`HELP_LINES` 更新示例与说明。
- `llama_ccp/web/ide/app.js`：速记表卡片 `人名缩写表规则`（`name_abbreviations` / `console_uses_abbreviations` / `.sh-abbrev-rule` / `.sh-abbrev-console`）；欢迎语提示缩写；新建角色成功与 console set 刷新时清空 `IDE.shorthand.data` 缓存，速记表自动重拉（实测新角色自动出现 `M`）；`.sh-abbrev-*` 样式。
- 版本 `0.6.4`（desktop/package.json、installer iss、测试断言）。

### 33.3 测试与实测

- **新增 `tests/test_name_abbreviations.py` 5 项，总 104 项全通过**：
  1. `test_every_project_gets_abbreviation_table_and_settings_rule_on_startup`：模拟老项目（删除 shorthand.json / settings.shorthand）→ 启动后 settings 与 shorthand 自动补齐规则/表；详情/API/UI 文案一致；新建项目自动拥有；新建「陆遥」→ `M`、relations.json 新增 L/陆遥 零值对、`quick`/`ls relations`/`get relation L M`/`set relation L M tension 72`/schema `characters[M]` & `relations.pairs[L|M]` 全部通过。
  2. `test_console_uses_shorthand_names_by_default`：quick / ls / get / set / 全名与编码互认 / 反向关系对规范化 / Tab schema / 错误提示 / 设置规则提示 / `ls settings.generation` 无回归。
  3. `test_toggle_console_abbreviations_off_and_on`：关闭→全名展示与 schema、代号仍可输入；非法布尔值被拒；重新开启→缩写恢复；`ls settings.shorthand`、`get settings.shorthand.name_abbreviation_rule`。
  4. `test_settings_validation`：shorthand 缺失合并默认；非法 rule/source/console 值均 ConfigError 且提示对应字段。
  5. `test_ui_assets_and_docs`：速记表卡片/欢迎语/CSS/后端函数/常量/版本 0.6.4 审计。
  - 既有 `tests/test_console.py` 的 8 项旧回归测试在 fixture 中显式关闭控制台缩写展示（`use_name_abbreviations_in_console=false`），继续覆盖全名输出；编码输入/迁移由新测试覆盖。其余 99 项全部无回归。
- **UI E2E（Edge headless 8781，临时工作区）**：启动后速记表顶部 `人名缩写表规则（4）`、规则原文、`控制台人名：使用简写（L / S / G / B）` 与对照；控制台欢迎/quick 使用 `角色：L 林雾[0]…` 与 `set relation L S tension 72`；schema=266 路径（启用缩写时无 `characters[0]`）、含 `characters[L].role` / `relations.pairs[L|S].tension`；`ls characters` 头部 `人名缩写表：L = 林雾…`；`get character L`→`characters[L]（林雾）`；`get characters[L` + Tab→`get characters[L]` 并列出候选；`set relation L S tension 72`→`（原 65）`且 `IDE.detail.relations` 同步 72；资源管理器新建「陆遥」后速记表自动刷新为 `人名缩写表规则（5）`、`控制台人名：使用简写（L / S / G / B / M）`、`M 陆遥`，`IDE.shorthand.data` 自动重拉；控制台自动含 `M 陆遥[4]`、`get characters[M` + Tab→`get characters[M]`、`ls relations[L|M]` 显示 `人名缩写：L ↔ M = 林雾 ↔ 陆遥`；关闭开关 quick 回全名、重新开启回缩写；浏览器异常 0。截图 `logs/vscode-62-shorthand-abbreviation-rule.png`、`vscode-63-console-abbreviations.png`、`vscode-64-console-ls-characters-abbrev.png`、`vscode-65-shorthand-new-character-code.png`、`vscode-66-console-new-character-abbreviation.png`。
- **边界**：① 缩写由规则自动生成并保持既有代号稳定；尚未做“手动改某个角色代号”的 UI（角色重名/大量冲突时按顺延规则自动处理）；② 控制台关闭缩写只影响展示与补全，输入仍接受代号/全名/数字索引；③ `relations_short.md` 的 `[人物]` 行仍只读，缩写表在 `shorthand.json` + `settings.shorthand` + 速记表卡片查看；④ 修改 `characters.json` 直接改角色名仍走设定校验，速记表会在下次控制台/速记刷新时同步；⑤ 旧项目首次打开时会自动写入 `settings.shorthand`（不覆盖已有关联设置）。
## 34. v0.6.5：删除模型中心的角色演员模型列表

### 34.1 改动

- **模型中心主面板**：移除 `角色演员模型（留空则跟随“角色演员（默认）”）` 标题与整块角色下拉列表（`#model-actor-*`）；模型分工只保留 7 个环节路由：导演构思、角色演员（默认）、旁白正文、人物关系评估、前情摘要、角色描写、3DGS 检查模型。
- **保存模型分工不再覆盖角色演员模型**：`saveModelsRouting()` 不再从已删除的 `#model-actor-*` 重建 `actors`；改为 `routing.actors = { ...((data.routing || {}).actors || {}) }`，只更新环节路由。已验证在资源管理器给「沈砚」选定 `测试云端 · mock-chat` 后，模型中心把“旁白正文”改为云端并保存：`routing.narrator=cloud_a`、`routing.actors={"沈砚":"cloud_a"}` 均保留，资源管理器下拉仍显示“测试云端 · mock-chat”。
- **模型中心侧栏**：删除 `角色单独指定：林雾 → …` 摘要列表；保留“当前模型分工”的 7 个环节与 `角色演员（默认）`；`已改派环节` 统计仍排除 `actors`（不把角色演员算进环节数）。
- **文案与入口指引**：模型中心副标题、模型分工副标题、路由区提示、保存 toast、侧栏提示、添加接口 toast 均改为说明——角色演员模型在 **资源管理器「角色与素材」每个角色下方** 逐个挑选或跟随默认；模型中心只保留“角色演员（默认）”；路由区明确提示 `保存本页不会改动已设置的角色演员模型`。
- **保留的功能**：资源管理器每个角色下方的演员模型下拉；新建角色随人物创建演员模型（`POST /api/projects/<pid>/characters`、`POST /api/projects/<pid>/characters/actor-model`）；`settings.routing.actors` 的数据/校验/路由解析；模型中心“角色演员（默认）”环节；添加/编辑/删除云端接口（删除 provider 时仍会把引用它的环节与角色路由回落 `primary`）；角色描写、模型下载、嵌入模型等其他模型中心功能全部保留。
- 清理前端 `IDE.modelsCenter.actorsDraft` 状态与所有读写（`actorsDraft` / `model-actor-` 已无引用）；后端 API 返回的 `models.characters` / `models.routing.actors` 保留兼容，不再在模型中心渲染成列表。

### 34.2 实测与测试

- **104 项测试全通过**：`tests/test_cast_models.py` 更新 UI 资产审计（断言 `actorsDraft` / `model-actor-` / `角色单独指定：` / `角色演员模型（留空则跟随` 等已不存在；断言保留 `routing.actors` 的代码存在），并新增 HTTP 保存验证：给「陆遥」绑定 `cloud_a` 后保存模型中心环节路由（director→cloud_a）→ `routing.actors` 仍为 `{"陆遥":"cloud_a"}`、`route_for("actor","陆遥")=="cloud_a"`；随后再验证清空/恢复逻辑无回归。
- **UI E2E（Edge headless 8781，临时工作区，预置 cloud_a）**：
  - 资源管理器把「沈砚」演员模型选为 `测试云端 · mock-chat` → `routing.actors={"沈砚":"cloud_a"}`；
  - 打开模型中心：`#model-actor-*` 数量 **0**，路由下拉仅 7 个 `model-route-{director,actor,narrator,relations,summary,description,inspector}`；无 `角色演员模型（留空则跟随` / `角色单独指定：` 文案；显示 `角色演员模型已移到资源管理器…` 与 `保存本页不会改动已设置的角色演员模型`；侧栏只列 7 个环节 + 角色演员（默认），提示指向资源管理器；截图 `logs/vscode-69-model-center-no-actor-list.png`、`logs/vscode-71-model-center-routing-section.png`。
  - 将 `旁白正文` 改为 `测试云端 · mock-chat` → 点“保存模型分工” → toast `模型分工已保存：下一次生成按新路由调用对应模型；角色演员模型仍按资源管理器设置`；`IDE.detail` 与 `/models` API 均为 `narrator=cloud_a`、`actors={"沈砚":"cloud_a"}`；模型中心仍无 actor 下拉；截图 `logs/vscode-70-model-center-routing-saved.png`。
  - 回到资源管理器：「沈砚」下拉仍为“测试云端 · mock-chat”；改回“跟随默认” → `actors={}`，而模型中心的 `narrator=cloud_a` 保持不变；浏览器异常 0。
- **安装版 v0.6.5（构建后只读验证）**：模型中心打开后 `#model-actor-*` 为 0、路由下拉仅 7 个环节、无角色演员列表/侧栏摘要，显示新指引；`models.routing.actors` 数据保留（当前为空）；runtime 仍 idle；40 个作品文件与 2 个本地模型保留；截图 `logs/vscode-72-installed-model-center-no-actor-list.png`；详见第 17 节。

### 34.3 边界

- 角色演员模型现在**只有一个 UI 入口**：资源管理器 → 角色与素材 → 每个角色下方下拉；模型中心“角色演员（默认）”仍用于未单独指定的角色。
- 已存在的 `routing.actors` 不迁移、不删除；保存模型分工/编辑接口时保留；仅删除对应 provider 时按既有逻辑回落 `primary`。
- `models.characters` / `routing.actors` 仍在后端 API 与项目详情中存在（控制台缩写、角色创建、设定校验、路由解析依赖），只是模型中心不再渲染角色演员列表。
## 11. 代码结构

| 路径 | 作用 |
|---|---|
| `novel.py` | CLI 入口 |
| `llama_ccp/config.py` | 配置校验、默认设置、`load_relations` |
| `llama_ccp/llm.py` | llama.cpp 客户端：chat/completion、SSE 流式、推理清理、timings/usage 捕获 |
| `llama_ccp/embedding.py` | bge-m3 OpenAI 兼容向量客户端 + 余弦相似度 |
| `llama_ccp/memory.py` | 切块、向量库持久化、余弦检索、见证者/章节过滤 |
| `llama_ccp/rng.py` | 事件/结局/出镜/分支骰，支持手动点数与记录 |
| `llama_ccp/prompts.py` | 导演、演员（含长期记忆段）、旁白、摘要、角色描写、关系评估提示词 |
| `llama_ccp/engine.py` | 一轮编排、手控骰子、流式事件、计时、关系更新、自动入库、角色记忆检索、导出与归档 |
| `llama_ccp/server.py` | 自动启动/复用/关闭生成 llama-server 与 bge-m3 embedding server（参考 Alice 桌宠的本地 llama.cpp 经验） |
| `llama_ccp/cli.py` | 子命令与交互式 REPL（含 `--stream`、`--dice`、`ui`、`memory`、`report`） |
| `llama_ccp/console.py` + `web.py` console_exec | v0.6.0 应用内控制台（白名单命令、get/set 校验写入、generate/run；v0.6.1 加 quick/ls/别名/具名路径/动态 schema） |
| `tests/test_console.py` | 控制台 8 项测试（解析/设定保存/生成任务/前端资源/便利性命令/动态 schema/去冗余 UI） |
| `tests/test_cast_models.py` | 角色演员模型 3 项测试（新建角色+选模型 HTTP/落盘/路由、资源管理器切换/清空、UI 资产） |
| `tests/test_name_abbreviations.py` | 人名缩写表 5 项测试（启动迁移/新项目/新角色同步、控制台缩写与全名互认、开关、settings 校验、UI 资产） |
| `llama_ccp/web.py` + `llama_ccp/web/` | stdlib Web 后端、SSE、多项目注册、设定文件校验保存、`/ide` 静态路由、`/api/shutdown` + 原生 JS/CSS 浏览器版创作台界面 |
| `llama_ccp/web/ide/` | VS Code 风格桌面 IDE 前端（`index.html` / `style.css` / `app.js`，零外部依赖） |
| `desktop/` | Electron 桌面壳源码：`main.js`、`preload.js`、`splash.html`、`build.mjs`、`make_icon.py`、`create_shortcut.ps1`、`assets/` |
| `dist/llama-ccp-win32-arm64/` | 已打包的 Windows ARM64 桌面版便携目录（ARM64 `electron.exe` + `resources/app`，约 310MB） |
| `tools/mock_llama_server.py` | 离线 mock（含 SSE 流式、关系 JSON、向量嵌入） |
| `tools/download_qwen.py` | 可断点续传的多块下载器（本轮 Qwen 下载尝试使用，未完成） |
| `Spinning Mist.lnk` | Windows 桌面快捷方式：v0.4.9 无字母旋雾科技图标，启动 `dist/.../electron.exe resources\app`（推荐入口） |
| `启动 Spinning Mist.bat` + `tools/launch_workbench.py` | 双击启动器（v0.4.9 由 `启动创作台.bat` 改名）：无参数启动桌面版；`--web` 或旧参数进入浏览器版（检测已有实例/占用端口、按需启动本地模型、打开浏览器；关闭控制台释放模型） |
| `tests/test_llama_ccp.py`、`tests/test_new_features.py`、`tests/test_library.py` | 31 项自动化测试（含项目库 API 与桌面 IDE 静态资源测试） |
| `TIME_REPORT.md` | 硬件实测时间、真实生成各阶段耗时、开发时间分布表 |
| `logs/` | 真实运行日志、界面截图、工作日志（开发过程记录） |
