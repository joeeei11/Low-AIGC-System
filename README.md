# 08-AIGCwriter

基于 **立创·泰山派 3M-RK3576**（推理节点）、**立创·实战派 ESP32-C3**（显示终端）与 **Web 工作台** 的三端协同离线中文降 AIGC 改写系统。

> 想快速看懂整体架构和实操步骤？请先阅读 [MyselfRead/README.md](./MyselfRead/README.md) 与 [MyselfRead/02-一步一步操作指南.md](./MyselfRead/02-一步一步操作指南.md)。

## 仓库目录总览

- `MyselfRead/` — **面向项目作者的中文手册**：整体架构图解与一步一步操作指南（含实机联调与改写质量抽检清单）
- `protocol/` — 三端通信强契约规范（工作台 HTTP/WS 协议 `workbench-api-v1.md`、显示终端 JSON-Lines 协议 `display-jsonl-v1.md` 与样例）
- `server/` — RK3576 推理节点编排服务（Ubuntu 24 / Python FastAPI + SQLite WAL + `llama-server` 适配器 + USB 串口传输层 + 板端部署脚本 `server/scripts/`）
- `web/` — Web 工作台（原生 HTML/CSS/JS，零 Node 构建依赖，由 `server/` 直接静态托管）
- `firmware/` — 实战派 ESP32-C3 显示终端固件（ESP-IDF v5.1+ / LVGL 8.3.11 + 纯 C 宿主机单元测试）
- `docs/` — 工程规范（`agents/`）、架构决策记录（`adr/0001`–`0004`）与硬件/模型参考资料（`references/`）
- `.scratch/` — 需求规格与任务单
- `GLOSSARY.md` — 项目统一领域术语表

## 本地自动化测试入口

```bash
# 1. 推理节点端到端与部署脚本测试（Python pytest）
cd server && pip install -r requirements.txt && python -m pytest -v

# 2. 工作台状态归约与 WS 协议一致性测试（开发机可选，Node.js）
node --test web/tests/state.test.mjs

# 3. 显示终端纯 C 宿主机测试（CMake + CTest；Windows MinGW 加 -G "MinGW Makefiles"）
cmake -S firmware/host_tests -B firmware/host_tests/build
cmake --build firmware/host_tests/build
ctest --test-dir firmware/host_tests/build --output-on-failure
```

## RK3576 板端部署脚本速查

位于 `server/scripts/`（详见 [server/README.md](./server/README.md)）：

- `check_rk3576_env.sh` — 核查 `lscpu -e` 的 Cortex-A72 大核编号、USB-UART 桥接节点、`dialout` 组与依赖工具
- `download_model.sh` — 从国内镜像断点续传下载 `qwen3-merged-aigc_zhv3-Q4_K_M.gguf` 并校验体积/可选 SHA256
- `start_llama_server.sh` — 强制仅监听 `127.0.0.1:8181`、`-c 2048`、`--reasoning off --reasoning-format none` 并支持 A72 大核绑核（`A72_CPU_RANGE` / `A72_CPU_MASK`）
- `start_server.sh` — 强制单进程单 Worker（`uvicorn --workers 1`）启动推理节点编排服务并静态托管 `web/` 工作台
- `99-aigcwriter-esp32.rules.template` — 固定 `/dev/ttyESP32` 串口软链的 `udev` 规则模板（含实机 VID/PID 替换说明）
