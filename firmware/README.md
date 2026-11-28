# firmware — 实战派 ESP32-C3 显示终端固件

基于 **ESP-IDF (v5.1+)** + **LVGL (v8.3.11)** 开发的立创·实战派 ESP32-C3 桌面显示与触控终端固件。遵循 ADR-0002/0003/0004：首期通过板载 USB-UART 桥接芯片连接 UART0（`115200 8N1`），关闭 Wi-Fi 与 BLE，不接收也不显示动态改写正文，仅内置存于 Flash 的固定 UI 中文字集。

## 目录结构

- `CMakeLists.txt`、`partitions.csv`（8 MB Flash）、`sdkconfig.defaults` — ESP-IDF 顶层工程配置（默认关闭 Wi-Fi/BLE、关闭二级 Bootloader 日志、应用日志切至 USB Serial/JTAG、LVGL 内存池 48 KB）
- `main/` — 主入口与实战派 ESP32-C3 板级外设驱动：
  - `Kconfig.projbuild` — 引脚、UART0、绘制缓冲行数、64 KB 堆红线告警阈值配置
  - `idf_component.yml` — 锁定 `lvgl/lvgl == 8.3.11`
  - `szpi_board.h/.c` — I2C0、PCA9557 IO 扩展、ST7789 240×320 SPI LCD、LEDC PWM 背光、FT6336 电容触摸与 LVGL 10 行单绘制缓冲初始化
  - `app_main.c` — FreeRTOS 任务分离（UI 任务 8 KB / 传输协议任务 4 KB / 主任务 4 KB 兼周期内部 SRAM 最小剩余堆监测）与定长队列通信
- `components/display_protocol/` — 纯 C99 JSON-Lines 协议解析（内嵌零动态分配 `jsmn`）、定长行接收器（`UART_RX_LINE_MAX = 1024`）、状态机与 `ping`/`cmd` 编码器（Testing Seam 2）
- `components/transport/` — 与协议解耦的传输抽象层：
  - `display_transport.h/.c` — `open/read/write/close/name` 传输虚表接口（二期可扩展 Wi-Fi 而不改协议与 UI）
  - `display_transport_uart.c` — ESP-IDF UART0 驱动（`115200 8N1`，2048 B RX 环形缓冲）
  - `display_transport_loopback.c` — 纯 C 内存环回驱动（宿主机测试用）
  - `display_bridge.h/.c` — 纯 C 传输-协议桥接器（2 秒 `ping`、分块 RX 注入、6 秒离线超时判定、带递增 `cmd_id` 的触控指令发送）
- `components/ui/` — LVGL 3 页触控界面（支持左右滑动与底部导航栏切换）：
  - `display_ui_model.h/.c` — 纯 C 视图模型（状态格式化、离线置灰/保留末次状态、链路与引擎状态分离、`set_mode` 确认提示，宿主机可测）
  - `display_ui.h/.c` — LVGL 3 页触控 UI（主状态页、历史统计页、设置与模式页）
  - `ui_font_zh_16.h/.c` — Flash `const` 固定 UI 中文子集 + ASCII 2bpp 字体（187 字形，约 7.2 KB Flash，0 B SRAM）
- `tools/gen_ui_charset.py` — 固定 UI 字符集清单、`lv_font_conv` 命令输出与 `ui_font_zh_16.c` 一键重建脚本
- `host_tests/` — PC 宿主机纯 C 单元测试套件（协议 + 传输桥接 + UI 视图模型与字库完整性）

## 编译与烧录（ESP-IDF v5.1+）

```bash
# 1. 加载 ESP-IDF 环境（以实际安装路径为准）
. $IDF_PATH/export.sh

# 2. 进入 firmware 目录并锁定目标芯片为 esp32c3
cd firmware
idf.py set-target esp32c3

# 3. （可选）按板卡版本核对引脚或背光极性
idf.py menuconfig
# -> Edge AIGC Display Terminal (LCSC SZPI ESP32-C3)

# 4. 编译并烧录（通过实战派 Type-C 串口，例如 /dev/ttyUSB0、/dev/ttyESP32 或 COMx，以实机识别结果为准）
idf.py build
idf.py -p <PORT> flash

# 5. 查看 SRAM 最小剩余堆等运行日志（注意：应用日志走内置 USB Serial/JTAG，不占用 UART0）
idf.py -p <USB_JTAG_PORT> monitor
```

