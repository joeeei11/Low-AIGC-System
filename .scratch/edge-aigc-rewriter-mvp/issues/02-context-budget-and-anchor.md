# 02: 上下文预算管理、执行前复核与可选上文锚点

**What to build:** 为改写任务引入独立的上下文预算管理器与两阶段校验机制，确保任意长度的中文稿件都能严格落在模型有效上下文窗口内，避免截断或超窗失败。同时支持默认关闭的可选上文锚点机制，在开启时提供前片末句参考并自动消除复读前缀。

**Blocked by:** 01: 推理节点最小改写闭环与测试接缝 1 基线

**Status:** resolved

- [x] 独立实现上下文预算管理器，仅依赖推理引擎抽象接口提供的上下文长度与 Token 计数能力；有效上下文取 `min(n_ctx, quality_window_tokens)`（默认 `n_ctx=2048`、`quality_window_tokens=1024`），`n_batch` 不参与预算计算。
- [x] 严格执行预算公式 `T_request + T_output + T_margin <= T_context`（默认 `safety_margin_tokens=64`、`min_output_tokens=128`、`output_ratio=1.5`），将计算出的 `T_output` 作为每次请求的 `max_tokens`；若连 `min_output_tokens` 均放不下则继续细切。
- [x] 提交阶段按约 300 汉字启发式长度（自然段 → 中文句末标点 → 安全长度）切分并用当时可用方式校验，在任务上持久化 `budget_source`（`engine` 或降级保守估算 `estimate`：非 ASCII 按 1 Token/字、ASCII 按 0.5 Token/字符）。
- [x] 执行前复核：任务启动时若 `budget_source=estimate` 且尚无已完成文本分片，在引擎可用时使用精确计数重新切分整个任务并更新 `seg_total`；每个文本分片发请求前再次精确复核，若因上文锚点等原因超预算，在该文本分片内部拆为多个分片子请求顺序执行并合并输出，保持 `seg_total` 与分片编号不变。
- [x] `GET /api/health` 正确返回当前 `n_ctx`、`effective_context_tokens`、`tokenizer_source` 与降级告警信息。
- [x] 实现配置项 `context_anchor.enabled`（默认 `false`）：关闭时不附带上文锚点；开启后在后续分片提示词中附带前一分片改写结果的最后 1 句（不超过 50 字，明确仅作语气参考禁止输出）并将其 Token 计入 `T_request`；若新分片输出开头与锚点或上一分片结尾连续重复 ≥ 10 字，自动剔除重复前缀并记录 `dedup_prefix` 质量警告。
- [x] 在测试接缝 1 中覆盖：`n_ctx` 小于 `quality_window_tokens` 时取较小值、`estimate` 任务在执行前重切、单分片超预算拆分为多个分片子请求且 `seg_total` 不变、段落与空行保真、上文锚点默认关闭以及开启后的预算计入与重复前缀剔除。

## Comments

- 2026-11-28：已在集成分支 eat/edge-aigc-rewriter-mvp 完成实现并合并（合并提交 98fb97f，含代码审查修复提交 d1613c9）。已合入 feat/edge-aigc-rewriter-mvp，并通过上下文预算/重切/分片子请求/可选锚点回归测试。
