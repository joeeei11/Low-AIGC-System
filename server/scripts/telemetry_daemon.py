#!/usr/bin/env python3
"""Lightweight 1 Hz RK3576 hardware telemetry sender for STM32F407 USB CDC monitor.

Zero third-party dependencies (runs on system Python 3). Non-invasive to aigc-server
and ESP32-C3: opens only /dev/ttySTM32 (or AIGC_TELEMETRY_SERIAL_PORT) and auto-reconnects.
"""

from __future__ import annotations

import glob
import json
import os
import signal
import socket
import sys
import termios
import time

PORT = os.getenv("AIGC_TELEMETRY_SERIAL_PORT", "/dev/ttySTM32")
INTERVAL_S = float(os.getenv("AIGC_TELEMETRY_INTERVAL_S", "1.0"))

_running = True


def _handle_stop(_signum: int, _frame: object) -> None:
    global _running
    _running = False


def _read_text(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _read_temp_c(zone: int) -> float:
    raw = _read_text(f"/sys/class/thermal/thermal_zone{zone}/temp")
    try:
        return round(int(raw) / 1000.0, 1)
    except ValueError:
        return 0.0


def _find_npu_devfreq_dir() -> str | None:
    for p in glob.glob("/sys/class/devfreq/*npu*"):
        if os.path.isdir(p):
            return p
    return None


def _read_npu_metrics(npu_dir: str | None) -> tuple[int, int]:
    if not npu_dir:
        return 0, 0
    freq_raw = _read_text(os.path.join(npu_dir, "cur_freq"))
    try:
        mhz = int(freq_raw) // 1_000_000
    except ValueError:
        mhz = 0

    busy = 0
    load_raw = _read_text(os.path.join(npu_dir, "load"))
    # Format on RK3576 is typically "<pct>@<freq>Hz"
    if load_raw:
        head = load_raw.split("@", 1)[0].strip()
        try:
            busy = 1 if int(head) >= 5 else 0
        except ValueError:
            busy = 0
    return mhz, busy


def _read_cpu_times() -> tuple[int, int]:
    line = _read_text("/proc/stat").splitlines()
    if not line:
        return 0, 0
    parts = line[0].split()[1:]
    vals = [int(x) for x in parts[:8]]
    idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
    total = sum(vals)
    return idle, total


def _read_mem_mb() -> tuple[int, int]:
    total_kb = 0
    avail_kb = 0
    for line in _read_text("/proc/meminfo").splitlines():
        if line.startswith("MemTotal:"):
            total_kb = int(line.split()[1])
        elif line.startswith("MemAvailable:"):
            avail_kb = int(line.split()[1])
    total_mb = total_kb // 1024
    used_mb = max(0, (total_kb - avail_kb) // 1024)
    return used_mb, total_mb


def _read_uptime_s() -> int:
    raw = _read_text("/proc/uptime")
    try:
        return int(float(raw.split()[0]))
    except (ValueError, IndexError):
        return 0


def _tcp_alive(port: int) -> int:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.2):
            return 1
    except OSError:
        return 0


def _read_lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.2)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "--.--.--.--"


def _read_wifi_rssi() -> int:
    for line in _read_text("/proc/net/wireless").splitlines()[2:]:
        parts = line.split()
        if len(parts) >= 4:
            try:
                val = int(float(parts[3].rstrip(".")))
                return val if val < 0 else (val - 256)
            except ValueError:
                pass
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
        cpu_pct = max(0, min(100, int(round(100.0 * (d_total - d_idle) / d_total))))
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
