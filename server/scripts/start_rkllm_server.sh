#!/usr/bin/env bash
set -euo pipefail

# Start the local RK3576 RKLLM NPU inference daemon (ADR-0001 Phase 2).
# Security & runtime constraints:
# - Strictly binds loopback 127.0.0.1 only (never exposed to LAN directly)
# - Uses Rockchip librkllmrt.so (v1.3.1+) for 6 TOPS RK3576 NPU acceleration
# - Supports --dry-run for automated validation without hardware

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVER_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
REPO_ROOT="$(cd "${SERVER_DIR}/.." && pwd)"

MODEL_PATH="${RKLLM_MODEL_PATH:-${REPO_ROOT}/models/qwen3-merged-aigc_zhv3-rk3576-w4a16.rkllm}"
LIB_PATH="${RKLLM_LIB_PATH:-${SERVER_DIR}/lib/librkllmrt.so}"
PLATFORM="${RKLLM_PLATFORM:-rk3576}"
RKLLM_PORT="${RKLLM_PORT:-8182}"
N_CTX="${RKLLM_N_CTX:-2048}"
MAX_NEW_TOKENS="${RKLLM_MAX_NEW_TOKENS:-1024}"

DRY_RUN=0

usage() {
  cat <<'EOF'
Usage: start_rkllm_server.sh [--dry-run] [-h|--help]

Environment variables:
  RKLLM_MODEL_PATH      Path to converted .rkllm model file
                        (default: <repo>/models/qwen3-merged-aigc_zhv3-rk3576-w4a16.rkllm)
  RKLLM_LIB_PATH        Path to Rockchip aarch64 librkllmrt.so
                        (default: <repo>/server/lib/librkllmrt.so)
  RKLLM_PLATFORM        Target Rockchip SoC (default: rk3576)
  RKLLM_PORT            Localhost port for RKLLM daemon (default: 8182; host locked to 127.0.0.1)
  RKLLM_N_CTX           Context window size (default: 2048)
  RKLLM_MAX_NEW_TOKENS  Max generated tokens per segment (default: 1024)
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "ERROR: Unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [[ -x "${SERVER_DIR}/.venv/bin/python" ]]; then
  PYTHON_BIN="${SERVER_DIR}/.venv/bin/python"
else
  PYTHON_BIN="python3"
fi

CMD=(
  "${PYTHON_BIN}"
  -m app.inference.rkllm_server
  --model-path "${MODEL_PATH}"
  --lib-path "${LIB_PATH}"
  --platform "${PLATFORM}"
  --host 127.0.0.1
  --port "${RKLLM_PORT}"
  --n-ctx "${N_CTX}"
  --max-new-tokens "${MAX_NEW_TOKENS}"
)

if [[ "${DRY_RUN}" -eq 1 ]]; then
  echo "[DRY-RUN] RKLLM_MODEL_PATH=${MODEL_PATH}"
  echo "[DRY-RUN] RKLLM_LIB_PATH=${LIB_PATH}"
  echo "[DRY-RUN] RKLLM_PLATFORM=${PLATFORM}"
  echo "[DRY-RUN] RKLLM_HOST=127.0.0.1"
  echo "[DRY-RUN] RKLLM_PORT=${RKLLM_PORT}"
  printf '[DRY-RUN] CMD:'
  printf ' %s' "${CMD[@]}"
  printf '\n'
  exit 0
fi

if [[ ! -f "${MODEL_PATH}" ]]; then
  echo "ERROR: RKLLM model file not found: ${MODEL_PATH}" >&2
  exit 1
fi

if [[ ! -f "${LIB_PATH}" ]]; then
  echo "ERROR: Rockchip runtime library not found: ${LIB_PATH}" >&2
  exit 1
fi

LIB_DIR="$(cd "$(dirname "${LIB_PATH}")" && pwd)"
export LD_LIBRARY_PATH="${LIB_DIR}${LD_LIBRARY_PATH:+:${LD_LIBRARY_PATH}}"
ulimit -n 102400 2>/dev/null || true

cd "${SERVER_DIR}"
echo "[INFO] Starting RK3576 RKLLM NPU server on http://127.0.0.1:${RKLLM_PORT} (n_ctx=${N_CTX})"
exec "${CMD[@]}"
