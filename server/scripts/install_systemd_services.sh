#!/usr/bin/env bash
set -euo pipefail

# Install and enable Edge AIGC Rewriter systemd services on RK3576 (Ubuntu 24).
# Renders unit paths from current REPO_ROOT and SERVICE_USER so non-default layouts work too.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVER_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
REPO_ROOT="$(cd "${SERVER_DIR}/.." && pwd)"
UNIT_SRC_DIR="${SCRIPT_DIR}/systemd"
UNIT_DST_DIR="${SYSTEMD_DIR:-/etc/systemd/system}"
SERVICE_USER="${SERVICE_USER:-lckfb}"

DRY_RUN=0

usage() {
  cat <<'EOF'
Usage: sudo ./install_systemd_services.sh [--dry-run] [-h|--help]

Installs and enables:
  - aigc-rkllm.service   (RK3576 NPU inference daemon on 127.0.0.1:8182)
  - aigc-server.service  (FastAPI orchestrator + Web workbench + ESP32 serial on 0.0.0.0:8000)

Environment overrides:
  SERVICE_USER   Linux user running the services (default: lckfb)
  SYSTEMD_DIR    Target systemd unit directory (default: /etc/systemd/system)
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

for unit in aigc-rkllm.service aigc-server.service; do
  if [[ ! -f "${UNIT_SRC_DIR}/${unit}" ]]; then
    echo "ERROR: Missing unit template: ${UNIT_SRC_DIR}/${unit}" >&2
    exit 1
  fi
done

if [[ "${DRY_RUN}" -eq 1 ]]; then
  echo "[DRY-RUN] SERVICE_USER=${SERVICE_USER}"
  echo "[DRY-RUN] REPO_ROOT=${REPO_ROOT}"
  echo "[DRY-RUN] UNIT_DST_DIR=${UNIT_DST_DIR}"
  echo "[DRY-RUN] UNITS=aigc-rkllm.service aigc-server.service"
  echo "[DRY-RUN] CMD: systemctl daemon-reload && systemctl enable --now aigc-rkllm.service aigc-server.service"
  exit 0
fi

if [[ "$(id -u)" -ne 0 ]]; then
  echo "ERROR: Please run as root (e.g. sudo ./scripts/install_systemd_services.sh)" >&2
  exit 1
fi

mkdir -p "${UNIT_DST_DIR}"
for unit in aigc-rkllm.service aigc-server.service; do
  sed \
    -e "s|/home/lckfb/08-AIGCwriter|${REPO_ROOT}|g" \
    -e "s|User=lckfb|User=${SERVICE_USER}|g" \
    -e "s|Group=lckfb|Group=${SERVICE_USER}|g" \
    -e "s|SupplementaryGroups=lckfb|SupplementaryGroups=${SERVICE_USER}|g" \
    "${UNIT_SRC_DIR}/${unit}" > "${UNIT_DST_DIR}/${unit}"
  chmod 0644 "${UNIT_DST_DIR}/${unit}"
  echo "[INFO] Installed ${UNIT_DST_DIR}/${unit}"
done

systemctl daemon-reload
systemctl enable aigc-rkllm.service aigc-server.service
systemctl restart aigc-rkllm.service
systemctl restart aigc-server.service

echo "[INFO] Services enabled and started. Check status with:"
echo "  systemctl status aigc-rkllm.service aigc-server.service --no-pager"
echo "  journalctl -u aigc-rkllm -u aigc-server -f"
