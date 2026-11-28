## Agent skills

### Issue tracker

Issues and specs are tracked as local markdown files under `.scratch/<feature>/`. See `docs/agents/issue-tracker.md`.

### Triage labels

Chinese triage status labels (`待评估`, `待补充`, `AI可执行`, `需人工处理`, `不予处理`). See `docs/agents/triage-labels.md`.

### Domain docs

Single-context layout (`GLOSSARY.md` + `docs/adr/` at the repo root). See `docs/agents/domain.md`.

## 文档维护规范

每次架构调整、协议变更、功能实现或部署步骤更新后，**必须同步更新对应文档**，保持代码与文档一致：

- **`MyselfRead/`（面向项目作者的中文手册）**：
  - 架构或三端交互变化时，同步更新 `MyselfRead/01-整体架构与原理.md`；
  - 新增启动命令、部署脚本、烧录步骤或排查经验时，及时补全 `MyselfRead/02-一步一步操作指南.md`。
- **`protocol/`（`display-jsonl-v1.md`、`workbench-api-v1.md` 与 `examples/`）**：工作台与推理节点、推理节点与显示终端的接口路径、消息字段、枚举或心跳规则有改动时，必须同步更新协议规范与示例帧。
- **`GLOSSARY.md` 与 `docs/adr/`**：引入新领域术语或做出重大不可逆架构权衡时，及时更新术语表与 ADR。
- **各模块 `README.md`**（根目录、`server/`、`web/`、`firmware/`）：目录结构或运行入口变化时保持同步。

