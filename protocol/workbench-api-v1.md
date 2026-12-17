# Web 工作台 ↔ 推理节点 HTTP / WebSocket 接口协议 (v1)

本协议是 **工作台（`web/`）** 与 **推理节点（`server/`）** 之间唯一的接口字段契约。字段名、枚举与事件格式以本文为准，不得私自改名。

## 0. 公共约定

### 0.1 枚举

| 字段 | 取值 |
| --- | --- |
| 改写模式 `mode` / `default_mode` | `conservative`（保守润色）、`standard`（标准降AI，默认）、`deep`（深度改写） |
| 算力功耗档位 `power_profile` | `eco`（节能 · 500 MHz + 1.5s 冷却）、`balanced`（均衡 · 800 MHz + 0.4s 冷却，默认）、`performance`（性能 · 950 MHz 满频） |
| 任务状态 `status` | `queued`、`running`、`pausing`、`paused`、`completed`、`cancelled`、`failed` |
| 引擎状态 `engine_state` | `ready`（就绪）、`loading`（加载中）、`error`（异常或不可达） |
| 预算来源 `budget_source` | `engine`（精确计数）、`estimate`（保守估算，任务开始前会用精确计数重切） |
| 质量警告类型 `warnings[].type` | `number`、`date`、`latin`、`quoted`、`low_change`、`dedup_prefix` |

- 时间戳统一为 Unix 秒。
- `tok_per_sec_est` 是**估算值**（界面显示带“≈”）；`avg_tok_per_sec` 是基于真实 Token 数的**精确值**。

### 0.2 任务摘要对象 `JobSummary`

在快照、列表与事件中复用：

```json
{
  "job_id": "job_20261128_001",
  "status": "running",
  "mode": "standard",
  "control_version": 7,
  "source_preview": "原文开头前 40 字...",
  "source_chars": 1420,
  "output_chars": 560,
  "seg_done": 2,
  "seg_total": 5,
  "progress_pct": 40,
  "generated_tokens": 410,
  "avg_tok_per_sec": 10.6,
  "duration_s": 38.7,
  "warnings_count": 1,
  "has_text": true,
  "queue_position": null,
  "error": null,
  "created_at": 1795710000,
  "started_at": 1795710001,
  "finished_at": null
}
```

- `mode` 为该任务的锁定模式（创建时快照绑定，之后不变）。
- `control_version`：每次成功的状态迁移加 1；客户端收到更小的版本时丢弃。
- `queue_position`：仅 `queued` 任务有值（从 1 开始），其余为 `null`。
- `duration_s`：实际推理耗时（不含暂停与排队）。

### 0.3 容量与限制

| 配置项 | 默认值 | 说明 |
| --- | --- | --- |
| `queue.max_pending_jobs` | 10 | 只统计 `queued`；`paused` 不占名额，但会阻塞后续任务 |
| `history.max_finished_jobs` | 20 | 最近已结束任务保留条数 |
| `history.max_retained_bodies` | 20 | 保留正文的已结束任务条数，超出后正文置空（`has_text=false`） |
| `limits.max_input_chars` | 20000 | 单次提交最大字数 |

---

## 1. HTTP REST API

### 1.1 `GET /api/health` — 健康与设备状态

```json
{
  "ok": true,
  "boot_id": "b_1795709000_ab12",
  "node_id": "nd_rk3576_a4e91c02",
  "node_name": "泰山派 3M-RK3576",
  "engine_state": "ready",
  "n_ctx": 2048,
  "effective_context_tokens": 1024,
  "tokenizer_source": "engine",
  "display_connected": true,
  "display_transport": "usb_serial",
  "node_ip": "192.168.1.50",
  "default_mode": "standard",
  "warnings": []
}
```

- `node_id` / `node_name` 为向后兼容扩展字段：`node_id` 持久化于 SQLite `settings` 表，用于移动工作台跨 IP 自动重连。
- `effective_context_tokens` = min(`n_ctx`, `quality_window_tokens`)。
- `/props` 读取失败、改用配置值等情况放在 `warnings` 中（字符串数组）。

### 1.2 `GET /api/snapshot` — 全量快照

与 WebSocket 首条 `snapshot` 事件的 `data` 结构一致，另带 `boot_id` 与 `seq`：

