#!/usr/bin/env bash
set -euo pipefail

# Start local llama-server for Edge AIGC Rewriter on RK3576 (Ubuntu 24).
# Enforces:
#   - Loopback only: --host 127.0.0.1 (never expose model port to LAN, spec §10)
#   - Context window: -c 2048 (spec §2)
#   - Disable Qwen3 thinking chain: --reasoning off --reasoning-format none (spec §1)
#   - 4 threads pinned to Cortex-A72 big cores via A72_CPU_RANGE / A72_CPU_MASK (spec §13)

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVER_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

LLAMA_HOST="${LLAMA_HOST:-127.0.0.1}"
LLAMA_PORT="${LLAMA_PORT:-8181}"
LLAMA_SERVER_BIN="${LLAMA_SERVER_BIN:-llama-server}"
MODEL_DIR="${MODEL_DIR:-${SERVER_DIR}/models}"
MODEL_FILE="${MODEL_FILE:-qwen3-merged-aigc_zhv3-Q4_K_M.gguf}"
MODEL_PATH="${MODEL_PATH:-${MODEL_DIR}/${MODEL_FILE}}"
LLAMA_THREADS="${LLAMA_THREADS:-4}"
LLAMA_CTX="2048"
A72_CPU_RANGE="${A72_CPU_RANGE:-}"
A72_CPU_MASK="${A72_CPU_MASK:-}"
LLAMA_EXTRA_ARGS="${LLAMA_EXTRA_ARGS:-}"

DRY_RUN=0

usage() {
  cat <<'EOF'
Usage: start_llama_server.sh [--dry-run] [-h|--help]

Environment overrides:
  LLAMA_SERVER_BIN  Path to llama-server binary (default: llama-server)
  MODEL_PATH        Path to GGUF model (default: server/models/qwen3-merged-aigc_zhv3-Q4_K_M.gguf)
  LLAMA_PORT        Localhost listen port (default: 8181; host is strictly 127.0.0.1)
  LLAMA_THREADS     Inference thread count (default: 4)
  A72_CPU_RANGE     Cortex-A72 core range from `lscpu -e`, e.g. "4-7" (passed as --cpu-range)
  A72_CPU_MASK      Cortex-A72 hex CPU mask, e.g. "0xf0" (passed as --cpu-mask)
  LLAMA_EXTRA_ARGS  Optional extra flags appended to llama-server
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

if [[ "${LLAMA_HOST}" != "127.0.0.1" ]]; then
  echo "ERROR: LLAMA_HOST must be 127.0.0.1 (got '${LLAMA_HOST}'). Never expose llama-server to LAN." >&2
  exit 1
fi

# Auto-detect Cortex-A72 CPU range from lscpu -e only when neither range nor mask was provided.
if [[ -z "${A72_CPU_RANGE}" && -z "${A72_CPU_MASK}" ]]; then
  if command -v lscpu >/dev/null 2>&1; then
    A72_DETECTED="$(lscpu -e 2>/dev/null | awk 'tolower($0) ~ /cortex-a72/ {print $1}' || true)"
    if [[ -n "${A72_DETECTED}" ]]; then
      FIRST_CORE="$(printf '%s\n' "${A72_DETECTED}" | head -n 1)"
      LAST_CORE="$(printf '%s\n' "${A72_DETECTED}" | tail -n 1)"
      A72_CPU_RANGE="${FIRST_CORE}-${LAST_CORE}"
      echo "[INFO] Auto-detected Cortex-A72 cores via lscpu -e: --cpu-range ${A72_CPU_RANGE}" >&2
    fi
  fi
fi

CMD=(
  "${LLAMA_SERVER_BIN}"
  -m "${MODEL_PATH}"
  --host 127.0.0.1
  --port "${LLAMA_PORT}"
  -c "${LLAMA_CTX}"
  -t "${LLAMA_THREADS}"
  --reasoning off
  --reasoning-format none
)

if [[ -n "${A72_CPU_RANGE}" ]]; then
  CMD+=(--cpu-range "${A72_CPU_RANGE}")
elif [[ -n "${A72_CPU_MASK}" ]]; then
  CMD+=(--cpu-mask "${A72_CPU_MASK}")
else
  echo "[WARN] Neither A72_CPU_RANGE nor A72_CPU_MASK is set (and Cortex-A72 not auto-detected)." >&2
  echo "[WARN] On RK3576, run './server/scripts/check_rk3576_env.sh' (lscpu -e) and set A72_CPU_RANGE (e.g. 4-7)." >&2
fi

if [[ -n "${LLAMA_EXTRA_ARGS}" ]]; then
  # shellcheck disable=SC2206
  EXTRA_ARR=(${LLAMA_EXTRA_ARGS})
  CMD+=("${EXTRA_ARR[@]}")
fi

if [[ "${DRY_RUN}" -eq 1 ]]; then
  printf '[DRY-RUN] CMD:'
  printf ' %s' "${CMD[@]}"
  printf '\n'
  exit 0
fi

if ! command -v "${LLAMA_SERVER_BIN}" >/dev/null 2>&1 && [[ ! -x "${LLAMA_SERVER_BIN}" ]]; then
  echo "ERROR: llama-server binary not found: ${LLAMA_SERVER_BIN}" >&2
  echo "       Build llama.cpp on RK3576 or set LLAMA_SERVER_BIN=/path/to/llama-server" >&2
  exit 1
fi

if [[ ! -f "${MODEL_PATH}" ]]; then
  echo "ERROR: Model file not found: ${MODEL_PATH}" >&2
  echo "       Run ./server/scripts/download_model.sh first." >&2
  exit 1
fi

echo "[INFO] Starting llama-server on http://127.0.0.1:${LLAMA_PORT} (ctx=${LLAMA_CTX}, threads=${LLAMA_THREADS})"
exec "${CMD[@]}"
