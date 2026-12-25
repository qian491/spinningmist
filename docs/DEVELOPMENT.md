# 开发、测试与构建

## 模块地图

| 路径 | 职责 |
|---|---|
| `源代码/novel.py` | 命令入口；加载 `llama_ccp.cli` |
| `llama_ccp/config.py` | 项目/世界/角色卡加载与校验；单角色卡读写与索引；默认设置 |
| `llama_ccp/engine.py` | 回合生成、导演选角、演员/旁白/关系/摘要流程与持久化 |
| `llama_ccp/prompts.py` | 导演/角色/旁白/摘要等消息模板，包含选角表要求 |
| `llama_ccp/staging.py` | 人物出场顺序表的解析、校验、归一化、回退与 Markdown 展示 |
| `llama_ccp/server.py` | 本地 `llama-server` 按需启动、路径解析、随附引擎回退 |
| `llama_ccp/web.py` | HTTP API、SSE、项目库归档/恢复/永久删除、模型中心、静态界面 |
| `llama_ccp/web/ide/` | 原生 JS/CSS 工作台（`app.js` / `style.css` / `theme.css` / `index.html`） |
| `llama_ccp/llm.py`、`embedding.py` | OpenAI 兼容客户端、流式输出、连接检测 |
| `llama_ccp/model_hub.py`、`model_scan.py` | 云端预设/小模型下载与扫描 |
| `llama_ccp/rng.py` | 可复现随机、事件/结局抽取、加权选角回退、分叉随机流 |
| `llama_ccp/memory.py`、`shorthand.py`、`terrain*.py` | 长期记忆、缩写表、3DGS 地形 |
| `llama_ccp/concurrent.py`、`cli.py`、`console.py` | 并发合并、CLI、控制台命令 |
| `desktop/main.js`、`splash.html` | Electron 启动壳、启动界面与后端进程管理 |
| `desktop/build.mjs` | 从已安装 Electron 复制/打包桌面壳，不联网下载 |
| `installer/llama-ccp.iss` | Inno Setup 6 安装脚本；版本号在此与 `desktop/package.json` 同步 |
| `engine/cpu/` | 随附 Windows ARM64 llama.cpp CPU 推理引擎（`llama-server.exe` 与 DLL） |

### 关键数据流

1. `WorkbenchServer` 扫描 `projects/`；无项目也允许启动，首个项目通过模板创建。
2. `NovelEngine._plan_options` 对 New chapter 调导演（allow_cast_selection）：prompt 给出全部候选人物，要求先输出【人物出场顺序表】再给【剧情走向】。
3. `staging.parse_cast_selection` 只接受合法名单（候选内、唯一、`1..actors_per_round`、含事件点名角色），`parse_options` 只从表后的走向段解析。缺表/非法表回退原加权骰选，`appearance_order.source` 记录来源。
4. 演员按最终名单顺序逐个调用；`record["appearance_order"]` 与 `record["cast"]` 同步保存。分叉不重新选角。
5. `project_detail` 输出 `appearance_orders` 和 `appearance_order_md`；旧记录由 `project_appearance_orders` 回填 `legacy`；前端 `appearanceTableElement` 在欢迎页、创作控制、章节页复用。

### 便携运行要点

- `server.resolve_engine_path(value, project_dir)`：先解析配置路径，找不到就用 `bundled_engine_path()`，依次查 `engine/cpu/llama-server.exe`、`engine/llama-server.exe`。源码根为 `llama_ccp` 的父目录，PyInstaller 冻结时为 `sys.executable` 的目录（安装版 `backend/`）。
- `templates/blank/settings.json` 与 `DEFAULT_SETTINGS` 的引擎默认是 `../../engine/cpu/llama-server.exe`。仅**模板**改成了小模型（Qwen2.5 0.5B / BGE Small）和 4K/512 上下文；`DEFAULT_SETTINGS` 保留旧模型与 8K 上下文，兼容缺字段的旧项目。
- `apply_scanned_model` 成功后会把失效 `engine_path` 修成随附引擎实际路径。
- 打包必须把 `engine/cpu/` 放在 `backend/engine/cpu/`（安装版）而不是只放进 PyInstaller 的临时解包目录；它靠可执行文件旁的目录查找。

