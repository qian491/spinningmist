# Spinning Mist 的数学结构与动态漫画运动方程

> 软件不只是“按钮集合”，而是一个带约束的状态迁移系统：  
> **生成**给候选状态，**审查/质检**给可行域，**缓存/并发**决定时间，**时间轴与渲染**把状态变成用户看到的画面。  
> 本文先给整体数学结构，再用它定位并修复“动态漫画始终没有动起来”。

## 1. 全局状态与迁移

一个作品在时刻 t 的完整状态写成多元组：

```text
X_t = ( W, K, H, M, V, C, T, R, U )
```

| 符号 | 含义 | 对应程序对象 |
|---|---|---|
| W | 世界规则、文风、项目设置 | `world.json` / `settings.json` |
| K | 角色卡、演员模型、关系图 | `characters` / `relations.json` |
| H | 章节历史与剧情分支树 | `novel.md` / state / forks |
| M | 长期记忆向量、速记账本 | `memory_vectors.json` / `shorthand.json` |
| V | 独立审查意见与可行性 | `review` / `parse_review` |
| C | 剧集、剧本、分镜、图、图层、配音、成片 | `comic/episodes/ep-xxx.json` |
| T | 地形 3DGS 点集 | terrain PLY / preview |
| R | 运行中任务、锁、日志、进度 | jobs / locks / timing |
| U | UI、当前标签页、播放状态 | IDE / gallery / dynamic-comic |

一次操作 a 把状态推进到

```text
X_{t+1} = F(X_t, a_t; θ)
```

其中 θ 是模型、缓存、随机种子、温度、超时等参数。软件选择 a 的目标不是单一“多写点”，而是带硬约束的效用最大化：

```text
max_a   E[ Quality(F(X_t,a)) ]
        − λ_time · Time(a) − λ_money · Money(a) − λ_risk · RetryRisk(a)

s.t.    JSON 可解析、镜头号唯一、关键约束满足可行性审查、预算/上下文不溢出
```

硬约束定义可行域，软目标决定在可行域里选哪个方案。任何“生成了但不可播/不可动画”的结果都只是把成本记到了后面，并没有增加最终效用。

## 2. 各子系统的数学算子

### 2.1 章节、分支与长期记忆

章节是从当前历史 h_t 和用户意图 u 采样的序列：

```text
x_{t+1} ~ p_θ( · | h_t, u, R(q) )
h_{t+1} = Compress(h_t, x_{t+1});   branch b 的分叉树 parent(b) → child
```

记忆检索按相关性取 top-k：

```text
R(q) = topK_{m∈M} [ α · cos(e(q), e(m)) + β · recency(m) + γ · importance(m) ]
```

生成长度、上下文预算、审查输出长度都是可行性边界，而不是事后建议。审查是约束映射：

```text
A_review(X) ∈ { pass=false 的 JSON 对象 } ∪ { pass=true }
```

审查结果不能破坏已知好状态：遇到截断/解析失败时，以 `finish_reason`、预算和重试次数为诊断，回到更小生成问题或保留原状态。

### 2.2 速记关系图

把人物集写成 V，对称关系写成 E_s，有向事件/关系写成 E_d：

```text
G_t = (V, E_s^t, E_d^t)
E_s: (信任 P, 同好 H, 对抗 C)
E_d: (T 信任, D 伤害, K 击杀, R 救助)
```

一轮关系评估只给本轮证据相关的诱导子图 G[O_q]，目标函数是：

```text
min_{A⊆F_q}  Σ_{f∈A} cost(f)
s.t.  coverage(A, q_i) ≥ 1, ∀ 需要评估的候选对 q_i
```

选角摘要用每个角色的 top-k 最小边覆盖去重，给演员“同场诱导图 + 自己的 ego 星”，给旁白纯场景图。这个结构把“给全部 190 对关系塞进 8k context”的不可行问题降为“证明哪个子图足够”。

### 2.3 地形 3DGS

地形是一个三维高斯集合：

```text
G_T = { (μ_i, Σ_i, α_i, c_i, normal_i) }, i=1..N, N≈18,000
```

相机投影：`μ_i' = π(K [R|t] μ_i)`；协方差以局部 Jacobian J 投影：

```text
Σ_i' = J_i R Σ_i Rᵀ J_iᵀ
```

按相机坐标的深度 z>0 从远到近排序 s=0..N−1（z_s ≥ z_{s+1}）。Python
`terrain_render._composite` 用 `np.argsort(-z, kind="stable")`，WebGL 查看器用
`sort((a,b) => z[b]−z[a])`；两者都把远高斯先画、近高斯后画（`over` 的后画者在上），
WebGL 用预乘 alpha 的 `blendFunc(ONE, ONE_MINUS_SRC_ALPHA)`。令 `C_{−1}=C_bg`：

```text
C_s = c_s α_s + (1−α_s) C_{s−1}                      # s: far → near
C   = C_bg Π_{s=0}^{N−1}(1−α_s) + Σ_s c_s α_s Π_{t=s+1}^{N−1}(1−α_t)
```

即按**代码的 far→near 序号**是 `Π_{j>i}`（后来画的更近高斯遮住它）。
若改按 near→far 重新编号 i，才等价于常见 front-to-back 式
`C = Σ_i c_i α_i Π_{j<i}(1−α_j)`。旧文档把“远到近”与 `Π_{j<i}` 放在一起是错的；代码本身一致。

天空/主光/体积雾/bloom/ACES 都是作用在这个可微投影结果上的确定算子。

### 2.4 短剧：从剧本到镜头

剧集 C 的生成链：

```text
章节 → 剧本 scenes → 分镜 shots (id, action, camera, duration, dialogue, image_prompt)
      → 生图候选 C_i = { I_i1..I_i4 } → 选主图 I_i → 拆层 (P_i, A_i) → 配音/字幕 → 成片
```

