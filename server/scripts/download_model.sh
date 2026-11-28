#!/usr/bin/env bash
set -euo pipefail

# Download qwen3-merged-aigc_zhv3-Q4_K_M.gguf (~1.05-1.11 GB) from domestic mirror.
# Supports resumable download, minimum size sanity check (> 900 MiB), and optional SHA256 verification.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVER_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

MODEL_FILE="${MODEL_FILE:-qwen3-merged-aigc_zhv3-Q4_K_M.gguf}"
MODEL_DIR="${MODEL_DIR:-${SERVER_DIR}/models}"
MODEL_URL="${MODEL_URL:-https://hf-mirror.com/skskk/aigc-rewriter/resolve/main/qwen3-merged-aigc_zhv3-Q4_K_M.gguf}"
MIN_MODEL_SIZE_BYTES="${MIN_MODEL_SIZE_BYTES:-943718400}" # 900 MiB sanity threshold
MODEL_SHA256="${MODEL_SHA256:-}"

DRY_RUN=0
FORCE=0

usage() {
  cat <<'EOF'
Usage: download_model.sh [--dry-run] [--force] [-h|--help]

Environment overrides:
  MODEL_URL              Download URL (default: domestic hf-mirror direct link)
  MODEL_DIR              Target directory (default: server/models)
  MODEL_FILE             Target filename (default: qwen3-merged-aigc_zhv3-Q4_K_M.gguf)
  MIN_MODEL_SIZE_BYTES   Minimum valid file size in bytes (default: 943718400 = 900 MiB)
  MODEL_SHA256           Optional expected lowercase/uppercase SHA256 checksum
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    --force)
      FORCE=1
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

TARGET_PATH="${MODEL_DIR}/${MODEL_FILE}"
PART_PATH="${TARGET_PATH}.part"

file_size_bytes() {
  local path="$1"
  if stat -c%s "${path}" >/dev/null 2>&1; then
    stat -c%s "${path}"
  else
    wc -c < "${path}" | tr -d '[:space:]'
  fi
}

verify_file() {
  local path="$1"
  local size
  size="$(file_size_bytes "${path}")"
  if [[ "${size}" -lt "${MIN_MODEL_SIZE_BYTES}" ]]; then
    echo "ERROR: File size (${size} bytes) is smaller than minimum threshold (${MIN_MODEL_SIZE_BYTES} bytes)." >&2
    return 1
  fi

  if [[ -n "${MODEL_SHA256}" ]]; then
    if ! command -v sha256sum >/dev/null 2>&1; then
      echo "ERROR: MODEL_SHA256 is set but 'sha256sum' was not found." >&2
      return 1
    fi
    local actual_sha
    actual_sha="$(sha256sum "${path}" | awk '{print tolower($1)}')"
    local expected_sha
    expected_sha="$(printf '%s' "${MODEL_SHA256}" | tr '[:upper:]' '[:lower:]')"
    if [[ "${actual_sha}" != "${expected_sha}" ]]; then
      echo "ERROR: SHA256 mismatch! expected=${expected_sha} actual=${actual_sha}" >&2
      return 1
    fi
    echo "[OK] SHA256 verified: ${actual_sha}"
  else
    echo "[INFO] MODEL_SHA256 not set; skipped checksum check (size=${size} bytes >= ${MIN_MODEL_SIZE_BYTES})."
  fi
}

if [[ "${DRY_RUN}" -eq 1 ]]; then
  echo "[DRY-RUN] MODEL_URL=${MODEL_URL}"
  echo "[DRY-RUN] TARGET_PATH=${TARGET_PATH}"
  echo "[DRY-RUN] MIN_MODEL_SIZE_BYTES=${MIN_MODEL_SIZE_BYTES}"
  echo "[DRY-RUN] MODEL_SHA256=${MODEL_SHA256:-<unset>}"
  if command -v curl >/dev/null 2>&1; then
    echo "[DRY-RUN] CMD: curl -fL -C - --retry 3 --retry-delay 2 -o \"${PART_PATH}\" \"${MODEL_URL}\""
  else
    echo "[DRY-RUN] CMD: wget -c --tries=3 -O \"${PART_PATH}\" \"${MODEL_URL}\""
  fi
  exit 0
fi

mkdir -p "${MODEL_DIR}"

if [[ -f "${TARGET_PATH}" && "${FORCE}" -eq 0 ]]; then
  echo "[INFO] Existing model found at ${TARGET_PATH}; verifying..."
  if verify_file "${TARGET_PATH}"; then
    echo "[OK] Model already ready: ${TARGET_PATH}"
    exit 0
  fi
  echo "[WARN] Existing file failed verification; re-downloading..." >&2
fi

echo "[INFO] Downloading model from: ${MODEL_URL}"
echo "[INFO] Destination: ${TARGET_PATH}"

if command -v curl >/dev/null 2>&1; then
  curl -fL -C - --retry 3 --retry-delay 2 -o "${PART_PATH}" "${MODEL_URL}"
elif command -v wget >/dev/null 2>&1; then
  wget -c --tries=3 -O "${PART_PATH}" "${MODEL_URL}"
else
  echo "ERROR: Neither 'curl' nor 'wget' is installed." >&2
  exit 1
fi

verify_file "${PART_PATH}"
mv -f "${PART_PATH}" "${TARGET_PATH}"

FINAL_SIZE="$(file_size_bytes "${TARGET_PATH}")"
echo "[OK] Model ready: ${TARGET_PATH} (${FINAL_SIZE} bytes)"
if command -v sha256sum >/dev/null 2>&1; then
  echo "[INFO] SHA256: $(sha256sum "${TARGET_PATH}" | awk '{print $1}')"
fi
