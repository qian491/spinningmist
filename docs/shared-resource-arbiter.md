# 共享资源闸门：多个任务排队，不再抢同一个模型

Spinning Mist 会同时存在很多会调用模型的入口：

- 小说的导演 / 演员 / 旁白 / 独立审查 / 关系评估 / 摘要；
- 短剧工坊的中间剧本、分镜批次（用户可设 1–4 批并发）、单镜重写；
- 日语配音的批量翻译、生图前的提示词翻译；
- 不同作品的后台生成任务。

本机 `llama-server` 默认 `--parallel 1`，只有一个解码槽；嵌入式向量服务同样是 `--parallel 1`。过去两个项目或短剧批次同时发起请求时，会在同一个槽位里互相抢：HTTP 请求排队占着连接、上下文缓存被反复抢占、更慢时出现超时或 503。另有同一项目的章节生成、漫剧写入、配音、渲染共用 `project_locks[pid]`，旧代码在漫画入口遇到生成中会立刻报“小说章节正在生成中”把操作退回去。

## 1. 模型资源闸门（`llama_ccp/resource_arbiter.py`）

`ResourceArbiter` 是一个进程内的按名资源 FIFO 闸门：

- `configure(name, capacity, label)` 注册资源与槽位数；
- `acquire(name, owner, label, timeout=None, on_wait=None)` 得到 `ResourceLease`；
- 所有调用按 ticket 顺序等待；即使 `capacity > 1`，也只在「已占用数 < capacity 且自己排在最前」时获得；
- 等待中有超时/异常路径会自动出队并 `notify_all`，不会留下幽灵排队；
- `ResourceLease.release()` 幂等，`with` 上下文或 `try/finally` 保证模型调用抛错也会放槽；
- `snapshot()` 给 UI/测试输出活跃占用者、持有时长、排队顺序、等待时长。

### 接入模型调用

`NovelEngine._call()` 在真正调用 `client.chat()` 前自动识别真实 endpoint（测试替身和没有 `.base_url`/`.cfg` 的客户端不参与）：

| 客户端 | 资源键 | 容量 | 行为 |
|---|---|---|---|
| 本地 llama-server（`127.0.0.1/localhost/::1`） | `llm:local:<base_url>` | `llm.server.parallel`（默认 1） | 单槽按到达顺序排队；同一远程服务上的不同项目共享同一闸门 |
| OpenAI 兼容云端 API | `llm:api:<base_url>` | 默认 4，可设 `max_concurrency` | 控制并发上限，避免限流/429 |
| 本地向量服务 | `embedding:<base_url>` | 1（服务端固定 `--parallel 1`） | 索引写入与检索共享队列 |
| 外部嵌入 API | `embedding:<base_url>` | 默认 4 | 与云端文本模型同样限流 |

当容量已满时，`NovelEngine` 会给出可读的 `progress`/`_emit` 事件（会进入生成 SSE 与会话日志）：

```text
共享模型闸门：本地模型 · llama31-8b 1/1 在运行，前面 1 个任务；已按 FIFO 排队，轮到后自动继续…
共享向量模型闸门：向量模型 · bge-m3 忙，前面 1 个任务；已按 FIFO 排队，轮到后自动继续…
```

### 可观测接口

`GET /api/resources` 返回：

```json
{
  "resources": [
    {
      "name": "llm:local:http://127.0.0.1:18090/v1",
      "label": "本地模型 · llama31-8b",
      "capacity": 1,
      "active_count": 1,
      "waiting": 1,
      "active": [{"owner": "章节 demo", "label": "章节 demo · director", "held_seconds": 4.2}],
      "queued": [{"ticket": 9, "owner": "小说 demo_b", "label": "小说 demo_b · narrator", "queued_seconds": 1.3}]
    }
  ],
  "active_count": 1,
  "waiting": 1,
  "project_gates": [{"project_id": "demo", "locked": true, "waiting": 1, "active_job": true, "queued_jobs": 0}],
  "auto_runs": []
}
```

左下角状态栏有「闸门 · 空闲 / 1 占用中 / 1 占用 / 1 排队」，每 2.6 秒轻量刷新；自动推进面板里还会展开当前资源、占用者和等待队列。`AutoRunManager.api_payload()` 也会内嵌同一份快照。

## 2. 项目级公平锁（`FairLock`）

Python 标准 `threading.Lock` 不保证唤醒顺序，也容易被一个等待者反复抢到。`FairLock` 保留工作台使用的 `acquire(blocking/timeout)`、`release()`、`locked()` 与 `with` 接口，同时加入 FIFO 等待队列和 `waiting` 计数：

- 章节后台线程可以释放 HTTP 线程获取的项目锁（生成是快照 + 后台 worker 模式），因此采用跨线程释放；
- 等待超时会从队列移除并唤醒下一名；`acquire(blocking=False)` 在没有锁但队列非空时返回 `False`，不插队。

### 同一项目多个重任务争锁

- **短剧工坊 / 配音 / 拆层 / 剪映 / 视频渲染 / 音乐导入**（`_comic_run_locked`、`comic_pipeline`、`comic_dubbing`）不再因为项目在生成章节就直接报错，而是调用公平锁排队；锁释放后按到达顺序运行。
- **小说生成与漫画同时在跑**：若漫画先拿到锁，`start_generation()` 不会把用户的生成请求丢掉，而是把 `GenerationJob` 放进 `job_queues`，由 `_dispatch_queued_generation()` 等待公平锁；拿到后进入原 `_launch_job()` 的快照/隔离生成流程，前端仍通过同一个 `events_url` 接回 SSE。
- **自动推进让路**：自动推进的一轮结束后若检测到 `project_locks[pid].waiting > 0`，会以「资源礼让刹车」暂停，先把项目锁让给等着的漫画/其他操作，用户点「继续」后再放行。

旧的项目生成排队（同一项目最多一个手动排队、归档延后）及跨项目隔离生成逻辑保持；`FairLock` 只改变同一项目后台重任务的相遇方式。

## 3. 回归

- `tests/test_resource_arbiter.py` 5 项：公平锁按到达顺序唤醒；单槽 FIFO、容量、排队快照、超时出队、异常释放；`NovelEngine._call` 在单槽本地配置下把第二个任务挡在槽外并发出排队进度；嵌入服务用同样方式排队；短剧脚本在小说生成占用项目时不报错，等生成结束后继续完成。
- `tests/test_auto_run.py` 中还包括：自动推进的排队生成在项目锁被其他任务占用时保持 `waiting`，释放后按队列启动而不是丢失。
- 全量回归 224 项；真实无头浏览器验收时状态栏显示「闸门 · 空闲」，`/api/resources` 可读。