每个 shot i 的时长在配音后定义：

```text
d_i = round(max(d_i^orig, Σ_j (dur(dialogue_j) + gap_j) + 0.05), 1)
t_i = Σ_{j<i} d_j
```

（审计修正：旧文档和旧代码有 `min(30, …)` 硬上限。台词超过 30 秒时它没有 warning，
会静默压短镜头并把后续行叠到下一镜。现在上限已移除：镜头按完整台词延长；
若所需时长 >30 秒，写入 `episode.dubbing.warnings`，并在配音完成时显示提醒。
回归测试 `test_long_performance_extends_shot_instead_of_truncating_at_30_seconds`。）

时间映射：

```text
τ(t) = i, 若 t_i ≤ t < t_i + d_i;  u_i(t) = (t−t_i)/d_i ∈ [0,1)
```

### 2.5 自动拆层 / 图层空间

主图 I_i 经本地 RMBG（细）与 SegFormer person（粗）得到蒙版。先做面积守卫：

```text
M_R = [p_R > 0.5],   M_P = [p_person > 0.3]
if area(M_R) > max(0.25, 2.8·area(M_P)): M = M_P
else: M = M_R ∪ M_P
```

闭运算、去小连通块、填洞、羽化得到 alpha `a_i(x,y)∈[0,1]`。落盘：

```text
A_i = RGBA(I_i, a_i)                  人物前景
P_i(x) = inpaint(I_i, a_i)             背景板（归一化卷积补 + 柔化）
E = { mist, dust, vignette }           三张 1080×1920 RGBA 氛围层
```

这些层是后面所有“动起来”的**素材**，不是运动本身。只有素材 + 时间变换，才会有动态漫画。

### 2.6 配音、并发与缓存

每句台词 / 旁白是一个作业，单次 Edge TTS 用时 p_j（含重试的实际完成时间记 r_j）。
代码 `_synthesize_many` 用 `asyncio.Semaphore(TTS_MAX_CONCURRENCY)`（默认 M=16，可由
`SPINNINGMIST_TTS_CONCURRENCY` 调整）围住 `one()` 的整个尝试循环，再对所有作业
`asyncio.gather`；因此最多 M 个同时进行，且重试时的 sleep 仍占用并发槽。

```text
N ≤ M:   T_make = max_j r_j
N > M:   T_make ≤ (1/M) Σ_j r_j + (1−1/M)·max_j r_j    # 同构机器的列表调度上界
equal p: N ≤ M → p;   N > M → ceil(N/M)·p
```

（审计修正：旧式 `(Σ p_j)/min(N,M) + tail` 在 N<M 时是平均值而不是最大项，N=16、M=16
时也不等于“最慢一条”；代码的 Semaphore+gather 调度没有这个错误，并已有并发回归测试。）

加入重试次数 r 与第 k 次超时 τ_k，响应时间 T_{attempt}=min(实际时延,τ_k)。单句 sidecache 按 (text,voice,rate,pitch) 的签名做记忆化：

```text
cache hit ⇔ h(text, voice, rate, pitch) = h_cached ∧ audio file valid
```

## 3. 动态漫画：时间演化算子

### 3.1 为什么静态图层永远等于“没动”

若只有图层集合 `{P_i,A_i,E}`，却只按 `frame_i = P_i ⊕ A_i ⊕ E` 显示一次，那是一个**常值映射**：

```text
F(t, x) = F_0(x),   ∂F/∂t = 0
```

不管素材抠得多干净、剪映关键帧写多少字段，只要 Spinning Mist 自己没有按 t 重绘画面，就无法作为“动态漫画”播放。之前图库页只有 `<img class="gallery-preview">`，没有任何时间轴播放器；动态只停留在“导出到剪映的草稿”里。这是第一个结构性缺口。

第二个结构性问题是：运动设计必须满足可见、非退化、可验证三条：

```text
E_i^endpoint = |ln(s_i(1)/s_i(0))| + |tx_i(1)−tx_i(0)| + |ty_i(1)−ty_i(0)|
E_i^endpoint ≥ ε > 0,   ∀i
```

> 上面是 **v1 端点式**（代码中的 `endpoint_energy`），旧 `min_energy=0.09284` 用的就是它：只看背景起止缩放/位移，**不含 θ、sway、演员/气氛层**。v2 当前完整的全通道定义、数值 `summary.min_energy=0.62544` 见 §5.2。

若只有 `KFTypeScaleX` 而 `uniform_scale` 开关仍为 on，渲染器解析的变换可能退化为常量/只作用于一个轴；“有没有写关键帧”不等于“运动算子是非平凡的”。

### 3.2 Spinning Mist 动态漫画的统一模型

对镜头 i 的局部时间 u∈[0,1]，第 k 层 k∈{bg, actors, mist, dust, vignette} 取如下相似变换：

```text
g_{i,k}(u) = ( s_{i,k}(u),  tx_{i,k}(u),  ty_{i,k}(u),  a_{i,k}(u) )
```

对像素坐标（以画布宽高归一化）p=(x,y)∈[0,1]²：

```text
g_{i,k}(p) = s_{i,k}(u) · (p − c) + c + (tx_{i,k}(u), ty_{i,k}(u)),   c=(0.5,0.5)
```

每条轨迹由关键点做分段线性求值；v1 的 `scale/x/y/alpha` 是双端点，v2 升级为
15 点缓动/旋转/呼吸曲线（§5）。JS `dynamicComicEval` 与 Python `interpolate` 对同一组点求值。

镜头画面按 source-over 从底到顶合成 `plan.layer_order = [background, actors, mist, dust, vignette]`。
记 `Over(S,D)=α_S S+(1−α_S)D`（先画的在底，后画的在顶）：

