# 01: 推理节点最小改写闭环与测试接缝 1 基线

**What to build:** 打通推理节点首条可端到端验证的垂直改写闭环。用户可通过工作台 HTTP 接口提交单篇中文原文创建改写任务，推理节点在单进程单 Worker 下将原文按自然段、句末标点与启发式长度切分为多个文本分片并保留原分隔符，经统一的推理引擎抽象接口逐片流式改写、按原段落与空行结构拼装最终正文；每个文本分片完成后以原子幂等事务写入 SQLite（开启 WAL、外键与版本迁移）并维护累计统计；同时通过 HTTP 快照/查询接口与 WebSocket 实时事件流（带启动标识 `boot_id` 与内存单调递增 `seq`，建连首帧必推 `snapshot`）对外暴露任务进度、流式增量与统计，并建立基于真实 HTTP/WS + 真实 SQLite + 假流式推理引擎的测试接缝 1。

**Blocked by:** None (can start immediately)

**Status:** resolved

- [x] 推理节点提供统一的推理引擎抽象接口（流式生成规范化事件、Token 计数与上下文信息查询、健康状态查询），首期可注入假流式推理引擎，不把具体引擎实现细节耦合进调度、存储或接口层。
- [x] `POST /api/jobs` 可接收合法中文原文与可选 `mode`（省略时绑定当前 `default_mode`），在一个数据库事务内同时创建任务与全部文本分片并返回 `201 Created`（含完整 `JobSummary` 与 `budget_source`）；空文本返回 `400`，非法 `mode` 返回 `422`。
- [x] 单个改写任务按 FIFO 单任务执行，顺序推理每个文本分片并在拼装最终正文时严格还原原分隔符（`\n\n`、`\n` 或段内空串），仅修剪各分片输出首尾空白、不破坏内部换行。
- [x] SQLite 启用 WAL、`busy_timeout=5000ms`、`foreign_keys=ON` 与 `PRAGMA user_version=1` 迁移机制，并在任务结束及每 10 分钟执行 `wal_checkpoint(PASSIVE)`；分片提交事务在单事务内完成分片写入（幂等跳过已 `done` 分片）、任务汇总更新与任务完成时的 `stats_totals` 累计，任一步失败整体回滚。
- [x] 实现符合 `workbench-api-v1` 契约的 `GET /api/health`、`GET /api/snapshot`、`GET /api/jobs`、`GET /api/jobs/{job_id}`（不存在返 `404`）、`GET /api/stats` 及 `GET /ws`。
- [x] 每次服务启动生成新的 `boot_id`，内存 `seq` 从 1 全局递增；WebSocket 建连时在同一临界区生成快照并注册连接，首条消息必为 `snapshot`，随后按连续 `seq` 推送 `token_delta`、`segment_done`、`job_updated`、`stats_updated` 与 `device_status`。
- [x] 实时速度 `tok_per_sec_est` 按最近 3 秒滑窗输出字符数 × 校准系数（冷启动 0.7，完成后取最近分片真实 Token/字符比）计算；任务平均速度 `avg_tok_per_sec` 与 `duration_s` 仅基于真实生成 Token 数与实际推理耗时计算。
- [x] 测试接缝 1 自动化测试套件通过：通过真实 FastAPI HTTP/WS 端点、临时 SQLite 与假流式推理引擎验证完整提交、多片流式输出、段落空行保真、分片幂等与事务回滚、`snapshot` 首帧与 `seq` 连续性及累计统计准确性。

## Comments

- 2026-11-28：已在集成分支 eat/edge-aigc-rewriter-mvp 完成实现并合并（合并提交 508b96f，含代码审查修复提交 d1613c9）。已合入 feat/edge-aigc-rewriter-mvp，并通过全部 pytest 回归与代码审查。
