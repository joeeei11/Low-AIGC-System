import test from "node:test";
import assert from "node:assert/strict";

import { computeWordDiff } from "../diff.js";
import { buildDocxBytes, extractTextFromDocxBuffer } from "../doc_io.js";

test("computeWordDiff highlights replacements and calculates rewrite rate", () => {
  const src = "端侧中文改写显著提升了推理吞吐至 8.5 tok/s。";
  const out = "端侧中文改写可稳定跑出推理吞吐至 8.5 tok/s。";
  const { ops, rewriteRatePct } = computeWordDiff(src, out);

  assert.ok(rewriteRatePct > 0 && rewriteRatePct < 100);
  const delText = ops
    .filter((o) => o.type === "del")
    .map((o) => o.text)
    .join("");
  const addText = ops
    .filter((o) => o.type === "add")
    .map((o) => o.text)
    .join("");
  assert.equal(delText, "显著提升了");
  assert.equal(addText, "可稳定跑出");
});

test("computeWordDiff returns 0% for identical text", () => {
  const { rewriteRatePct, ops } = computeWordDiff("测试原文", "测试原文");
  assert.equal(rewriteRatePct, 0);
  assert.equal(ops.length, 1);
  assert.equal(ops[0].type, "eq");
});

test("buildDocxBytes & extractTextFromDocxBuffer round-trip Chinese paragraphs", async () => {
  const sample = "第一段：边缘计算与本地离线推理。\n第二段：支持 6 TOPS NPU 加速 & 隐私保护。";
  const docxBytes = buildDocxBytes(sample);
  assert.ok(docxBytes instanceof Uint8Array);
  assert.ok(docxBytes.length > 200);
  // ZIP local header magic PK\x03\x04
  assert.equal(docxBytes[0], 0x50);
  assert.equal(docxBytes[1], 0x4b);

  const extracted = await extractTextFromDocxBuffer(docxBytes.buffer);
  assert.equal(
    extracted,
    "第一段：边缘计算与本地离线推理。\n\n第二段：支持 6 TOPS NPU 加速 & 隐私保护。"
  );
});
