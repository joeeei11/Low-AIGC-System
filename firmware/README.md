# firmware — 实战派 ESP32-C3 显示终端固件

基于 ESP-IDF + LVGL 开发的桌面显示与触控终端固件（不展示动态改写正文，仅内置固定 UI 中文字集）。

## 目录结构

- `main/` — ESP-IDF 主入口与实战派板级外设初始化（2.0 寸屏、电容触摸、UART）
- `components/display_protocol/` — 纯 C99/C11 JSON-Lines 协议解析（内嵌零动态分配 `jsmn`）、定长行接收器（`UART_RX_LINE_MAX = 1024`）、显示状态机与 `ping`/`cmd` 编码器（无 ESP-IDF/FreeRTOS/LVGL 依赖，Testing Seam 2）
- `components/transport/` — 传输抽象层（首期 USB/UART，二期预留 Wi-Fi）
- `components/ui/` — LVGL 3 页触控界面（主状态页、历史统计页、设置与模式页）
- `host_tests/` — PC 宿主机纯 C 单元测试套件（直接回放 `protocol/examples/frames.jsonl` 与 `noisy-boot.txt`）

## 运行宿主机协议单元测试（Testing Seam 2）

### 方式 1：直接使用 GCC 编译运行

```bash
cd firmware/host_tests
gcc -std=c99 -Wall -Wextra -Werror -I../components/display_protocol/include \
    ../components/display_protocol/src/display_protocol.c \
    test_display_protocol.c -o test_display_protocol -lm
./test_display_protocol
```

### 方式 2：使用 CMake + CTest

```bash
cmake -S firmware/host_tests -B firmware/host_tests/build -G "MinGW Makefiles"
cmake --build firmware/host_tests/build
ctest --test-dir firmware/host_tests/build --output-on-failure
```