```json
{
  "boot_id": "b_1795709000_ab12",
  "seq": 128,
  "engine_state": "ready",
  "display_connected": true,
  "display_transport": "usb_serial",
  "node_ip": "192.168.1.50",
  "default_mode": "deep",
  "active_job": {
    "job_id": "job_20261128_001",
    "status": "running",
    "mode": "standard",
    "control_version": 7,
    "source_preview": "原文开头前 40 字...",
    "source_chars": 1420,
    "output_chars": 560,
    "seg_done": 2,
    "seg_total": 5,
    "progress_pct": 40,
    "generated_tokens": 410,
    "avg_tok_per_sec": 10.6,
    "duration_s": 38.7,
    "warnings_count": 1,
    "has_text": true,
    "queue_position": null,
    "error": null,
    "created_at": 1795710000,
    "started_at": 1795710001,
    "finished_at": null,
    "budget_source": "engine",
    "tok_per_sec_est": 11.4,
    "output_text": "已完成的第 1、2 分片按原段落结构拼装后的正文...",
    "current_segment_text": "第 3 分片已过滤思考内容的实时文本..."
  },
  "queue": ["JobSummary ..."],
  "recent_jobs": ["JobSummary ..."],
  "stats": {
    "total_jobs": 12,
    "total_chars": 18420,
    "total_generated_tokens": 26310,
    "avg_tok_per_sec": 10.8,
    "last_duration_s": 24.5
  }
}
```

- `active_job`：当前处于 `running` / `pausing` / `paused` 的任务（最多一个），没有时为 `null`。
- `queue`：按执行顺序排列的 `queued` 任务。
- `recent_jobs`：最近已结束任务，按结束时间倒序，最多 `history.max_finished_jobs` 条。

### 1.3 `POST /api/jobs` — 提交改写任务

- 请求体：

  ```json
  {"text": "待改写的完整中文原文...", "mode": "standard"}
  ```

  `mode` 可省略，省略时绑定当前 `default_mode`。
- 错误码：

| 情况 | 状态码 | 响应 |
| --- | --- | --- |
| 文本为空 | `400` | `{"detail":"文本不能为空"}` |
| 超过 `limits.max_input_chars` | `413` | `{"detail":"文本超过单次最大长度限制"}` |
| `queued` 数量已达 `queue.max_pending_jobs` | `429` | `{"detail":"任务队列已满，请稍后再试"}` |
| `mode` 非法 | `422` | 校验错误详情 |
| 来源不在 `security.allowed_networks` | `403` | `{"detail":"访问来源不被允许"}` |

- 成功（`201 Created`）：返回新任务的 `JobSummary`，并附 `budget_source`。

### 1.4 `GET /api/jobs?limit=20` — 队列与最近任务列表

```json
{"active_job": "JobSummary | null", "queue": ["JobSummary ..."], "recent_jobs": ["JobSummary ..."]}
```

### 1.5 `GET /api/jobs/{job_id}` — 任务详情（查看与复制）

```json
{
  "job_id": "job_20261128_000",
  "status": "completed",
  "mode": "conservative",
  "control_version": 9,
  "budget_source": "engine",
  "source_text": "完整原文（已清空时为 null）",
  "output_text": "按原段落与空行拼装的完整改写结果（已清空时为 null）",
  "source_chars": 950,
  "output_chars": 932,
  "seg_done": 3,
  "seg_total": 3,
  "generated_tokens": 702,
  "avg_tok_per_sec": 10.6,
  "duration_s": 18.2,
  "warnings_count": 1,
  "has_text": true,
  "error": null,
  "created_at": 1795709500,
  "started_at": 1795709501,
  "finished_at": 1795709519,
  "segments": [
    {
      "seg_index": 0,
      "seg_status": "done",
      "input_text": "该分片原文（已清空时为 null）",
      "output_text": "该分片改写结果（已清空时为 null）",
      "output_chars": 310,
      "generated_tokens": 236,
      "finish_reason": "stop",
      "retry_count": 0,
      "warnings": [
        {"type": "number", "missing": ["3.5%"], "added": ["35%"]}
      ]
    }
  ]
}
```

- 任务不存在返回 `404`。
- `warnings[].missing`：原文中有、改写结果中没有的项；`added`：改写结果中新出现的项。`low_change`、`dedup_prefix` 类型两个数组为空。

### 1.6 任务控制

