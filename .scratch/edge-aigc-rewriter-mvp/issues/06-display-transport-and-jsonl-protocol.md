# 06: 推理节点显示终端传输层与双向 JSON-Lines 协议

**What to build:** 在推理节点打通与显示终端的双向状态同步与触控指令闭环，并将消息协议与物理传输解耦（首期 USB 串口，预留局域网 Wi-Fi 扩展点）。插上 Type-C 线后即可在不误复位显示终端的前提下被动配对，持续同步链路状态、引擎状态、任务进度与统计，并将显示终端发来的暂停、继续、取消与默认改写模式切换指令经统一仲裁执行后实时反映到工作台。

**Blocked by:** 04: 改写任务并发仲裁、断点续跑与改写模式切换

**Status:** resolved

- [x] 实现与物理介质解耦的显示终端传输抽象接口与 JSON-Lines 编解码层，严格遵守 `display-jsonl-v1` 的单行紧凑 JSON（`\n` 结尾、≤ 512 字节）与字段枚举，不下发任何动态改写正文。
- [x] 强制执行逐行帧过滤与丢弃规则：忽略开机日志与非 `{...}` 行、非法 JSON、缺 `type`、`v != 1`、未知 `type`/`action`/`mode` 及超长行（超过 1024 字节丢弃至下一 `\n` 恢复），不崩溃、不中断连接。
- [x] 实现 USB 串口传输适配器（`115200 8N1`）：打开与关闭串口前强制关闭硬件流控（`dsrdtr=False`、`rtscts=False`）、预置 `dtr=False`、`rts=False` 并关闭 Linux `termios` 的 `HUPCL`；优先使用配置的固定设备路径，不硬编码单一设备名或芯片 VID/PID；自动发现模式下严禁向陌生串口主动发送任何探测数据，仅被动监听合法 `ping` 完成配对。
- [x] 实现心跳与连接状态机：每 2 秒下行 `heartbeat`；6 秒未收到有效上行帧即判定显示终端离线并广播 `device_status`；链路在线与引擎状态（`ready`/`loading`/`error`）相互独立；首次配对或断连恢复后立即依次推送 `heartbeat → job_state → stats` 全量快照。
- [x] 任务状态变化时立即推送 `job_state`，运行流式输出期间按不超过每 250 ms 节流推送；任务进入 `completed` 时推送最新 `stats`。
- [x] 收到上行 `cmd`（`pause`/`resume`/`cancel`/`set_mode`）后经唯一仲裁入口执行，立即回复对应 `cmd_id` 的 `ack`（含 `ok`、`state`、`job_mode`、`default_mode`）；非法或终态指令回 `ok=false` 并补推最新 `job_state`；`set_mode` 成功后向工作台广播 `mode_changed`（`source="display_terminal"`），暂停/继续/取消同步广播 `job_updated`。
- [x] 在测试接缝 1 中通过内存环回传输通道与 `protocol/examples/`（`frames.jsonl`、`noisy-boot.txt` 及动态超长行）验证噪声与非法帧丢弃、`cmd`/`ack` 往返、工作台状态联动、链路在线但引擎 `loading` 的 `heartbeat` 分离表现，以及 6 秒离线判定与重连快照补发。

## Comments

- 2026-11-28：已在集成分支 eat/edge-aigc-rewriter-mvp 完成实现并合并（合并提交 9013949，含代码审查修复提交 d1613c9）。已合入 feat/edge-aigc-rewriter-mvp，代码审查后补齐 AIGC_DISPLAY_SERIAL_PORT=disabled/none/off 归一化回归测试。