## 测试

```powershell
cd 源代码
python -X utf8 -m unittest discover -s tests -v
```

当前共 **131 项**，全部通过。重点测试文件：

- `test_llama_ccp.py`：随机、回合流程、隔离、摘要、CLI/mock；旧输出没有选角表时回退。
- `test_appearance_order.py`：导演选角表解析、候选过滤、演员顺序与分叉。
- `test_single_character_cards.py`：每角色一份 `character.json`、迁移、热更新、原子保存。
- `test_permanent_delete.py`：普通/归档永久删除、确认标题、忙碌保护、沙盒/元数据清理与 UI。
- `test_portable_engine.py`：随附引擎存在性、相对默认、旧路径回退、无模型引导、下载预设对齐。
- `test_lazy_models.py`、`test_model_hub.py`、`test_cast_models.py`：按需模型、下载、云端 API、角色演员路由。
- 其余：`test_chapter_fork.py`、`test_new_features.py`、`test_shorthand.py`、`test_terrain.py`、`test_library.py`、`test_scan_rename.py`、`test_concurrent.py`、`test_import_text.py`、`test_name_abbreviations.py`、`test_console.py` 等。

运行测试不需要真实模型或联网（模型客户端用 Fake/mock；下载器用本地 Range 测试服务）。

## 桌面壳构建（Windows ARM64）

依赖本机已有的 ARM64 Electron 运行时、Node.js、PyInstaller、Inno Setup 6。源码不包含 `dist/`，也不包含大型 GGUF 或用户项目。

