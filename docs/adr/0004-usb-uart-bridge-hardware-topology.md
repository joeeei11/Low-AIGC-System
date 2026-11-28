---
status: accepted
---

# 显示终端物理链路经板载 USB 转串口桥接芯片连接 UART0

ESP32-C3 不具备原生 USB OTG Device 控制器；立创·实战派 ESP32-C3 通过板载 USB 转串口桥接芯片（官方文档标注为 CH343P）将 Type-C 接口接入 ESP32-C3 的 UART0，用于供电、烧录与串口通信。因此本项目的真实物理通信拓扑为 `RK3576 USB-HOST → Type-C → USB-UART 桥接芯片 → UART0 → ESP32-C3`，而非原生 USB Device 直连；同时明确 USB RNDIS 访问工作台仅作为使用独立 OTG 口时的可选拓扑，不假设同一 USB 口同时承担 Host 与 Device 角色。

## Consequences

- **开机日志共线**：业务 JSON-Lines 协议与 ESP32-C3 ROM 一级启动日志共用 UART0。ROM 启动日志无法通过纯软件关闭，因此双端必须强制执行逐行 JSON 过滤与非法帧丢弃（见 `protocol/display-jsonl-v1.md`）；应用层控制台日志则切至内置 USB Serial/JTAG 或关闭。
- **DTR/RTS 防误复位**：板载一键自动下载电路利用桥接芯片的 DTR/RTS 信号控制 ESP32-C3 的 EN（复位）与 GPIO9（下载模式）。推理节点开关串口时必须禁用硬件流控（`dsrdtr=False, rtscts=False`）、预置 `dtr=False, rts=False` 并关闭 Linux `HUPCL`，自动发现模式仅被动监听 `ping`，严禁向未知串口主动发探测数据。
- **实机核查待回填项**：上板联调时需用 `lsusb`、设备树/节点检查与万用表核实并回填：
  - ① 实际桥接芯片型号与 VID/PID：**已双端实机确认 `1a86:55d3`（`QinHeng Electronics USB Single Serial`，WCH CH343P，序列号 `5A35002477`）**；
  - ② Linux 驱动与设备节点：**已在泰山派 RK3576（Ubuntu 24.04.4 LTS / 内核 6.1.99）实测确认内核驱动为 `cdc_acm`，动态节点 `/dev/ttyACM0`，持久化路径 `/dev/serial/by-id/usb-1a86_USB_Single_Serial_5A35002477-if00`，并已配置 `/etc/udev/rules.d/99-aigcwriter-esp32.rules` 固定软链 `/dev/ttyESP32 -> ttyACM0`**；
  - ③ 按无复位配置开关串口时 EN/GPIO9 是否稳定不复位：**已在 Windows `COM7` 与 RK3576 `/dev/ttyESP32` 实机反复启停服务与热拔插验证通过，建立 `display_connected=true` 链路全程无误复位**；
  - ④ 屏幕背光全亮且 RK3576 满载推理时 USB-HOST 的 5V 供电电压稳定性：**已在 RK3576 连续 3.2 分钟（30 篇样本）NPU 950 MHz 满载推理 + ESP32 背光全亮工况下实测 0 闪屏、0 断连（`display_connected` 全程在线）；因手头无 USB 电压表/万用表，5V 具体压降数值暂未仪表采集（后续如有仪表再补填）**；
  - ⑤ 运行中 Type-C 热拔插自愈实测（2026-11-29）：**连续 2 次物理拔插 ESP32-C3 Type-C 线均验证通过**——拔出后 `aigc-server` 立即捕获 `Display transport read failed; closing for reconnect` 并在目标 ≤ 6 s 内将 `display_connected` 切为 `false`；重新插入后内核 `cdc_acm` 自动重新绑定 `/dev/ttyACM0` 与 `/dev/ttyESP32`，服务自动重连并下发状态快照恢复 `display_connected=true`（实测离线至重连自愈窗口 `4.52 s`）。
  - 附实机确认补充：
    - 立创·实战派 **ESP32-C3** 的 ST7789 片选 `LCD_CS` 直连 **`GPIO4`**（不经 PCA9557），已在 `firmware/main/Kconfig.projbuild` 默认配置并实机点亮通过；
    - 立创·泰山派 **3M-RK3576** 实测 `lscpu -e` 确认 `CPU 0–3` 为 `2016 MHz`（Cortex-A53 小核）、**`CPU 4–7` 为 `2208 MHz`（Cortex-A72 大核，对应 `A72_CPU_RANGE=4-7`）**，`llama-server` 实测 `/props` 返回 `n_ctx=2048`、`effective_context_tokens=1024`。
