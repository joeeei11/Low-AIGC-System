# 08: 显示终端纯 C 协议解析与状态机（测试接缝 2）

**What to build:** 在不依赖 ESP32 硬件与 LVGL 的纯 C 模块中，完整实现显示终端的零动态分配 JSON-Lines 协议解析、上行指令编码以及链路/引擎/任务/统计/设置状态模型，并在 PC 宿主机上建立可一键编译运行的单元测试套件（测试接缝 2），确保固件核心逻辑在上板前即可 100% 回归验证。

**Blocked by:** None (can start immediately)

**Status:** resolved

- [x] 纯 C 协议与状态模块不依赖 ESP-IDF、FreeRTOS、UART 驱动或 LVGL 头文件，可在 PC 宿主机标准 C 编译器下独立编译测试，并可直接被后续 ESP-IDF 固件组件复用。
- [x] 逐字节/逐块行接收器采用固定静态缓冲 `UART_RX_LINE_MAX = 1024` 字节；当单行超过上限时丢弃已缓冲内容并持续忽略直至遇到下一个 `\n` 后自动恢复正常解析，全程零堆内存分配。
- [x] 基于 `jsmn` 静态 token 数组解析下行帧（`heartbeat`、`job_state`、`stats`、`ack`）；严格按 `display-jsonl-v1` 丢弃开机日志与非 `{...}` 行、非法 JSON、缺少 `type`、`v != 1`、未知 `type`/枚举值以及 token 数组溢出帧，且不污染已有状态。
- [x] 链路状态与引擎状态严格分离：依据最后一次收到合法帧的单调时间戳实现 6 秒离线判定（离线时保留最后状态并标记离线与禁控，收到新合法帧立即恢复在线）；链路在线时独立反映 `engine_state`（`ready` / `loading` / `error`），不把引擎未就绪误判为离线。
- [x] 维护 3 页视图所需的完整状态模型：主状态页（链路状态、引擎状态、任务状态、锁定 `job_mode`、分片进度 `seg_done`/`seg_total`/`progress_pct`、排队数、`tok_per_sec_est`、控制按钮可用性）、历史统计页（累计任务数、累计字数、平均速度、最近耗时）、设置与模式页（`default_mode`、节点 IP、通道名、模式切换待确认与收到 `ack` 后的“新任务生效”提示状态）。
- [x] 提供安全定长缓冲的 `ping`（2 秒周期触发）与 `cmd`（`pause`/`resume`/`cancel`/`set_mode`，带从 1 递增的 `cmd_id`）JSON-Lines 编码函数，输出严格以 `\n` 结尾且不超过 512 字节。
- [x] 宿主机测试接缝 2 全部通过：直接回放 `protocol/examples/frames.jsonl` 与 `protocol/examples/noisy-boot.txt` 校验预期接受/丢弃条数，并覆盖超长行恢复、`jsmn` token 溢出、链路/引擎状态独立性、`cmd_id` 递增与 `ack` 匹配、6 秒离线超时与重连恢复。

## Comments

- 2026-11-28：已在集成分支 eat/edge-aigc-rewriter-mvp 完成实现并合并（合并提交 b27d6be，含代码审查修复提交 d1613c9）。已合入 feat/edge-aigc-rewriter-mvp，代码审查后优化编码栈占用与模式提示 5s 自动清除，GCC C99 宿主机测试全通过。
