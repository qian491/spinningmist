# 运行与使用

## 环境

- 桌面安装包：**Windows ARM64**，自带 Electron 运行时与 Python 后端，不需要另装 Python/Node。
- 从源码运行 Web 工作台：Python 3.13，主要用标准库。Windows 11 ARM64 是当前发布目标；其他平台可运行 Web 后端，但桌面打包脚本默认针对 Windows ARM64。
- 本地生成模型为 GGUF，由随附的 `llama-server.exe`（CPU）按需启动；需要足够内存。0.5B 小模型可低配试跑，8B 模型建议 16 GB 内存。

## 使用安装版

1. 运行 `安装包/SpinningMist-Setup-0.6.9.exe`。当前未签名，SmartScreen 提示时选择“更多信息 → 仍要运行”。
2. 安装到 `%LOCALAPPDATA%\Programs\llama-ccp`，可使用桌面或开始菜单快捷方式。
3. 首次打开可能没有项目：在项目库点「新建项目」，选择空白模板；也可以导入 TXT/Markdown/HTML/DOCX。
4. 创建后进入「模型中心」：
   - 本地：在「模型下载」选一个生成模型（推荐先试 Qwen2.5 0.5B，约 469 MB），下载完成后点「设为生成模型」。需要长期记忆时下载并设置一个嵌入模型（如 BGE Small 中文）。应用已带 llama.cpp 引擎，无需另装；下载的模型默认位于 `backend/models/`，与空白模板默认相对路径匹配。
   - 云端：在「云端 API 接口」选择预设或自定义 OpenAI 兼容接口，填写自己的 Base URL / 模型 / API Key，先「测试连接」，再到「模型分工」把导演、演员默认、旁白等环节改到该接口并保存。
5. 回到章节/创作控制写导演指示，点生成（Ctrl+Enter）。第一次本地生成会按需加载模型，CPU 上需要等待。

### 旧电脑迁移与模型路径

- 新项目默认使用相对路径 `../../engine/cpu/llama-server.exe`，从 `projects/<作品>` 解析到安装目录的随附引擎。
- 老项目若仍保存别的电脑的绝对引擎路径，配置不存在时会自动回退到随附引擎；不会改动原项目文件，直到你在模型中心设新模型时会写回实际引擎路径。
- 模型路径必须先在本机存在。扫描会查配置目录、`项目/models`、应用 `models` 和 `LLAMA_CCP_MODEL_DIRS`（多个目录用系统路径分隔符隔开），然后「重新扫描本地模型」。
- 只使用云端时不必下载本地模型；删除所有项目后仍能启动并在项目库新建。

## 从源码运行

```powershell
cd 源代码
python -X utf8 novel.py ui --port 8781 --no-open
```

- 浏览器打开 `http://127.0.0.1:8781/ide`。
- 打开指定作品：`python -X utf8 novel.py ui --port 8781 --no-open --project projects\<作品目录>`。
- 无项目时 UI 也从空白模板创建项目（已修复空库启动）。
- `python -X utf8 novel.py --help` 查看命令行子命令（new/check/describe/run/status/report/memory/export/reset 等）；mock 服务、模型下载等工具在 `tools/`。

### 模型配置（源码或安装版）

`settings.json` 的常用关键项：

```json
{
  "llm": {
    "base_url": "http://127.0.0.1:18090/v1",
    "model": "qwen25-05b",
    "mode": "chat",
    "auto_start": true,
    "engine_path": "../../engine/cpu/llama-server.exe",
    "model_path": "../../models/qwen2.5-0.5b-instruct-q4_k_m.gguf",
    "server": {"ctx_size": 4096, "threads": 8, "parallel": 1}
  },
  "embedding": {
    "enabled": true,
    "base_url": "http://127.0.0.1:18092/v1",
    "model": "bge-small-zh-v15",
    "engine_path": "../../engine/cpu/llama-server.exe",
    "model_path": "../../models/bge-small-zh-v1.5-q8_0.gguf",
    "ctx_size": 512,
    "pooling": "cls"
  }
}
```

优先通过模型中心修改，避免手工写错。`auto_start=true` 只表示允许应用按需拉起本地服务，不代表启动应用就加载。路由 `routing` 的值 `primary` 使用本地引擎，其它值使用已保存的云端接口名；`routing.actors` 可按角色覆盖默认演员。

## 模型中心操作速查

