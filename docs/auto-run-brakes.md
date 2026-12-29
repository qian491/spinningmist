# 自动推进的刹车点：到点必停，确认才走

“开始自动推进”不是无限连点。`llama_ccp/auto_run.py` 在服务端维护每个项目的一次自动运行；每一轮仍走普通 `start_generation()` 的沙箱生成、三段合并、关系/长期记忆更新与 SSE 事件。

![自动推进到达刹车点，等待确认继续](autorun-brake-v0.11.png)

## 控制项

| 控制 | 默认 | 说明 |
|---|---:|---|
| 最多轮数 `max_rounds` | 3 | 1–50 轮。一轮 = 一次完整的 `step`（新章）或 `step_fork`（章内分叉） |
| 每几轮刹车 `brake_every` | 1 | 0–20。每完成 N 轮自动停到“已到刹车点”，必须点「确认并继续」；0 关闭常规刹车点，但三项硬上限始终有效 |
| 最多新写字数 `max_chars` | 3000 | 50–200000 字。当前轮可能略超额度，但下一轮不会启动；结余与累计字数显示在面板 |
| 最多分钟 `max_minutes` | 30 | 1–1440 分钟，按从启动起的墙钟时间计（跨暂停累计） |
| 出错 | 总是自动刹车 | 某轮抛错后状态变 `error`，不静默重试、不自旋；错误原文保留在 `last_error` 与面板 |

另外两个独立的“保险”：

- **手动踩刹车 / 停止**：任意时刻可按。正在进行的这一轮会完整跑完并保存（不会留半成品）；如果任务还在 `job_queues` 里尚未开始，则立即用 `cancelled` 事件撤回（`WorkbenchServer.cancel_queued_job()`）。
- **资源礼让刹车**：一轮完成后若看到 `project_locks[pid].waiting > 0`（漫画、配音等已经在等这个项目），状态会变 `paused` 并注明资源礼让；确认后才继续。
- 后端重启后自动推进状态不恢复（只在内存中），不会在无人看守时自行继续；项目数据早已逐轮落盘。

## 状态机

```text
idle ──start──▶ running ──完成一轮──┬─达轮次/字数/分钟上限──▶ completed（自动收车）
                           │          ├─brake_every 到点────────▶ paused（常规刹车点）
                           │          ├─手动暂停 / 停止────────▶ braking ──本轮落盘──▶ paused / stopped
                           │          ├─等待其他项目任务────────▶ paused（资源礼让）
                           │          ├─另一任务持有项目锁──────▶ waiting（进项目队列，之后自动接上）
                           │          └─本轮错误──────────────▶ error（出错自动刹车）
                           └─收到暂停/停止：若本轮在排队，立即撤回并进入 paused / stopped
paused ──resume──▶ running（同一个 run_id，计数/累计字数/时间保留）
paused ──stop────▶ stopped
completed / stopped / error ──start（新的 run_id）──▶ running
```

`status=braking` 是“正在刹车”：界面/接口会立刻回应「本轮保存后停车」，但不会把正在输出的半章强行打断。`current_job_id` 记录该轮普通生成任务，`last_action` 保留 `chars_added`、`chars_total`、`target_chars`、`complete` 等当轮摘要。

## UI 与操作

创作控制顶部（待生成标题和状态提示下方、导演指示之前）有「自动推进 · 刹车点」面板，显示：

- 状态徽标、进度条、已完成轮数、新写字数、新章/分叉、已刹车次数；
- 当前刹车原因（黄色 `paused` 提示会解释为什么停下）；
- 最多轮数 / 每几轮刹车 / 最多新写字数 / 最多分钟四个输入；
- 运行中「踩刹车（本轮后暂停）」「停止」；刹车中「改为立即停止」；已刹车「确认并继续」「结束自动推进」；已收车/停止/出错时「开始自动推进」「刷新」；
- 共享模型闸门的实时占用/排队；
- 左下角状态栏的闸门摘要，也可点击跳到自动推进面板。

自动推进沿用启动时的导演指示、手动骰子与人工关系变化（每轮都按同一组约束进入模型提示）。启动后若手动点「生成下一章」，运行中的自动推进会提示先踩刹车；已暂停在刹车点时，可以手动生成一轮，再回来点继续。

## HTTP API

| 方法 | 路径 | 请求体 | 结果 |
|---|---|---|---|
| GET | `/api/projects/<pid>/auto-run` | — | 当前/最近状态、默认值与共享资源快照 |
| POST | `/api/projects/<pid>/auto-run/start` | `max_rounds, brake_every, max_chars, max_minutes, note?, overrides?, relation_overrides?, relation_matrix?` | 启动；返回新状态 |
| POST | `/api/projects/<pid>/auto-run/pause` | `{}` | 运行/等待中 → `braking`；若本轮还在排队则立刻撤回 |
| POST | `/api/projects/<pid>/auto-run/resume` | `{}` | 只接受 `paused`：确认放行，从刹车点继续 |
| POST | `/api/projects/<pid>/auto-run/stop` | `{}` | 运行中 → `braking`（本轮保存后停）；`paused` → 立即 `stopped` |

状态对象字段：`run_id, status, reason, pending_action, config, started_at, updated_at, finished_at, elapsed_seconds, completed_rounds, chars_added, chapters_added, forks_added, brake_count, current_job_id, current_round, last_round, last_action, last_error, active`。`start()` 会拒绝配置越界、重复运行（运行中或 paused）及不存在的项目。

## 验证

`tests/test_auto_run.py` 8 项：

1. 默认值与参数范围/类型校验；
2. 每轮刹车：完成 1 轮 → `paused` → 无后台任务、无锁、没有计时器自行开始；`resume` 才完成第 2 轮；`stop` 后保持停止；
3. 轮次上限 3/3 自动 `completed`；字数 60 额度在第 2 轮超额后自动收车；回拨启动时间验证分钟额度在第下一轮前收车；
4. 生成抛错 → `error` 自动刹车且不重试；
5. 运行中/已刹车状态拒绝重复启动和非法配置；
6. 真实阻塞模型调用时按「暂停」→ `braking`（当前轮完成保存才 `paused`）→ 可继续/停止；
7. 阻塞期间按「停止」→ 完成当前轮 → `stopped`，之后计数/轮数不增长；
8. 另一任务占用项目锁且有等待者时，`resume` 进入 `waiting` 而非丢失，锁释放后按公平队列执行并再次到刹车点。

真实无头 Edge（1480×1040）操作验证：创作控制显示「未启动」→ 设置 2 轮/每 1 轮刹车 → 启动；第一轮后截图显示「已到刹车点 · 等你确认」、按钮为「确认并继续 / 结束自动推进」；确认后第 2 轮触发上限显示「已自动收车」。全程 `JS_ERRORS=[]`、异常 0。截图：[自动推进已到刹车点](autorun-brake-v0.11.png)。
