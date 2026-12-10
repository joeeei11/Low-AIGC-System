# firmware_stm32 — RK3576 硬件健康监控副屏（STM32F407VET6）

运行于 **极客 `GK-407VET6`（STM32F407VET6）+ 板载 30-Pin 2.8 寸 ILI9341（`320×240` 横屏）** 上的独立硬件遥测仪表盘，通过板载原生 Type-C `USB_OTG_FS`（TinyUSB CDC 虚拟串口，`VID=0483, PID=5740, SER=STM32F407-TELEM-01`）直连泰山派 RK3576 USB-HOST 口，对现有推理与 ESP32-C3 业务零侵入。

## 硬件引脚映射（`GK-407VET6 V1.0`）

- **时钟**：外部 `8 MHz` 晶振 → `168 MHz` SYSCLK、`48 MHz` USB 时钟；
- **LCD（30-Pin FPC 16 位 FSMC 并口，ILI9341 `MADCTL=0x68` 横屏）**：
  - `CS1=PD7 (FSMC_NE1)`、`RS=PD11 (FSMC_A16)`、`RD=PD4`、`WR=PD5`、`D0..D15=PD/PE FSMC`；
  - `BL=PD12 (TIM4_CH1)` 20 kHz PWM 背光调节；`RST` 跟随系统 `NRST`；
- **通信**：原生 `USB_OTG_FS`（`PA11/PA12`，关闭 VBUS 检测 `NOVBUSSENS`），同时兼容 `USART1 (PA9/PA10, 115200 8N1)`；
- **交互**：
  - `KEY K0 (PA0)`：短按循环调节背光（`100% → 50% → 20%`），长按 `≥ 1 s` 清零 `MAX` 最高温峰值；
  - `LED2 (PA8)`：正常心跳慢闪，SoC `≥ 75°C` 告警快闪。

## 构建与烧录（Windows PowerShell）

```powershell
# 1. 首次拉取第三方依赖（TinyUSB 0.17.0 + CMSIS F4，不入库）
.\firmware_stm32\fetch_deps.ps1

# 2. 仅编译（输出 build/rk3576_telemetry.{elf,bin,hex}）
.\firmware_stm32\flash.ps1 -BuildOnly

# 3. 方式 A：ST-Link V2 + OpenOCD 一键烧录
.\firmware_stm32\flash.ps1

# 4. 方式 B：USB-TTL 串口 ISP 烧录（短接 BOOT0->3.3V 后按 RST，烧完拔掉 BOOT0）
.\firmware_stm32\flash.ps1 -SerialPort COM13
```

## 遥测帧格式（1 Hz JSON-Lines）

由泰山派 `server/scripts/telemetry_daemon.py`（`aigc-telemetry.service`）通过 `/dev/ttySTM32` 每秒发送一行：

```json
{"soc":51.8,"a72":52.7,"npu":50.8,"npu_mhz":950,"npu_busy":1,"cpu":24,"ram_used":1820,"ram_tot":3890,"rkllm":1,"srv":1,"up":8100,"ip":"192.168.x.x","rssi":-48}
```