- **重新扫描本地模型**：重新读取磁盘，列出可用 GGUF；未下载时显示 0 个，不报错。
- **设为生成模型 / 设为向量模型**：把扫描到的文件路径写入该项目设置、自动启用按需启动并选择合理上下文；如果记录的引擎路径失效，会改为实际随附引擎。
- **启动 / 停止本地模型**：手动启动，查看进度与错误；停止只结束本应用启动的模型进程，生成期间拒绝停止。
- **模型下载**：查看 7 个预设（3 个生成、4 个嵌入），下载可断点续传并校验文件；下载完成后可用「设为…」切换。
- **云端 API**：连接测试会发一条极短请求；API Key 只保存在本机项目设置或环境变量，界面不回显。
- **模型分工**：可分别指定导演、旁白、关系、摘要、描写等；角色演员在资源管理器每个角色下方单独配置。

## 创作控制与人物出场顺序表

- 创作控制里显示当前章节进度、下一次是开新章还是章内分叉、导演指示、手动骰子、关系变化与生成按钮。
- 生成新章时，导演模型从全部候选角色里选出场名单并排序。界面中「人物出场顺序表」的来源会标为「导演生成」；若模型没输出合法表，会回退骰选并标「骰选回退」。
- 旧章节没有导演表，会按旧章 `cast` 顺序显示「旧章回填」。分叉不改写原表，只续写正文。
- 手动骰子打开时可控制事件类别/事件卡/结局骰/分支点数；分叉时只能指定分支骰，其他沿用本章已固定的抽取。

## 永久删除

- 项目库中普通项目卡片有「删除」，切换到「归档」筛选后归档卡片有「永久删除」。
- 必须完整输入项目标题后确认按钮才可点击；后端再次校验标题。正在生成、排队或有待处理任务的普通项目拒绝删除。
- 删除会立即清除整个目录及元数据/临时沙盒，**不可在应用内恢复**。删除前请自行导出需要保留的正文。归档删除清除 `projects/_archive/<archive_id>`。

## 控制台与快捷键

- 底部控制台支持 `help`、`status`、`projects`、`open`、`get`、`set`、`ls`、`quick`、`generate`、`run`、`export`、`clear` 等；有 28 个中英文别名、Tab 补全与设置校验回显。
- 常用：Ctrl+Enter 生成，Ctrl+N 新建项目，Ctrl+Shift+P 命令面板，Ctrl+Shift+G 创作控制，Ctrl+Shift+` 控制台。以界面提示为准。
- 角色可在控制台用人名缩写操作，例如 `set character L role 领航员`；新建角色自动同步缩写。

## 数据与边界

- 项目在本机 `projects/<目录名>/`；单角色卡 `characters/<名字>/character.json`；旧 `characters.json` 是兼容镜像。
- 章节、设定、关系、记忆向量、时间统计、地形都在项目目录内；归档移动到 `projects/_archive/`。
- `.gitignore` 排除 `models/`、`projects/`、`build/`、`dist/`、日志、缓存与安装包 exe。GitHub 仓库只保留源码、文档、示例与模板；不要提交自己的项目或 API Key。
- 发布仓库里的 `examples/mist_harbor` 是测试用示例，不是用户当前作品。


## 独立审查模型（v0.6.9）

1. 进入「模型中心 → 模型分工」，最下方是「独立审查模型」。默认值「独立审查 · 自动选不同模型」会按当前演员/旁白路由自动选另一个已配置路由；例如演员走 DeepSeek 时用本地主模型审查，演员走本地时用 DeepSeek 审查。
2. 若只有 primary 一个路由，自动模式没有第二个模型可选，本轮审查会跳过并在章节审核里明确显示“未执行（没有独立第二路由）”；请先配置至少一个云端 API（填入自己的 Key）或 utility，再生成。这样不会把同一模型自审伪装成独立审查。
3. 想固定某个审查模型：在「模型分工 → 独立审查模型」选择具体路由后点「保存模型分工」。显式把审查模型设成与演员同一路由时仍会执行复核，但记录标记 `independent=false`，不满足独立性要求。
4. 演员稿被审查模型判 `pass=false`（或有 major 违规）时，界面会显示「未通过独立审查，正在带修改意见重写」；第二次仍不通过，本轮错误并中止且不写入章节/正文。旁白稿同理。
5. 章节页“独立审查 · 全部通过（已审 3 项）”可展开看每位演员和旁白正文用哪个审查路由、审了几稿、前稿怎么违规。旧章节没有 `independent_review` 字段，表示当时还没有这项功能。
6. 可用 `settings.json` 的 `features.independent_review=false` 关闭审核（记录会标 skipped），或 `generation.review_retries=0..3` 调整退回重写次数。
