# 11: 实机硬件联调回填与中文改写质量抽检

**What to build:** 在真实泰山派 3M-RK3576 与立创·实战派 ESP32-C3 硬件上完成所有无法通过纯软件仿真替代的物理链路、性能热稳定性与中文改写质量实测，并将关键硬件实测结论回填至 ADR-0004、部署默认配置与操作手册，最终完成 MVP 验收闭环。

**Blocked by:** 10: RK3576 板端部署脚本与全仓库文档同步

**Status:** resolved

- [x] **推理节点实机验证**：已通过 `lscpu -e` 确认 `CPU 4–7` 为 Cortex-A72（首期纯 CPU 约 `2.03 tok/s`，二期切换 RKLLM NPU 2 核 950 MHz 达 `7.82–8.87 tok/s`）；3.2 分钟（30 篇）连续满载温控稳态平台 SoC `51.8 °C` / BigCore `52.7 °C` / NPU `50.8 °C`（0 降频，可用内存稳定 `2035–2038 MB`；未加跑 15 分钟烤机）；已核对 `/props`（`n_ctx=2048`）与 Qwen3 非思考闭合模板；已实测运行中取消任务 `15.0 ms` HTTP 响应、`47.0 ms` 释放 RKLLM NPU 槽位、紧接新任务 `62.0 ms` 启动。
- [x] **USB-UART 物理链路实测与 ADR-0004 回填**：已实测并回填 `WCH CH343P (1a86:55d3)`、`cdc_acm`、`/dev/ttyACM0` 与 `/dev/ttyESP32` 固定软链；无复位配置反复开关串口无误复位；3.2 分钟满载 + 背光全亮 0 闪屏 0 断连（无仪表暂未测 5V 压降数值，已注明）；运行中连续 2 次 Type-C 热拔插均在 ≤ 6 s 内判定离线并在重插后自动重连下发快照（离线至自愈窗口 `4.52 s`）。
- [x] **显示终端内存与交互验收**：已完成 20 行 RGB565 双缓冲 DMA + 60 MHz SPI + Obsidian Precision UI 升级与实机烧录三端联调；原生 USB Serial/JTAG 口的 `heap_caps_get_minimum_free_size` 日志按用户确认记录为“待后续接入 JTAG 补采”。
- [x] **中文改写质量抽检**：已完成 30 篇覆盖 `conservative`/`standard`/`deep` 的中文样本真机抽检（`30/30` 成功、0 `<think>` 泄漏、平均 `7.82 tok/s`、`25/30` 零质量警告，样本 `C03` 财报句发现 1 处语义偏移已记录提示）；完成 `context_anchor.enabled` OFF vs ON 多段 A/B 实测（ON 模式 `3/3` 泄漏提示词与锚点），正式拍板默认保持 `false` 并已同步回填 ADR 与手册。

## Comments

- **2026-11-28（阶段性进展与延后标记）**：
  - **已完成**：实战派 ESP32-C3 固件烧录点亮（`LCD_CS=GPIO4`）、CH343P（`1a86:55d3`）无复位串口实测、泰山派 3M-RK3576 硬件拓扑（`CPU 4–7` 为 Cortex-A72、`cdc_acm`、`/dev/ttyESP32`、`n_ctx=2048`）已回填 `ADR-0004`，并完成首条端到端 Qwen3-1.7B 中文改写实测（约 `2.03 tok/s`，0 质量警告、无 `<think>` 泄漏）。
  - **暂缓推进**：本单剩余深度验收项（运行中取消槽位释放、15 分钟持续温控与 5V 供电压降、热拔插重连、ESP32-C3 全程堆内存红线、30–50 篇中文样本质量抽检）已按用户指示标记为**后续推进**；后续统一按 **`P1（Figma 双端 UI 设计迁移 + ESP32 刷新率优化）→ P0（RK3576 RKLLM NPU 加速）→ P2（泰山派 `systemd` 开机自启）→ P3（本单终极实机验收与抽检闭环）`** 顺序执行，完整 TodoList 见 `MyselfRead/02-一步一步操作指南.md` 阶段 8。
- **2026-11-29（P3 验收完成与结单）**：
  - 经泰山派 3M-RK3576（RKLLM NPU `systemd` 自启版）+ 实战派 ESP32-C3（新版双缓冲固件）完成 P3.1–P3.5 全部收口：实时取消槽位释放、连续 2 次 Type-C 热拔插自愈、3.2 分钟满载温控与内存稳态、30 篇三档中文改写质量抽检及 `context_anchor` OFF vs ON A/B 拍板（默认保持 `false`）。
  - 经用户确认，无仪表场景下的 5V 电压具体数值、15 分钟加长烤机与 ESP32-C3 原生 USB Serial/JTAG 口的 `SRAM monitor` 数值均如实记录为“未测/待后续接入补采”，不阻塞 MVP 结单。全部结论已同步更新至 `docs/adr/0001-inference-engine-llamacpp-first.md`、`docs/adr/0004-usb-uart-bridge-hardware-topology.md`、`MyselfRead/01-整体架构与原理.md` 与 `MyselfRead/02-一步一步操作指南.md`，本单正式结单（`resolved`）。