1. **桌面壳**

   ```powershell
   cd 源代码
   node desktop\build.mjs
   ```

   脚本复制本机 Electron 运行时并装好 `resources/app`，产物默认 `dist\llama-ccp-win32-arm64\`。可用 `ELECTRON_DIST` 指向 Electron 的 dist 目录。图标使用 `desktop/assets/` 内已提交资产；需要重生成才跑 `python desktop\make_icon.py`。`start-desktop.cmd` / `启动 Spinning Mist.bat` 为源码启动脚本（需先构建 dist 或安装版）。

2. **后端单文件（PyInstaller）**

   ```powershell
   python -m PyInstaller --noconfirm --clean --onefile --name llama-ccp-backend `
     --paths=. `
     --add-data "llama_ccp\web;llama_ccp\web" `
     --add-data "templates;templates" `
     --add-data "examples\mist_harbor;examples\mist_harbor" `
     novel.py
   ```

   产物 `build\backend-exe\llama-ccp-backend.exe`。运行新 exe 的目录必须是 ASCII 路径（PyInstaller onefile 在含中文 cwd 下可能报临时目录创建失败）；安装版位于 `%LOCALAPPDATA%\Programs\llama-ccp\backend\`，所以正常。

3. **安装器 staging**

   在 `源代码/` 下创建 `build/installer-stage/`，布局：

   ```text
   build/installer-stage/
   ├─ runtime/                         Electron 运行时（含 resources/app 的最新 main.js、splash、app 静态文件）
   ├─ backend/                         llama-ccp-backend.exe、llama_ccp 源码、templates、engine/cpu、tools 等
   │  ├─ engine/cpu/                   ← 必须包含 llama-server.exe 与所有 DLL
   │  ├─ models/README.txt             ← 只放说明，不放 GGUF
   │  └─ projects/.library_meta.json   ← 仅空元数据，不放私人项目
   └─ llama-ccp.ico
   ```

   注意安装脚本会 `Excludes: "projects\*"` 复制 `backend\*`，再单独 `onlyifdoesntexist` 复制 `backend\projects\*`，升级时不会覆盖已有作品。不要执行会生成旧私有项目的 `create_project` 到 staging。安装版 runtime 的 `resources/app/runtime-config.json` 由安装步骤写入实际 `{app}\backend`。

4. **编译安装器**

   ```powershell
   & "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe" installer\llama-ccp.iss
   ```

   `llama-ccp.iss` 的路径相对脚本（staging 在 `../build/installer-stage`），输出到 `../dist-installer/SpinningMist-Setup-<version>.exe`。版本号改 `installer/llama-ccp.iss` 的 `MyAppVersion`/`VersionInfoVersion` 和 `desktop/package.json`，并更新测试中的版本断言。当前目标版本 **0.6.8**，安装器约140.4MiB，包含引擎、不含 GGUF。

5. **发布前检查**

   - 在隔离目录把安装器静默安装或手动安装到空目录，确认 `backend/engine/cpu/llama-server.exe`、`runtime/resources/app/main.js` 存在；`backend/models` 只有 README；`backend/projects` 没有私人作品或 Key。
   - 不提交 `build/`、`dist/`、`dist-installer/`、`models/`、`logs/`、`projects/`、`.generation-sandboxes/`、`*.gguf`、`*.log`。
   - 用 `git status`、`git diff --cached --stat` 检查变更；运行全部 131 项测试。
   - git tag / GitHub Release 的资产上传见下一节。

## 发布（GitHub）

- 仓库：<https://github.com/qian491/spinningmist>（public）
- 当前版本 tag：`v0.6.8`
- 资产：`SpinningMist-Setup-0.6.8.exe`、`SHA256SUMS.txt`
- 仓库的 `/安装包/*.exe` 被 `.gitignore` 排除，exe 放 GitHub Release，不塞进 Git 历史；SHA256 文本可提交。
- 上传资产前先计算 `Get-FileHash -Algorithm SHA256`，更新 `安装包/SHA256SUMS.txt` 与 README；发布后再确认资产大小和下载链接。

## 已知约束

- 桌面和安装包仅针对 Windows ARM64；普通 x64 Windows 要另行构建 x64 版 Electron/后端/引擎。
- 安装器没有商业代码签名，SmartScreen 可能拦截；新构建的静默安装也需目标机实际验证。
- 本地大模型速度/内存依赖设备；无模型的新环境可以先走云端 API（需用户自己的 Key/额度）。
- 模型下载的实际网络传输依赖镜像可达；可离线把已有 GGUF 放到 `models/` 再扫描。


## 独立审查器扩展（v0.6.8）

- `源代码/llama_ccp/review.py`：解析审查 JSON（支持代码围栏/前后解释，要求布尔 pass），归一化 major/minor 违规，生成退回修改意见，汇总章节审计状态。
- `prompts.build_reviewer_messages`：actor 与 narrator 两种审查提示；审查模型独立于生成模型，不续写。
- `engine._reviewer_route_for`：`routing.reviewer="auto"` 按演员/旁白路由选不同路由；显式路由按配置执行并记录 independent。`engine._run_review` 调 `_call("reviewer")`，`_actor_turn`/`_narrate` 在提交前循环重写，失败抛 EngineError 且不保存。
- `config.DEFAULT_SETTINGS`：routing.reviewer=auto，features.independent_review=true，generation.review_retries=1，llm.max_tokens.reviewer=480。
- 模型中心 `purposes` 与 `models_payload.routing` 暴露 reviewer；前端路由下拉含 auto 选项，章节视图读取 `independent_review` 展示审核记录。
- 新增 `tests/test_independent_review.py` 5 项；test helper 与离线 mock provider 处理 reviewer 请求。当前 **131 项**测试通过。发布版本 0.6.8，新安装包大小 147,245,048 字节，sha `6a3900888759b1c572249fff8d23d83b4d728429f9e056466a3571458e569aa8`。