- `POST /api/jobs/{job_id}/pause`
- `POST /api/jobs/{job_id}/resume`
- `POST /api/jobs/{job_id}/cancel`

响应：

```json
{"ok": true, "job_id": "job_20261128_001", "status": "pausing", "control_version": 8}
```

- 迁移规则见 `spec.md` 第 4 节迁移表。
- 重复同一指令（如对 `paused` 再发 pause）：`ok=true`，状态与版本不变。
- 终态任务或不支持的迁移（如对 `queued` 发 pause）：仍返回 `200`，`ok=false`，并附真实 `status` 与 `control_version`；前端以返回值为准。
- 任务不存在返回 `404`。

### 1.7 `PUT /api/mode` — 切换默认改写模式

- 请求体：`{"mode": "deep"}`
- 响应：`{"ok": true, "default_mode": "deep"}`
- 只对之后提交且未指定 `mode` 的任务生效，不改变任何已有任务的锁定模式；同时广播给所有工作台与显示终端。

### 1.8 `GET /api/stats` — 历史累计统计

返回结构同快照中的 `stats`。统计来自累计计数表，不受历史裁剪影响。

### 1.9 `DELETE /api/history/texts` — 清空已结束任务正文

- 只清理 `completed` / `cancelled` / `failed` 任务的原文、分片原文与改写正文（`has_text` 置为 `false`），保留元数据与 Token 统计。
- 不触碰 `queued` / `running` / `pausing` / `paused` 任务。
- 响应：`{"ok": true, "cleared_jobs": 5}`

### 1.10 `GET /api/system/metrics` — 节点只读硬件遥测

供移动工作台 `设备` 标签页按需轮询（建议 2s 周期，仅停留在该页时轮询），复用 RK3576 系统采集逻辑；非 Linux 宿主优雅降级返回 `available: false`：

```json
{
  "available": true,
  "soc_temp_c": 51.8,
  "npu_temp_c": 50.8,
  "cpu_temp_c": 52.7,
  "npu_freq_mhz": 950,
  "npu_busy": false,
  "cpu_load_pct": 24,
  "mem_used_mb": 1842,
  "mem_total_mb": 3890,
  "wifi_rssi_dbm": -48,
  "uptime_s": 14280,
  "stm32_detected": true,
  "stm32_port": "/dev/ttySTM32",
  "power_profile": "balanced",
  "npu_governor": "rknpu_ondemand",
  "npu_max_freq_mhz": 800
}
```

### 1.13 `GET /api/system/power` 与 `PUT /api/system/power` — 算力与功耗档位控制

- `GET /api/system/power` 返回当前档位与硬件生效状态：

```json
{
  "ok": true,
  "profile": "balanced",
  "npu_governor": "rknpu_ondemand",
  "npu_max_freq_mhz": 800,
  "npu_cur_freq_mhz": 800,
  "cooldown_s": 0.4,
  "applied_to_hardware": true
}
```

- `PUT /api/system/power` 请求体 `{"profile": "eco" | "balanced" | "performance"}`：持久化至 SQLite、真实写入 RK3576 NPU `devfreq`（非 Linux 优雅降级返回 `applied_to_hardware: false`），并广播 WebSocket `power_changed` 事件。

### 1.11 `POST /api/jobs/{job_id}/segments/{seg_index}/retry` — 单分片局部重改

对已保存原文的单分片重新执行一次本地模型改写并原地落盘，同时重拼任务完整 `output_text`：

- 请求体（可为空对象 `{}`）：`{"mode": "deep"}`（`mode` 可省略，省略时沿用该任务锁定模式）。
- 若当前推理节点正有任务处于 `running`/`pausing`，返回 `409 Conflict`；任务或分片不存在返回 `404`；正文已被清空返回 `409`。
- 响应：

```json
{
  "ok": true,
  "job_id": "job_20261128_000",
  "seg_index": 1,
  "segment": {"seg_index": 1, "seg_status": "done", "input_text": "...", "output_text": "...", "output_chars": 120, "generated_tokens": 95, "finish_reason": "stop", "retry_count": 1, "warnings": []},
  "output_text": "重拼后的完整改写正文...",
  "output_chars": 932,
  "warnings_count": 0
}
```

### 1.12 `POST /api/jobs/{job_id}/segments/{seg_index}/revert` — 单分片还原原文

将指定分片的 `output_text` 原地还原为 `input_text`，清空该分片质量警告并重拼任务完整 `output_text`，响应结构同 `1.11`。

