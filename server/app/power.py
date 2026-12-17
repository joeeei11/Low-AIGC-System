from __future__ import annotations

import glob
import logging
import os
import sys
from dataclasses import dataclass

from app.models import PowerProfile

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class PowerProfileSpec:
    profile: PowerProfile
    governor: str
    min_freq_hz: int
    max_freq_hz: int
    cooldown_s: float
    thermal_guard_c: float
    thermal_guard_max_hz: int


POWER_SPECS: dict[PowerProfile, PowerProfileSpec] = {
    PowerProfile.ECO: PowerProfileSpec(
        profile=PowerProfile.ECO,
        governor="rknpu_ondemand",
        min_freq_hz=300_000_000,
        max_freq_hz=500_000_000,
        cooldown_s=1.5,
        thermal_guard_c=60.0,
        thermal_guard_max_hz=400_000_000,
    ),
    PowerProfile.BALANCED: PowerProfileSpec(
        profile=PowerProfile.BALANCED,
        governor="rknpu_ondemand",
        min_freq_hz=300_000_000,
        max_freq_hz=800_000_000,
        cooldown_s=0.4,
        thermal_guard_c=65.0,
        thermal_guard_max_hz=600_000_000,
    ),
    PowerProfile.PERFORMANCE: PowerProfileSpec(
        profile=PowerProfile.PERFORMANCE,
        governor="performance",
        min_freq_hz=300_000_000,
        max_freq_hz=950_000_000,
        cooldown_s=0.0,
        thermal_guard_c=75.0,
        thermal_guard_max_hz=800_000_000,
    ),
}


def _find_npu_dir() -> str | None:
    if not sys.platform.startswith("linux"):
        return None
    for path in glob.glob("/sys/class/devfreq/*npu*"):
        if os.path.isdir(path):
            return path
    return None


def _read_text(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _write_text(path: str, value: str) -> bool:
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(value)
        return True
    except OSError as exc:
        logger.warning("Failed to write sysfs %s=%s: %s", path, value, exc)
        return False


class PowerProfileController:
    """Applies real RK3576 NPU devfreq policies and inter-segment cooling."""

    def __init__(self, *, initial_profile: PowerProfile = PowerProfile.BALANCED) -> None:
        self._profile = initial_profile
        self._npu_dir = _find_npu_dir()
        self._applied_to_hardware = False

    @property
    def profile(self) -> PowerProfile:
        return self._profile

    @property
    def spec(self) -> PowerProfileSpec:
        return POWER_SPECS[self._profile]

    def apply_profile(
        self, profile: PowerProfile, *, soc_temp_c: float | None = None
    ) -> dict[str, object]:
        self._profile = profile
        spec = POWER_SPECS[profile]
        max_hz = spec.max_freq_hz
        if soc_temp_c is not None and soc_temp_c >= spec.thermal_guard_c:
            max_hz = min(max_hz, spec.thermal_guard_max_hz)

        applied = False
        if self._npu_dir is None:
            self._npu_dir = _find_npu_dir()
        if self._npu_dir is not None:
            ok_gov = _write_text(os.path.join(self._npu_dir, "governor"), spec.governor)
            ok_min = _write_text(
                os.path.join(self._npu_dir, "min_freq"), str(spec.min_freq_hz)
            )
            ok_max = _write_text(os.path.join(self._npu_dir, "max_freq"), str(max_hz))
            applied = ok_gov and ok_min and ok_max
        self._applied_to_hardware = applied
        return self.get_status()

    def get_cooldown_s(self, soc_temp_c: float) -> float:
        spec = self.spec
        if soc_temp_c >= spec.thermal_guard_c:
            return max(spec.cooldown_s, 1.0)
        return spec.cooldown_s

    def get_status(self) -> dict[str, object]:
        spec = self.spec
        cur_gov = spec.governor
        cur_max_mhz = spec.max_freq_hz // 1_000_000
        cur_mhz = 0
        if self._npu_dir is not None:
            raw_gov = _read_text(os.path.join(self._npu_dir, "governor"))
            if raw_gov:
                cur_gov = raw_gov
            try:
                cur_max_mhz = int(_read_text(os.path.join(self._npu_dir, "max_freq"))) // 1_000_000
            except ValueError:
                pass
            try:
                cur_mhz = int(_read_text(os.path.join(self._npu_dir, "cur_freq"))) // 1_000_000
            except ValueError:
                pass
        return {
            "ok": True,
            "profile": self._profile.value,
            "npu_governor": cur_gov,
            "npu_max_freq_mhz": cur_max_mhz,
            "npu_cur_freq_mhz": cur_mhz,
            "cooldown_s": spec.cooldown_s,
            "applied_to_hardware": self._applied_to_hardware,
        }
