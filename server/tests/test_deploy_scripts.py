from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = REPO_ROOT / "server" / "scripts"

SHELL_SCRIPTS = (
    "download_model.sh",
    "check_rk3576_env.sh",
    "start_llama_server.sh",
    "start_server.sh",
)
UDEV_TEMPLATE = "99-aigcwriter-esp32.rules.template"


def _find_working_bash() -> str | None:
    """Locate a working GNU bash binary (preferring Git Bash over unconfigured WSL on Windows)."""
    candidates: list[str] = []
    if os.name == "nt":
        for win_path in (
            r"C:\Program Files\Git\bin\bash.exe",
            r"C:\Program Files\Git\usr\bin\bash.exe",
            r"C:\Program Files (x86)\Git\bin\bash.exe",
        ):
            if Path(win_path).is_file():
                candidates.append(win_path)
    which_bash = shutil.which("bash")
    if which_bash and which_bash not in candidates:
        candidates.append(which_bash)

    for candidate in candidates:
        try:
            proc = subprocess.run(
                [candidate, "--version"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if proc.returncode == 0 and "bash" in (proc.stdout + proc.stderr).lower():
                return candidate
        except OSError:
            continue
    return None


BASH_BIN = _find_working_bash()


def _to_bash_path(path: Path) -> str:
    """Convert a host path into a POSIX-friendly path for bash execution."""
    text = str(path.resolve())
    if os.name == "nt" and len(text) >= 2 and text[1] == ":":
        drive = text[0].lower()
        rest = text[2:].replace("\\", "/")
        return f"/{drive}{rest}"
    return text


def test_expected_deploy_files_exist_and_gitkeep_removed() -> None:
    for name in (*SHELL_SCRIPTS, UDEV_TEMPLATE):
        assert (SCRIPTS_DIR / name).is_file(), f"Missing deploy script/template: {name}"
    assert not (SCRIPTS_DIR / ".gitkeep").exists(), "server/scripts/.gitkeep should be removed"


@pytest.mark.parametrize("script_name", [*SHELL_SCRIPTS, UDEV_TEMPLATE])
def test_unix_lf_line_endings_only(script_name: str) -> None:
    raw = (SCRIPTS_DIR / script_name).read_bytes()
    assert b"\r\n" not in raw, f"{script_name} must use LF (\\n) line endings for Linux RK3576"
    assert b"\r" not in raw, f"{script_name} contains stray CR (\\r) bytes"
    assert raw.endswith(b"\n"), f"{script_name} should end with a trailing LF"


@pytest.mark.parametrize("script_name", SHELL_SCRIPTS)
def test_shell_scripts_shebang_strict_mode_and_no_hardcoded_ttyacm0(script_name: str) -> None:
    text = (SCRIPTS_DIR / script_name).read_text(encoding="utf-8")
    lines = text.splitlines()
    assert lines[0] == "#!/usr/bin/env bash"
    assert "set -euo pipefail" in text
    assert "/dev/ttyACM0" not in text, f"{script_name} must not hardcode /dev/ttyACM0"


def test_download_model_script_contracts() -> None:
    text = (SCRIPTS_DIR / "download_model.sh").read_text(encoding="utf-8")
    assert "https://hf-mirror.com/skskk/aigc-rewriter/resolve/main/qwen3-merged-aigc_zhv3-Q4_K_M.gguf" in text
    assert "MODEL_URL" in text
    assert "MODEL_DIR" in text
    assert "MODEL_SHA256" in text
    assert "curl" in text and "-C -" in text
    assert "wget" in text and "-c" in text
    assert "sha256sum" in text


def test_check_rk3576_env_script_contracts() -> None:
    text = (SCRIPTS_DIR / "check_rk3576_env.sh").read_text(encoding="utf-8")
    assert "lscpu -e" in text
    assert "Cortex-A72" in text
    assert "--cpu-range" in text
    assert "lsusb" in text
    assert "/dev/serial/by-id" in text
    assert "/dev/ttyESP32" in text
    assert "0004-usb-uart-bridge-hardware-topology.md" in text


def test_start_llama_server_script_contracts() -> None:
    text = (SCRIPTS_DIR / "start_llama_server.sh").read_text(encoding="utf-8")
    assert "127.0.0.1" in text
    assert "8181" in text
    assert "-c" in text and "2048" in text
    assert "--reasoning" in text and "off" in text
    assert "--reasoning-format" in text and "none" in text
    assert "-t" in text
    assert "A72_CPU_RANGE" in text
    assert "A72_CPU_MASK" in text
    assert "--cpu-range" in text
    assert "--cpu-mask" in text
    assert "--dry-run" in text


def test_start_server_script_contracts() -> None:
    text = (SCRIPTS_DIR / "start_server.sh").read_text(encoding="utf-8")
    assert "app.main:app" in text
    assert "--workers" in text and "1" in text
    assert "AIGC_ALLOWED_NETWORKS" in text
    assert "AIGC_DISPLAY_SERIAL_PORT" in text
    assert "AIGC_LLAMA_BASE_URL" in text
    assert "AIGC_DB_PATH" in text
    assert "AIGC_NODE_IP" in text
    assert "/dev/ttyESP32" in text
    assert "--dry-run" in text


def test_udev_rule_template_uses_placeholders_not_hardcoded_vid_pid() -> None:
    text = (SCRIPTS_DIR / UDEV_TEMPLATE).read_text(encoding="utf-8")
    assert 'SYMLINK+="ttyESP32"' in text
    assert 'MODE="0660"' in text
    assert 'GROUP="dialout"' in text
    assert "REPLACE_WITH_LSUSB_VENDOR_ID" in text
    assert "REPLACE_WITH_LSUSB_PRODUCT_ID" in text
    assert "0004-usb-uart-bridge-hardware-topology.md" in text

    # Ensure no active (uncommented) rule hardcodes a 4-hex VID or PID
    active_lines = [
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert active_lines, "udev template must contain an active rule line with placeholders"
    for line in active_lines:
        assert not re.search(r'ATTRS\{idVendor\}=="[0-9a-fA-F]{4}"', line), (
            "Do not hardcode an unverified idVendor in udev template"
        )
        assert not re.search(r'ATTRS\{idProduct\}=="[0-9a-fA-F]{4}"', line), (
            "Do not hardcode an unverified idProduct in udev template"
        )


@pytest.mark.skipif(BASH_BIN is None, reason="GNU bash not available on this host")
@pytest.mark.parametrize("script_name", SHELL_SCRIPTS)
def test_bash_syntax_check(script_name: str) -> None:
    assert BASH_BIN is not None
    script_path = _to_bash_path(SCRIPTS_DIR / script_name)
    proc = subprocess.run(
        [BASH_BIN, "-n", script_path],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert proc.returncode == 0, f"bash -n failed for {script_name}: {proc.stderr}"


@pytest.mark.skipif(BASH_BIN is None, reason="GNU bash not available on this host")
def test_start_llama_server_dry_run_enforces_loopback_ctx_and_a72_pinning() -> None:
    assert BASH_BIN is not None
    script_path = _to_bash_path(SCRIPTS_DIR / "start_llama_server.sh")

    env_range = os.environ.copy()
    env_range.pop("A72_CPU_MASK", None)
    env_range["A72_CPU_RANGE"] = "4-7"
    env_range["LLAMA_PORT"] = "8181"
    proc = subprocess.run(
        [BASH_BIN, script_path, "--dry-run"],
        env=env_range,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    out = proc.stdout
    assert "--host 127.0.0.1" in out
    assert "--port 8181" in out
    assert "-c 2048" in out
    assert "--reasoning off" in out
    assert "--reasoning-format none" in out
    assert "-t 4" in out
    assert "--cpu-range 4-7" in out

    env_mask = os.environ.copy()
    env_mask.pop("A72_CPU_RANGE", None)
    env_mask["A72_CPU_MASK"] = "0xf0"
    proc_mask = subprocess.run(
        [BASH_BIN, script_path, "--dry-run"],
        env=env_mask,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert proc_mask.returncode == 0, proc_mask.stderr
    assert "--cpu-mask 0xf0" in proc_mask.stdout
    assert "--host 127.0.0.1" in proc_mask.stdout

    # Attempting to expose llama-server on 0.0.0.0 must be rejected
    env_lan = os.environ.copy()
    env_lan["LLAMA_HOST"] = "0.0.0.0"
    proc_lan = subprocess.run(
        [BASH_BIN, script_path, "--dry-run"],
        env=env_lan,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert proc_lan.returncode != 0
    assert "127.0.0.1" in proc_lan.stderr


@pytest.mark.skipif(BASH_BIN is None, reason="GNU bash not available on this host")
def test_start_server_dry_run_enforces_single_worker_and_env_wiring() -> None:
    assert BASH_BIN is not None
    script_path = _to_bash_path(SCRIPTS_DIR / "start_server.sh")

    env = os.environ.copy()
    env["PORT"] = "8088"
    env["LOG_LEVEL"] = "warning"
    env["AIGC_ALLOWED_NETWORKS"] = "127.0.0.0/8,192.168.1.0/24"
    env["AIGC_DISPLAY_SERIAL_PORT"] = "/dev/ttyESP32"
    env["AIGC_DB_PATH"] = "/tmp/test-rewriter.db"
    env.pop("AIGC_LLAMA_BASE_URL", None)

    proc = subprocess.run(
        [BASH_BIN, script_path, "--dry-run"],
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    out = proc.stdout
    assert "app.main:app" in out
    assert "--host 0.0.0.0" in out
    assert "--port 8088" in out
    assert "--workers 1" in out
    assert "--log-level warning" in out
    assert "AIGC_ALLOWED_NETWORKS=127.0.0.0/8,192.168.1.0/24" in out
    assert "AIGC_DISPLAY_SERIAL_PORT=/dev/ttyESP32" in out
    assert "AIGC_LLAMA_BASE_URL=http://127.0.0.1:8181" in out
    assert "AIGC_DB_PATH=/tmp/test-rewriter.db" in out

    # Explicit disable should unset serial port
    env_disabled = os.environ.copy()
    env_disabled["AIGC_DISPLAY_SERIAL_PORT"] = "disabled"
    proc_disabled = subprocess.run(
        [BASH_BIN, script_path, "--dry-run"],
        env=env_disabled,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert proc_disabled.returncode == 0, proc_disabled.stderr
    assert "AIGC_DISPLAY_SERIAL_PORT=<disabled>" in proc_disabled.stdout


@pytest.mark.skipif(BASH_BIN is None, reason="GNU bash not available on this host")
def test_download_model_dry_run_outputs_mirror_url_and_target() -> None:
    assert BASH_BIN is not None
    script_path = _to_bash_path(SCRIPTS_DIR / "download_model.sh")
    proc = subprocess.run(
        [BASH_BIN, script_path, "--dry-run"],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "https://hf-mirror.com/skskk/aigc-rewriter/resolve/main/qwen3-merged-aigc_zhv3-Q4_K_M.gguf" in proc.stdout
    assert "qwen3-merged-aigc_zhv3-Q4_K_M.gguf" in proc.stdout
