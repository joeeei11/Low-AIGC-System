enum DiffOpType { equal, delete, insert }

class DiffOp {
  final DiffOpType type;
  final String text;
  const DiffOp(this.type, this.text);
}

class WordDiffResult {
  final List<DiffOp> ops;
  final int rewriteRatePct;
  const WordDiffResult({required this.ops, required this.rewriteRatePct});
}

final RegExp _tokenRegex =
    RegExp(r'[A-Za-z0-9]+(?:[._-][A-Za-z0-9]+)*|\s+|.', unicode: true);

List<String> tokenizeForDiff(String text) {
  if (text.isEmpty) return const [];
  return _tokenRegex.allMatches(text).map((m) => m.group(0)!).toList();
}

WordDiffResult computeWordDiff(String sourceText, String outputText) {
  final a = tokenizeForDiff(sourceText);
  final b = tokenizeForDiff(outputText);
  final n = a.length;
  final m = b.length;

  if (n == 0 && m == 0) {
    return const WordDiffResult(ops: [], rewriteRatePct: 0);
  }
  if (n == 0) {
    return WordDiffResult(
      ops: [DiffOp(DiffOpType.insert, outputText)],
      rewriteRatePct: 100,
    );
  }
  if (m == 0) {
    return WordDiffResult(
      ops: [DiffOp(DiffOpType.delete, sourceText)],
      rewriteRatePct: 100,
    );
  }

  var prefix = 0;
  while (prefix < n && prefix < m && a[prefix] == b[prefix]) {
    prefix++;
  }
  var suffix = 0;
  while (suffix < n - prefix &&
      suffix < m - prefix &&
      a[n - 1 - suffix] == b[m - 1 - suffix]) {
    suffix++;
  }

  final midA = a.sublist(prefix, n - suffix);
  final midB = b.sublist(prefix, m - suffix);
  final ops = <DiffOp>[];

  if (prefix > 0) {
    ops.add(DiffOp(DiffOpType.equal, a.sublist(0, prefix).join()));
  }

  var eqCount = prefix + suffix;
  if (midA.length * midB.length <= 200000) {
    final la = midA.length;
    final lb = midB.length;
    final stride = lb + 1;
    final dp = List<int>.filled((la + 1) * stride, 0);

    for (var i = la - 1; i >= 0; i--) {
      final row = i * stride;
      final nextRow = (i + 1) * stride;
      for (var j = lb - 1; j >= 0; j--) {
        if (midA[i] == midB[j]) {
          dp[row + j] = dp[nextRow + j + 1] + 1;
        } else {
          final down = dp[nextRow + j];
          final right = dp[row + j + 1];
          dp[row + j] = down >= right ? down : right;
        }
      }
    }

    var i = 0;
    var j = 0;
    while (i < la && j < lb) {
      if (midA[i] == midB[j]) {
        _pushOp(ops, DiffOpType.equal, midA[i]);
        eqCount++;
        i++;
        j++;
      } else if (dp[(i + 1) * stride + j] >= dp[i * stride + j + 1]) {
        _pushOp(ops, DiffOpType.delete, midA[i]);
        i++;
      } else {
        _pushOp(ops, DiffOpType.insert, midB[j]);
        j++;
      }
    }
    while (i < la) {
      _pushOp(ops, DiffOpType.delete, midA[i++]);
    }
    while (j < lb) {
      _pushOp(ops, DiffOpType.insert, midB[j++]);
    }
  } else {
    if (midA.isNotEmpty) _pushOp(ops, DiffOpType.delete, midA.join());
    if (midB.isNotEmpty) _pushOp(ops, DiffOpType.insert, midB.join());
  }

  if (suffix > 0) {
    _pushOp(ops, DiffOpType.equal, a.sublist(n - suffix).join());
  }

  final denom = n > m ? n : m;
  final rate = ((1.0 - eqCount / denom) * 100.0).round().clamp(0, 100);
  return WordDiffResult(ops: ops, rewriteRatePct: rate);
}

void _pushOp(List<DiffOp> ops, DiffOpType type, String text) {
  if (text.isEmpty) return;
  if (ops.isNotEmpty && ops.last.type == type) {
    ops[ops.length - 1] = DiffOp(type, ops.last.text + text);
  } else {
    ops.add(DiffOp(type, text));
  }
}