```text
C0 = T_bg(P_i)
C1 = Over(T_actors(A_i), C0)
C2 = Over(T_mist(E_mist), C1)
C3 = Over(T_dust(E_dust), C2)
C_i(t) = Over(T_vignette, C3)
```

JS `drawShotLayers` 与 Python `_composite_frame` 读取同一个 `plan.layer_order`；
Python 用 `Image.paste(layer, mask=alpha)` 实现同样的 source-over。
其中每个 T 使用该层的 `g_{i,k}(u)`；alpha 用 `a_{i,k}(u)`。字幕与配音是 t 的另两个时间函数：

```text
Subtitle(t) = lines_j 中 start_j ≤ t < start_j+dur_j 的 text
Audio(t) = waveform(mix.wav, t);   播放器把 time 与 audio.currentTime 相互校准
```

连续镜头片段因此是：

```text
Shot_i = { (t,g_{i,k}(u_i(t)),Subtitle) | t_i ≤ t < t_i+d_i }, k=五层
```

这不是给静态图贴一个“动态”名字，而是对每个 t 的完整重绘轨迹。

### 3.3 运动策略（从镜头语言到参数）

`camera` 字符串到变换的映射（v1 基线；v2 见 §5.2）：

| camera 关键词 | 背景 scale 起→止 | 人物 scale 起→止 | 背景位移 | 前景位移 |
|---|---:|---:|---:|---:|
| 推近 | 1.04 → 1.16 | 1.00 → 1.06 | 左右交替 ±0.012 | 反方向 ±0.006 |
| 拉远 | 1.16 → 1.05 | 1.06 → 1.00 | ±0.012 | 反方向 |
| 横移 | 1.12 恒定 | 1.03 恒定 | −0.055 → +0.055 | +0.028 → −0.028 |
| 上移 / 下移 | 1.10 | 1.03 | 垂直 ±0.045 | 反向 ±0.018 |
| 俯拍 / 仰拍 | 1.06 → 1.13 | 1.00 → 1.045 | 垂直 ±0.018 | 反向 ±0.008 |
| 静止 / 其他 | 1.045 → 1.115 | 1.00 → 1.05 | 交替 ±0.014 | 反向 ±0.007 |

流雾：scale 1.12 恒定、x 从 −0.055 到 +0.055、alpha 0.48→0.84→0.5；浮尘：scale 1.035→1.045、y 0.018→−0.028、x ±0.012；暗角：固定。**v1 基线**所有镜头都有 `E_i^endpoint ≥ 0.09284`；这不是 v2 的 `summary.min_energy`，v2 完整定义见 §5.2。

### 3.4 运行时

- 计划生成：`llama_ccp/dynamic_comic.py::build_plan(episode, project_dir)`，把每个镜头的轨迹、字幕、音频、层路径写到 `comic_state.dynamic_comic`。
- 播放器：`llama_ccp/web/ide/dynamic-comic-ui.js::openDynamicComic`，前端按钮 **动态漫画** 打开覆盖层。
- 画布：540×960（9:16），30fps 目标；`requestAnimationFrame` 逐帧绘制；音频用 `audio.currentTime` 作时间主时钟，失败时退回性能时钟。
- 预加载：所有 `plate/actors` 与三张 atmosphere 图片先 `Promise.all` 加载；每帧只做 5 次 `ctx.drawImage` + 变换 + 少量分段线性求值。
- 优化：计划只算一次；按镜头查表 O(N)；每层最多 2–4 个关键点；没有逐帧重新请求 API；没有依赖剪映。

### 3.5 复杂度与验证

一帧代价 O(L·W·H)，L=5；总代价 O(F·L·W·H)。W=540,H=960, F≈120.7×30≈3621 帧，浏览器 GPU 合成可以实时。

以下为 v1 基线在真实 ep-002 上的验证（Chrome DevTools 只读检查 + 截图；v2 见 §5.4）：

- `dynamic_comic.summary = {shot_count:21, moving_shots:21, min_energy:0.09284}`
- `has_layers=true`，5 层、有效长度 120.7s、16 条日语字幕
- 点击播放后：time 从 `00:00.0` → `00:02.2`（等待 2.2s），按钮从「播放」→「暂停」；两个时刻 canvas `toDataURL` 哈希不同（`bb81c34a…` → `5ed2d1f7…`），确认不是只换时间文字，而是**画面真的发生了变化**。
- 实时绘制实测：2.011 秒内触发 **121 个 requestAnimationFrame ≈ 60fps**（`plan.fps=30` 只是基准参数）；播放进度与 wall clock 同步。
- 测试：新增 8 项动态漫画测试（所有 camera 有非零能量、方向正确、字幕/时间线投影、无配音退化时间线、曲线插值、前端静态资源路由白名单、真实 H.264/AAC MP4 生成与缓存、素材变化签名失效），全量 **190 项通过**。

### 3.6 从预览到可交付：持久化生成算子

Canvas 播放只证明 `F(t)` 存在；要“生成动态漫画”，还必须把连续轨迹离散化并持久化为真正的视频文件：

```text
t_f = f / fps, f = 0..F-1, F = round(T · fps)
V_MP4 = Encode_H264( Compose(Plan(t_f)) for f )
A_AAC = Encode_AAC( mix.wav[0 : T·rate] )
M = Mux_MP4(video=V_MP4, audio=A_AAC, width=W, height=H, fps=fps)
```

Spinning Mist 现在真正执行这一条链：

