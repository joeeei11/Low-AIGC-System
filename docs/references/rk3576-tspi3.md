# 立创·泰山派 3M-RK3576 参考文档

- **官方文档入口**：https://wiki.lckfb.com/zh-hans/tspi-3-rk3576/
- **项目角色**：本地推理层（Inference Layer）

## 1. 核心硬件规格

- **主控 SoC**：瑞芯微 Rockchip **RK3576**
- **CPU**：八核大小核架构
  - 4 × ARM Cortex-A72（大核）
  - 4 × ARM Cortex-A53（小核）
  - 另含 1 × ARM Cortex-M0 协处理器
- **GPU**：ARM Mali-G52 MC3（支持 OpenGL ES 1.1/2.0/3.2、OpenCL 2.1、Vulkan 1.2）
- **NPU**：内置独立 NPU，标称算力 **6 TOPS**（INT8）
  - 支持精度：INT4 / INT8 / INT16 / FP16 / BF16 / TF32
  - 官方工具链：RKNN / RKLLM
- **内存与存储**：
  - 内存：高速 **LPDDR5**（具体容量以实际采购版本为准）
  - 存储：板载 **eMMC 5.1**，支持 **TF 卡** 与 **mSATA 硬盘**扩展

## 2. 关键外设与通信接口

- **无线网络**：板载 **AP6256** Wi-Fi / 蓝牙模块
- **有线网络**：支持千兆以太网口上网
- **USB**：支持 USB-HOST（可直接连接 ESP32-C3 的 Type-C 串口，兼顾供电与通信）及 OTG（ADB / 烧录）
- **扩展排针**：40Pin GPIO（UART、SPI、I2C、PWM 等）
- **调试串口**：板载串口 Debug 接口
- **显示与音频**：支持 HDMI / DP / MIPI 屏幕、MIPI 摄像头、音频输入输出
- **散热与供电**：官方配套散热风扇与电源适配器（持续 LLM 推理建议配备散热风扇）

## 3. 官方支持的操作系统

立创 Wiki 为 3M-RK3576 提供了以下系统的快速开始与外设使用文档：
- **Ubuntu 24**（推荐用于本地 `llama.cpp` 编译、Python/Node 服务部署与开发调试）
- **Debian 12**（轻量级 Linux 服务端替代方案）
- **Android 14**（出厂预装系统）

## 4. 在本项目中的推理路线分析

目标模型为 `Qwen3-1.7B`（Q4_K_M GGUF 约 1.05 GB），在 RK3576 上主要有两条推理路线：

1. **`llama.cpp`（`llama-server`，CPU 或 Vulkan）**
   - 优点：直接加载官方现成的 `.gguf` 文件，零模型转换成本；自带 OpenAI 兼容 HTTP API（`/v1/chat/completions`）与前端页面；1.7B Q4 内存占用约 1.5~2 GB。
   - 注意：ARM64 Linux 需在板端或交叉编译 `llama.cpp`（开启 ARM NEON / dotprod / i8mm 等加速指令）。
2. **瑞芯微官方 RKLLM（NPU 6 TOPS）**
   - 优点：推理卸载至 NPU，CPU 占用更低、功耗与发热表现更好。
   - 注意：需要原始未量化（FP16/BF16）Hugging Face 权重，在 x86 Linux PC 上通过 `rkllm-toolkit` 转换为 `.rkllm` 格式，并自行封装 HTTP/串口服务。
