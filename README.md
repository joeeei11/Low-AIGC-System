<div align="center">

<img src="assets/banner.jpg" alt="Low-AIGC-System" width="100%" />

# Low-AIGC-System

**基于 RK3576 边缘推理节点、Web 工作台、ESP32-C3 触控终端与 STM32F407 遥测副屏的离线中文降 AIGC 改写系统**

全链路局域网离线运行 · 双引擎推理（RKLLM NPU / llama.cpp） · 强契约状态同步 · 硬件健康实时监测

<p>
  <img src="https://img.shields.io/badge/Python-FastAPI%20%2B%20SQLite%20WAL-3776AB?style=flat-square" alt="Python FastAPI" />
  <img src="https://img.shields.io/badge/Inference-RKLLM%20NPU%20%7C%20llama.cpp-0F172A?style=flat-square" alt="Inference Engines" />
  <img src="https://img.shields.io/badge/Web-Vanilla%20HTML%2FCSS%2FES%20Modules-2563EB?style=flat-square" alt="Web Workbench" />
  <img src="https://img.shields.io/badge/ESP32--C3-ESP--IDF%20v5.1%2B%20%2B%20LVGL%208.3.11-0D9488?style=flat-square" alt="ESP32-C3 Firmware" />
  <img src="https://img.shields.io/badge/STM32F407-C%20%2B%20TinyUSB%20%2B%20FSMC%20ILI9341-D97706?style=flat-square" alt="STM32F407 Telemetry" />
</p>

