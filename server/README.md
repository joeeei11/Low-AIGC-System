# server — RK3576 推理节点编排服务

运行于立创·泰山派 3M-RK3576（Ubuntu 24）上的 Python FastAPI 服务，以**单进程单 Worker**（`uvicorn app.main:app --workers 1`）运行，负责：

- 提供符合 `protocol/workbench-api-v1.md` 的 HTTP / WebSocket 接口，并直接静态托管 `web/` 工作台（板端零 Node 构建依赖）；
- `app/segmenter.py`：中文文本分片（自然段 → 句末标点 → 安全长度，保留原分隔符）、单任务 FIFO 队列与结构保真拼装；
- `app/budget.py`：`ContextBudgetManager` 上下文预算管理器（有效窗口 `min(n_ctx, quality_window_tokens)`、预算公式 `T_request + T_output + T_margin <= T_context`、提交切分与执行前精确复核/分片子请求、以及默认关闭的可选上文锚点与重复前缀剔除）；
- `app/inference/`：统一推理引擎抽象层，提供面向本地 `llama-server` 的 `LlamaServerAdapter`、面向 RK3576 NPU 的 `RKLLMServerAdapter` + `rkllm_server.py`（封装 Rockchip `librkllmrt.so v1.3.1` 流式 SSE、`enable_thinking=False` 与 `rkllm_abort` 实时中断，支持通过 `AIGC_ENGINE=llamacpp|rkllm` 切换）以及用于测试的 `FakeInferenceEngine`；
- `app/transport/`：与物理介质解耦的显示终端传输层与双向 JSON-Lines 协议（`base.py` 传输抽象与内存环回通道、`jsonl_protocol.py` 1024 B 行缓冲帧过滤与 ≤ 512 B 紧凑编解码、`serial_transport.py` `115200 8N1` 无复位 USB 串口与被动 `ping` 自动发现、`display_link.py` 2 s 心跳 / 6 s 离线判定 / 重连全量快照 / 250 ms 流式节流与 `cmd`/`ack` 仲裁闭环；预留 Wi-Fi 扩展点）；
- `app/db.py`：SQLite 持久化（WAL、`busy_timeout=5000ms`、`foreign_keys=ON`、`PRAGMA user_version=1` 迁移、原子幂等分片提交事务与被动检查点）；
- `app/ws.py`：`EventHub`（每次启动生成 `boot_id`、内存单调 `seq`、临界区快照注册与事件广播）；
- `app/arbitrator.py`：改写任务状态迁移表与优先级纯裁决模块（终态不可逆、`cancel` 优先于 `pause`、末片完成优先于 `pausing`、幂等与启动恢复规则）；
- `app/quality.py`：改写质量警告检测（`number`、`date`、`latin`、`quoted`、`low_change`，只提示不触发重试）；
- `app/security.py`：基于 `security.allowed_networks` 的 CIDR 网段来源校验中间件（非允许来源 HTTP 返回 `403`、WS 以 `1008` 拒绝）；
- `app/metrics.py`：共享只读 RK3576 硬件遥测采集模块（供 `GET /api/system/metrics` 与 `scripts/telemetry_daemon.py` 复用，非 Linux 环境优雅返回 `available: false`）；
- `app/discovery.py`：内置 UDP 8001 局域网广播发现响应器（接入 FastAPI `lifespan`，响应移动工作台 `aigc_discover` 探测帧并返回持久化的 `node_id`）；
- `app/orchestrator.py`：任务编排、唯一单异步状态锁仲裁入口、首字/字间超时失败与空输出/截断单次重试、队列容量与历史隐私裁剪（`DELETE /api/history/texts`）、Worker 4 检查点 `control_version` 核对、启动断点恢复、默认改写模式切换、3 秒滑窗实时速度估算与真实 Token 平均速度统计；
- `tests/`：端到端与脚本契约自动化测试（Testing Seam 1，含 `test_baseline_e2e.py`、`test_context_budget_e2e.py`、`test_llama_adapter_e2e.py`、`test_arbitration_recovery_e2e.py`、`test_governance_retry_quality_e2e.py`、`test_display_link_e2e.py`、`test_web_workbench.py`、`test_speed_and_segmenter.py`、`test_deploy_scripts.py`）；
- `scripts/`：RK3576 板端环境核查、模型下载、`llama-server` 绑核启动、单 Worker 编排服务启动与 `udev` 规则模板。

## 板端部署脚本（`server/scripts/`）

