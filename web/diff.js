/**
 * Zero-dependency word/character-level LCS diff & rewrite rate calculator
 * for Chinese + Latin/numeric technical prose.
 */

export function tokenizeForDiff(text) {
  if (!text) return [];
  const matches = text.match(/[A-Za-z0-9]+(?:[._-][A-Za-z0-9]+)*|\s+|./gu);
  return matches || [];
}

/**
 * Compute inline diff operations: [{ type: 'eq' | 'del' | 'add', text }]
 * plus rewriteRatePct (0..100).
 */
export function computeWordDiff(sourceText, outputText) {
  const a = tokenizeForDiff(sourceText || "");
  const b = tokenizeForDiff(outputText || "");
  const n = a.length;
  const m = b.length;

  if (n === 0 && m === 0) {
    return { ops: [], rewriteRatePct: 0 };
  }
  if (n === 0) {
    return { ops: [{ type: "add", text: outputText }], rewriteRatePct: 100 };
  }
  if (m === 0) {
    return { ops: [{ type: "del", text: sourceText }], rewriteRatePct: 100 };
  }

  // Guard extremely long inputs (> 900 tokens per segment) with prefix/suffix trim
  let prefix = 0;
  while (prefix < n && prefix < m && a[prefix] === b[prefix]) {
    prefix++;
  }
  let suffix = 0;
  while (
    suffix < n - prefix &&
    suffix < m - prefix &&
    a[n - 1 - suffix] === b[m - 1 - suffix]
  ) {
    suffix++;
  }

  const midA = a.slice(prefix, n - suffix);
  const midB = b.slice(prefix, m - suffix);
  const ops = [];

  if (prefix > 0) {
    ops.push({ type: "eq", text: a.slice(0, prefix).join("") });
  }

  let eqCount = prefix + suffix;

  if (midA.length * midB.length <= 250000) {
    const la = midA.length;
    const lb = midB.length;
    const stride = lb + 1;
    const dp = new Uint16Array((la + 1) * stride);

    for (let i = la - 1; i >= 0; i--) {
      const row = i * stride;
      const nextRow = (i + 1) * stride;
      for (let j = lb - 1; j >= 0; j--) {
        if (midA[i] === midB[j]) {
          dp[row + j] = dp[nextRow + j + 1] + 1;
        } else {
          const down = dp[nextRow + j];
          const right = dp[row + j + 1];
          dp[row + j] = down >= right ? down : right;
        }
      }
    }

    let i = 0;
    let j = 0;
    while (i < la && j < lb) {
      if (midA[i] === midB[j]) {
        pushOp(ops, "eq", midA[i]);
        eqCount++;
        i++;
        j++;
      } else if (dp[(i + 1) * stride + j] >= dp[i * stride + j + 1]) {
        pushOp(ops, "del", midA[i]);
        i++;
      } else {
        pushOp(ops, "add", midB[j]);
        j++;
      }
    }
    while (i < la) {
      pushOp(ops, "del", midA[i++]);
    }
    while (j < lb) {
      pushOp(ops, "add", midB[j++]);
    }
  } else {
    if (midA.length > 0) pushOp(ops, "del", midA.join(""));
    if (midB.length > 0) pushOp(ops, "add", midB.join(""));
  }

  if (suffix > 0) {
    pushOp(ops, "eq", a.slice(n - suffix).join(""));
  }

  const denom = Math.max(n, m, 1);
  const rewriteRatePct = Math.max(
    0,
    Math.min(100, Math.round((1 - eqCount / denom) * 100))
  );
  return { ops, rewriteRatePct };
}

function pushOp(ops, type, text) {
  if (!text) return;
  const last = ops[ops.length - 1];
  if (last && last.type === type) {
    last.text += text;
  } else {
    ops.push({ type, text });
  }
}
