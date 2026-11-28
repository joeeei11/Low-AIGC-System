# 03: llama-server 推理引擎适配器与流式思考标签过滤

**What to build:** 实现面向本地 `llama-server` 的真实推理引擎适配器，使推理节点能够真正驱动量化中文改写模型（`qwen3-merged-aigc_zhv3-Q4_K_M.gguf`）进行 3 种改写模式的流式推理，并在适配器边界内彻底屏蔽模型思考内容、精准核算 Token 与速度、及时发现引擎健康状态并在取消时真正释放推理连接。

**Blocked by:** 01: 推理节点最小改写闭环与测试接缝 1 基线, 02: 上下文预算管理、执行前复核与可选上文锚点

**Status:** resolved

- [x] 实现 3 种改写模式预设（`conservative`、`standard`、`deep`）的采样参数与提示词约束（所有预设均强约束不得改动数字、日期、百分比、专有名词与事实结论），调用 `llama-server` 流式接口时传入 `stream: true`、`reasoning: "off"` 与 `chat_template_kwargs: {"enable_thinking": false}`。
- [x] 在适配器内为每个分片请求维护独立的流式思考标签状态机 `ThinkingFilter`（`NORMAL` / `PENDING_TAG` / `THINKING`），默认大小写不敏感支持可配置的 `think` 与 `thinking` 标签：支持标签跨多帧 SSE 拆分、孤立闭合标签丢弃、未闭合思考块与结尾半截 `<...` 标签在 `finalize()` 时全部丢弃，确保任何思考内容绝不推送给工作台。
- [x] 适配器直接丢弃上游返回中的 `reasoning_content` 字段，不依赖上层清洗。
- [x] 精确 Token 预算与计数：启动时及引擎每次恢复就绪后调用 `/props` 读取实际 `n_ctx`（失败回退配置值并在健康响应 `warnings` 中告警）；通过 `/apply-template` 展开真实模板后再调用 `/tokenize` 计数；不以 SSE 帧次数作为 Token 数，分片结束时优先读取流式末帧 `timings` / `usage` 的真实生成 Token 数，缺失时降级调用 `/tokenize` 对最终正文计数。
- [x] 每 2 秒轮询 `llama-server` 的 `/health`，将引擎状态准确映射为 `ready` / `loading` / `error`，变化时对外广播 `device_status`。
- [x] 改写任务被取消时，适配器立即中止对应的异步流式请求并主动关闭底层 `httpx` 连接。
- [x] 在测试接缝 1 中将替身下沉至 `httpx.MockTransport` 回放 SSE 与 HTTP 响应，全面验证跨帧拆分 `<thi`+`nk>`、未闭合、半截结尾、孤立闭合、`thinking` 变体、`reasoning_content` 丢弃、多 Token 合并推送计数与 `timings`/`usage` 缺失降级、`/props` 与 `/apply-template`+`/tokenize` 预算计算，以及取消时流式连接被关闭。

## Comments

- 2026-11-28：已在集成分支 eat/edge-aigc-rewriter-mvp 完成实现并合并（合并提交 dd5628b，含代码审查修复提交 d1613c9）。已合入 feat/edge-aigc-rewriter-mvp，代码审查后补齐惰性 httpx 客户端与 8181 默认端口对齐。
