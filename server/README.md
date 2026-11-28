# server — RK3576 推理节点编排服务

运行于立创·泰山派 3M-RK3576（Ubuntu 24）上的 Python FastAPI 服务，以**单进程单 Worker**（`uvicorn app.main:app --workers 1`）运行，负责：

- 提供符合 `protocol/workbench-api-v1.md` 的 HTTP / WebSocket 接口（后续托管 `web/` 工作台静态页面）；
- 中文文本分片（自然段 → 句末标点 → 安全长度，保留原分隔符）、单任务 FIFO 队列与结构保真拼装；
- `app/budget.py`：`ContextBudgetManager` 上下文预算管理器（有效窗口 `min(n_ctx, quality_window_tokens)`、预算公式 `T_request + T_output + T_margin <= T_context`、提交切分与执行前精确复核/分片子请求、以及默认关闭的可选上文锚点与重复前缀剔除）；
- `app/inference/`：统一推理引擎抽象层，提供面向本地 `llama-server` 的 `LlamaServerAdapter`（含 3 档改写预设与防思考参数、适配器边界直接丢弃 `reasoning_content`、每请求独立流式状态机 `ThinkingFilter`、`/props` 与 `/apply-template`+`/tokenize` 精确预算及 `timings`/`usage`/降级 `/tokenize` 计数、取消即时关闭 `httpx` 流式连接）与用于测试的 `FakeInferenceEngine`，预留二期 RKLLM 适配器；
- `app/transport/`：与物理介质解耦的显示终端传输层与双向 JSON-Lines 协议（`base.py` 传输抽象与内存环回通道、`jsonl_protocol.py` 1024 B 行缓冲帧过滤与 ≤ 512 B 紧凑编解码、`serial_transport.py` `115200 8N1` 无复位 USB 串口与被动 `ping` 自动发现、`display_link.py` 2 s 心跳 / 6 s 离线判定 / 重连全量快照 / 250 ms 流式节流与 `cmd`/`ack` 仲裁闭环；预留 Wi-Fi 扩展点）；
- `app/db.py`：SQLite 持久化（WAL、`busy_timeout=5000ms`、`foreign_keys=ON`、`PRAGMA user_version=1` 迁移、原子幂等分片提交事务与被动检查点）；
- `app/ws.py`：`EventHub`（每次启动生成 `boot_id`、内存单调 `seq`、临界区快照注册与事件广播）；
- `app/arbitrator.py`：改写任务状态迁移表与优先级纯裁决模块（终态不可逆、`cancel` 优先于 `pause`、末片完成优先于 `pausing`、幂等与启动恢复规则）；
- `app/quality.py`：改写质量警告检测（`number`、`date`、`latin`、`quoted`、`low_change`，只提示不触发重试）；
- `app/security.py`：基于 `security.allowed_networks` 的 CIDR 网段来源校验中间件（非允许来源 HTTP 返回 `403`、WS 以 `1008` 拒绝）；
- `app/orchestrator.py`：任务编排、唯一单异步状态锁仲裁入口、首字/字间超时失败与空输出/截断单次重试、队列容量与历史隐私裁剪（`DELETE /api/history/texts`）、Worker 4 检查点 `control_version` 核对、启动断点恢复、默认改写模式切换、3 秒滑窗实时速度估算与真实 Token 平均速度统计；
- `tests/`：端到端自动化测试（Testing Seam 1）；
- `scripts/`：板端模型下载与服务启动脚本。

## 本地运行与测试

```bash
cd server
pip install -r requirements.txt

# 运行测试接缝 1 自动化测试套件
python -m pytest

# 单进程单 Worker 启动推理节点服务
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```
