# Live2D Lite：人物卡一入项目，就生成会动的分层纸偶

目标很直接：**人物不需要等第一章写出来才有形象**。创建、克隆、导入或首次打开项目时，Spinning Mist 就读 `characters/<角色名>/character.json`；每张人物卡会得到一套可独立预览、表情切换、导出 SVG / rig JSON 的 Live2D 风格 2.5D 纸偶。

这是 Spinning Mist 自带的程序化 Live2D 风格引擎（`llama_ccp/live2d.py` + `web/ide/live2d-ui.js`）：

- 不需要下载绘图模型，不联网，不依赖 Cubism Editor 或 `.moc3` 作者工程；
- 发色、发型、瞳色、服装颜色/款式、常驻表情与标志物全部从人物卡文字推断；
- 同一张人物卡得到同一张脸与同一套造型；改卡后自动刷新该角色，其余角色不重建；
- 分层 SVG 和动作契约都落盘到项目，可继续编辑或用于其他工具。

![Live2D 纸偶工坊：林雾的人物卡成品](live2d-studio-v0.11.png)

## 从卡面到造型

| 人物卡字段 | 推断出的造型参数 | 例子（《雾港钟声》林雾） |
|---|---|---|
| `appearance` 中紧邻“发”的色词 | 发色 + 渐变高光/阴影 | 黑发 → 墨黑长渐变 |
| “耳下/短发/长发/马尾/双马尾/盘发/卷发…” | 六类后发 + 四类前发/刘海 | 黑发剪到耳下 → 耳下短发 |
| `appearance` 中紧邻眼/眸/瞳的色词，缺省按角色名稳定哈希 | 虹膜颜色 | 深琥珀棕 |
| “穿/制服/外套/长袍/斗篷/裙/甲…”所在分句 | 服装主色（离服装名词最近的色词优先） | 洗得发白的深蓝工装外套 → 深蓝外套 |
| 服装类别词 | `coat` / `uniform` / `robe` / `cape` / `dress` / `armor` / `blouse` | 工装外套 |
| 随身物件词 | 眼镜、怀表、银铃、铜哨、齿轮、羽毛、花、帽、围巾、耳坠、星芒、月牙等矢量饰物 | 黄铜怀表 + 齿轮徽记 |
| `gender` / `age` / `personality` / `voice` | 身形框架、年龄感、默认神态 | 女 / 24岁 / 冷静沉默 → 自然 |

没有写出的数值（如瞳色、肤色）由 `name` 的 SHA-256 稳定派生，所以角色不是随机换脸：同一张卡始终得到同样的结果。`role`、`appearance`、`personality`、`voice` 和其余设定字段一起进入指纹 `fingerprint`；人物卡变动后，`ensure_live2d_project()` 只重建指纹变化的角色。

## 分层与运行

`model.json` 存完整 rig；`character.svg` 存可直接打开的完整矢量立绘。四层顶层角色：

| 图层 | 内容 | 运行时动作 |
|---|---|---|
| `l2d-hair-back` | 后发轮廓、内层暗影、高光 | 跟随头部，轻微滞后摆动 |
| `l2d-body` | 颈部、服装轮廓、领口、腰带、纽扣、随身怀表等 | 呼吸上下浮动 |
| `l2d-head` | 脸、耳、腮红、雀斑/疤、双眼、眉、鼻、五种口型；内嵌前发 | 头部左右轻摆、视线跟随、眨眼、情绪眉形与口型 |
| `l2d-hair-front` | 刘海、鬓发、发饰、动物耳/帽/眼镜等头饰相关前层 | 跟随头部并叠加滞后摆动 |

每个 `model.json` 还带：

- `layers`：图层 ID、标签、职责、动作说明；
- `motions`：`idle`（4.6 秒呼吸待机）、`talk`（口型循环）、`greet`、`nod` 的动作参数；
- `expressions`：`neutral / smile / stern / sad / surprised / think`；
- `style`：解析后的色板与本体特征；`viewport`：600×820 的锚点；
- `fingerprint` 与 `generated_at`。

