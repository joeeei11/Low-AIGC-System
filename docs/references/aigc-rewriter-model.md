# 开源模型 `h5box/aigc-rewriter` 参考文档

- **GitHub 仓库**：https://github.com/h5box/aigc-rewriter
- **Hugging Face 权重**：https://huggingface.co/skskk/aigc-rewriter/tree/main
- **国内镜像直链**：https://hf-mirror.com/skskk/aigc-rewriter/resolve/main/qwen3-merged-aigc_zhv3-Q4_K_M.gguf

## 1. 模型基本参数

- **基座模型**：`Qwen3-1.7B`
- **微调方式**：LoRA 微调（`r=16, alpha=32, dropout=0.05, bf16, lr=2e-4, seq=1024, 2 epoch / 432 step`）-> 权重合并 -> 导出 GGUF
- **训练数据**：十万条数据集经筛选链（`diff_01_20 + dual_aigc`）保留 2726 条高质量样本
- **分发文件名**：`qwen3-merged-aigc_zhv3-Q4_K_M.gguf`
- **量化格式与体积**：`Q4_K_M`，体积由 `3.28 GiB` 压缩至约 **`1.05 ~ 1.11 GB`**

## 2. 推理服务启动方式（原仓库参考）

原仓库使用 `llama.cpp` 的 `llama-server` 启动本地 OpenAI 兼容服务：

```bash
llama-server \
  -m qwen3-merged-aigc_zhv3-Q4_K_M.gguf \
  --host 0.0.0.0 \
  --port 8181 \
  --reasoning off \
  --reasoning-format none
```

> 关键点：Qwen3 默认带有思考链（reasoning / `<think>`），本项目必须显式关闭（`--reasoning off --reasoning-format none`），避免输出思考过程或拖慢推理速度。

## 3. API 协议与默认提示词（提取自原仓库 `index.html`）

- **健康检查 / 模型列表**：`GET /v1/models`
- **改写接口**：`POST /v1/chat/completions`（OpenAI 兼容格式，支持流式 `stream: true`）
- **默认采样与防思考参数**（原仓库 `index.html` 实测提取）：
  - `model`: `"qwen3-merged-aigc_zhv3-Q4_K_M.gguf"`
  - `temperature`: `0.62`
  - `top_p`: `0.9`
  - `max_tokens`: `1024`（与训练 `seq=1024` 对应，长文需分片处理）
  - `presence_penalty`: `0`
  - `frequency_penalty`: `0.2`
  - `reasoning`: `"off"`，`reasoning_format`: `"none"`，`chat_template_kwargs`: `{"enable_thinking": false}`
  - `timeoutMs`: `120000`
  - 原版前端使用 `stream: false`（非流式），且输出端自带 `<think>...</think>` 正则清洗兜底；我们在 RK3576 编排层中可改为 `stream: true` 以实时统计 `tok/s` 并支持中途取消。
- **默认 System Prompt**：
  > 你是中文文本降AIGC改写专家。你的任务是在不改变原意、不增加事实、不删减关键信息的前提下，将文本改写为自然、流畅、有个人表达痕迹的人类写作风格。避免模板化和机械重复，句式可适当变化。只输出改写后的正文，不要解释。
- **默认 User Prompt 前缀**：
  > `请将下面文本进行降AIGC改写，保留原意与信息完整性，风格自然、不机械：\n\n`

## 4. 部署注意点

- **单次输入长度**：模型训练序列长度为 `seq=1024`，默认 `max_tokens=1024`，面对长段落时建议在推理层网关中实现按段切分与逐段改写，并实时向显示层上报当前进度（如第 2/5 段）。
- **合规定位**：仅用于中文文本润色、表达优化与本地离线写作辅助。
