#!/usr/bin/env python3
"""Lightweight 1 Hz RK3576 hardware telemetry & physical console daemon for STM32F407 USB CDC.

Zero third-party dependencies (runs on system Python 3). Non-invasive to aigc-server
and ESP32-C3: opens only /dev/ttySTM32 (or AIGC_TELEMETRY_SERIAL_PORT) and auto-reconnects.
Supports bidirectional control from STM32 physical key K0:
  - {"cmd":"set_power","profile":"eco|balanced|performance"} -> PUT /api/system/power
  - {"cmd":"wipe_history"} -> DELETE /api/history/texts
"""

from __future__ import annotations

import errno
import json
import os
import select
import signal
import socket
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

if sys.platform.startswith("linux"):
    import termios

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
API_BASE = os.getenv("AIGC_TELEMETRY_API_BASE", "http://127.0.0.1:8000").rstrip("/")

_VALID_PROFILES = frozenset({"eco", "balanced", "performance"})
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


def _http_json(
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    *,
    timeout_s: float = 2.0,
) -> dict[str, Any] | None:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(
        f"{API_BASE}{path}",
        data=data,
        headers=headers,
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            raw = resp.read().decode("utf-8", errors="ignore")
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else None
    except (OSError, urllib.error.URLError, json.JSONDecodeError):
        return None


def handle_stm32_command(
    line: str,
    http_fn: Callable[[str, str, dict[str, Any] | None], dict[str, Any] | None]
    | None = None,
) -> dict[str, Any] | None:
    """Process one JSON-Lines command from STM32 K0 and return an ack payload."""
    call = http_fn or _http_json
    try:
        msg = json.loads(line)
    except json.JSONDecodeError:
        return None
    if not isinstance(msg, dict):
        return None

    cmd = msg.get("cmd")
    if cmd == "set_power":
        profile = str(msg.get("profile", "")).strip().lower()
        if profile not in _VALID_PROFILES:
            return {"ack": "set_power", "ok": 0, "profile": profile}
        res = call("PUT", "/api/system/power", {"profile": profile})
        if res and res.get("ok"):
            return {
                "ack": "set_power",
                "ok": 1,
                "profile": str(res.get("profile", profile)),
            }
        return {"ack": "set_power", "ok": 0, "profile": profile}

    if cmd == "wipe_history":
        res = call("DELETE", "/api/history/texts", None)
        if res and res.get("ok"):
            return {
                "ack": "wipe_history",
                "ok": 1,
                "cleared": int(res.get("cleared_jobs", 0)),
            }
        return {"ack": "wipe_history", "ok": 0, "cleared": 0}

    return None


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


def _write_frame(fd: int, payload: dict[str, Any]) -> None:
    frame = (json.dumps(payload, separators=(",", ":")) + "\n").encode("ascii")
    os.write(fd, frame)


def _query_current_power_profile() -> str:
    res = _http_json("GET", "/api/system/power", None, timeout_s=0.5)
    if res and isinstance(res.get("profile"), str):
        p = res["profile"].strip().lower()
        if p in _VALID_PROFILES:
            return p
    return "balanced"


def main() -> int:
    signal.signal(signal.SIGTERM, _handle_stop)
    signal.signal(signal.SIGINT, _handle_stop)

    npu_dir = _find_npu_devfreq_dir()
    prev_idle, prev_total = _read_cpu_times()
    fd: int | None = None
    rx_buf = bytearray()
    last_warn_t = 0.0
    last_tx_t = 0.0
    cached_power = "balanced"

    print(f"[telemetry] started; target={PORT}, interval={INTERVAL_S}s", flush=True)

    while _running:
        now = time.monotonic()

        if fd is None:
            if os.path.exists(PORT):
                try:
                    fd = _open_serial_raw(PORT)
                    rx_buf.clear()
                    print(f"[telemetry] connected to {PORT}", flush=True)
                except OSError as exc:
                    if now - last_warn_t > 10.0:
                        print(f"[telemetry] open {PORT} failed: {exc}", flush=True)
                        last_warn_t = now
            else:
                if now - last_warn_t > 15.0:
                    print(f"[telemetry] waiting for {PORT}...", flush=True)
                    last_warn_t = now
            if fd is None:
                time.sleep(0.5)
                continue

        # Poll RX with short timeout so K0 commands react within < 50 ms
        try:
            rlist, _, _ = select.select([fd], [], [], 0.05)
        except OSError:
            rlist = []

        if rlist:
            try:
                chunk = os.read(fd, 256)
                if chunk:
                    rx_buf.extend(chunk)
                    while b"\n" in rx_buf:
                        nl = rx_buf.index(b"\n")
                        raw_line = bytes(rx_buf[:nl]).decode("ascii", errors="ignore").strip()
                        del rx_buf[: nl + 1]
                        if not raw_line:
                            continue
                        ack = handle_stm32_command(raw_line)
                        if ack is not None:
                            if ack.get("ack") == "set_power" and ack.get("ok") == 1:
                                cached_power = str(ack.get("profile", cached_power))
                            _write_frame(fd, ack)
                            print(f"[telemetry] cmd ack -> {ack}", flush=True)
            except OSError as exc:
                if exc.errno not in (errno.EAGAIN, errno.EWOULDBLOCK):
                    print(f"[telemetry] read failed ({exc}); reconnecting", flush=True)
                    try:
                        os.close(fd)
                    except OSError:
                        pass
                    fd = None
                    continue

        if fd is not None and (now - last_tx_t >= INTERVAL_S):
            last_tx_t = now
            idle, total = _read_cpu_times()
            d_total = max(1, total - prev_total)
            d_idle = max(0, idle - prev_idle)
            cpu_pct = max(0, min(100, round(100.0 * (d_total - d_idle) / d_total)))
            prev_idle, prev_total = idle, total

            npu_mhz, npu_busy = _read_npu_metrics(npu_dir)
            ram_used, ram_tot = _read_mem_mb()
            srv_ok = _tcp_alive(8000)
            if srv_ok:
                cached_power = _query_current_power_profile()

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
                "srv": srv_ok,
                "up": _read_uptime_s(),
                "ip": _read_lan_ip(),
                "rssi": _read_wifi_rssi(),
                "pwr": cached_power,
            }
            try:
                _write_frame(fd, payload)
            except OSError as exc:
                print(f"[telemetry] write failed ({exc}); closing for reconnect", flush=True)
                try:
                    os.close(fd)
                except OSError:
                    pass
                fd = None

    if fd is not None:
        try:
            os.close(fd)
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
