# 05: 超时重试、改写质量警告、队列治理与隐私裁剪

**What to build:** 为推理节点补齐长文批量改写场景下的容错、质量核对、多任务队列治理与隐私保护能力。推理超时或重试耗尽时安全失败并推进后续排队任务；改写结果中的关键事实标记变化自动产出质量警告供人工复核；多篇稿件连续提交时按容量与来源限制有序排队、裁剪旧历史正文而不损累计统计，并支持一键清空已结束任务正文。

**Blocked by:** 02: 上下文预算管理、执行前复核与可选上文锚点, 04: 改写任务并发仲裁、断点续跑与改写模式切换

**Status:** resolved

- [x] 超时与重试边界：首字超时（30 秒）与字间空闲超时（15 秒）直接将任务置为 `failed`（不重试）并推进队列；过滤思考内容后为空输出，或 `finish_reason=length` 发生截断时，单分片最多自动重试 1 次（截断时剩余预算允许则调大 `max_tokens`，否则拆为 2 个分片子请求；空输出按原参数重试），仍失败则置为 `failed`、保留已完成分片与错误信息并推进队列。
- [x] 改写质量警告：在剔除思考标签后对每个文本分片检查阿拉伯数字/小数/百分比变化（`number`）、日期表达变化（`date`）、英文单词/缩写/型号变化（`latin`）、书名号/引号内词语变化（`quoted`）及与原文相似度 ≥ 95%（`low_change`）；按 `missing`/`added` 结构持久化至分片并在 `segment_done` 与 `GET /api/jobs/{job_id}` 返回；质量警告绝不触发自动重试。
- [x] 队列与容量限制：`paused` 任务继续占据队首阻塞后续任务，但 `queue.max_pending_jobs`（默认 10）仅统计 `queued` 数量，队列满返回 `429`；超过 `limits.max_input_chars`（默认 20000）返回 `413`；队列中各任务正确返回从 1 开始的 `queue_position` 及各自的锁定 `mode`。
- [x] 历史裁剪与隐私清理：按 `history.max_finished_jobs`（默认 20）删除最早结束的任务行及分片，按 `history.max_retained_bodies`（默认 20，不大于前者）将超出上限的旧结束任务原文与改写正文置空（`has_text=false`），全过程不影响 `stats_totals`；`DELETE /api/history/texts` 仅清空 `completed`/`cancelled`/`failed` 任务的原文、分片原文与改写正文并返回 `cleared_jobs`，严禁触碰 `queued`/`running`/`pausing`/`paused` 任务。
- [x] 访问与日志安全：按 `security.allowed_networks` 校验来源网段，非允许来源返回 `403`；普通运行日志严禁打印或记录用户原文与改写正文。
- [x] 在测试接缝 1 中覆盖：首字/字间超时直接失败并推进队列、空输出与截断重试 1 次（含调大输出与拆 2 个子请求）、5 类质量警告检出且不重试、`max_pending_jobs` 与 `paused` 占位行为、`413`/`429`/`403` 错误码、历史裁剪保持 `stats_totals` 不变、`DELETE /api/history/texts` 保留活跃与排队任务正文，以及日志防正文泄漏校验。

## Comments

- 2026-11-28：已在集成分支 eat/edge-aigc-rewriter-mvp 完成实现并合并（合并提交 e510ae3，含代码审查修复提交 d1613c9）。已合入 feat/edge-aigc-rewriter-mvp，代码审查后补齐重试前流式重置信号与回归测试。
