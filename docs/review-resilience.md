# 独立审查 JSON 失败修复 · 审查容错 2.0

## 现场

2026-12-27 19:13，第 2 章「继续本章 · 剧情分叉」在等待约 7 分钟后，底部问题面板出现：

![问题现场](review-error-before.png)

> 生成失败：独立审查模型返回了无法解析的结果，本轮尚未保存。独立审查模型返回的 JSON 无法解析：Expecting ',' delimiter.

原始输出开头还是合法格式：

```json
{"pass": false, "score": 35, "summary": "……", "violations": [{"code": "direction_contradicted", "severity": "major", "quote": "哎呀，不小心就被你拽走了，……"
```

## 根因（有证据的部分）

1. **审查输出预算过小。** 真实项目的 `routing.reviewer = deepseek`，provider 没单独设置审查预算，合并后 `llm.max_tokens.reviewer = 480`（旧默认值）。DeepSeek 返回的是长中文 JSON：summary + 多组 `quote/reason/fix`。失败现场恰好就是一段长拒绝意见，写到第一条 violation 的 quote 附近就出现 `Expecting ',' delimiter`——这是 JSON 在一个完整值之后、闭合 `}`/`]` 之前结束时会报的错。旧代码没有记录 `finish_reason`，所以无法回放当次是否 `finish_reason=length`；但 480 token 的预算显然不足以稳定承载这种长拒绝 JSON。
2. **旧解析器太脆。** `parse_review` 取第一个 `{` 和最后一个 `}` 之间的全部内容交给 `json.loads`；模型只要在 JSON 后面多写一句带 `{}` 的备注，或 JSON 中一个引号/逗号出错，就整段作废。
3. **没有自动恢复。** `_run_review` 只调用一次审查模型，遇到 `ReviewParseError` 立刻抛 `EngineError`，整轮丢弃。演员用本地 8B 模型已生成的两轮表演（每轮约 220 秒）和旁白草稿全部没保存。
4. **错误诊断不完整。** `LlamaClient.last_metrics` 没有 `finish_reason`，timings 里也没有 `max_tokens`；错误提示只把 raw 截到前 240 字，既看不出是否被截断，也看不到预算。

## 修复

| 层 | 修改 |
|---|---|
| 预算默认 | `config.DEFAULT_SETTINGS.llm.max_tokens.reviewer` 和空白模板由 `480` → `1600`；引擎再设 `_REVIEW_MIN_TOKENS=1600` 下限，旧项目 settings 里即使写着 480/120，审查调用也会自动抬到安全预算 |
| 截断信号 | `llama_ccp/llm.py` 新增 `_finish_reason()`：从 OpenAI `choices[0].finish_reason` 与 llama-server `stop_type` 读取停止原因；写入 `last_metrics["finish_reason"]` 和 timings 的 `max_tokens` / `finish_reason` |
| 自动重试 | 审查输出格式失败时不再立刻放弃：最多 3 次格式尝试，预算 `max(1600, 设置值)` → 约 ×2 → 上限 4096 tokens；同一独立审查模型、同一审查卡、同一草稿，不改结论，只给更大输出空间并追加紧凑格式修复指令 |
| 截断专用指令 | 检测到 `finish_reason in (length, max_tokens, limit)` 时，提示「上次在结束前被截断」；若是普通 JSON 句法错，则给出具体解析错误；要求只输出 JSON、最多 1–2 条 violation、缩短 quote/reason/fix、务必闭合引号与括号 |
| 容错解析 | `parse_review` 改用 `json.JSONDecoder().raw_decode` 只读取第一个完整 JSON 值，忽略后续解释或带大括号的备注；去掉 BOM/零宽字符；报错带行列号 |
| 提示词收紧 | 审查卡明确：最多 4 条 violations、summary ≤ 80 字、quote ≤ 30 字、reason/fix ≤ 60 字，只保留最重要问题，减少长拒绝 JSON 的 token 压力 |
| 仍有确定性兜底 | 连续 3 次都失败仍按 fail-closed 处理：本轮不保存；错误包含尝试次数、预算、finish_reason、具体解析错误及 raw 片段，并提示更换 reviewer 或重试；不会把未审查草稿悄悄写入 |
| 审计 | 审查结果的 `review_attempts`、`review_budget` 写入审查条目，timings 新增 `max_tokens`、`finish_reason`，后续可直接排查 |

## 新增回归测试

`tests/test_independent_review.py` 新增 4 项（该文件共 9 项）：

1. 截断的 reviewer 第一次回复被自动以 2× 预算重试，并成功完成整轮（包含「格式修复」指令、timings 中 `finish_reason=length`、预算 1600→3200）。
2. 连续 3 次都不合法 → 抛出明确错误、3 次预算 `[1600, 3200, 4096]`、`state["rounds"] == []`，保持 fail-closed、不保存。
3. 带尾巴备注（备注里也有 `{}`）的合法审查 JSON 可正常解析（旧代码会失败）。
4. `_finish_reason` 与 `LlamaClient.last_metrics["finish_reason"]` 的 `length` 检测。

## 效果

- **修复前**：480 token 的拒绝意见一旦在 JSON 结束前被截断/句法损坏，单次解析失败直接丢弃整轮（实测约 7 分钟本地演员算力，外加旁白/审查调用）。
- **修复后**：同样故障注入下，第一次截断由 1600→3200 token 自动重试恢复；解析器对尾部备注宽容；最坏情况下 3 次重试后才报错，保留可解释的 finish_reason/预算/错误位置。
- 这不是「把同一次坏请求假装成功」：只增加**输出预算与格式恢复**，不改变独立审查的独立性、不降低判定标准、不在不合法时偷偷放行。

## 边界

- 真实 DeepSeek 当次调用的完整 raw 和 finish_reason 没被旧版本记录，无法在事后还原是否 `length`；本修复同时覆盖截断与非法 JSON 两种情况，并在下一次真实调用时记录 finish_reason。
- 默认 budget 提高会增加极少量的 reviewer 输出成本（只在实际需要重试时翻倍，成功一次通常仍约 200–400 tokens）。
- 全量回归测试：**160 项全部通过**（`build/review-upgrade-full-tests.log`）；独立审查专项 9 项全部通过。
