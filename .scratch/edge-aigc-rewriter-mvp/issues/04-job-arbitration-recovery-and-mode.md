# 04: 改写任务并发仲裁、断点续跑与改写模式切换

**What to build:** 为改写任务建立严格、无竞态的生命周期控制能力。用户可通过工作台控制接口对改写任务执行分片边界暂停、断点继续或立即取消，任意并发触发均经唯一锁内仲裁与单调递增的 `control_version` 裁决；推理节点意外重启后自动保留已完成文本分片并进入 `paused` 等待用户决定；同时支持动态切换全局默认改写模式而不干扰任何已提交任务的锁定模式。

**Blocked by:** 01: 推理节点最小改写闭环与测试接缝 1 基线

**Status:** resolved

- [x] 建立唯一的异步锁内状态仲裁入口，所有状态迁移（工作台控制、显示终端指令、Worker 分片完成/失败、服务启动恢复）均通过该入口按完整状态迁移表校验、递增持久化 `control_version` 并落库；异步锁仅包裹极短内存与落库临界区，绝不包住推理 I/O。
- [x] Worker 在分片生成结束、分片落盘前、状态迁移前与启动下一分片前四个检查点核对 `control_version`，发现变化后在锁内重读最新状态再决定动作。
- [x] 实现 `POST /api/jobs/{job_id}/pause`、`POST /api/jobs/{job_id}/resume`、`POST /api/jobs/{job_id}/cancel`（任务不存在返 `404`）：
  - `running` 收到 `pause` 进入 `pausing`，当前分片完成后若仍有剩余则入 `paused`，若为最后一片则直接 `completed`；
  - `pausing` 收到 `resume` 撤销暂停回到 `running`；
  - `running` / `pausing` 收到 `cancel` 立即置为 `cancelled`、中止正在进行的流式推理并丢弃晚到的分片结果（不写库、不改状态）；
  - `paused` 收到 `resume` 从首个 `pending` 文本分片继续执行，收到 `cancel` 进入 `cancelled`；
  - `queued` 收到 `cancel` 进入 `cancelled`，收到 `pause` / `resume` 返回 `200` 且 `ok=false`；
  - 终态任务不可逆，收到任意指令返回 `200` 且 `ok=false` 并附真实状态与版本；非终态重复同一指令返回 `ok=true` 且状态与版本不变。
- [x] 服务启动恢复时，将数据库中残留的 `running` / `pausing` 任务经仲裁转为 `paused`（`control_version` 加 1）；恢复执行时按 `input_hash` 校验文本分片内容未被篡改，且绝不重复推理已 `done` 分片。
- [x] 实现 `PUT /api/mode`，持久化更新 `default_mode` 并广播 `mode_changed`（带 `source`）；仅影响之后未显式指定 `mode` 的新任务，已存在任务的锁定 `job_mode` 保持不变。
- [x] 在测试接缝 1 中全面验证：`pause → cancel → 分片恰好完成` 的并发竞态（最终为 `cancelled` 且晚到结果不落库）、`pausing` 末片完成优先于暂停、`pausing` 撤销暂停、终态与幂等语义、`control_version` 单调递增、验证锁不阻塞并发推理、重启后断点无损续跑，以及 `default_mode` 与 `job_mode` 隔离。

## Comments

- 2026-11-28：已在集成分支 eat/edge-aigc-rewriter-mvp 完成实现并合并（合并提交 e996068，含代码审查修复提交 d1613c9）。已合入 feat/edge-aigc-rewriter-mvp，单锁仲裁、control_version 与崩溃续跑回归全部通过。
