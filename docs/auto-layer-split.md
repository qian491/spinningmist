# 剪映自动拆层（真·5 轨，不是降级）

这是软件内新增的功能：`llama_ccp/layer_split.py` + 图库「自动拆层」按钮 + 导出接口自动拆层。
不再要求人工拆层，也不再靠单轨降级充数。

## 软件里怎么用

1. 图库 · 配音页面顶部点 **「自动拆层」**（已经拆过会显示「重做自动拆层」）；首次 21 镜约 5 分钟，进度状态显示在按钮上。
2. 或直接点 **「自动拆层并导出剪映草稿」**：导出接口会先自动补拆层，再导出 5 轨草稿。
3. 切片变化（重新选主图、改图）会按 `source + mtime + size` 自动判定失效，只重拆变化镜头；没变化直接走缓存。

接口：`POST /api/projects/<pid>/comic/layers/split` `{episode_id}`；导出接口 `POST /api/projects/<pid>/comic/jianying/export` 已内置自动拆层。

## 拆层算法（本地运行，无需云 API / 手工操作）

1. **前景人物细抠**：本地 RMBG-1.4（plain PyTorch 版，177MB 权重随软件打包）对 1024px 主图推理取第一侧输出完整分辨率 mask，保留帽子、头发、扫帚、服装等细节。
2. **人物粗分割补洞**：本地 SegFormer-B0（ADE20K，15MB 权重）的 `person` 类（class 12）补回 RMBG 偶尔漏掉的白围裙、长袍等区域。两者做并集后形态学闭运算、去小区块、填洞、羽化。
3. **远景防误判**：若 RMBG 前景面积异常大（如 SH010 远景小人物却把整片森林判成前景），改用 SegFormer person-only。SH010 的 coverage 从 0.7604 修正为 0.1244。
4. **背景板**：在缩略尺度做归一化高斯卷积填掉主体，再用 36px 高斯估计背景颜色、4.5px 柔化背景板，得到 `plate`。
5. **氛围层**：纯 numpy/Pillow 生成三张 1080×1920 RGBA 层：`atmosphere-mist.png`（低频雾）、`atmosphere-dust.png`（浮尘）、`atmosphere-vignette.png`（暗角）。
6. **落盘结构**：
   - `comic/episodes/ep-002/layers/SHxxx-actors.png`：原分辨率 RGBA（alpha 透明前景）
   - `comic/episodes/ep-002/layers/SHxxx-plate.jpg`：背景板
   - `comic/episodes/ep-002/layers/atmosphere-*.png`：三张共用氛围层
   - `episode.layers = {engine, version, shots:{SHxxx:{plate,actors,source,source_mtime_ns,source_size,alpha_coverage}}, atmosphere:{...}}`

模型文件随 exe 一起进 `_MEIPASS/models`；运行期由本机 Python 3.13 的 torch/transformers 提供推理引擎（当前机器已装；exe 只做懒加载，不把 500MB torch 包进安装包）。权重与代码都不出本机、不调用外部服务。

## 导出结果

已实际生成 ep-002 并导出新草稿：

```
C:\Users\ASUS\AppData\Local\JianyingPro\User Data\Projects\com.lveditor.draft\水洼里的门-分层景深导演版
```

- `mode=layered`
- `layer_tracks=5`（背景 / 人物 / 流雾 / 浮尘 / 暗角）
- 21 镜 · 16 条日语字幕 · 21 个 SFX · 120.7 秒
- `split_engine=RMBG-1.4 local matting + inpainted plate + procedural atmosphere`
- 之前的「缺少拆层结果」错误已消除；单轨 fallback 保留为直接调用 `export_jianying` 时的最后兜底，正常软件流程不会走到。

## 实测

- ep-002 全量 21 镜首次拆层：**329.7 秒**（RMBG + SegFormer CPU，模型加载约 30 秒；包含生成 21 张 RGBA 前景、21 张背景板、3 张氛围层）。
- 已有缓存后再次请求：不加载模型，只做签名检查。
- 缓存命中后用「导出剪映草稿」实际执行：API 耗时 **1.4 秒**，`mode=layered`。
- 单镜头 SH010 重新拆层（冷启动模型）：12–24 秒；此前错误修后 coverage 0.1244。

## 测试

新增 `tests/test_layer_split.py` 5 项：RMBG+person 合并、远景 only-person guard、小连通块过滤、layers 文件完整性、缓存命中不加载模型。全量 **182 项通过**（包含原日语配音/导出/短剧测试）。
