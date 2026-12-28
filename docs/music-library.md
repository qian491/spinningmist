# Spinning Mist 音乐库（项目级）+ 动态漫画音视频合成

## 界面

图库 · 配音页眉 → **音乐库**：

- **导入外部音频**：文件多选或拖放；支持 MP3 / WAV / M4A / AAC / FLAC / OGG / OPUS，单文件 ≤ 80 MB，单次 ≤ 8 个。
- **试听**：每首曲目带 `<audio controls>`。
- **设为剧集 BGM**：把当前曲目绑定到当前剧集；也有「使用内置配乐」回到 `雾钟夜想`。
- **删除**：同时清掉引用它的剧集 BGM 与旧动态视频/剪映结果元数据。

音乐库是项目级的，保存到 `projects/<id>/comic/music_library/`：

```text
comic/music_library/library.json    清单（id/title/original_name/path/duration/...）
comic/music_library/mus_xxxx.mp3    原音频字节（保留导入的格式）
```

## API

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/projects/<pid>/music` | 列出曲目、路径、限制、允许扩展名 |
| POST | `/api/projects/<pid>/music/import` | `{files:[{name,data_b64}]}` 导入，返回 imported/tracks |
| POST | `/api/projects/<pid>/music/select` | `{episode_id,track_id}` 设为 BGM；`track_id:""` 回内置配乐 |
| POST | `/api/projects/<pid>/music/delete` | `{track_id}` 删除并清理引用 |

导入体上限是 128 MB（80 MB 文件 base64 后的余量）；原有文本导入 12 MB 限制不变。

## 音乐如何进入动态漫画

`music/select` 会调用 `soundtrack.ensure_soundtrack()`：

1. 用 PyAV 把外部曲目解码为单声道 48kHz float；
2. 循环到剧集精确时长并加 1.5s 淡入 / 2s 淡出，写到
   `comic/episodes/<id>/soundtrack/library-bgm-timeline.wav`；
3. 置 `soundtrack.bgm_source="library"`、`bgm_title`、`bgm_track_id`、`bgm_volume`；
4. 清掉旧 `dynamic_video` / `jianying`，确保旧结果不会被误用。

动态漫画的 `render_dynamic()` 在编码之前把三部分混合成 24kHz 单声道总音轨：

```text
y[n] = 1.00·voice[n] + 0.16·bgm[n] + 0.52·Σ shot_sfx[n−τ]
```

- `voice`：`dubbing.mix`（日语配音）
- `bgm`：选中的音乐库曲目；未选时是内置 `雾钟夜想`
- `shot_sfx`：每个镜头自己的环境音效（21 条）
- 峰值 > 0.98 时整体缩放，避免削波
- 最后 H.264 视频帧 + AAC 音轨封装成 `dynamic-comic.mp4`

`dynamic_video` 会记录 `bgm_title/bgm_source/bgm_gain/sfx_count/audio_mix`；缓存签名包含 music 与 sfx 文件指纹，换歌或改音量自动失效重渲染。剪映导出使用同一 `soundtrack`，因此也同步使用所选配乐。

## 实测

- 临时外部 WAV：11,664,044 字节 / 121.5 秒；`music/import` 约 0.5 秒
- `music/select` 约 0.5 秒；生成精确 120.7 秒音乐时间线
- 低清动态漫画 180×320@10fps：10.2 秒，600 帧，`bgm_source=library`, `audio_mix.bgm=true`, `sfx=21`
- 删除测试曲后自动清理选择
- 最终 540×960@30fps（配音+雾钟夜想+21 SFX）：154.3 秒，3621 帧，11,094,600 字节，`audio_mix={voice:true,bgm:true,sfx:21}`
- 全量测试：204 项通过（其中 6 项音乐库/混音相关测试）

数学结构与音频混合公式见 [spinningmist-mathematical-structure.md](spinningmist-mathematical-structure.md) §4。

## 已导入的东方 Project 测试曲（2026-12-28）

来自粉丝复刻项目 [TH06 Web](https://github.com/kaoxi998533/th6_web) 的
`assets/audio/`（《东方红魔乡》BGM，原作者 ZUN / 上海アリス幻楽団；仅作本地测试）。
下载副本保留在 `build/touhou_music_test/`，并经 Spinning Mist 的
`POST /api/projects/spinning_mist_04/music/import` 导入音乐库。

| 曲目 | 来源文件 | 时长 | 字节 |
|---|---|---|---:|---:|
| おてんば恋娘 | th06_05.mp3 | 182.525s | 2,924,504 |
| 明治十七年の上海アリス | th06_07.mp3 | 196.188s | 3,143,097 |
| ラクトガール　～ 少女密室 | th06_09.mp3 | 228.945s | 3,667,218 |
| 月時計 ～ ルナ・ダイアル | th06_11.mp3 | 180.279s | 2,888,560 |
| 亡き王女の為のセプテット | th06_13.mp3 | 280.014s | 4,484,328 |

导入后音乐库显示「音乐库 · 5 首外部音频」，5 个 `<audio>` 元素均 `readyState=4`；
当前剧集 BGM 仍为内置「雾钟夜想」，没有自动替换。