- `llama_ccp/dynamic_comic.py::render_dynamic`：每帧做 5 层仿射变换与 alpha 合成，再用 PyAV 编成 H.264/yuv420p，并把 16-bit PCM 配音编码为 AAC 封装进同一个 MP4。
- API：`POST /api/projects/<pid>/comic/dynamic/render`；完成结果写回 `episode.dynamic_video`。
- 动态漫画弹层新增「生成动态漫画 MP4」按钮；生成成功后直接显示 `<video controls>` 并给「下载 MP4」。
- **v1 历史阶段输出**（只有配音+字幕，无 BGM/SFX；文件已被覆盖，当前口径见 §5.4 表）：`comic/episodes/ep-002/dynamic/dynamic-comic.mp4`，**540×960@30fps**，3621 帧，**120.7 秒**，**10,817,628 字节（UI 显示 10.32 MB）**，H.264 + AAC、5 层全有、日语字幕烧入，实测第一次 **237.8 秒**，第二次缓存命中即时返回。

缓存键不是“文件名相同”，而是 **`render_signature(plan, project_dir, W, H, fps)`**。当前唯一、完整的签名定义见 §6（统一后的 `plan_signature` + `W×H@fps` + render pipeline/backend）；命中条件仍是 `σ_old = σ_request ∧ output.mp4 exists`。

历史注：v1 阶段（纯配音+字幕）曾只哈希 v1 Plan、v1 资产和 `W×H@fps`，当时 Plan 尚无 `music/sfx`；音乐库接入后的 v1.5 阶段把 `Plan with music & sfx` 放入同一哈希。两套旧式都已被 §6 的统一实现取代，**当前验收只认 §6 的 `render_signature`**。换分辨率/帧率、重选主图、重拆层、改字幕、改配音、换 BGM 或改音效都会失效重做。

渲染并行：PIL 的 `transform` 在 4 个线程下把 16 帧耗时从 2.07 秒降到 0.59 秒（约 **3.5×**）；worker 只负责合成，主线程按帧序把画面送给唯一 encoder，保证 PTS 严格递增：

```text
T_render ≈ Σ_{batch} max_{f∈batch} C_f + Σ_f E_f + T_mux
```

这一轮按报告查出的实际 bug：

| 现象 | 数学/代码层的根因 | 修复 |
|---|---|---|
| 有预览、不能“生成” | 只有 `F(t)` 轨迹，缺持久化算子 `Encode∘Sample`；没有 render API | 加 `render_dynamic`、MP4 输出、按钮、下载 |
| 新播放器打不开 | 新 JS 不在静态路由 allowlist，请求 404；函数未定义 | 加入 `IDE_STATIC_FILES` 与 `/ide/` 路由，并加回归测试 |
| 低分辨率试跑污染正式结果 | 缓存 signature 未包含 `width/height/fps` | 把 `W×H@fps` 混入 signature |
| 编码时 `Cannot rebase to zero time` | 音频流在首个视频包之后才加入，MP4 header 已写 | 所有 stream 在第一次 mux 前创建 |
| 打开弹层看到黑屏一瞬 | 预览初始 t=0 落在 alpha 淡入的 0 值 | 初始定位 0.75s 的可见帧 |

### 3.7 结论

“动态漫画没有动”在数学上就是缺少时间演化算子，或者该算子在渲染解析中退化。修复不能靠再导出一次草稿，而是给 Spinning Mist 本身加上：

```text
Plan = { Shot_i, g_{i,k}(u), Subtitle(t), Audio(t) }
Canvas 按 t 逐帧执行 Plan
```

并保证每条轨迹满足能量下界。现在的软件已经完全在本地完成这个闭环，完全不依赖剪映。

## 4. 音乐库与音视频合成（本轮）

### 4.1 音乐库是项目状态的一部分

对项目 `P`，定义项目级音乐库：

```text
L_P = { t_r | r = 1..R },  t_r = (id_r, title_r, path_r, duration_r, rate_r, channels_r, bytes_r, added_at_r)
```

清单保存在 `comic/music_library/library.json`，音频文件保存在 `comic/music_library/mus_<id>.<ext>`。
导入是一个可逆算子：

```text
Import(files) : (L_P, {name_j, bytes_j}) → L_P' = L_P ∪ {t_j}
限制：ext ∈ {.mp3,.wav,.m4a,.aac,.flac,.ogg,.opus}, 单文件 ≤ 80 MB，单次 ≤ 8 文件
Delete(id) : L_P' → L_P \ {t_id}
```

导入会先用 PyAV `probe_audio` 验证存在音频流并读出时长/采样率/声道，失败不落 manifest。
外部音频从浏览器 `File` 对象 → `FileReader` base64 → `POST /api/projects/<pid>/music/import` → 原子写文件 → 写清单；
界面支持多选、拖放、逐首试听、删除。`GET /api/projects/<pid>/music` 返回库列表与限制；媒体仍走统一
`/api/projects/<pid>/comic/media?path=…` 路由（已支持 `video/mp4`）。

### 4.2 BGM 选择与时间轴适配

当前剧集绑定：

```text
episode.music = { track_id, title, path, volume }
```

默认（未绑定或 `track_id=""`）使用内置 `雾钟夜想`；绑定外部曲目后，`soundtrack.ensure_soundtrack` 对其做：

```text
a_b = Decode_Library_TO_MONO_48k(s_b)
b[n] = Loop_Fade(a_b, T·48000)        # 精确到 T 的 120.7 秒时间轴，1.5s 淡入 / 2s 淡出
bgm_path = comic/episodes/<id>/soundtrack/library-bgm-timeline.wav
```

`soundtrack.bgm_source="library"`，并写 `bgm_title / bgm_track_id / bgm_track_signature / bgm_volume`。
`bgm_track_signature = [track_id, file_size, file_mtime_ns, timeline_duration]`，音乐文件或时长变了就重做时间轴。
选中 BGM 会清掉旧的 `dynamic_video` / `jianying` 结果元数据，避免旧视频与新配乐错配。

### 4.3 音乐与视频文件的合成算子

