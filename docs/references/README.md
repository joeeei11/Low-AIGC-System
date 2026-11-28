# 项目参考资料索引

本目录存放 **AIGC 文本改写边缘推理与显示系统** 的前期调研与一手参考文档，便于后续架构设计、领域建模与编码实现随时查阅。

## 系统三要素速览

| 模块 | 选型 | 角色定位 | 参考文档 |
| --- | --- | --- | --- |
| **推理层硬件** | 立创·泰山派 3M-RK3576 | 本地运行大语言模型推理与 API 服务 | [rk3576-tspi3.md](./rk3576-tspi3.md) |
| **开源模型** | `h5box/aigc-rewriter`（Qwen3-1.7B Q4_K_M） | 本地离线中文降 AIGC 改写模型 | [aigc-rewriter-model.md](./aigc-rewriter-model.md) |
| **显示层硬件** | 立创·实战派 ESP32-C3 | 2.0 寸彩屏触控终端，负责状态展示与轻量交互 | [esp32c3-szpi.md](./esp32c3-szpi.md) |

## 原始资料链接

- 立创·泰山派 3M-RK3576 官方文档：https://wiki.lckfb.com/zh-hans/tspi-3-rk3576/
- 立创·实战派 ESP32-C3 官方文档：https://wiki.lckfb.com/zh-hans/szpi-esp32c3/
- 开源改写模型仓库：https://github.com/h5box/aigc-rewriter
- 模型权重（Hugging Face）：https://huggingface.co/skskk/aigc-rewriter/tree/main
- 模型权重（国内镜像）：https://hf-mirror.com/skskk/aigc-rewriter/resolve/main/qwen3-merged-aigc_zhv3-Q4_K_M.gguf
