from __future__ import annotations

import glob
import os
import socket
import sys
from typing import Any


def read_text_file(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def read_temp_c(zone: int) -> float:
    raw = read_text_file(f"/sys/class/thermal/thermal_zone{zone}/temp")
    try:
        return round(int(raw) / 1000.0, 1)
    except ValueError:
        return 0.0


def find_thermal_zones_by_type() -> dict[str, int]:
    """Map RK3576 thermal zone type names (e.g. soc-thermal, bigcore-thermal, npu-thermal) to indices."""
    mapping: dict[str, int] = {}
    for path in glob.glob("/sys/class/thermal/thermal_zone*"):
        base = os.path.basename(path)
        suffix = base.replace("thermal_zone", "")
        if not suffix.isdigit():
            continue
        ztype = read_text_file(os.path.join(path, "type")).lower()
        if ztype:
            mapping[ztype] = int(suffix)
    return mapping


def find_npu_devfreq_dir() -> str | None:
    for path in glob.glob("/sys/class/devfreq/*npu*"):
        if os.path.isdir(path):
            return path
    return None


def read_npu_metrics(npu_dir: str | None) -> tuple[int, int]:
    if not npu_dir:
        return 0, 0
    freq_raw = read_text_file(os.path.join(npu_dir, "cur_freq"))
    try:
        mhz = int(freq_raw) // 1_000_000
    except ValueError:
        mhz = 0

    busy = 0
    load_raw = read_text_file(os.path.join(npu_dir, "load"))
    if load_raw:
        head = load_raw.split("@", 1)[0].strip()
        try:
            busy = 1 if int(head) >= 5 else 0
        except ValueError:
            busy = 0
    return mhz, busy


def read_cpu_times() -> tuple[int, int]:
    lines = read_text_file("/proc/stat").splitlines()
    if not lines:
        return 0, 0
    parts = lines[0].split()[1:]
    vals = [int(x) for x in parts[:8]]
    if len(vals) < 4:
        return 0, 0
    idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
    total = sum(vals)
    return idle, total


def read_mem_mb() -> tuple[int, int]:
    total_kb = 0
    avail_kb = 0
    for line in read_text_file("/proc/meminfo").splitlines():
        if line.startswith("MemTotal:"):
            total_kb = int(line.split()[1])
        elif line.startswith("MemAvailable:"):
            avail_kb = int(line.split()[1])
    total_mb = total_kb // 1024
    used_mb = max(0, (total_kb - avail_kb) // 1024)
    return used_mb, total_mb


def read_uptime_s() -> int:
    raw = read_text_file("/proc/uptime")
    try:
        return int(float(raw.split()[0]))
    except (ValueError, IndexError):
        return 0


def read_wifi_rssi() -> int:
    for line in read_text_file("/proc/net/wireless").splitlines()[2:]:
        parts = line.split()
        if len(parts) >= 4:
            try:
                val = int(float(parts[3].rstrip(".")))
                return val if val < 0 else (val - 256)
            except ValueError:
                pass
    return 0


def read_lan_ip() -> str:
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(0.2)
        sock.connect(("8.8.8.8", 80))
        ip = sock.getsockname()[0]
        sock.close()
        return ip
    except OSError:
        return "--.--.--.--"


class SystemMetricsCollector:
    """Shared read-only RK3576 hardware telemetry collector (graceful on non-Linux)."""

    def __init__(self, *, stm32_port: str = "/dev/ttySTM32") -> None:
        self._stm32_port = stm32_port
        self._npu_dir: str | None = (
            find_npu_devfreq_dir() if sys.platform.startswith("linux") else None
        )
        self._thermal_zones: dict[str, int] = (
            find_thermal_zones_by_type() if sys.platform.startswith("linux") else {}
        )
        self._prev_idle, self._prev_total = (
            read_cpu_times() if sys.platform.startswith("linux") else (0, 0)
        )

    def collect(
        self,
        *,
        power_profile: str = "balanced",
    ) -> dict[str, Any]:
        if not sys.platform.startswith("linux"):
            return {
                "available": False,
                "soc_temp_c": 0.0,
                "npu_temp_c": 0.0,
                "cpu_temp_c": 0.0,
                "npu_freq_mhz": 0,
                "npu_busy": False,
                "cpu_load_pct": 0,
                "mem_used_mb": 0,
                "mem_total_mb": 0,
                "wifi_rssi_dbm": 0,
                "uptime_s": 0,
                "stm32_detected": False,
                "stm32_port": self._stm32_port,
                "power_profile": power_profile,
                "npu_governor": "",
                "npu_max_freq_mhz": 0,
            }

        idle, total = read_cpu_times()
        d_total = max(1, total - self._prev_total)
        d_idle = max(0, idle - self._prev_idle)
        cpu_pct = max(0, min(100, round((1.0 - d_idle / d_total) * 100)))
        self._prev_idle, self._prev_total = idle, total

        if self._npu_dir is None:
            self._npu_dir = find_npu_devfreq_dir()
        if not self._thermal_zones:
            self._thermal_zones = find_thermal_zones_by_type()
        npu_mhz, npu_busy = read_npu_metrics(self._npu_dir)
        mem_used_mb, mem_total_mb = read_mem_mb()

        soc_zone = self._thermal_zones.get("soc-thermal", 0)
        cpu_zone = self._thermal_zones.get("bigcore-thermal", 1)
        npu_zone = self._thermal_zones.get("npu-thermal", 4)

        npu_gov = ""
        npu_max_mhz = 0
        if self._npu_dir:
            npu_gov = read_text_file(os.path.join(self._npu_dir, "governor"))
            try:
                npu_max_mhz = (
                    int(read_text_file(os.path.join(self._npu_dir, "max_freq")))
                    // 1_000_000
                )
            except ValueError:
                npu_max_mhz = 0

        return {
            "available": True,
            "soc_temp_c": read_temp_c(soc_zone),
            "cpu_temp_c": read_temp_c(cpu_zone),
            "npu_temp_c": read_temp_c(npu_zone),
            "npu_freq_mhz": npu_mhz,
            "npu_busy": bool(npu_busy),
            "cpu_load_pct": cpu_pct,
            "mem_used_mb": mem_used_mb,
            "mem_total_mb": mem_total_mb,
            "wifi_rssi_dbm": read_wifi_rssi(),
            "uptime_s": read_uptime_s(),
            "stm32_detected": os.path.exists(self._stm32_port),
            "stm32_port": self._stm32_port,
            "power_profile": power_profile,
            "npu_governor": npu_gov,
            "npu_max_freq_mhz": npu_max_mhz,
        }
