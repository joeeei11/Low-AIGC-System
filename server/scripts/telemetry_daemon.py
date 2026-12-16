#!/usr/bin/env python3
"""Lightweight 1 Hz RK3576 hardware telemetry sender for STM32F407 USB CDC monitor.

Zero third-party dependencies (runs on system Python 3). Non-invasive to aigc-server
and ESP32-C3: opens only /dev/ttySTM32 (or AIGC_TELEMETRY_SERIAL_PORT) and auto-reconnects.
"""

from __future__ import annotations

import json
import os
import signal
import socket
import sys
import termios
import time
from pathlib import Path

# Reuse shared RK3576 metric readers from server/app/metrics.py (zero 3rd-party deps)
_SERVER_ROOT = str(Path(__file__).resolve().parents[1])
if _SERVER_ROOT not in sys.path:
    sys.path.insert(0, _SERVER_ROOT)

from app import metrics as _metrics

_find_npu_devfreq_dir = _metrics.find_npu_devfreq_dir
_read_cpu_times = _metrics.read_cpu_times
_read_lan_ip = _metrics.read_lan_ip
_read_mem_mb = _metrics.read_mem_mb
_read_npu_metrics = _metrics.read_npu_metrics
_read_temp_c = _metrics.read_temp_c
_read_uptime_s = _metrics.read_uptime_s
_read_wifi_rssi = _metrics.read_wifi_rssi

PORT = os.getenv("AIGC_TELEMETRY_SERIAL_PORT", "/dev/ttySTM32")
INTERVAL_S = float(os.getenv("AIGC_TELEMETRY_INTERVAL_S", "1.0"))

_running = True


def _handle_stop(_signum: int, _frame: object) -> None:
    global _running
    _running = False


def _tcp_alive(port: int) -> int:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.2):
            return 1
    except OSError:
        return 0


def _open_serial_raw(path: str) -> int:
    fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    attrs = termios.tcgetattr(fd)
    attrs[0] = 0  # iflag
    attrs[1] = 0  # oflag
    attrs[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
    attrs[3] = 0  # lflag (raw)
    attrs[4] = termios.B115200
    attrs[5] = termios.B115200
    termios.tcsetattr(fd, termios.TCSANOW, attrs)
    return fd


def main() -> int:
    signal.signal(signal.SIGTERM, _handle_stop)
    signal.signal(signal.SIGINT, _handle_stop)

    npu_dir = _find_npu_devfreq_dir()
    prev_idle, prev_total = _read_cpu_times()
    fd: int | None = None
    last_warn_t = 0.0

    print(f"[telemetry] started; target={PORT}, interval={INTERVAL_S}s", flush=True)

    while _running:
        t_start = time.monotonic()

        if fd is None:
            if os.path.exists(PORT):
                try:
                    fd = _open_serial_raw(PORT)
                    print(f"[telemetry] connected to {PORT}", flush=True)
                except OSError as exc:
                    if time.monotonic() - last_warn_t > 10.0:
                        print(f"[telemetry] open {PORT} failed: {exc}", flush=True)
                        last_warn_t = time.monotonic()
            else:
                if time.monotonic() - last_warn_t > 15.0:
                    print(f"[telemetry] waiting for {PORT}...", flush=True)
                    last_warn_t = time.monotonic()

        idle, total = _read_cpu_times()
        d_total = max(1, total - prev_total)
        d_idle = max(0, idle - prev_idle)
        cpu_pct = max(0, min(100, round(100.0 * (d_total - d_idle) / d_total)))
        prev_idle, prev_total = idle, total

        if fd is not None:
            npu_mhz, npu_busy = _read_npu_metrics(npu_dir)
            ram_used, ram_tot = _read_mem_mb()
            payload = {
                "soc": _read_temp_c(0),
                "a72": _read_temp_c(1),
                "npu": _read_temp_c(4),
                "npu_mhz": npu_mhz,
                "npu_busy": npu_busy,
                "cpu": cpu_pct,
                "ram_used": ram_used,
                "ram_tot": ram_tot,
                "rkllm": _tcp_alive(8182),
                "srv": _tcp_alive(8000),
                "up": _read_uptime_s(),
                "ip": _read_lan_ip(),
                "rssi": _read_wifi_rssi(),
            }
            frame = (json.dumps(payload, separators=(",", ":")) + "\n").encode("ascii")
            try:
                os.write(fd, frame)
            except OSError as exc:
                print(f"[telemetry] write failed ({exc}); closing for reconnect", flush=True)
                try:
                    os.close(fd)
                except OSError:
                    pass
                fd = None

        elapsed = time.monotonic() - t_start
        sleep_s = max(0.1, INTERVAL_S - elapsed)
        time.sleep(sleep_s)

    if fd is not None:
        try:
            os.close(fd)
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