动态漫画生成不再只封装配音，而是先构造一个 24000Hz 单声道总混音 `y[n], n=0..N−1`：

```text
r[n] = 1.00 · v[n]                             # dubbing.mix 配音
     + 0.16 · b[n]                             # 外部音乐库曲目或内置雾钟夜想
     + 0.52 · Σ_i sfx_i[n − τ_i]               # 每镜环境音效，τ_i = round(start_i · 24000)
     （浮点累加，此步不 clip）
p = max_n |r[n]|
y[n] = r[n]                     if p ≤ 0.98
y[n] = r[n] · (0.98 / p)        otherwise
pcm16[n] = clip(round(y[n] · 32767), −32768, 32767)
```

**顺序是：先在未裁切的浮点和上求 peak，再乘 0.98/p，最后写 16-bit WAV 时才 clip。**
`_write_wave_f32_mono` 里的 `np.clip(audio, -1, 1)` 在 peak 缩放之后；`dubbing` 的
`mix.wav` 同样是 peak→`0.98/peak`→最后 `np.clip`。旧报告把 `Clip` 画在 peak 之前，是错的。
新增测试用 0.9 语音 + 0.52×0.9 SFX 的浮点和 1.368：正确顺序使未重叠段为 0.645，
若先 clip 再缩放会留下约 0.88。

然后走完整封装：

```text
video = H264_yuv420p( { Compose(Plan(t_f)) | t_f=f/30, f=0..3620 } )
audio = AAC_24k_mono( y[0 : round(120.7·24000)] )
dynamic-comic.mp4 = Mux(video, audio)
```

`dynamic_video` 元数据记录 `bgm_title / bgm_source / bgm_gain / sfx_count / audio_mix`，所以 UI 和审计都能确认音乐真的进了文件。
**签名不在这里另写一套公式**：`music` 与 `sfx`（及其文件指纹）已经通过当前完整 Plan 进入 §6 的 `render_signature`。选/换/删音乐、改变音量或修改配乐文件指纹，都会让下一次渲染自动失效并重新合成。
剪映导出同样调用 `soundtrack.ensure_soundtrack`，因此也会得到所选 BGM，并按其 `bgm_volume` 和标题生成音轨。

### 4.4 验证（ep-002）

- 音乐库初始为空（仍可选用内置 `雾钟夜想`）。
- 用真实 WAV 走 `POST /music/import`：11,664,044 字节、121.5 秒，接口耗时约 0.5 秒；
  再 `POST /music/select`：`music.track_id` 写入，`soundtrack.bgm_source="library"`，音乐时间线生成为 120.7 秒；API 实测约 0.5 秒。
- `POST /comic/dynamic/render`（180×320@10fps 低清验证）：result
  `bgm_source="library", bgm=true, sfx=21`，10.2 秒生成 600 帧 —— 证明音乐真的进入了视频音频混合。
- 删除测试曲会自动清除该剧集 BGM 选择、动态视频/剪映元数据；清理后重新生成默认音乐。
- **初版音乐库历史阶段输出**（v1 动感；配音 + 内置 BGM + 21 条环境音效；不是当前 v2 文件）：
  **154.3 秒**，3621 帧，**11,094,600 字节**，`audio_mix={"voice":true,"bgm":true,"sfx":21}`，
  `bgm_source="generated"`, `bgm_title="雾钟夜想 · 原创合成氛围配乐"`，`workers=4`。
- 全部测试：**195 项通过**，新增 `tests/test_music_library.py` 5 项（导入/探测/删除、格式拒绝、BGM 时间线、音视频混合、脚本路由）。

## 5. 动感升级 v2（回应用户“动得还不是很好”）

### 5.1 v1 的问题：有运动，但机械

v1 的 `E_i^endpoint ≥ 0.09284` 只证明了“不是完全静止”，并不等于“动得好看”：

- 每条变换只有起止 2 个关键点、线性插值 → 匀速移动，起止速度突变，像在拖动一张图片；
- 所有“静止”镜头都是同一种居中推近；人物层没有自己的呼吸/摆动，只是整层反方向位移；
- 每镜用 `alpha` 从 1 淡到 0 再淡入 → 每次切镜先黑一下，像幻灯片；
- 运动无旋转、无手持微动，幅度偏小；用户看到的是“在推一张图”，不是有生命的镜头。

### 5.2 v2 运动算子

扩展每层相似变换，加入旋转：

```text
g_{i,k}(p,u) = R(θ_{i,k}(u)) · s_{i,k}(u) · (p − c) + c + (tx_{i,k}(u), ty_{i,k}(u))
```

每条曲线改为 14 段（15 个采样点）、带零端点包络的缓动 + 呼吸：

```text
e(u) = 3u² − 2u³
q(u) = a + (b−a)·e(u) + A·sin(2π·m·u + φ)·sin^1.4(πu)
q(0)=a, q(1)=b,  q'(0)=q'(1)=0
```

`A` 是 `sway` 呼吸/手持幅度，`m` 是周期数，φ 使各层错相位；包络的
`sin^1.4(πu)` 保证端点不受摆动干扰。`_still()` 就是 `a=b` 但仍有摆动的常量曲线。
JS 的 `dynamicComicEval` 与 Python 的 `interpolate` 仍对同一组 15 个点做分段线性求值。

v2 主要幅度（左右交替由镜头 index 决定）：

