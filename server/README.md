# server — RK3576 推理节点编排服务

运行于立创·泰山派 3M-RK3576（Ubuntu 24）上的 Python FastAPI 服务，负责：
- 托管 `web/` 工作台静态页面并提供 HTTP / WebSocket 接口；
- 文本分片（`seq=1024`）、单任务 FIFO 队列、分片边界暂停/恢复与立即取消；
- `app/inference/`：推理引擎抽象层（首期 `llama-server`，二期预留 RKLLM）；
- `app/transport/`：显示终端传输抽象层（首期 USB 串口 JSON-Lines，二期预留 Wi-Fi）；
- SQLite 历史统计持久化；
- `tests/`：端到端自动化测试（Testing Seam 1）；
- `scripts/`：板端模型下载与服务启动脚本。