[核心技术](#核心技术) · [系统架构](#系统架构) · [快速运行与测试](#快速运行与测试) · [板端部署脚本](#板端部署脚本) · [目录结构](#目录结构)

</div>

---

## 核心技术

| 模块 | 关键实现与工程约束 |
| --- | --- |
| **推理编排 (`server/`)** | 运行于 **立创·泰山派 3M-RK3576（Ubuntu 24）**，强制单进程单 Worker（`uvicorn --workers 1`）+ SQLite WAL 持久化 + 唯一异步状态锁仲裁（终态不可逆、`cancel` 优先于 `pause`、支持断点恢复）。 |
| **双推理引擎抽象** | 通过 `AIGC_ENGINE=rkllm\|llamacpp` 切换：支持 **RK3576 NPU（`librkllmrt.so` + W4A16 `.rkllm`）** 与 **CPU `llama-server`（Cortex-A72 绑核 + Q4_K_M `.gguf`）**，推理守护强制仅监听 `127.0.0.1` 并关闭思考输出。 |
| **预算与结构保真** | `segmenter.py` 按自然段 → 句末标点 → 安全长度切分并保留原分隔符；`budget.py` 基于有效窗口（默认 `n_ctx=2048`）动态核算预算；`quality.py` 检出数字/日期/拉丁字符/引号/低改写警告（仅提示不重试）。 |
| **安全与网络边界** | `security.py` 按 `AIGC_ALLOWED_NETWORKS`（默认本机 + RFC1918 私有网段）拦截非白名单访问（HTTP `403` / WS `1008`）；支持 `DELETE /api/history/texts` 历史原文清理。 |
| **Web 工作台 (`web/`)** | 原生 HTML / CSS / ES Modules，零 Node 构建依赖，由 `server/` 直接静态托管；基于 `boot_id` + 单调 `seq` 实现 WS 流式同步与断线重连补齐。 |
| **Android 移动工作台 (`mobile/`)** | Flutter Android 局域网 App，含泰山派 3M / ESP32-C3 真实 3D 模型 360° 引导与 STM32 弹窗提示、UDP 8001 自动发现、系统文本分享接收、运行中进度通知及 Light/Dark 双主题仪表舱。 |
| **ESP32-C3 交互终端 (`firmware/`)** | **立创·实战派 ESP32-C3**（ST7789 240×320 + FT6336 电容触控），USB-UART `115200 8N1` JSON-Lines 双向协议（2 s 心跳 / 6 s 离线判定 / 250 ms 节流）；仅传状态与统计、不传动态正文；Flash 固定中文子集（0 B SRAM），运行期监测内部 SRAM 最小剩余堆 ≥ 64 KB。 |
| **STM32F407 遥测副屏 (`firmware_stm32/`)** | **STM32F407VET6（168 MHz）** + 16 位 FSMC 并口 ILI9341（320×240 横屏），通过原生 `USB_OTG_FS` TinyUSB CDC（`/dev/ttySTM32`）接收 1 Hz JSON-Lines 硬件遥测（SoC/NPU/A72 温度、NPU 频率、CPU/RAM、服务状态与 Wi-Fi RSSI），对主业务零侵入。 |

---

## 系统架构

<img src="assets/system_architecture.svg" alt="Low-AIGC-System System Architecture" width="100%" />

---

## 快速运行与测试

### 1. 推理节点单元测试与端到端测试（Python）

```bash
cd server
pip install -r requirements.txt
python -m pytest -v
```

### 2. Web 工作台状态归约测试（Node.js，可选）

```bash
node --test web/tests/state.test.mjs
```

### 3. ESP32-C3 协议 / 传输 / UI 视图模型纯 C 宿主机测试（CMake + CTest）

```bash
# Linux / macOS
cmake -S firmware/host_tests -B firmware/host_tests/build
cmake --build firmware/host_tests/build
ctest --test-dir firmware/host_tests/build --output-on-failure

# Windows (MinGW)
cmake -S firmware/host_tests -B firmware/host_tests/build -G "MinGW Makefiles"
cmake --build firmware/host_tests/build
ctest --test-dir firmware/host_tests/build --output-on-failure
```

### 4. STM32F407 遥测副屏构建与烧录（Windows PowerShell）

```powershell
# 首次拉取第三方依赖（TinyUSB 0.17.0 + CMSIS F4，不入库）
.\firmware_stm32\fetch_deps.ps1

# 仅编译（输出 firmware_stm32/build/rk3576_telemetry.{elf,bin,hex}）
.\firmware_stm32\flash.ps1 -BuildOnly

# ST-Link V2 + OpenOCD 烧录 / 或指定串口 ISP 烧录
.\firmware_stm32\flash.ps1
.\firmware_stm32\flash.ps1 -SerialPort COM13
```

---

## 板端部署脚本

位于 [`server/scripts/`](./server/scripts/)（完整环境变量说明见 [`server/README.md`](./server/README.md)）：

| 脚本 / 配置 | 说明 |
| --- | --- |
| `check_rk3576_env.sh` | 检查 `lscpu -e` Cortex-A72 大核编号、USB-UART 串口节点、`dialout` 组与依赖工具 |
| `download_model.sh` | 断点续传下载 `qwen3-merged-aigc_zhv3-Q4_K_M.gguf` 并校验文件体积 / 可选 SHA256 |
| `start_rkllm_server.sh` | 启动 RK3576 NPU 本地推理守护（强制 `127.0.0.1:8182`，加载 `librkllmrt.so` 与 `.rkllm`） |
| `start_llama_server.sh` | 启动本地 `llama-server`（强制 `127.0.0.1:8181`、`-c 2048`、`--reasoning off`、支持 A72 绑核） |
| `start_server.sh` | 强制单 Worker（`uvicorn --workers 1`）启动编排服务，支持 `AIGC_ENGINE=llamacpp\|rkllm` |
| `install_systemd_services.sh` | 安装并启用 `systemd/aigc-rkllm.service` 与 `systemd/aigc-server.service` |
| `telemetry_daemon.py` | 零依赖 1 Hz 硬件遥测守护脚本，配套 `systemd/aigc-telemetry.service` 与 `udev/99-aigcwriter-stm32.rules` |
| `99-aigcwriter-esp32.rules.template` | 固定 `/dev/ttyESP32` 的 `udev` 规则模板 |

---

## 目录结构

```text
Low-AIGC-System/
├── assets/                   # README 架构图资源
├── protocol/                 # 三端通信协议规范与测试样例帧（HTTP/WS + JSON-Lines）
├── server/                   # RK3576 推理节点编排服务（FastAPI + 双引擎适配器 + 测试 + 板端脚本）
├── web/                      # Web 工作台（原生 HTML/CSS/JS，零构建，由 server 静态托管）
├── mobile/                   # Android 局域网移动工作台（Flutter + 3D GLB 模型 + UDP 8001 发现）
├── firmware/                 # ESP32-C3 触控显示终端固件（ESP-IDF + LVGL 8.3.11 + CTest）
└── firmware_stm32/           # STM32F407VET6 硬件健康监控副屏固件（Bare-metal + TinyUSB + FSMC）
```
