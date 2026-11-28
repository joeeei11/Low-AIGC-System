# 推理节点 ↔ 显示终端 JSON-Lines 通信协议 (v1)

本协议是 **推理节点（RK3576）** 与 **显示终端（ESP32-C3）** 之间唯一的双向消息字段契约。协议与物理传输解耦，首期承载于 USB 串口（`115200 8N1`），二期可复用于局域网 Wi-Fi。物理链路见 ADR-0004：RK3576 USB-HOST → 实战派板载 USB 转串口芯片 → ESP32-C3 UART0。

## 0. 基本帧约定

- 编码：UTF-8，每条消息为单行紧凑 JSON，以 `\n`（LF）结尾。
- 单帧长度 ≤ 512 字节；显示终端行缓冲固定为 `UART_RX_LINE_MAX = 1024` 字节。
- 公共字段：`v`（协议版本，当前为 `1`，必填）、`type`（消息类型，必填）。

### 0.1 帧过滤与丢弃规则（双端强制）

按 `\n` 切行，以下情况**整帧丢弃**，继续解析下一行，不得断开连接、崩溃或阻塞 UI：

1. 去除首尾空白后不以 `{` 开头或不以 `}` 结尾（ROM 启动日志、普通文本）；
2. 不是合法 JSON 对象，或缺少字符串类型的 `type`；
3. `v` 不等于 `1`；
4. `type` 未知，或 `action`、`mode`、`state`、`engine_state` 取值不在枚举内；
5. 行长度超过 `UART_RX_LINE_MAX`：丢弃已接收内容，并一直丢弃到下一个 `\n` 之后再恢复解析。

显示终端使用零动态分配的 JSON 解析器（`jsmn`，静态 token 数组）；token 数组溢出也按非法帧丢弃。

### 0.2 串口打开与设备发现（推理节点，强制）

- 实战派一键下载电路由 DTR/RTS 控制 ESP32-C3 的 EN（复位）与 GPIO9（启动模式）。打开和关闭串口时必须：关闭硬件流控（`dsrdtr=False`、`rtscts=False`），打开前预置 `dtr=False`、`rts=False`，并关闭 Linux `termios` 的 `HUPCL`。
- 优先使用配置的固定路径（`udev` 软链 `/dev/ttyESP32` 或 `/dev/serial/by-id/...`），不得硬编码 `/dev/ttyACM0` 或单一芯片 VID:PID。
- 自动发现模式下**严禁向陌生串口发送任何数据**：只在上述无复位配置下打开候选 USB 串口，被动监听显示终端主动发出的合法 `ping`，收到后锁定配对。

## 1. 枚举与字段语义

| 字段 | 取值 |
| --- | --- |
| `state`（任务状态） | `idle`、`queued`、`running`、`pausing`、`paused`、`completed`、`cancelled`、`failed` |
| `engine_state`（引擎状态） | `ready`、`loading`、`error` |
| `default_mode` / `job_mode` / `mode` | `conservative`、`standard`、`deep`；`job_mode` 在空闲时为 `""` |
| `action` | `pause`、`resume`、`cancel`、`set_mode` |

- **`default_mode`**：默认改写模式，新提交任务生效，是「设置与模式页」的高亮项。
- **`job_mode`**：当前运行或暂停任务的锁定模式。
- **`tok_per_sec_est`**：估算的实时速度，屏幕显示为“≈ x tok/s”。
- **`avg_tok_per_sec`**：基于真实 Token 数的平均速度。

## 2. 下行消息（推理节点 → 显示终端）

### 2.1 `heartbeat` — 节点与引擎状态（每 2 秒）

```json
{"v":1,"type":"heartbeat","engine_state":"ready","transport":"usb_serial","node_ip":"192.168.1.50","default_mode":"standard"}
```

### 2.2 `job_state` — 当前任务状态（状态变化时立即推送；运行中最多每 250 ms 推送一次）

```json
{"v":1,"type":"job_state","state":"running","queue_len":1,"seg_done":2,"seg_total":5,"progress_pct":40,"tok_per_sec_est":11.4,"job_mode":"standard","default_mode":"deep"}
```

- `queue_len`：`queued` 任务数（不含运行或暂停中的任务）。
- 空闲时 `state` 为 `idle`，`seg_done`、`seg_total`、`progress_pct`、`tok_per_sec_est` 为 `0`，`job_mode` 为 `""`。

### 2.3 `stats` — 历史累计统计（任务完成时及重连快照时推送）

```json
{"v":1,"type":"stats","total_jobs":12,"total_chars":18420,"avg_tok_per_sec":10.8,"last_duration_s":24.5}
```

### 2.4 `ack` — 指令确认（收到 `cmd` 后立即回复）

```json
{"v":1,"type":"ack","cmd_id":42,"ok":true,"state":"pausing","job_mode":"standard","default_mode":"deep"}
```

- 终态任务或不合法迁移：`ok=false`，并附真实 `state`、`job_mode`、`default_mode`，随后补推一条最新 `job_state`。
- 重复同一指令：`ok=true`，状态不变。

## 3. 上行消息（显示终端 → 推理节点）

### 3.1 `ping` — 终端心跳（每 2 秒，同时用于自动发现配对）

```json
{"v":1,"type":"ping","fw":"0.1.0"}
```

### 3.2 `cmd` — 触控指令（`cmd_id` 从 1 起递增，上电后重新计数）

```json
{"v":1,"type":"cmd","cmd_id":42,"action":"pause"}
{"v":1,"type":"cmd","cmd_id":43,"action":"resume"}
{"v":1,"type":"cmd","cmd_id":44,"action":"cancel"}
{"v":1,"type":"cmd","cmd_id":45,"action":"set_mode","mode":"deep"}
```

`pause` / `resume` / `cancel` 作用于当前活跃任务（`running` / `pausing` / `paused`）；没有活跃任务时回复 `ok=false`。

## 4. 心跳、断连与状态分离

| 参数 | 值 |
| --- | --- |
| `ping` 周期（显示终端 → 推理节点） | 2 秒 |
| `heartbeat` 周期（推理节点 → 显示终端） | 2 秒 |
| 离线判定 | 6 秒未收到对端任何有效帧 |
| 重连快照 | 配对或重连成功后立即下发 `heartbeat` → `job_state` → `stats` |
| 引擎健康轮询 | 推理节点每 2 秒查询 `llama-server` 的 `/health` |

- **链路状态**（`online` / `offline`）由各端本地根据是否在 6 秒内收到有效帧判定，不在协议中传输。
- **引擎状态**（`engine_state`）由 `heartbeat` 下发，与链路状态相互独立：链路在线但 `engine_state` 为 `loading` / `error` 时，显示终端显示“已连接 · 引擎未就绪”，不得显示为离线。
- 链路离线期间，显示终端保留最后一次状态并置灰，同时禁用控制按钮。