| 文件 | 用途 |
| --- | --- |
| `check_rk3576_env.sh` | 打印 `lscpu -e` 并提取 Cortex-A72 核编号与建议 `--cpu-range`；检查 `lsusb`、`/dev/serial/by-id/`、`/dev/ttyESP32`、`dialout` 组与依赖工具；提醒回填 ADR-0004 |
| `download_model.sh` | 从国内 `hf-mirror.com` 镜像断点续传下载 `qwen3-merged-aigc_zhv3-Q4_K_M.gguf` 至 `MODEL_DIR`（默认 `server/models/`），执行 > 900 MiB 体积校验与可选 `MODEL_SHA256` 校验（支持 `--dry-run`） |
| `start_llama_server.sh` | 强制 `--host 127.0.0.1`（默认端口 `8181`）、`-c 2048`、`--reasoning off --reasoning-format none`、`-t 4`，支持通过 `A72_CPU_RANGE` / `A72_CPU_MASK` 绑定 Cortex-A72 大核（支持 `--dry-run`） |
| `start_rkllm_server.sh` | 启动 RK3576 NPU 本地守护 `app.inference.rkllm_server`（强制 `--host 127.0.0.1`、默认端口 `8182`、加载 `librkllmrt.so` 与 `.rkllm` 模型，支持 `--dry-run`） |
| `start_server.sh` | 强制 `uvicorn app.main:app --workers 1` 启动编排服务，支持 `AIGC_ENGINE=llamacpp|rkllm` 切换后端，开机自动等待局域网 IP 就绪并衔接 `web/` 静态目录与 `/dev/ttyESP32`（支持 `--dry-run`） |
| `install_systemd_services.sh` | 一键安装并启用 `scripts/systemd/aigc-rkllm.service` 与 `aigc-server.service`（开机自动锁定 NPU `performance` 满频、按依赖拉起双服务与故障自动重启；支持 `--dry-run`） |
| `telemetry_daemon.py` | 零依赖 1 Hz RK3576 硬件遥测采集守护脚本（读取 SoC/NPU/A72 温度、NPU 频率、RAM/CPU、服务健康与 Wi-Fi RSSI，推送至 `/dev/ttySTM32`，配套 `scripts/systemd/aigc-telemetry.service` 与 `scripts/udev/99-aigcwriter-stm32.rules`） |
| `99-aigcwriter-esp32.rules.template` | 创建 `/dev/ttyESP32`（`MODE="0660", GROUP="dialout"`）的 `udev` 规则模板；使用 `REPLACE_WITH_LSUSB_VENDOR_ID` / `REPLACE_WITH_LSUSB_PRODUCT_ID` 显式占位符，不硬编码未经实机验证的 VID/PID |

## 关键环境变量（对齐 `app/config.py`）

| 环境变量 | `AppConfig` 默认值 | 说明 |
| --- | --- | --- |
| `AIGC_ENGINE` | `llamacpp` | 推理后端类型：`llamacpp`（纯 CPU）或 `rkllm`（RK3576 NPU） |
| `AIGC_LLAMA_BASE_URL` | `http://127.0.0.1:8181` | 本地 `llama-server` 地址（与 `start_llama_server.sh` / `start_server.sh` 默认端口一致） |
| `AIGC_LLAMA_MODEL_NAME` | `qwen3-merged-aigc_zhv3-Q4_K_M.gguf` | 传给 `llama-server` 的模型标识 |
| `AIGC_RKLLM_BASE_URL` | `http://127.0.0.1:8182` | 本地 `rkllm_server` 地址（`AIGC_ENGINE=rkllm` 时生效） |
| `AIGC_RKLLM_MODEL_NAME` | `qwen3-merged-aigc_zhv3-rk3576-w4a16.rkllm` | 传给 `rkllm_server` 的模型标识 |
| `AIGC_DB_PATH` | `data/rewriter.db` | SQLite 数据库路径 |
| `AIGC_NODE_IP` | `127.0.0.1` | 展示在显示终端设置页的推理节点局域网 IP（`start_server.sh` 未设置时自动探测） |
| `AIGC_ALLOWED_NETWORKS` | 本机 + RFC1918 私有网段 | 允许访问工作台与 API 的逗号分隔 CIDR 白名单 |
| `AIGC_DISPLAY_SERIAL_PORT` | `None`（关闭串口） | 固定串口路径（如 `/dev/ttyESP32` 或 `/dev/serial/by-id/...`）或 `auto`（被动监听 `ping`）；`start_server.sh` 优先 `/dev/ttyESP32` 否则 `auto` |
| `AIGC_DISPLAY_BAUDRATE` | `115200` | 显示终端串口波特率 |
| `AIGC_DEFAULT_MODE` | `standard` | 初始默认改写模式（`conservative` / `standard` / `deep`） |
| `AIGC_N_CTX` | `2048` | `/props` 不可用时的上下文窗口兜底值 |
| `AIGC_CONTEXT_ANCHOR_ENABLED` | `false` | 可选上文锚点开关（默认关闭，待 30–50 篇样本抽检决定） |
| `AIGC_WEB_DIR` | 仓库根下 `web/` | 自定义工作台静态文件目录 |
| `AIGC_NODE_NAME` | `泰山派 3M-RK3576` | 返回给移动工作台与 UDP 发现帧的设备名称 |
| `AIGC_HTTP_PORT` | `8000` | 写入 UDP 发现响应帧的 HTTP 端口 |
| `AIGC_DISCOVERY_ENABLED` | `true` | 是否启用内置 UDP 局域网广播发现响应器 |
| `AIGC_DISCOVERY_PORT` | `8001` | UDP 广播发现监听端口 |
| `AIGC_TELEMETRY_SERIAL_PORT` | `/dev/ttySTM32` | STM32 遥测串口路径（用于 `/api/system/metrics` 检测 `stm32_detected`） |

## 本地运行与测试

```bash
cd server
pip install -r requirements.txt

# 运行全量自动化测试套件
python -m pytest -v

# 推荐通过启动脚本以单进程单 Worker 启动（自动绑定本地 8181 引擎与串口策略）
./scripts/start_server.sh

# 或直接手动调用 uvicorn（必须保留 --workers 1）
AIGC_LLAMA_BASE_URL=http://127.0.0.1:8181 \
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```