| camera | 背景 scale | 人物 scale | 背景位移 x | 背景位移 y | 背景旋转 |
|---|---:|---:|---:|---:|---:|
| 推近 | 1.06 → 1.195 | 1.075 → 1.115 | ±0.018→0.020 | ±0.010 | −0.28°→+0.28° |
| 拉远 | 1.19 → 1.065 | 1.115 → 1.065 | ±0.022 | ±0.008 | ±0.28° |
| 横移 | 1.18 恒定 | 1.11 恒定 | −0.074 → +0.074 | ±0.008 | ±0.20° |
| 上移 / 下移 | 1.125 恒定 | 1.105 恒定 | ±0.012 | ±0.046 | ±0.22° |
| 俯拍 / 仰拍 | 1.07 → 1.175 | 1.08 → 1.12 | ±0.015 | ±0.025（俯仰） | ±0.30° |
| 静止（偶/奇） | 1.065 ↔ 1.175 | 1.075 ↔ 1.11 | ±0.022 | ±0.010 | ±0.24° |

人物层加 `±0.16°` 的呼吸滚转与 `±0.25%–0.35%` 的缩放/漂移；流雾 `scale 1.22`、`x ±0.075`、
`rotation ±0.45°`、alpha `0.80±0.06`；浮尘 `scale 1.14`、`y 0.030→−0.034`、`rotation ±1.0°`、alpha `0.88±0.08`；
暗角仍固定。画面每层都留了超过位移 + 滚转 + 摆动的安全 margin。
覆盖检查不是只查端点：`tests/test_dynamic_comic.py` 调用 `layer_coverage_errors`，对每个镜头
按 30fps 的每个整数帧、background/actors/mist/dust 四层分别检查四角是否仍在源图内；
`render_dynamic` 也会用实际 `W/H/fps` 再执行此检查，不通过即抛出 `DynamicComicError`。

**审计修正的完整动能定义（energy_version=2，离散启发式指标）**。v2 发布时 `motion["energy"]` 仍沿用
旧端点式 `|ln(s(1)/s(0))|+|Δx|+|Δy|`，只检验背景缩放+位移，不含 θ 和呼吸中间变化。
旧数 `min 0.15761` 只是 `endpoint_energy` 的最小值，不能宣称覆盖了旋转。
现在改为每个非固定层在 15 点折线上的范围之和（自然对数 `ln`）：

```text
E_full(i) = Σ_{k∈{bg,actors,mist,dust}} [
  |ln(max(s_k)/min(s_k))| + (max x_k−min x_k) + (max y_k−min y_k)
  + (max θ_rad,k−min θ_rad,k)
]
θ_rad,k = θ_deg,k · π/180
```

**量纲说明**：这是无量纲化后的**启发式指标，不是物理量**。`ln(scale ratio)` 本身无量纲，
`x,y` 除 W/H 后是归一化位移，θ 换成弧度；三项直接相加、且四层等权，仅为本项目
“非退化”检查的确定性排序/回归信号，不宣称为能量、光学量或可跨场景比较的物理测量。

**采样边界说明**：Plan 真正保存并在 Canvas/Pillow 上使用的是 15 个采样点之间的分段线性曲线；
该折线的极值必定出现在端点上，所以 `E_full` 对**这个离散 Plan** 是精确的 range。它相对于用来生成
15 点的连续 sway 公式是**离散近似**（sin 的连续极值不保证落在采样点，未解析求极值，可能略低估）；
因此不宣称“连续曲线的解析能量”。每个 motion 仍保留旧指标为 `endpoint_energy`，
`summary.min_energy` 使用 `E_full`。

```text
v2 endpoint_energy: mean 0.16998, min 0.15761, max 0.17788
v2 E_full:          mean 0.65135, min 0.62544, max 0.67015   (21/21 moving)
```

### 5.3 转场：从“黑一下”改为叠化

v2 的背景/人物 alpha 恒为 1（不再 fade to black）。镜头边界用 0.45 秒 crossfade：

```text
w(u) = 3u²−2u³,  u = local / 0.45
F(t) = (1−w)·F_{i−1}(end) + w·F_i(local),  0 ≤ local < 0.45
```

第一个镜头从黑场叠入。字幕在混合后由外层统一绘制，不会重影。
Canvas 用离屏 canvas 在过渡时保存上一镜末帧；Python `_compose_plan_frame` 用 `Image.blend`，
两条路径共用同一 transition 参数。`plan.transition = {"type":"crossfade","duration":0.45}`。

**字幕归属（审计确认）**：过渡中的两张图片都不带字幕。混合完成后两路径都按全局 `t`
找**唯一**活动区间 `start ≤ t < end`：JS 是 `draw(t)` 末尾的 `subtitleAt(tt)`，Python 是
`encode_at()` 的 `next(...)`，`_compose_plan_frame` 只混合无字幕图层。
因此不会出现前后镜双字幕；若新镜的台词在切点后才开始，过渡期间按全局时间线暂时无字幕；
若某个 cue 在全局时间线上确实跨过切点，则这个 cue 继续显示（仍只有一条）。

### 5.4 v2 实测

- `PLAN_VERSION=2`，`ENGINE="Spinning Mist Canvas 2D · cinematic layered motion v2"`；
  cache signature 包含新 Plan，因此旧的 v1 视频会自动失效并重新渲染。
- 真实 ep-002：21 镜、120.7 秒、16 行字幕；`summary.moving_shots=21/21`;
  审计后的全通道 `min_energy=0.62544`（旧端点值 `endpoint_energy.min=0.15761` 保留作对照）。
- 预览：2000ms 内 121 个 rAF ≈60fps；Canvas(t=2.0s) 与 Python `_compose_plan_frame(t=2.0s)`
  的平均绝对像素差仅 **1.31 / 1.27 / 1.19**（R/G/B，0–255），说明 Canvas 与成片是同一套旋转/缓动/叠化变换。
- 180×320@10fps 低清试跑：20.9 秒，1207 帧，`audio_mix.voice=bgm=true, sfx=21`。
- 最终 540×960@30fps v2：初始 **154.8 秒**渲染，审计后（energy_version=2、显式 layer_order）重新渲染
  **203.1 秒**；两次均 3621 帧，**10,349,661 字节**，H.264+AAC 与 BGM「ラクトガール　～ 少女密室」保持不变；
  `summary.min_energy=0.62544`, `transition=crossfade 0.45s`, `workers=4`，新 signature
  `2788f668…`。字节数相同证明审计只改正了定义/验证元数据，没有偷偷改变画面或声音。
