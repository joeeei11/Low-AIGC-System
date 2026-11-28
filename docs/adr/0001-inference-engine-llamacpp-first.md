---
status: accepted
---

# 推理引擎首期采用 llama.cpp (GGUF) 并抽象推理层接口

RK3576 内置 6 TOPS NPU（支持 RKLLM），但开源模型 `h5box/aigc-rewriter` 官方仅直接分发量化后的 `qwen3-merged-aigc_zhv3-Q4_K_M.gguf`（Qwen3-1.7B，约 1.05 GB）而非未量化权重。我们决定在首期于 Ubuntu 24 上直接采用 `llama.cpp`（`llama-server`）加载 GGUF 快速跑通全链路，并在编排层中将推理引擎抽象为独立适配器接口，待业务闭环验证后再评估转换模型并升级为 RKLLM NPU 推理。

## Considered Options

- **llama.cpp (`llama-server`)**：零模型转换成本，原生 OpenAI 兼容流式 API，开发调试快；缺点是主要消耗 CPU/内存而非 NPU。
- **瑞芯微 RKLLM (NPU)**：可卸载计算至 6 TOPS NPU，CPU 占用与发热更低；缺点是需额外获取/还原 FP16 权重并在 x86 环境转换 `.rkllm` 及自封装流式服务。

## Consequences

- 推理节点编排服务必须通过统一的内部推理接口调用模型（不把 `llama-server` 的进程细节耦合进任务调度与显示协议），保证未来切换到 RKLLM 时 Web 工作台与 ESP32 显示终端零改动。
- 首期纯 CPU 推理时，单纯 `-t 4` 不保证绑定 Cortex-A72 大核；需先通过 `lscpu -e` 确认 A72 对应的 Linux CPU 编号，再配合 `-t 4` 与 `--cpu-range` / `--cpu-mask` 绑定大核，为系统、编排服务与串口保留 4 颗 A53 小核，并配合散热风扇与足功率独立电源避免过热降频或 USB 供电跌落。

## Phase 2 Evolution (2026-11-28 — RKLLM NPU Adapter & Conversion)

- 首期纯 CPU 4×A72 实测吞吐约 `2.03 tok/s`（Cortex-A72 为 ARMv8.0-A，无 `dotprod`/`i8mm` 扩展）。
- 二期已验证并完成基于 Rockchip **`rknn-llm release-v1.3.1`** 的模型转换与引擎适配：
  - 将 `qwen3-merged-aigc_zhv3-Q4_K_M.gguf` 反量化为标准 Qwen3-1.7B FP16 权重并用中文改写校准样本编译为 RK3576 双核 NPU 产物 `qwen3-merged-aigc_zhv3-rk3576-w4a16.rkllm`（`1606.9 MB`）；
  - 新增 `server/app/inference/rkllm.py`（v1.3.1 ABI ctypes 绑定 + `RKLLMServerAdapter`）、`server/app/inference/rkllm_server.py`（仅监听 `127.0.0.1:8182`，支持 OpenAI 兼容 SSE 流式、原生 `enable_thinking=False`、`rkllm_abort` 实时中断）与 `server/scripts/start_rkllm_server.sh`；
  - 编排层通过 `AIGC_ENGINE=llamacpp | rkllm` 配置化切换，Web 工作台与 ESP32-C3 显示终端实现零改动。
- **泰山派 3M-RK3576 真机 NPU 实测结果（2026-11-28，RKNPU 驱动 `v0.9.8`，NPU `performance` 950 MHz，2 核 NPU + CPU 4–7）**：
  - 模型加载耗时约 **6 s**，加载后板端仍剩余 **2.0 GiB** 可用内存（总 3.8 GiB）；
  - 端到端改写吞吐（含 Prefill 与编排总耗时）：`standard` 模式 `64 tokens / 7.46 s = 8.58 tok/s`、`conservative` 模式 `78 tokens / 8.79 s = 8.87 tok/s`（较首期纯 CPU 4×A72 的 `2.03 tok/s` 提速约 **4.3–4.4×**）；
  - 质量核查：两条样本均 `0` 质量警告、无 `<think>` 泄漏，准确保留 `2025年3月`、`RK3576`、`35%` 等数字与专有名词。