---

## 3. 局域网 UDP 广播发现协议（UDP 8001）

用于移动工作台在局域网内零配置发现推理节点（推理节点可通过 `AIGC_DISCOVERY_ENABLED=false` 关闭，端口可通过 `AIGC_DISCOVERY_PORT` 配置，默认 `8001`）：

- **探测请求帧（移动端向 `255.255.255.255:8001` 广播）**：

  ```json
  {"type": "aigc_discover", "version": 1}
  ```

- **响应帧（推理节点单播回复请求来源地址）**：

  ```json
  {
    "type": "aigc_node",
    "version": 1,
    "node_id": "nd_rk3576_a4e91c02",
    "node_name": "泰山派 3M-RK3576",
    "http_port": 8000,
    "node_ip": "192.168.1.50",
    "engine_state": "ready",
    "display_connected": true
  }
  ```

---

## 2. WebSocket 实时事件流（`GET /ws`）

### 2.1 一致性规则

- 每条消息都是 JSON 对象，必带 `seq`（服务端内存中全局单调递增，每次服务启动从 1 重新计数）与 `event`。
- 连接建立后，服务端**首条消息必为 `snapshot`**；快照生成与连接注册在同一临界区完成，之后推给该连接的事件 `seq` 都大于快照的 `seq`。
- 客户端处理规则：
  1. 收到 `snapshot`：整体替换本地状态，记 `last_seq = seq`、`boot_id`。
  2. 收到 `seq = last_seq + 1`：应用并更新 `last_seq`。
  3. 收到 `seq ≤ last_seq`：丢弃。
  4. 收到 `seq > last_seq + 1`（断档）：主动关闭并重连，以新快照为准。
- 不提供历史事件补发；**快照是恢复一致性的唯一权威来源**。

### 2.2 `snapshot` — 全量快照

```json
{"seq":128,"event":"snapshot","boot_id":"b_1795709000_ab12","data":{"engine_state":"ready","display_connected":true,"display_transport":"usb_serial","node_ip":"192.168.1.50","default_mode":"deep","active_job":null,"queue":[],"recent_jobs":[],"stats":{"total_jobs":12,"total_chars":18420,"total_generated_tokens":26310,"avg_tok_per_sec":10.8,"last_duration_s":24.5}}}
```

`data` 结构同 `GET /api/snapshot`（不含 `boot_id`、`seq`）。

### 2.3 `token_delta` — 当前分片流式增量（已过滤思考内容）

```json
{"seq":129,"event":"token_delta","job_id":"job_20261128_001","seg_index":2,"delta":"自然流畅的改写片段","tok_per_sec_est":11.8}
```

### 2.4 `segment_done` — 分片完成并已落盘

```json
{"seq":130,"event":"segment_done","job_id":"job_20261128_001","seg_index":2,"seg_done":3,"seg_total":5,"progress_pct":60,"generated_tokens":231,"retry_count":0,"warnings":[{"type":"date","missing":["2025年3月"],"added":["2024年3月"]}],"output_text":"第 1~3 分片按原段落结构拼装后的完整正文"}
```

### 2.5 `job_updated` — 任务创建、状态变化或队列变化

```json
{"seq":131,"event":"job_updated","job":{"job_id":"job_20261128_001","status":"paused","mode":"standard","control_version":8,"seg_done":3,"seg_total":5,"progress_pct":60,"queue_position":null,"error":null},"queue_len":1}
```

- `job` 为 `JobSummary`（示例中省略了部分字段，实际下发完整对象）。
- `queue_len`：当前 `queued` 任务数。

### 2.6 `mode_changed` — 默认改写模式变更

```json
{"seq":132,"event":"mode_changed","default_mode":"deep","source":"display_terminal"}
```

`source` 取值：`workbench`、`display_terminal`。

### 2.7 `stats_updated` — 累计统计刷新

```json
{"seq":133,"event":"stats_updated","stats":{"total_jobs":13,"total_chars":19840,"total_generated_tokens":28020,"avg_tok_per_sec":10.9,"last_duration_s":21.3}}
```

### 2.8 `device_status` — 引擎或显示终端状态变化

```json
{"seq":134,"event":"device_status","engine_state":"loading","display_connected":true,"display_transport":"usb_serial","node_ip":"192.168.1.50"}
```