- 全量测试 **204 项通过**；新增 v2 测试：15 点缓动/旋转曲线、全镜头四角覆盖、镜头间叠化像素验证；
  审计追加旋转能量、共享层序、签名覆盖、音频 peak 顺序、30 秒长台词、3DGS 远到近排序回归测试。

#### 三个历史字节数的口径

三者都是 ep-002、540×960@30fps、120.7 秒、3621 帧的 H.264+AAC MP4；数字不同是因为音频配置、
动感版本和编码阶段不同，**不是同一配置的波动**。

| 字节数 | 阶段 | 音轨配置 | 状态 |
|---:|---|---|---|
| 10,817,628 | §3.6 的 v1 动态漫画首发 | 配音 + 字幕；**无 BGM、无 SFX** | 历史值，文件已被覆盖 |
| 11,094,600 | §4.4 的初版音乐库（v1 动感 + 混音） | 配音 + 内置「雾钟夜想」BGM + 21 SFX | 历史值，文件已被覆盖 |
| **10,349,661** | **v2 动感（当前）** | 配音 + 用户所选音乐库 BGM「ラクトガール　～ 少女密室」+ 21 SFX | **当前 `dynamic_video` 文件**；审计前后两次渲染相同 |

所以 `10,349,661 == 10,349,661` 只能证明“审计修改没有改变当前 v2 的视频/音频字节”，不能拿来和
§3.6/§4.4 的历史配置比较码率或画质。当前文件与签名字段见 §5.4 上一条。

## 6. 数学/代码一致性审计（2026-12-28）

逐项查 `motion_for_shot`、`summary`、`_compose_plan_frame`、JS 绘制、`_build_audio_mix`、
`dubbing.synthesize_episode` 与 `terrain_render._composite` 后，结论：