> **引脚默认配置（可在 `menuconfig` 修改）**：
> - UART0（连接板载 CH343P）：`TX=GPIO21`、`RX=GPIO20`、`115200 8N1`
> - I2C0（PCA9557 `@0x19`、FT6336 `@0x38`）：`SDA=GPIO0`、`SCL=GPIO1`、`400 kHz`
> - ST7789 SPI LCD：`SCLK=GPIO3`、`MOSI=GPIO5`、`DC=GPIO6`、`CS=PCA9557 IO0`、`BL=GPIO2`（默认低电平有效 PWM 80%）

## SRAM 内存预算与红线

规划与实机红线严格对齐 `spec.md` 第 14 节（ESP32-C3 共 400 KB SRAM，首期关闭 Wi-Fi 与 BLE）：

| 模块 | 配置与占用 |
| --- | --- |
| LVGL 单绘制缓冲 | `240 × 10 × 2 B = 4,800 B`（约 4.8 KB，DMA 内部 SRAM） |
| LVGL 对象内存池 | `CONFIG_LV_MEM_SIZE_KILOBYTES=48`（48 KB） |
| FreeRTOS 任务栈 | UI `8 KB` + Transport/Protocol `4 KB` + Main `4 KB` = `16 KB` |
| UART0 驱动与协议静态缓冲 | RX 环形缓冲 `2 KB` + TX `0.5 KB` + 行缓冲 `1 KB` + `jsmn` / 发送缓冲 `≈ 1.5 KB` |
| 触摸、SPI DMA 描述符与队列 | `≈ 3 KB` |
| 固定 UI 中文字体（`ui_font_zh_16`） | **0 B SRAM**（全部 `const` 存放于 8 MB Flash `.rodata`，约 7.2 KB） |
| **应用层合计** | **≈ 76 KB** |
| **实机验收红线** | 运行全程 `heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL) >= 64 KB`（`app_main` 每 10 秒监测，低于 65,536 B 自动告警） |

## 重建固定 UI 中文子集字体

若修改了 UI 固定标签，只需更新 `tools/gen_ui_charset.py` 中的 `FIXED_UI_PHRASES` 并重新生成：

```bash
# 方式 1：使用本仓库脚本 + 开源 Noto Sans SC（SIL OFL 1.1）直接生成 ui_font_zh_16.c
python firmware/tools/gen_ui_charset.py --ttf /path/to/NotoSansSC-VF.ttf

# 方式 2：打印等价的 lv_font_conv 命令
python firmware/tools/gen_ui_charset.py --print-lv-font-conv
```

生成后运行宿主机 `test_ui_model` 会自动校验所有静态标签与视图模型输出的每一个 UTF-8 码点均被 `ui_font_zh_16` 覆盖。

## 运行宿主机纯 C 单元测试（Testing Seam 2）

### 方式 1：使用 CMake + CTest（推荐，一次运行全部 3 组共 18 项测试）

```bash
# Linux / macOS:
cmake -S firmware/host_tests -B firmware/host_tests/build
cmake --build firmware/host_tests/build
ctest --test-dir firmware/host_tests/build --output-on-failure

# Windows (MinGW):
cmake -S firmware/host_tests -B firmware/host_tests/build -G "MinGW Makefiles"
cmake --build firmware/host_tests/build
ctest --test-dir firmware/host_tests/build --output-on-failure
```

### 方式 2：直接使用 GCC 编译运行

```bash
cd firmware/host_tests

# 1. 协议解析与状态机（10 项）
gcc -std=c99 -Wall -Wextra -Werror -I../components/display_protocol/include \
    ../components/display_protocol/src/display_protocol.c \
    test_display_protocol.c -o test_display_protocol -lm && ./test_display_protocol

# 2. 传输抽象层与协议桥接（4 项）
gcc -std=c99 -Wall -Wextra -Werror -I../components/display_protocol/include \
    -I../components/transport/include \
    ../components/display_protocol/src/display_protocol.c \
    ../components/transport/src/display_transport.c \
    ../components/transport/src/display_transport_loopback.c \
    ../components/transport/src/display_bridge.c \
    test_transport_bridge.c -o test_transport_bridge -lm && ./test_transport_bridge

# 3. UI 视图模型与 Flash 字库覆盖率（4 项）
gcc -std=c99 -Wall -Wextra -Werror -I../components/display_protocol/include \
    -I../components/ui/include \
    ../components/display_protocol/src/display_protocol.c \
    ../components/ui/src/display_ui_model.c \
    ../components/ui/src/ui_font_zh_16.c \
    test_ui_model.c -o test_ui_model -lm && ./test_ui_model
```
