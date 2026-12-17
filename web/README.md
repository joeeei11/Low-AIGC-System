# web — Web 工作台

面向电脑与手机浏览器的轻量原生 HTML/CSS/JS 工作台，由推理节点编排服务（`server/`）直接静态托管，板端零 Node 构建依赖、零外部 CDN 资源，可在完全离线的局域网（Wi-Fi / 以太网 / RK3576 USB RNDIS）中直接访问。

## 目录结构

| 文件 | 职责 |
| --- | --- |
| `index.html` | 语义化中文工作台页面骨架（桌面双栏编辑/流式视图、移动端自适应堆叠、任务详情与清空正文确认弹窗） |
| `styles.css` | 纸墨浅色 + Obsidian 暗黑双主题离线样式表，支持词级红删绿增 Diff 高亮与质量警告标识 |
| `state.js` | 无 DOM 依赖的纯状态与 WebSocket 协议同步归约模块（严格遵循 `protocol/workbench-api-v1.md` §2.1：`snapshot` 整包替换、`seq` 连续校验、断档重连、`boot_id` 变更重置、`control_version` 过期丢弃） |
| `diff.js` | 零依赖词级 LCS Diff 引擎与改写率计算模块 |
| `doc_io.js` | 零依赖纯前端离线 `.txt` / `.md` / `.docx` 导入与导出模块（原生 `DecompressionStream` 解析 `.docx`，Store-mode ZIP 生成合规 `.docx`） |
| `app.js` | DOM 交互绑定、HTTP API 调用（含单分片 `retry`/`revert`）、主题切换、文档导入导出、指数退避 WebSocket 自动重连与局域网兼容复制 |
| `tests/` | 纯 JS 单元测试（`state.test.mjs` 与 `diff_and_doc.test.mjs`，运行 `node --test web/tests/*.test.mjs`） |

## 静态托管与访问方式

推理节点启动后默认将仓库 `web/` 目录托管在根路径（使用 `server/scripts/start_server.sh` 时会自动导出 `AIGC_WEB_DIR`，也可手动通过环境变量 `AIGC_WEB_DIR` 或 `AppConfig.web_dir` 指定自定义目录）：

- `GET /` → `index.html`
- `GET /styles.css`、`GET /state.js`、`GET /diff.js`、`GET /doc_io.js`、`GET /app.js` → 核心工作台资源
- `GET /static/*` → `web/` 目录静态文件挂载

所有页面与静态资源均受 `NetworkAllowlistMiddleware`（`security.allowed_networks`）保护。

## 核心交互能力

1. **原文输入与模式区分**：支持最高 `20000` 字中文粘贴、实时字数统计与超限提醒、一键清空输入；明确区分「全局默认改写模式（`PUT /api/mode`，仅对新任务生效）」与「本次任务改写模式 / 当前与排队任务的锁定 `job_mode`」。
2. **实时流式视图与任务控制**：实时展示过滤思考内容后的流式正文、文本分片进度（`seg_done/seg_total` 与百分比）、带 `≈` 标注的估算实时速度 `tok_per_sec_est`、真实平均速度 `avg_tok_per_sec` 与实际推理耗时；按状态机规则启用/禁用暂停、继续与取消按钮，并以推理节点返回的 `control_version` 为准。
3. **队列、历史与质量警告审阅**：展示当前活跃任务、带 1-based 排队序号的 `queued` 任务及最近已结束任务；点击任意任务调用 `GET /api/jobs/{job_id}` 查看完整原文与改写结果、一键复制，并逐分片高亮 `number`/`date`/`latin`/`quoted`（原文独有 vs 改写新增）及 `low_change`/`dedup_prefix` 提示；支持一键「清空已结束任务正文（`DELETE /api/history/texts`）」，不触碰进行中与排队任务。
4. **断线与重启自愈**：WebSocket 断连、出现 `seq` 断档或服务重启导致 `boot_id` 变更时自动重连，以首帧 `snapshot` 无损恢复工作台状态。