**当前唯一的缓存签名定义**（代码 `render_signature`，[dynamic_comic.py:381](../llama_ccp/dynamic_comic.py#L381)）：

```text
plan_signature = SHA256(
    JSON(plan, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    + Σ_paths [ "\n" + (path | st_size | st_mtime_ns) ]
)
σ = render_signature(plan, dir, W, H, fps)
  = SHA256( hex(plan_signature) + "|" + f"{W}x{H}@{fps}"
            + "|rp" + RENDER_PIPELINE_VERSION + "-" + backend )
```

`RENDER_PIPELINE_VERSION=3`；`backend = "cv2"`（OpenCV 快路径可用）或 `"pillow"`（便携回退）。
两条路径的像素并非逐 bit 相同，所以后端和渲染管线也必须进签名；v3 新签名的旧 v2 文件会自动失效。

其中 Plan JSON 含 `version`、`engine`、`energy_version`、`layer_order`、`transition`、全部曲线、`music`、`sfx`；
`_render_paths` 收 bg/actors/atmosphere/audio/music/sfx。**§3.6、§4.3 的历史阶段公式全部废止，后续文档只指向这个定义。**

| 审计点 | 代码事实 | 判定 / 修复 |
|---|---|---|
| v2 能量是否含旋转 | 旧 `energy` 只算 `ln(bg scale ratio)+Δbg x+Δbg y` 的起止差；没有 θ，也没计 sway / 演员 / 气氛层 | **定义漏了**。新增 `motion_energy()` 覆盖 bg/actors/mist/dust 全部曲线的 scale/x/y/rotation 范围；`energy_version=2`；旧值保留为 `endpoint_energy`。新 `summary.min_energy=0.62544`；回归测试会去掉 rotation 后断言能量下降 |
| 5 层 Porter-Duff 顺序 | Python `_composite_frame` 按 `plan.layer_order` 逐层 `paste(mask)`；JS `drawShotLayers` 用同一 `plan.layer_order` 逐层 `drawImage` | **一致**：`background` 最底，依次 `actors → mist → dust → vignette` 在上。源 over 目的：`S ▷ D = αS+(1−α)D`。不是 `over(bg,fg)` 的含糊记法；旧 §3.2 的嵌套公式已不再作为实现描述 |
| 混音 Clip/peak 顺序 | `_build_audio_mix` 的 `mix` 是 float32 加法；先 `peak = max(abs(mix))`，`peak>.98` 时乘 `0.98/peak`；最后 `_write_wave_f32_mono` 才 `clip(...,−1,1)` 转 int16。`dubbing.mix` 也是 peak→scale→写盘 clip | **代码正确，旧文档写错**（它把 Clip 写在 peak 前）。已改 §4.3；新增 1.368 峰值浮点和的测试：未重叠段应≈0.645 而非早 clip 的≈0.88 |
| 30 秒台词上限 | 旧 `dubbing.py:397`：`min(30.0, required+0.05)`；无 warning；台词更长会压短镜头，后续 cue 溢出下一镜 | **静默截断 bug**。移除 30s cap；任何 >30s 需求写入 `episode.dubbing.warnings`，UI `galleryDub` 用 info toast 显示；长句镜头自动延长，不裁配音 |
| crossfade 字幕 | JS `draw(t)` 在混合后调用 `subtitleAt(tt)`；Python `_compose_plan_frame` 只混无字幕图层，`encode_at` 按全局 t 取第一个活动 cue 后 `_draw_subtitle` | **一致**：`Subtitle(t)` 是全局区间函数，过渡中只显示 t 唯一活动的一条；不会前后镜双字幕。新镜台词若在切点后开始，过渡期间无字幕；跨切的旧 cue 仍显示 |
| 缓存签名 | 当前唯一定义见本节上方公式（`plan_signature` + `W×H@fps` + `rp3-{backend}`）；Plan JSON 含版本、层序、能量版本、转场、全部曲线、music、sfx | **齐全**。test_render_signature 验证改 version/音乐/sfx/layer_order/尺寸/帧率都会变；v3 起渲染管线/后端变化也会失效 |
| mtime_ns 误失效 | `_file_fingerprint` 组成：`path / size / mtime_ns`；mtime 改动、或重写相同内容导致 mtime 变 → 缓存 miss | **会误失效，但方向是保守的（不是错误复用）**；优化前重渲染一轮约 155–203s。若要减少误 miss 可升级为内容 hash；目前保留 size+mtime 以保持缓存检查轻量 |
| 四角覆盖检查在哪 | 旧文档称“30fps 全时间点”，实际最初只有一次性脚本 + 测试仅取每镜 31 个均匀点 | **文档超过代码现状**。现在 `layer_coverage_errors(plan,W,H,fps)` 按每镜每整数帧对 bg/actors/mist/dust 四角做真实映射；测试调用全帧检验；`render_dynamic` 在实际渲染 W/H/fps 上再做运行时检查，失败抛 `DynamicComicError` |
| 3DGS 排序/α 公式 | `terrain_render._composite`: `order = np.argsort(-projected["z"], kind="stable")`，z>0 越大越远，先画远；每点 `patch = patch*(1−α)+cα`。WebGL `fillPack` 用 `sort((a,b)=>z[b]−z[a])`，`struct sort` 同为远到近；FS 输出预乘 `(c·α,α)` 且 `blendFunc(ONE,ONE_MINUS_SRC_ALPHA)` | **代码一致为 far→near + over**。按代码 sort 序号 s 的展开式是 `Σ_s c_s α_s Π_{t>s}(1−α_t)` 再加背景项；旧报告写 `Π_{j<i}` 是符号错误（除非 i 改按近→远编号）。已改 §2.3 并加远蓝近红像素测试 |
| T_make 公式 | `_synthesize_many_async`：Semaphore(M=默认16) 包住整个 retry 循环，`asyncio.gather` 一次提交 N 个 `one()`；同一时刻至多 M 个在跑 | **调度代码是正常列表调度，文档近似式错**：N≤M 时 makespan 是 `max_j r_j`，不是 `(Σ p_j)/N`。已改 §2.6 并注明 N>M 的列表调度上界 |

本轮只改代码/测试/文档中有证据的项；3DGS、Porter-Duff、crossfade 字幕和 TTS 调度是**文档写错而代码正确**，
能量定义、30 秒上限与覆盖检查证据则是**确实的代码/验证缺口**，已修。

## 7. 成片渲染 10× 优化（render pipeline v3）

详细实现、瓶颈测量与复现见 [dynamic-comic-render-10x.md](dynamic-comic-render-10x.md)。

### 7.1 瓶颈

审计后的 v2 成片（Pillow `Image.transform`，4 workers）在 ep-002 上 203.1s wall / 198.0s 内部计时。
实测瓶颈：Pillow 仿射 540×960 每层 39–44ms；`VideoFrame.from_image(...).reformat(yuv420p)`
9.05ms/帧；字幕每帧重画 5.18ms；4 worker 只用了部分并行度。

### 7.2 优化与签名

- OpenCV `warpAffine(..., WARP_INVERSE_MAP)` 取代 PIL warp（单层约 12×），之后仍用
  Pillow RGBA source-over paste 保持层序/alpha；没有 cv2 时自动回退 Pillow。
- `_draw_subtitle` 缓存 tight-crop RGBA overlay（5.18→0.70ms/字幕帧）。
- `cv2.cvtColor(RGB→YUV_I420)` 后 `VideoFrame.from_ndarray(..., yuv420p)`（9.05→1.14ms/帧）。
- cv2 路径默认 8 workers；恒等变换的暗角层跳过 warp。
- `render_signature` 的 key 追加 `rp3-{cv2|pillow}`（见 §6 当前公式），新管线/不同后端不会复用旧视频。
- UI 新增 **极速生成 360×640@24**；标准按钮仍是 540×960@30。两者都使用同一
  voice+BGM+SFX 混音、同为 H.264/AAC，不改运动方程或字幕。

### 7.3 实测（同一 ep-002 / 同一 BGM「ラクトガール」/ voice+BGM+21 SFX）

| 方案 | 分辨率 / fps / 帧数 | wall | render 计时 | 字节 | 加速 |
|---|---|---:|---:|---:|---:|
| v2 审计后（Pillow，4 workers） | 540×960 / 30 / 3621 | 203.1s | 198.0s | 10,349,661 | 1.00× |
| **v3 标准档**（cv2 hybrid，8 workers） | 540×960 / 30 / 3621 | **41.94s** | 37.5s | 10,358,251 | **4.84×** |
| **v3 极速档** | 360×640 / 24 / 2897 | **18.79s** | 14.7s | 6,016,897 | **10.81×** |

10.81× 是空载首测；在系统另有 CPU 负载时复测为标准 64.7s / 极速 27.7s（3.1×/7.3×）。
所以“10×”是新增极速档在这台机器的实测档位，标准档约 3–4.8×，两者都受 CPU 负载波动。

画质/方程未改：cv2 合成与 Pillow 参考在 t=2.0s 的平均绝对像素差 0.86/255（>8 差值像素约 0.09%）；
成片仍是 H.264+AAC、120.7s，`audio_mix={voice:true,bgm:true,sfx:21}`；
新增 `render_backend="cv2-warpaffine+pillow-source-over"`, `pipeline_version=3`, `workers=8`。
全量测试 **204 项通过**（新增 fast-compositor/字幕缓存等价测试）。