播放器在 `web/ide/live2d-ui.js` 中用 `requestAnimationFrame` 逐帧驱动：

1. 呼吸让 `l2d-rig` 上下浮动，头部轻摆；
2. 移动鼠标到舞台，头部、瞳孔按指针偏移，失去指针时缓慢归中；
3. 随机眨眼：约 180ms 完成闭合与张开，双眼同步；
4. 情绪改变眉形、眼睛开合与口型；`试说话` 以约 11.5 rad/s 循环 `neutral → open → wide`；
5. 导出时直接下载 `character.svg` 或包含全部图层/动作契约的 `model.json`。

## 自动建档时机

- `WorkbenchServer.create_project()`：`ensure_character_cards(dest)` 后立即 `ensure_live2d_project(dest)`；全新项目第一章写之前就有全部纸偶。
- `clone_project()`：克隆新项目时立即根据克隆到的人物卡重建。
- `project_detail()`（打开项目、页面刷新）：再次执行指纹检查；旧项目第一次打开也会自动补齐，不需要迁移脚本。
- `create_character()` / 保存 `characters.json`：下一次 `project_detail()` 就会刷新对应人物卡；人物设定编辑器保存后立即看到新纸偶。
- 请求 `GET /api/projects/<pid>/live2d` 总是按当前卡面再做一次指纹校验。

目录结构：

```text
projects/<作品>/
└─ live2d/
   ├─ index.json                  人物清单、指纹、标签
   ├─ 林雾/
   │  ├─ character.svg            600×820 分层矢量化立绘
   │  └─ model.json               纸偶 rig、分层、表情、动作契约
   ├─ 沈砚/…
   ├─ 顾潮/…
   └─ 白鹭/…
```

## 界面与 API

界面入口：

- 左侧活动栏「更多工具 → Live2D 纸偶」；
- 资源管理器「数据视图 → Live2D 纸偶工坊」；
- 命令面板「视图: Live2D 纸偶工坊」；
- 打开后的固定特殊标签，可与小说编辑、控制台、短剧工坊并存。

界面左侧按角色列出所有纸偶与自动识别的标签；主舞台可移动鼠标试眼神，下方有六种表情、试说话、眼神跟随、呼吸待机和导出按钮。右侧显示档案指纹、建档时间、图层数、默认神态、分层与动作契约。

| 方法 | 路径 | 作用 |
|---|---|---|
| GET | `/api/projects/<pid>/live2d` | 读取全部纸偶（SVG + rig），必要时自动指纹刷新 |
| POST | `/api/projects/<pid>/live2d/rebuild` | `{name?: "角色名"}`：按最新人物卡强制重建一个角色或全部 |
| GET | `/api/projects/<pid>` | 返回 `live2d: {engine, count, rebuilt, models, error}`，打开项目即触发建档 |
| GET | `/api/projects/<pid>/live2d?name=角色名` | 只挑出指定角色的完整纸偶 |

文件名、角色名和 SVG 的标题都由安全的 slug / HTML escape 处理，`model_asset_path()` 拒绝 `../` 路径穿越。

## 验证

- 单元/接口测试：`tests/test_live2d.py` 7 项，覆盖卡面解析、默认哈希稳定、四层 SVG 与口型、名称转义、首次建档先于第一章、缓存稳定、改卡仅重建对应角色、单角色重建保留完整响应、新建项目/新角色自动建档、静态资源与 API。
- 真实无头 Edge 验收（1480×1040）：打开项目后侧栏显示 4 个自动建档纸偶；切到 Live2D 后 4 个角色可切换；头部/眼睛逐帧变化；表情与口型可切换；全程 `JS_ERRORS=[]`、运行时异常 0。截图：[Live2D 纸偶工坊](live2d-studio-v0.11.png)、[白鹭（盘发/雪白长袍）](live2d-bailu-v0.11.png)。
- 全量回归见 `build/v0.11.0-full-tests.log`（224 项）。
