# 动态漫画成片渲染 · 10× 优化（render pipeline v3）

目标：同一集 ep-002（21 镜 / 120.7 秒 / 16 条字幕 / 21 条音效），把“生成动态漫画 MP4”的耗时从 v2 审计后的 **203.1 秒**降下来。  
范围：只优化 Spinning Mist 自己的成片渲染；不改运动方程、不改音频混合公式、不依赖剪映。

## 瓶颈定位

用 cProfile + 分层计时测到的四个主要成本：

| 位置 | 旧实现 | 实测成本 |
|---|---|---:|
| 5 层相似变换 | `PIL.Image.transform(AFFINE)` | 540×960 一层 39–44ms；一帧 115–190ms（串行） |
| 8× 工作线程 | 默认 `workers=4` | 4 线程合成一帧约 30ms；8 线程仍有明显下降空间 |
| 字幕 | 每个带字幕帧重新 `multiline_text` | 5.18ms/带字幕帧（全片约 3000 帧） |
| 编码前转换 | `VideoFrame.from_image(canvas).reformat(yuv420p)` | 9.05ms/帧 |
| MP4 输出 | 4 线程合成 + 串行编码 | 审计后基线：**203.1 秒 wall / 198.0 秒计时** |

## 实现（均落在 `llama_ccp/dynamic_comic.py` 与动态漫画 UI）

1. **OpenCV 仿射变换**：`_cv_affine()` 生成与 Pillow 相同的 destination→source 矩阵，
   用 `cv2.warpAffine(..., WARP_INVERSE_MAP)`。必须带 `WARP_INVERSE_MAP`：矩阵已经是
   `Image.transform` 使用的逆映射，若让 OpenCV 再反一次会转成错误的 2× 缩放方向。
   单层 warp 从约 40ms 降到约 3ms（约 12×）。
2. **混合合成回退**：warp 后仍使用 Pillow 的 source-over `paste(mask)`；alpha=1 时直接把
   RGBA 图像当 mask。整个 `_composite_frame_cv` 对 180000 像素的一帧保持与旧 Pillow
   路径的视觉等价（t=2.0s 平均绝对像素差 0.86/255；>8 差值的像素约 0.09%）。
3. **worker 4 → 8**（`cv2` 路径默认 8，受 `os.cpu_count()` 与环境变量
   `SPINNINGMIST_DYNAMIC_WORKERS` 限制）；旧 Pillow 回退仍默认 4。
4. **字幕 overlay 缓存**：`_draw_subtitle` 把每个文本的描边字幕一次性渲成 RGBA overlay，
   裁到 459×55 的 tight bbox 后只 paste 该矩形；带字幕帧 5.18→0.70ms。
   两套合成器共用此缓存，字幕文本与定位未改。
5. **RGB → YUV 直通**：`cv2.cvtColor(canvas, COLOR_RGB2YUV_I420)` 后
   `av.VideoFrame.from_ndarray(..., format="yuv420p")`，不再走 `from_image+reformat`；
   9.05→1.14ms/帧。Pillow 回退仍用原 `from_image+reformat`。
6. **静态暗角跳过 warp**：`_is_identity_layer` 识别所有曲线恒为
   `scale=1,x=0,y=0,rotation=0,alpha=1` 的层，直接用源数组 paste，省掉每帧一次 warp。
7. **签名 v3**：`render_signature` 追加 `rp3-{cv2|pillow}`；旧缓存（包括同一 plan 的
   v2 慢路径视频）自动失效。Plan 的 `version/energy_version/layer_order/transition/music/sfx`
   与所有资产指纹仍在 `plan_signature` 内。
8. **极速档**：动态漫画弹层新增按钮 `极速生成 360×640@24`（仍用同一配音/BGM/SFX 混音，
   H.264/AAC，不降字幕或声音）；标准按钮仍为 540×960@30。
9. **可移植性**：`cv2` 导入失败时自动走原 Pillow 路径；签名中的 backend 会变为 pillow，
   不会拿两种后端的结果互相复用。

## 实测（ep-002，当前 BGM「ラクトガール　～ 少女密室」，voice+BGM+21 SFX）

| 方案 | 分辨率 / 帧率 / 帧数 | wall | render 计时 | 字节 | 相对 203.1s |
|---|---|---:|---:|---:|---:|
| v2 审计后（Pillow，4 worker） | 540×960@30 / 3621 | 203.1s | 198.0s | 10,349,661 | 1.00× |
| **优化标准档**（cv2 hybrid，8 worker） | 540×960@30 / 3621 | **41.94s** | 37.5s | 10,358,251 | **4.84×** |
| **优化极速档**（cv2 hybrid，8 worker） | 360×640@24 / 2897 | **18.79s** | 14.7s | 6,016,897 | **10.81×** |

10.81× 是这台机器的空载/首次测量。后续同一部署在系统有其它 CPU 负载时复测得到
标准 64.7s / 极速 27.7s（仍为 3.1× / 7.3×）；因此“10×”是**极速档的实测档位**，
不是任何负载下的硬实时保证。标准档相对旧版约 3–4.8×。

## 验证

- 全量测试：**204 项通过**；动态漫画测试 14 项，新增：
  - `test_fast_cv_compositor_and_cached_subtitle_match_pillow_reference`
  - `render_backend` 断言在真实 MP4 生成测试中确认 cv2 路径生效。
- 视觉等价：`_compose_plan_frame_cv` vs `_compose_plan_frame` 在 t=2.0s 平均绝对像素差
  0.86/255（旧素材/旧 plan），运动能量、层级顺序、crossfade、字幕位置保持一致。
- 输出仍为 H.264 + AAC，帧数 3621，时长 120.7s；`audio_mix` 仍为
  `{voice:true,bgm:true,sfx:21}`，BGM 仍是用户选的音乐库曲目。
- `render_signature` 包含 `rp3-cv2`；强制重渲染后 `dynamic_video` 元数据记录
  `render_backend="cv2-warpaffine+pillow-source-over"`、`workers=8`、`pipeline_version=3`。
- 打包：PyInstaller 已移除 cv2 排除并打入 OpenCV 4.12 + cv2 数据/动态库；
  安装版 exe 约 295 MB（原约 256 MB），启动后接口实测 backend 为 cv2。

## 复现/验收

```powershell
# 标准 540×960@30
POST /api/projects/spinning_mist_04/comic/dynamic/render
{"episode_id":"ep-002"}

# 极速 360×640@24（UI 的“极速生成 360×640@24”按钮发送同样的 body）
POST /api/projects/spinning_mist_04/comic/dynamic/render
{"episode_id":"ep-002","width":360,"height":640,"fps":24}
```

`dynamic_video` 会记录 `render_backend`、`workers`、`pipeline_version` 与 signature，验收时先看这三项。
