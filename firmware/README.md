# firmware — 实战派 ESP32-C3 显示终端固件

基于 ESP-IDF + LVGL 开发的桌面显示与触控终端固件（不展示动态改写正文，仅内置固定 UI 中文字集）。

## 目录结构
- `main/` — ESP-IDF 主入口与实战派板级外设初始化（2.0 寸屏、电容触摸、UART）
- `components/display_protocol/` — 纯 C JSON-Lines 协议解析与显示状态机（无硬件依赖，Testing Seam 2）
- `components/transport/` — 传输抽象层（首期 USB/UART，二期预留 Wi-Fi）
- `components/ui/` — LVGL 3 页触控界面（主状态页、历史统计页、设置与模式页）
- `host_tests/` — PC 宿主机纯 C 单元测试
