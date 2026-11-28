#!/usr/bin/env bash
set -euo pipefail

# Start the RK3576 inference node FastAPI orchestration service.
# Strictly enforces single-process, single-worker mode (`uvicorn --workers 1`, spec §1)
# so in-process locks, FIFO job queue, EventHub seq, and USB serial handle remain unique.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVER_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
REPO_ROOT="$(cd "${SERVER_DIR}/.." && pwd)"

SERVER_HOST="${SERVER_HOST:-0.0.0.0}"
PORT="${PORT:-8000}"
LOG_LEVEL="${LOG_LEVEL:-info}"
LLAMA_PORT="${LLAMA_PORT:-8181}"

DRY_RUN=0

usage() {
  cat <<'EOF'
Usage: start_server.sh [--dry-run] [-h|--help]

Key environment variables (aligned with server/app/config.py):
  SERVER_HOST                Bind host for FastAPI (default: 0.0.0.0)
  PORT                       Bind port for FastAPI (default: 8000)
  LOG_LEVEL                  Uvicorn log level (default: info)
  AIGC_ENGINE                Inference backend: llamacpp|rkllm (default: llamacpp)
  AIGC_LLAMA_BASE_URL        Local llama-server URL (default: http://127.0.0.1:8181)
  AIGC_RKLLM_BASE_URL        Local rkllm-server URL (default: http://127.0.0.1:8182)
  AIGC_ALLOWED_NETWORKS      Comma-separated allowed CIDRs (default: loopback + RFC1918 LAN)
  AIGC_DISPLAY_SERIAL_PORT   Fixed path (/dev/ttyESP32 or /dev/serial/by-id/...), "auto" for
                             passive ping discovery, or "disabled" to turn off serial link
  AIGC_DISPLAY_BAUDRATE      Display serial baudrate (default: 115200)
  AIGC_DB_PATH               SQLite database path (default: server/data/rewriter.db)
  AIGC_NODE_IP               Node LAN IP shown on display terminal (auto-detected if unset)
  AIGC_DEFAULT_MODE          Default rewrite mode: conservative|standard|deep (default: standard)
  AIGC_N_CTX                 Fallback n_ctx when /props unavailable (default: 2048)
  AIGC_WEB_DIR               Static web workbench directory (default: <repo>/web)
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

export AIGC_ENGINE="${AIGC_ENGINE:-llamacpp}"
export AIGC_LLAMA_BASE_URL="${AIGC_LLAMA_BASE_URL:-http://127.0.0.1:${LLAMA_PORT}}"
export AIGC_LLAMA_MODEL_NAME="${AIGC_LLAMA_MODEL_NAME:-qwen3-merged-aigc_zhv3-Q4_K_M.gguf}"
export AIGC_RKLLM_BASE_URL="${AIGC_RKLLM_BASE_URL:-http://127.0.0.1:8182}"
export AIGC_RKLLM_MODEL_NAME="${AIGC_RKLLM_MODEL_NAME:-qwen3-merged-aigc_zhv3-rk3576-w4a16.rkllm}"
export AIGC_ALLOWED_NETWORKS="${AIGC_ALLOWED_NETWORKS:-127.0.0.0/8,::1/128,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16}"
export AIGC_DB_PATH="${AIGC_DB_PATH:-${SERVER_DIR}/data/rewriter.db}"
export AIGC_DEFAULT_MODE="${AIGC_DEFAULT_MODE:-standard}"
export AIGC_N_CTX="${AIGC_N_CTX:-2048}"
export AIGC_DISPLAY_TRANSPORT="${AIGC_DISPLAY_TRANSPORT:-usb_serial}"
export AIGC_DISPLAY_BAUDRATE="${AIGC_DISPLAY_BAUDRATE:-115200}"
export AIGC_WEB_DIR="${AIGC_WEB_DIR:-${REPO_ROOT}/web}"

if [[ -z "${AIGC_NODE_IP:-}" ]]; then
  DETECTED_IP=""
  if command -v hostname >/dev/null 2>&1; then
    DETECTED_IP="$(hostname -I 2>/dev/null | awk '{print $1}' || true)"
    if [[ -z "${DETECTED_IP}" && "${DRY_RUN}" -eq 0 ]]; then
      # On cold boot Wi-Fi DHCP may arrive a few seconds after service start
      for _ in 1 2 3 4 5 6 7 8 9 10; do
        sleep 1
        DETECTED_IP="$(hostname -I 2>/dev/null | awk '{print $1}' || true)"
        [[ -n "${DETECTED_IP}" ]] && break
      done
    fi
  fi
  export AIGC_NODE_IP="${DETECTED_IP:-127.0.0.1}"
else
  export AIGC_NODE_IP
fi

# Resolve display serial port without ever hardcoding unverified device nodes.
SERIAL_DISPLAY_STATE=""
if [[ "${AIGC_DISPLAY_SERIAL_PORT+x}" == "x" ]]; then
  LOWER_PORT="$(printf '%s' "${AIGC_DISPLAY_SERIAL_PORT}" | tr '[:upper:]' '[:lower:]')"
  if [[ "${LOWER_PORT}" == "disabled" || "${LOWER_PORT}" == "none" || "${LOWER_PORT}" == "off" ]]; then
    unset AIGC_DISPLAY_SERIAL_PORT
    SERIAL_DISPLAY_STATE="<disabled>"
  else
    export AIGC_DISPLAY_SERIAL_PORT
    SERIAL_DISPLAY_STATE="${AIGC_DISPLAY_SERIAL_PORT}"
  fi
else
  if [[ -e /dev/ttyESP32 ]]; then
    export AIGC_DISPLAY_SERIAL_PORT="/dev/ttyESP32"
  else
    # Passive ping auto-discovery (ADR-0004: non-reset open, zero probe writes)
    export AIGC_DISPLAY_SERIAL_PORT="auto"
  fi
  SERIAL_DISPLAY_STATE="${AIGC_DISPLAY_SERIAL_PORT}"
fi

if [[ -x "${SERVER_DIR}/.venv/bin/uvicorn" ]]; then
  UVICORN_CMD=("${SERVER_DIR}/.venv/bin/uvicorn")
elif command -v uvicorn >/dev/null 2>&1; then
  UVICORN_CMD=(uvicorn)
else
  UVICORN_CMD=(python3 -m uvicorn)
fi

CMD=(
  "${UVICORN_CMD[@]}"
  app.main:app
  --host "${SERVER_HOST}"
  --port "${PORT}"
  --workers 1
  --log-level "${LOG_LEVEL}"
)

if [[ "${DRY_RUN}" -eq 1 ]]; then
  echo "[DRY-RUN] AIGC_LLAMA_BASE_URL=${AIGC_LLAMA_BASE_URL}"
  echo "[DRY-RUN] AIGC_ALLOWED_NETWORKS=${AIGC_ALLOWED_NETWORKS}"
  echo "[DRY-RUN] AIGC_DISPLAY_SERIAL_PORT=${SERIAL_DISPLAY_STATE}"
  echo "[DRY-RUN] AIGC_DISPLAY_BAUDRATE=${AIGC_DISPLAY_BAUDRATE}"
  echo "[DRY-RUN] AIGC_DB_PATH=${AIGC_DB_PATH}"
  echo "[DRY-RUN] AIGC_NODE_IP=${AIGC_NODE_IP}"
  echo "[DRY-RUN] AIGC_DEFAULT_MODE=${AIGC_DEFAULT_MODE}"
  echo "[DRY-RUN] AIGC_N_CTX=${AIGC_N_CTX}"
  echo "[DRY-RUN] AIGC_WEB_DIR=${AIGC_WEB_DIR}"
  printf '[DRY-RUN] CMD:'
  printf ' %s' "${CMD[@]}"
  printf '\n'
  exit 0
fi

mkdir -p "$(dirname "${AIGC_DB_PATH}")"
cd "${SERVER_DIR}"

echo "[INFO] Starting Edge AIGC Rewriter inference node on http://${SERVER_HOST}:${PORT} (workers=1)"
echo "[INFO] llama-server=${AIGC_LLAMA_BASE_URL} serial=${SERIAL_DISPLAY_STATE} node_ip=${AIGC_NODE_IP}"
exec "${CMD[@]}"
