#!/usr/bin/env bash
set -euo pipefail

# Pre-flight hardware and runtime environment check for TaishanPi 3M-RK3576 (Ubuntu 24).
# Inspects Cortex-A72 core IDs, USB-UART bridge nodes, dialout permissions, and binaries.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVER_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
MODEL_DIR="${MODEL_DIR:-${SERVER_DIR}/models}"
MODEL_FILE="${MODEL_FILE:-qwen3-merged-aigc_zhv3-Q4_K_M.gguf}"

echo "============================================================"
echo " Edge AIGC Rewriter — RK3576 推理节点环境核查"
echo "============================================================"

echo ""
echo "[1/4] CPU 大小核拓扑 (lscpu -e)"
if command -v lscpu >/dev/null 2>&1; then
  LSCPU_OUT="$(lscpu -e 2>/dev/null || true)"
  if [[ -n "${LSCPU_OUT}" ]]; then
    echo "${LSCPU_OUT}"
    A72_CPUS="$(printf '%s\n' "${LSCPU_OUT}" | awk 'tolower($0) ~ /cortex-a72/ {print $1}')"
    if [[ -n "${A72_CPUS}" ]]; then
      A72_FIRST="$(printf '%s\n' "${A72_CPUS}" | head -n 1)"
      A72_LAST="$(printf '%s\n' "${A72_CPUS}" | tail -n 1)"
      A72_COUNT="$(printf '%s\n' "${A72_CPUS}" | wc -l | tr -d '[:space:]')"
      echo ""
      echo "  -> 检测到 ${A72_COUNT} 颗 Cortex-A72 大核，CPU 编号: $(printf '%s' "${A72_CPUS}" | tr '\n' ' ')"
      echo "  -> 建议绑核启动参数: A72_CPU_RANGE=${A72_FIRST}-${A72_LAST}  (即 llama-server -t 4 --cpu-range ${A72_FIRST}-${A72_LAST})"
    else
      echo "  -> 未在 lscpu -e 输出中识别到 Cortex-A72 标识（非 RK3576 宿主机或内核未上报 MODELNAME），"
      echo "     请核对 MAXMHZ 最高频大核编号并手动设置 A72_CPU_RANGE（例如 4-7）与 --cpu-range。"
    fi
  else
    echo "  -> lscpu -e 无输出，请检查当前平台。"
  fi
else
  echo "  -> 未找到 lscpu 命令，请在 Ubuntu 24 上安装 util-linux。"
fi

echo ""
echo "[2/4] USB-UART 桥接芯片与显示终端串口节点 (ADR-0004)"
if command -v lsusb >/dev/null 2>&1; then
  echo "--- lsusb ---"
  lsusb || true
else
  echo "  -> 未找到 lsusb（可安装: sudo apt install usbutils）"
fi

echo "--- /dev/serial/by-id/ ---"
if [[ -d /dev/serial/by-id ]]; then
  ls -la /dev/serial/by-id/ || true
else
  echo "  -> 目录 /dev/serial/by-id 不存在（尚未接入 USB 串口设备或未加载驱动）"
fi

echo "--- /dev/ttyESP32 (udev 固定软链) ---"
if [[ -e /dev/ttyESP32 ]]; then
  ls -la /dev/ttyESP32
else
  echo "  -> 未检测到 /dev/ttyESP32；可按 server/scripts/99-aigcwriter-esp32.rules.template 配置 udev 规则。"
fi

echo "--- 当前用户组 (串口需 dialout) ---"
CURRENT_GROUPS="$(id -Gn 2>/dev/null || true)"
echo "  groups: ${CURRENT_GROUPS}"
if [[ " ${CURRENT_GROUPS} " != *" dialout "* ]]; then
  echo "  -> [提示] 当前用户不在 dialout 组，建议执行: sudo usermod -aG dialout \$USER 并重新登录。"
fi

echo ""
echo "[3/4] 运行时依赖与模型文件检查"
check_cmd() {
  local name="$1"
  if command -v "${name}" >/dev/null 2>&1; then
    echo "  [OK] ${name}: $(command -v "${name}")"
  else
    echo "  [MISS] ${name}: 未在 PATH 中找到"
  fi
}

check_cmd python3
check_cmd uvicorn
check_cmd llama-server
check_cmd curl
check_cmd udevadm

if [[ -x "${SERVER_DIR}/.venv/bin/uvicorn" ]]; then
  echo "  [OK] .venv uvicorn: ${SERVER_DIR}/.venv/bin/uvicorn"
fi

MODEL_PATH="${MODEL_DIR}/${MODEL_FILE}"
if [[ -f "${MODEL_PATH}" ]]; then
  echo "  [OK] 模型文件已就绪: ${MODEL_PATH}"
else
  echo "  [MISS] 未找到模型文件: ${MODEL_PATH}（请运行 ./server/scripts/download_model.sh）"
fi

echo ""
echo "[4/4] 实机回填与硬件提醒 (ADR-0004 / Ticket 11)"
echo "  1. 请将本次实测的 USB-UART 桥接芯片真实型号、VID:PID、Linux 驱动与设备节点、"
echo "     无复位开关串口验证结果及 5V USB-HOST 供电稳定性回填至："
echo "     docs/adr/0004-usb-uart-bridge-hardware-topology.md"
echo "  2. 持续 LLM 推理请务必使用足功率独立电源适配器（5V/3A 或 PD）与散热风扇，"
echo "     切勿用电脑 USB 口给泰山派供电。"
