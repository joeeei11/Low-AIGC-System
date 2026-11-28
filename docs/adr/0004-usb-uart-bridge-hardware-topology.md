---
status: accepted
---

# 显示终端物理链路经板载 USB 转串口桥接芯片连接 UART0

ESP32-C3 不具备原生 USB OTG Device 控制器；立创·实战派 ESP32-C3 通过板载 USB 转串口桥接芯片（官方文档标注为 CH343P）将 Type-C 接口接入 ESP32-C3 的 UART0，用于供电、烧录与串口通信。因此本项目的真实物理通信拓扑为 `RK3576 USB-HOST → Type-C → USB-UART 桥接芯片 → UART0 → ESP32-C3`，而非原生 USB Device 直连；同时明确 USB RNDIS 访问工作台仅作为使用独立 OTG 口时的可选拓扑，不假设同一 USB 口同时承担 Host 与 Device 角色。

## Consequences

- **开机日志共线**：业务 JSON-Lines 协议与 ESP32-C3 ROM 一级启动日志共用 UART0。ROM 启动日志无法通过纯软件关闭，因此双端必须强制执行逐行 JSON 过滤与非法帧丢弃（见 `protocol/display-jsonl-v1.md`）；应用层控制台日志则切至内置 USB Serial/JTAG 或关闭。
- **DTR/RTS 防误复位**：板载一键自动下载电路利用桥接芯片的 DTR/RTS 信号控制 ESP32-C3 的 EN（复位）与 GPIO9（下载模式）。推理节点开关串口时必须禁用硬件流控（`dsrdtr=False, rtscts=False`）、预置 `dtr=False, rts=False` 并关闭 Linux `HUPCL`，自动发现模式仅被动监听 `ping`，严禁向未知串口主动发探测数据。
- **实机核查待回填项**：上板联调时需用 `lsusb`、设备树/节点检查与万用表核实并回填：
  - ① 实际桥接芯片型号与 VID/PID：**已在 Windows 主机实测确认 `USB\VID_1A86&PID_55D3`（WCH CH343P，串口节点 `COM7`）**，待在 RK3576 Linux 上用 `lsusb` 复核；
  - ② Linux 驱动与设备节点：待在 RK3576 上用 `dmesg` 与 `/dev/serial/by-id/` 回填；
  - ③ 按无复位配置开关串口时 EN/GPIO9 是否稳定不复位：**已在 Windows `COM7` 上按 `dsrdtr=False, rtscts=False, dtr=False, rts=False` 实测连续开关串口，ESP32-C3 持续输出 `ping` 未发生复位**，待在 RK3576 Linux 上复核 `HUPCL` 行为；
  - ④ 屏幕背光全亮且 RK3576 满载推理时 USB-HOST 的 5V 供电电压稳定性：待实测回填。
  - 附实机引脚确认：立创·实战派 **ESP32-C3** 的 ST7789 片选 `LCD_CS` 直连 **`GPIO4`**（不经 PCA9557），已在 `firmware/main/Kconfig.projbuild` 默认配置并实机点亮通过。
