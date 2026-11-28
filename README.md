# 08-AIGCwriter

基于 **立创·泰山派 3M-RK3576**（推理节点）、**立创·实战派 ESP32-C3**（显示终端）与 **Web 工作台** 的三端协同离线中文降 AIGC 改写系统。

> 想快速看懂整体架构和实操步骤？请先阅读 [MyselfRead/README.md](./MyselfRead/README.md)。

## 仓库目录总览

- `MyselfRead/` — **给人看的中文文档**：整体架构图解与一步一步操作指南
- `protocol/` — 三端通信强契约规范（工作台 HTTP/WS 协议 `workbench-api-v1.md`、显示终端 JSON-Lines 协议 `display-jsonl-v1.md` 与样例）
- `server/` — RK3576 推理节点编排服务（Ubuntu 24 / Python FastAPI + SQLite）
- `web/` — Web 工作台（原生 HTML/CSS/JS，由 `server/` 托管）
- `firmware/` — 实战派 ESP32-C3 显示终端固件（ESP-IDF + LVGL）
- `docs/` — 工程规范（`agents/`）、架构决策记录（`adr/`）与硬件/模型参考资料（`references/`）
- `.scratch/` — 需求规格与任务单
- `GLOSSARY.md` — 项目统一领域术语表
