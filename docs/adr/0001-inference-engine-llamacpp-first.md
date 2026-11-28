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
