from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config import AppConfig
from app.inference.base import FakeInferenceEngine, RewriteRequest
from app.main import create_app
from app.models import EngineState, RewriteMode
from app.transport.base import DisplayTransport, LoopbackDisplayTransport
from app.transport.jsonl_protocol import (
    MAX_FRAME_BYTES,
    UART_RX_LINE_MAX,
    AckFrame,
    CmdFrame,
    HeartbeatFrame,
    JobStateFrame,
    JsonlLineFramer,
    PingFrame,
    StatsFrame,
    decode_frame,
    encode_ack,
    encode_heartbeat,
    encode_job_state,
    encode_stats,
)
from app.transport.serial_transport import UsbSerialDisplayTransport

REPO_ROOT = Path(__file__).resolve().parents[2]
PROTOCOL_EXAMPLES_DIR = REPO_ROOT / "protocol" / "examples"


def _make_config(tmp_path: Path, **overrides: Any) -> AppConfig:
    defaults: dict[str, Any] = {
        "db_path": str(tmp_path / "display_test.db"),
        "node_ip": "192.168.1.50",
        "display_transport": "usb_serial",
        "display_connected": False,
        "checkpoint_interval_s": 600.0,
        "engine_health_poll_interval_s": 0.1,
        "display_heartbeat_interval_s": 0.15,
        "display_offline_timeout_s": 0.6,
        "display_job_state_throttle_s": 0.25,
    }
    defaults.update(overrides)
    return AppConfig(**defaults)


def _wait_for_job_status(
    client: TestClient,
    job_id: str,
    target_statuses: set[str],
    timeout_s: float = 5.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_s
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        resp = client.get(f"/api/jobs/{job_id}")
        assert resp.status_code == 200
        last = resp.json()
        if last["status"] in target_statuses:
            return last
        time.sleep(0.015)
    raise AssertionError(f"Job {job_id} did not reach {target_statuses}; last={last}")


def _wait_for_health(
    client: TestClient,
    predicate: Any,
    timeout_s: float = 3.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_s
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        resp = client.get("/api/health")
        assert resp.status_code == 200
        last = resp.json()
        if predicate(last):
            return last
        time.sleep(0.015)
    raise AssertionError(f"/api/health predicate not satisfied in time; last={last}")


def _recv_until(
    transport: LoopbackDisplayTransport,
    predicate: Any,
    *,
    timeout_s: float = 3.0,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    seen: list[dict[str, Any]] = []
    deadline = time.monotonic() + timeout_s
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AssertionError(
                f"Did not receive matching frame within {timeout_s}s; seen={seen}"
            )
        frame = transport.recv_frame(timeout=remaining)
        seen.append(frame)
        if predicate(frame):
            return frame, seen


def _recv_ws_until(ws: Any, predicate: Any, max_messages: int = 100) -> dict[str, Any]:
    seen: list[dict[str, Any]] = []
    for _ in range(max_messages):
        msg = ws.receive_json()
        seen.append(msg)
        if predicate(msg):
            return msg
    raise AssertionError(f"WS predicate not matched in {max_messages} msgs; seen={seen}")


# ---------------------------------------------------------------------------
# 1. Config defaults & JSON-Lines protocol compliance (with protocol/examples)
# ---------------------------------------------------------------------------


def test_config_defaults_match_protocol_timings() -> None:
    cfg = AppConfig()
    assert cfg.display_baudrate == 115200
    assert cfg.display_heartbeat_interval_s == 2.0
    assert cfg.display_offline_timeout_s == 6.0
    assert cfg.display_job_state_throttle_s == 0.25
    assert cfg.engine_health_poll_interval_s == 2.0
    assert cfg.display_serial_port is None


@pytest.mark.parametrize(
    "raw_value",
    ["", "   ", "disabled", "DISABLED", " none ", "Off", "OFF"],
)
def test_display_serial_port_disabled_values_normalize_to_none_and_skip_transport(
    raw_value: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    # Direct AppConfig construction
    direct_cfg = AppConfig(
        db_path=str(tmp_path / "direct.db"),
        display_serial_port=raw_value,
    )
    assert direct_cfg.display_serial_port is None

    # Environment variable parsing via AppConfig.from_env()
    monkeypatch.setenv("AIGC_DISPLAY_SERIAL_PORT", raw_value)
    monkeypatch.setenv("AIGC_DB_PATH", str(tmp_path / "env.db"))
    env_cfg = AppConfig.from_env()
    assert env_cfg.display_serial_port is None

    # create_app() must NOT instantiate UsbSerialDisplayTransport / DisplayLinkManager
    app = create_app(config=env_cfg, engine=FakeInferenceEngine())
    assert app.state.display_link is None


@pytest.mark.parametrize(
    ("raw_value", "expected"),
    [
        ("auto", "auto"),
        ("  auto  ", "auto"),
        ("/dev/ttyESP32", "/dev/ttyESP32"),
        (" /dev/serial/by-id/usb-test ", "/dev/serial/by-id/usb-test"),
    ],
)
def test_display_serial_port_preserves_auto_and_explicit_paths(
    raw_value: str,
    expected: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    direct_cfg = AppConfig(
        db_path=str(tmp_path / "direct.db"),
        display_serial_port=raw_value,
    )
    assert direct_cfg.display_serial_port == expected

    monkeypatch.setenv("AIGC_DISPLAY_SERIAL_PORT", raw_value)
    env_cfg = AppConfig.from_env()
    assert env_cfg.display_serial_port == expected


def test_jsonl_protocol_examples_frames_and_noisy_boot() -> None:
    # 1) Every single line in protocol/examples/frames.jsonl must decode cleanly
    frames_path = PROTOCOL_EXAMPLES_DIR / "frames.jsonl"
    raw_lines = [ln for ln in frames_path.read_text(encoding="utf-8").splitlines() if ln]
    assert len(raw_lines) == 12

    decoded = [decode_frame(line) for line in raw_lines]
    assert all(f is not None for f in decoded)
    assert isinstance(decoded[0], HeartbeatFrame)
    assert decoded[0].engine_state == EngineState.READY
    assert isinstance(decoded[1], HeartbeatFrame)
    assert decoded[1].engine_state == EngineState.LOADING
    assert isinstance(decoded[2], JobStateFrame)
    assert decoded[2].state == "running"
    assert decoded[2].job_mode == "standard"
    assert decoded[2].default_mode == RewriteMode.DEEP
    assert isinstance(decoded[3], JobStateFrame)
    assert decoded[3].state == "idle"
    assert decoded[3].job_mode == ""
    assert isinstance(decoded[4], StatsFrame)
    assert decoded[4].total_jobs == 12
    assert isinstance(decoded[5], AckFrame)
    assert decoded[5].ok is True and decoded[5].cmd_id == 42
    assert isinstance(decoded[6], AckFrame)
    assert decoded[6].ok is False and decoded[6].state == "cancelled"
    assert isinstance(decoded[7], PingFrame)
    assert decoded[7].fw == "0.1.0"
    assert [type(f) for f in decoded[8:12]] == [CmdFrame, CmdFrame, CmdFrame, CmdFrame]
    assert decoded[11] == CmdFrame(cmd_id=45, action="set_mode", mode=RewriteMode.DEEP)

    # 2) Encoders produce compact single-line UTF-8 JSON <= 512 bytes ending with \n
    encoded_frames = [
        encode_heartbeat(
            engine_state=EngineState.READY,
            transport="usb_serial",
            node_ip="192.168.1.50",
            default_mode=RewriteMode.STANDARD,
        ),
        encode_job_state(
            state="running",
            queue_len=1,
            seg_done=2,
            seg_total=5,
            progress_pct=40,
            tok_per_sec_est=11.4,
            job_mode="standard",
            default_mode=RewriteMode.DEEP,
        ),
        encode_stats(
            total_jobs=12,
            total_chars=18420,
            avg_tok_per_sec=10.8,
            last_duration_s=24.5,
        ),
        encode_ack(
            cmd_id=42,
            ok=True,
            state="pausing",
            job_mode="standard",
            default_mode=RewriteMode.DEEP,
        ),
    ]
    for raw in encoded_frames:
        assert raw.endswith(b"\n")
        assert len(raw) <= MAX_FRAME_BYTES
        assert b"\n" not in raw[:-1]
        assert b": " not in raw and b", " not in raw  # compact JSON
        reparsed = decode_frame(raw.decode("utf-8"))
        assert reparsed is not None

    # 3) protocol/examples/noisy-boot.txt: exactly 3 valid frames accepted, all noise dropped
    noisy_bytes = (PROTOCOL_EXAMPLES_DIR / "noisy-boot.txt").read_bytes()

    framer_whole = JsonlLineFramer()
    accepted_whole = framer_whole.feed(noisy_bytes)
    assert accepted_whole == [
        PingFrame(fw="0.1.0"),
        CmdFrame(cmd_id=1, action="pause", mode=None),
        CmdFrame(cmd_id=3, action="set_mode", mode=RewriteMode.DEEP),
    ]
    assert framer_whole.dropped_lines == 8

    # Byte-by-byte streaming yields the exact same 3 frames
    framer_byte = JsonlLineFramer()
    accepted_byte = []
    for idx in range(len(noisy_bytes)):
        accepted_byte.extend(framer_byte.feed(noisy_bytes[idx : idx + 1]))
    assert accepted_byte == accepted_whole

    # 4) Dynamic overlong lines (> 1024 bytes) must be discarded until next \n and recover cleanly
    framer_overlong = JsonlLineFramer()
    overlong_garbage = b"X" * (UART_RX_LINE_MAX + 256) + b"\n"
    overlong_valid_json = (
        b'{"v":1,"type":"ping","fw":"' + (b"a" * (UART_RX_LINE_MAX + 32)) + b'"}\n'
    )
    recovery_ping = b'{"v":1,"type":"ping","fw":"0.2.0"}\n'

    # Feed in awkward partial chunks across the >1024 boundary
    stream = overlong_garbage + overlong_valid_json + recovery_ping
    recovered = []
    for pos in range(0, len(stream), 73):
        recovered.extend(framer_overlong.feed(stream[pos : pos + 73]))
    assert recovered == [PingFrame(fw="0.2.0")]

    # 5) Strict type/enum/edge-case rejection
    bad_lines = [
        "",
        "   ",
        '{"v":true,"type":"ping","fw":"0.1.0"}',  # bool is not int 1
        '{"v":1,"type":"cmd","cmd_id":true,"action":"pause"}',
        '{"v":1,"type":"cmd","cmd_id":0,"action":"pause"}',
        '{"v":1,"type":"cmd","cmd_id":5,"action":"set_mode"}',  # missing mode
        '{"v":1,"type":"cmd","cmd_id":5,"action":"set_mode","mode":"turbo"}',
        '{"v":1,"type":"cmd","cmd_id":5,"action":"pause","mode":"invalid"}',
        '{"v":1,"type":"unknown","fw":"0.1.0"}',
        '{"v":1,"type":123,"fw":"0.1.0"}',
        '{"v":1,"type":"heartbeat","engine_state":"booting","transport":"usb_serial","node_ip":"1.2.3.4","default_mode":"standard"}',
        '{"v":1,"type":"ping","fw":"0.1.0"} trailing',
        'prefix {"v":1,"type":"ping","fw":"0.1.0"}',
        '{"v":1,"type":"ping","fw":""}',
        '{"v":1,"type":"ping","fw":"0.1.0\x00"}',
    ]
    for bad in bad_lines:
        assert decode_frame(bad) is None, f"Should have rejected: {bad!r}"

    # Invalid UTF-8 bytes are dropped without crashing
    framer_utf8 = JsonlLineFramer()
    assert framer_utf8.feed(b"\xff\xfe\xfd\n" + recovery_ping) == [PingFrame(fw="0.2.0")]


# ---------------------------------------------------------------------------
# 2. USB Serial Adapter: Non-Reset Open/Close, HUPCL, and Passive Discovery
# ---------------------------------------------------------------------------


@dataclass
class _FakePortInfo:
    device: str
    description: str = "USB Serial"
    hwid: str = "USB VID:PID=1A86:55D3"
    vid: int | None = 0x1A86
    pid: int | None = 0x55D3


class _FakeTermios:
    HUPCL = 0x0400
    TCSANOW = 0

    def __init__(self) -> None:
        self.attrs: dict[int, list[int]] = {}
        self.calls: list[tuple[str, int, int]] = []

    def tcgetattr(self, fd: int) -> list[int]:
        cur = self.attrs.setdefault(fd, [0, 0, self.HUPCL | 0x0080, 0, 0, 0, []])
        return list(cur)

    def tcsetattr(self, fd: int, when: int, attrs: list[Any]) -> None:
        self.attrs[fd] = list(attrs)
        self.calls.append(("tcsetattr", fd, int(attrs[2])))


class _SpySerial:
    """Fake pyserial.Serial recording exact call ordering to enforce ADR-0004 invariants."""

    _next_fd = 100

    def __init__(
        self,
        *,
        rx_script: dict[str, list[bytes]] | None = None,
        port: str | None = None,
        baudrate: int = 9600,
        bytesize: int = 8,
        parity: str = "N",
        stopbits: int = 1,
        timeout: float | None = None,
        write_timeout: float | None = None,
        rtscts: bool = False,
        dsrdtr: bool = False,
    ) -> None:
        self.init_kwargs = {
            "port": port,
            "baudrate": baudrate,
            "bytesize": bytesize,
            "parity": parity,
            "stopbits": stopbits,
            "timeout": timeout,
            "write_timeout": write_timeout,
            "rtscts": rtscts,
            "dsrdtr": dsrdtr,
        }
        self._rx_script = rx_script or {}
        self.port: str | None = port
        self.is_open: bool = False
        self._dtr: bool | None = None
        self._rts: bool | None = None
        self.events: list[tuple[str, Any]] = []
        self.written: list[bytes] = []
        self._fd = _SpySerial._next_fd
        _SpySerial._next_fd += 1
        self._rx_chunks: list[bytes] = []

    @property
    def dtr(self) -> bool | None:
        return self._dtr

    @dtr.setter
    def dtr(self, value: bool) -> None:
        self._dtr = value
        self.events.append(("set_dtr", value))

    @property
    def rts(self) -> bool | None:
        return self._rts

    @rts.setter
    def rts(self, value: bool) -> None:
        self._rts = value
        self.events.append(("set_rts", value))

    def fileno(self) -> int:
        return self._fd

    def open(self) -> None:
        assert self.port is not None
        self.events.append(("open", self.port))
        self.is_open = True
        self._rx_chunks = list(self._rx_script.get(self.port, []))

    def close(self) -> None:
        self.events.append(("close", self.port))
        self.is_open = False

    def read(self, size: int = 1) -> bytes:
        if not self.is_open:
            return b""
        if self._rx_chunks:
            return self._rx_chunks.pop(0)
        time.sleep(0.01)
        return b""

    def write(self, data: bytes) -> int:
        self.written.append(bytes(data))
        self.events.append(("write", bytes(data)))
        return len(data)

    def flush(self) -> None:
        pass


@pytest.mark.asyncio
async def test_usb_serial_non_reset_open_close_and_hupcl_order() -> None:
    created: list[_SpySerial] = []
    fake_termios = _FakeTermios()
    list_ports_called = False

    def serial_factory(**kwargs: Any) -> _SpySerial:
        inst = _SpySerial(**kwargs)
        created.append(inst)
        return inst

    def list_ports_fn() -> list[_FakePortInfo]:
        nonlocal list_ports_called
        list_ports_called = True
        return []

    transport = UsbSerialDisplayTransport(
        port="/dev/ttyESP32",
        baudrate=115200,
        serial_factory=serial_factory,
        list_ports_fn=list_ports_fn,
        termios_module=fake_termios,
    )
    assert isinstance(transport, DisplayTransport)
    assert transport.name == "usb_serial"
    assert transport.is_open is False

    await transport.open()
    assert transport.is_open is True
    assert list_ports_called is False  # Fixed path preferred; no auto-scan needed
    assert len(created) == 1

    ser = created[0]
    assert ser.init_kwargs["port"] is None  # Must defer open until DTR/RTS preset
    assert ser.init_kwargs["baudrate"] == 115200
    assert ser.init_kwargs["bytesize"] == 8
    assert ser.init_kwargs["parity"] == "N"
    assert ser.init_kwargs["stopbits"] == 1
    assert ser.init_kwargs["rtscts"] is False
    assert ser.init_kwargs["dsrdtr"] is False

    # Verify dtr=False and rts=False were explicitly set BEFORE open()
    open_idx = ser.events.index(("open", "/dev/ttyESP32"))
    dtr_idx = ser.events.index(("set_dtr", False))
    rts_idx = ser.events.index(("set_rts", False))
    assert dtr_idx < open_idx
    assert rts_idx < open_idx

    # Verify Linux termios HUPCL bit was cleared
    assert len(fake_termios.calls) >= 1
    _, fd, cflag = fake_termios.calls[-1]
    assert fd == ser.fileno()
    assert (cflag & fake_termios.HUPCL) == 0

    await transport.close()
    assert transport.is_open is False
    close_idx = ser.events.index(("close", "/dev/ttyESP32"))
    # Ensure dtr=False & rts=False were enforced again before close()
    pre_close_events = ser.events[open_idx + 1 : close_idx]
    assert ("set_dtr", False) in pre_close_events
    assert ("set_rts", False) in pre_close_events


@pytest.mark.asyncio
async def test_usb_serial_auto_discovery_passive_only_zero_probe_bytes() -> None:
    created: list[_SpySerial] = []
    fake_termios = _FakeTermios()

    rx_script: dict[str, list[bytes]] = {
        "/dev/ttyUSB0": [b"unrelated sensor binary\n"],
        # Arbitrary bridge VID:PID (not hardcoded!) with ROM boot noise + valid ping
        "/dev/ttyUSB1": [
            b"ESP-ROM:esp32c3-api1-20210207\n",
            b'{"v":1,"type":"ping","fw":"0.1.0"}\n',
        ],
        "/dev/ttyACM9": [],
    }

    def serial_factory(**kwargs: Any) -> _SpySerial:
        inst = _SpySerial(rx_script=rx_script, **kwargs)
        created.append(inst)
        return inst

    def list_ports_fn() -> list[_FakePortInfo]:
        return [
            _FakePortInfo(device="/dev/ttyS0", description="Onboard UART", hwid="PNP0501", vid=None, pid=None),
            _FakePortInfo(device="/dev/ttyUSB0", description="USB UART", hwid="USB VID:PID=10C4:EA60", vid=0x10C4, pid=0xEA60),
            _FakePortInfo(device="/dev/ttyUSB1", description="USB Bridge", hwid="USB VID:PID=0403:6001", vid=0x0403, pid=0x6001),
            _FakePortInfo(device="/dev/ttyACM9", description="USB CDC", hwid="USB VID:PID=2341:0043", vid=0x2341, pid=0x0043),
        ]

    transport = UsbSerialDisplayTransport(
        port=None,
        discovery_listen_s=0.3,
        serial_factory=serial_factory,
        list_ports_fn=list_ports_fn,
        termios_module=fake_termios,
    )

    await transport.open()
    assert transport.is_open is True
    assert transport.active_port == "/dev/ttyUSB1"

    # ZERO probe bytes sent to ANY candidate port during auto-discovery!
    assert len(created) >= 1
    for ser in created:
        assert ser.written == [], f"Auto-discovery illegally wrote bytes to {ser.port}!"
        assert ("set_dtr", False) in ser.events
        assert ("set_rts", False) in ser.events
        if ser.port != "/dev/ttyUSB1":
            assert ser.is_open is False  # Non-matching ports closed cleanly

    # Onboard non-USB /dev/ttyS0 must not even be opened
    opened_ports = {ser.port for ser in created}
    assert "/dev/ttyS0" not in opened_ports

    # Prefetched ping bytes must be immediately readable so DisplayLinkManager pairs instantly
    chunk = await transport.read_chunk()
    framer = JsonlLineFramer()
    assert PingFrame(fw="0.1.0") in framer.feed(chunk)

    await transport.close()


@pytest.mark.asyncio
async def test_usb_serial_auto_discovery_timeout_closes_all_candidates_cleanly() -> None:
    created: list[_SpySerial] = []
    fake_termios = _FakeTermios()

    def serial_factory(**kwargs: Any) -> _SpySerial:
        inst = _SpySerial(rx_script={"/dev/ttyUSB0": [b"noise\n"], "/dev/ttyUSB1": []}, **kwargs)
        created.append(inst)
        return inst

    def list_ports_fn() -> list[_FakePortInfo]:
        return [
            _FakePortInfo(device="/dev/ttyUSB0", vid=0x10C4, pid=0xEA60),
            _FakePortInfo(device="/dev/ttyUSB1", vid=0x1A86, pid=0x55D3),
        ]

    transport = UsbSerialDisplayTransport(
        port="auto",
        discovery_listen_s=0.06,
        serial_factory=serial_factory,
        list_ports_fn=list_ports_fn,
        termios_module=fake_termios,
    )

    with pytest.raises(OSError):
        await transport.open()

    assert transport.is_open is False
    assert len(created) == 2
    for ser in created:
        assert ser.written == []
        assert ser.is_open is False
        assert ("set_dtr", False) in ser.events
        assert ("set_rts", False) in ser.events


# ---------------------------------------------------------------------------
# 3. Testing Seam 1 End-to-End: Display Link + FastAPI + SQLite + WS
# ---------------------------------------------------------------------------


def test_e2e_display_pairing_noisy_boot_snapshot_and_no_dynamic_text(
    tmp_path: Path,
) -> None:
    cfg = _make_config(tmp_path)
    secret_source = "机密原文段落一绝对不能下发给显示终端。"
    secret_output = "秘密改写结果绝对禁止出现在串口帧中。"

    engine = FakeInferenceEngine(
        rewrite_fn=lambda req: secret_output,
        chunk_size=6,
        chunk_delay_s=0.005,
    )
    loopback = LoopbackDisplayTransport(name="usb_serial")
    app = create_app(config=cfg, engine=engine, display_transport=loopback)

    with TestClient(app) as client:
        # Before first valid ping: display is offline
        h0 = client.get("/api/health").json()
        assert h0["display_connected"] is False
        assert h0["display_transport"] == "usb_serial"

        with client.websocket_connect("/ws") as ws:
            snap_msg = ws.receive_json()
            assert snap_msg["event"] == "snapshot"
            assert snap_msg["data"]["display_connected"] is False

            # Feed noisy-boot.txt + a dynamically generated >1024B garbage line
            noisy_bytes = (PROTOCOL_EXAMPLES_DIR / "noisy-boot.txt").read_bytes()
            overlong_line = b'{"v":1,"type":"ping","fw":"' + (b"Z" * 1100) + b'"}\n'
            loopback.inject_bytes(overlong_line + noisy_bytes)

            # 1) Initial pairing snapshot must arrive in exact order: heartbeat -> job_state -> stats
            f1 = loopback.recv_frame(timeout=2.0)
            f2 = loopback.recv_frame(timeout=2.0)
            f3 = loopback.recv_frame(timeout=2.0)
            assert [f1["type"], f2["type"], f3["type"]] == [
                "heartbeat",
                "job_state",
                "stats",
            ]
            assert f1["engine_state"] == "ready"
            assert f1["transport"] == "usb_serial"
            assert f1["node_ip"] == "192.168.1.50"
            assert f2["state"] == "idle"
            assert f2["job_mode"] == ""
            assert f3["total_jobs"] == 0

            # 2) cmd 1 (pause when idle) -> ack(ok=False) + authoritative follow-up job_state
            ack1, _ = _recv_until(
                loopback, lambda f: f["type"] == "ack" and f["cmd_id"] == 1
            )
            assert ack1["ok"] is False
            assert ack1["state"] == "idle"
            assert ack1["job_mode"] == ""

            followup_js, _ = _recv_until(
                loopback, lambda f: f["type"] == "job_state" and f["state"] == "idle"
            )
            assert followup_js["job_mode"] == ""

            # 3) cmd 3 (set_mode deep) -> ack(ok=True, default_mode="deep") + WS mode_changed
            ack3, _ = _recv_until(
                loopback, lambda f: f["type"] == "ack" and f["cmd_id"] == 3
            )
            assert ack3["ok"] is True
            assert ack3["default_mode"] == "deep"

            # Verify WS received device_status(display_connected=True) and mode_changed(source="display_terminal")
            dev_evt = _recv_ws_until(
                ws,
                lambda m: m["event"] == "device_status"
                and m["display_connected"] is True,
            )
            assert dev_evt["display_transport"] == "usb_serial"

            mode_evt = _recv_ws_until(
                ws,
                lambda m: m["event"] == "mode_changed"
                and m["default_mode"] == "deep",
            )
            assert mode_evt["source"] == "display_terminal"

            # Health & snapshot now reflect display_connected=True and default_mode="deep"
            h1 = client.get("/api/health").json()
            assert h1["display_connected"] is True
            assert h1["default_mode"] == "deep"

            # Keep link alive and run a real rewrite job to verify ZERO dynamic text leaks to display
            loopback.inject_frame({"v": 1, "type": "ping", "fw": "0.1.0"})
            r = client.post("/api/jobs", json={"text": secret_source})
            assert r.status_code == 201
            job_id = r.json()["job_id"]
            assert r.json()["mode"] == "deep"  # Bound to display-selected default_mode

            detail = _wait_for_job_status(client, job_id, {"completed"})
            assert detail["output_text"] == secret_output

            # Stats frame must arrive on completion and match /api/stats
            stats_frame, _ = _recv_until(
                loopback,
                lambda f: f["type"] == "stats" and f["total_jobs"] == 1,
            )
            api_stats = client.get("/api/stats").json()
            assert stats_frame["total_chars"] == len(secret_output)
            assert stats_frame["avg_tok_per_sec"] == pytest.approx(
                api_stats["avg_tok_per_sec"], abs=0.05
            )
            assert stats_frame["last_duration_s"] == pytest.approx(
                api_stats["last_duration_s"], abs=0.05
            )

            # Inspect EVERY raw byte ever sent over the display transport (ADR-0003)
            all_tx_bytes = b"".join(loopback.tx_history)
            all_tx_text = all_tx_bytes.decode("utf-8")
            assert secret_source not in all_tx_text
            assert secret_output not in all_tx_text
            assert "机密" not in all_tx_text
            assert "秘密" not in all_tx_text
            for line in all_tx_bytes.splitlines(keepends=True):
                assert line.endswith(b"\n")
                assert len(line) <= MAX_FRAME_BYTES
                assert decode_frame(line.decode("utf-8")) is not None


def test_e2e_display_cmd_pause_resume_cancel_set_mode_and_workbench_sync(
    tmp_path: Path,
) -> None:
    cfg = _make_config(
        tmp_path,
        heuristic_segment_chars=20,
        display_heartbeat_interval_s=0.2,
        display_offline_timeout_s=2.0,
    )
    seg_started: dict[int, asyncio.Event] = {}
    seg_release: dict[int, asyncio.Event] = {}

    class _GatedEngine(FakeInferenceEngine):
        async def stream_rewrite(self, request: RewriteRequest):  # type: ignore[override]
            idx = request.seg_index or 0
            seg_started.setdefault(idx, asyncio.Event()).set()
            gate = seg_release.setdefault(idx, asyncio.Event())
            await gate.wait()
            async for ev in super().stream_rewrite(request):
                yield ev

    engine = _GatedEngine(
        rewrite_fn=lambda req: f"改写{req.seg_index}",
        chunk_size=2,
        chunk_delay_s=0.01,
    )
    loopback = LoopbackDisplayTransport(name="usb_serial")
    app = create_app(config=cfg, engine=engine, display_transport=loopback)

    with TestClient(app) as client:
        # Pair display
        loopback.inject_frame({"v": 1, "type": "ping", "fw": "0.1.0"})
        _recv_until(loopback, lambda f: f["type"] == "stats")

        with client.websocket_connect("/ws") as ws:
            assert ws.receive_json()["event"] == "snapshot"

            # Submit a 2-segment job explicitly in "standard" mode
            text = "第一段测试中文内容足够长以独立分段。\n\n第二段测试中文内容同样独立分段。"
            r = client.post("/api/jobs", json={"text": text, "mode": "standard"})
            assert r.status_code == 201
            job_id = r.json()["job_id"]
            assert r.json()["seg_total"] == 2

            # Wait for job_state running on display
            js_run, _ = _recv_until(
                loopback, lambda f: f["type"] == "job_state" and f["state"] == "running"
            )
            assert js_run["job_mode"] == "standard"
            assert js_run["default_mode"] == "standard"

            # 1) set_mode deep while standard job is running: job_mode stays standard, default_mode becomes deep
            loopback.inject_frame(
                {"v": 1, "type": "cmd", "cmd_id": 10, "action": "set_mode", "mode": "deep"}
            )
            ack10, _ = _recv_until(
                loopback, lambda f: f["type"] == "ack" and f["cmd_id"] == 10
            )
            assert ack10 == {
                "v": 1,
                "type": "ack",
                "cmd_id": 10,
                "ok": True,
                "state": "running",
                "job_mode": "standard",
                "default_mode": "deep",
            }
            mode_evt = _recv_ws_until(ws, lambda m: m["event"] == "mode_changed")
            assert mode_evt["default_mode"] == "deep"
            assert mode_evt["source"] == "display_terminal"

            # 2) pause active running job from display -> pausing -> WS job_updated
            loopback.inject_frame({"v": 1, "type": "cmd", "cmd_id": 11, "action": "pause"})
            ack11, _ = _recv_until(
                loopback, lambda f: f["type"] == "ack" and f["cmd_id"] == 11
            )
            assert ack11["ok"] is True
            assert ack11["state"] == "pausing"
            assert ack11["job_mode"] == "standard"
            assert ack11["default_mode"] == "deep"

            _recv_ws_until(
                ws,
                lambda m: m["event"] == "job_updated"
                and m["job"]["job_id"] == job_id
                and m["job"]["status"] == "pausing",
            )

            # Release segment 0 -> job transitions to paused at segment boundary
            seg_release[0].set()
            js_paused, _ = _recv_until(
                loopback, lambda f: f["type"] == "job_state" and f["state"] == "paused"
            )
            assert js_paused["seg_done"] == 1
            assert js_paused["seg_total"] == 2
            assert js_paused["progress_pct"] == 50

            # 3) Duplicate pause while paused -> ok=True, state unchanged
            loopback.inject_frame({"v": 1, "type": "cmd", "cmd_id": 12, "action": "pause"})
            ack12, _ = _recv_until(
                loopback, lambda f: f["type"] == "ack" and f["cmd_id"] == 12
            )
            assert ack12["ok"] is True
            assert ack12["state"] == "paused"

            # 4) Resume from display -> running + WS job_updated
            loopback.inject_frame({"v": 1, "type": "cmd", "cmd_id": 13, "action": "resume"})
            ack13, _ = _recv_until(
                loopback, lambda f: f["type"] == "ack" and f["cmd_id"] == 13
            )
            assert ack13["ok"] is True
            assert ack13["state"] == "running"
            _recv_ws_until(
                ws,
                lambda m: m["event"] == "job_updated"
                and m["job"]["job_id"] == job_id
                and m["job"]["status"] == "running",
            )

            # 5) Cancel while running segment 1 (still blocked on gate) -> immediate cancelled
            loopback.inject_frame({"v": 1, "type": "cmd", "cmd_id": 14, "action": "cancel"})
            ack14, _ = _recv_until(
                loopback, lambda f: f["type"] == "ack" and f["cmd_id"] == 14
            )
            assert ack14["ok"] is True
            assert ack14["state"] == "cancelled"
            assert ack14["job_mode"] == "standard"
            _recv_ws_until(
                ws,
                lambda m: m["event"] == "job_updated"
                and m["job"]["job_id"] == job_id
                and m["job"]["status"] == "cancelled",
            )

            # 6) Command after terminal state (no active job) -> ok=False + authoritative job_state
            loopback.inject_frame({"v": 1, "type": "cmd", "cmd_id": 15, "action": "pause"})
            ack15, _ = _recv_until(
                loopback, lambda f: f["type"] == "ack" and f["cmd_id"] == 15
            )
            assert ack15["ok"] is False
            assert ack15["state"] == "idle"
            assert ack15["job_mode"] == ""
            assert ack15["default_mode"] == "deep"

            followup, _ = _recv_until(
                loopback, lambda f: f["type"] == "job_state" and f["state"] == "idle"
            )
            assert followup["default_mode"] == "deep"


def test_e2e_display_job_state_250ms_throttling_and_stats_on_complete(
    tmp_path: Path,
) -> None:
    cfg = _make_config(
        tmp_path,
        display_heartbeat_interval_s=5.0,
        display_offline_timeout_s=5.0,
        display_job_state_throttle_s=0.25,
    )
    # 20 chunks at 20ms each = ~400ms streaming duration -> at most ~2-3 throttled updates during streaming
    engine = FakeInferenceEngine(
        rewrite_fn=lambda req: "甲" * 40,
        chunk_size=2,
        chunk_delay_s=0.02,
    )
    loopback = LoopbackDisplayTransport(name="usb_serial")
    app = create_app(config=cfg, engine=engine, display_transport=loopback)

    with TestClient(app) as client:
        loopback.inject_frame({"v": 1, "type": "ping", "fw": "0.1.0"})
        _recv_until(loopback, lambda f: f["type"] == "stats")
        loopback.drain_frames()

        r = client.post("/api/jobs", json={"text": "一段用于测试节流的中文文本。"})
        assert r.status_code == 201
        job_id = r.json()["job_id"]

        running_timestamps: list[float] = []
        completed_seen = False
        stats_seen: dict[str, Any] | None = None
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and stats_seen is None:
            frame = loopback.recv_frame(timeout=max(0.05, deadline - time.monotonic()))
            if frame["type"] == "job_state":
                if frame["state"] == "running":
                    running_timestamps.append(time.monotonic())
                elif frame["state"] == "completed":
                    completed_seen = True
            elif frame["type"] == "stats" and frame["total_jobs"] == 1:
                stats_seen = frame

        assert completed_seen is True
        assert stats_seen is not None
        assert stats_seen["total_jobs"] == 1
        assert stats_seen["total_chars"] == 40
        assert stats_seen["last_duration_s"] > 0
        # 20 token deltas arrived, but running job_state frames MUST be throttled to <= 1 per 250ms
        assert len(running_timestamps) >= 2
        assert len(running_timestamps) < 12
        total_span = running_timestamps[-1] - running_timestamps[0]
        assert len(running_timestamps) <= int(total_span / 0.25) + 3
        intervals = [
            running_timestamps[i + 1] - running_timestamps[i]
            for i in range(len(running_timestamps) - 1)
        ]
        for dt in intervals:
            assert dt >= 0.20, f"Throttled job_state arrived too fast: dt={dt:.3f}s"

        detail = _wait_for_job_status(client, job_id, {"completed"})
        assert detail["status"] == "completed"


def test_e2e_display_link_online_independent_of_engine_loading_and_error(
    tmp_path: Path,
) -> None:
    cfg = _make_config(
        tmp_path,
        display_heartbeat_interval_s=0.1,
        display_offline_timeout_s=1.0,
        engine_health_poll_interval_s=0.05,
    )
    engine = FakeInferenceEngine(engine_state=EngineState.LOADING)
    loopback = LoopbackDisplayTransport(name="usb_serial")
    app = create_app(config=cfg, engine=engine, display_transport=loopback)

    with TestClient(app) as client:
        # Pair display while engine is LOADING
        loopback.inject_frame({"v": 1, "type": "ping", "fw": "0.1.0"})

        hb_loading, _ = _recv_until(
            loopback,
            lambda f: f["type"] == "heartbeat" and f["engine_state"] == "loading",
        )
        assert hb_loading["transport"] == "usb_serial"

        # Link MUST be online while engine is loading (strict separation!)
        h_loading = client.get("/api/health").json()
        assert h_loading["display_connected"] is True
        assert h_loading["engine_state"] == "loading"
        snap_loading = client.get("/api/snapshot").json()
        assert snap_loading["display_connected"] is True
        assert snap_loading["engine_state"] == "loading"

        # Periodic heartbeat continues with engine_state="loading"
        hb_loading_2, _ = _recv_until(
            loopback,
            lambda f: f["type"] == "heartbeat" and f["engine_state"] == "loading",
        )
        assert hb_loading_2["engine_state"] == "loading"

        # Keep link alive and switch engine to ERROR -> link stays online, heartbeat reports error
        loopback.inject_frame({"v": 1, "type": "ping", "fw": "0.1.0"})
        engine.engine_state = EngineState.ERROR
        hb_err, _ = _recv_until(
            loopback,
            lambda f: f["type"] == "heartbeat" and f["engine_state"] == "error",
            timeout_s=2.0,
        )
        assert hb_err["engine_state"] == "error"
        assert client.get("/api/health").json()["display_connected"] is True

        # Switch engine to READY -> heartbeat reports ready, link still online
        loopback.inject_frame({"v": 1, "type": "ping", "fw": "0.1.0"})
        engine.engine_state = EngineState.READY
        hb_ready, _ = _recv_until(
            loopback,
            lambda f: f["type"] == "heartbeat" and f["engine_state"] == "ready",
            timeout_s=2.0,
        )
        assert hb_ready["engine_state"] == "ready"
        assert client.get("/api/health").json()["display_connected"] is True


def test_e2e_display_offline_timeout_and_reconnect_snapshot(tmp_path: Path) -> None:
    cfg = _make_config(
        tmp_path,
        display_heartbeat_interval_s=0.1,
        display_offline_timeout_s=0.35,
    )
    engine = FakeInferenceEngine(rewrite_fn=lambda req: "离线期间完成改写", chunk_delay_s=0.002)
    loopback = LoopbackDisplayTransport(name="usb_serial")
    app = create_app(config=cfg, engine=engine, display_transport=loopback)

    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        assert ws.receive_json()["event"] == "snapshot"

        # 1) Initial pairing
        loopback.inject_frame({"v": 1, "type": "ping", "fw": "0.1.0"})
        f1 = loopback.recv_frame(timeout=2.0)
        f2 = loopback.recv_frame(timeout=2.0)
        f3 = loopback.recv_frame(timeout=2.0)
        assert [f1["type"], f2["type"], f3["type"]] == [
            "heartbeat",
            "job_state",
            "stats",
        ]
        _recv_ws_until(
            ws,
            lambda m: m["event"] == "device_status"
            and m["display_connected"] is True,
        )

        # 2) Stop sending pings -> wait for offline timeout -> device_status broadcast + /api/health offline
        _recv_ws_until(
            ws,
            lambda m: m["event"] == "device_status"
            and m["display_connected"] is False,
        )
        h_off = _wait_for_health(client, lambda h: h["display_connected"] is False)
        assert h_off["display_connected"] is False
        assert client.get("/api/snapshot").json()["display_connected"] is False

        # 3) While display is offline, mutate mode & complete a job
        assert (
            client.put("/api/mode", json={"mode": "conservative"}).status_code
            == 200
        )
        job_id = client.post(
            "/api/jobs", json={"text": "断连期间提交并完成的文稿。"}
        ).json()["job_id"]
        _wait_for_job_status(client, job_id, {"completed"})

        # Clear any earlier frames buffered before going offline
        loopback.drain_frames()

        # 4) Reconnect with a fresh ping -> MUST immediately push full snapshot: heartbeat -> job_state -> stats
        loopback.inject_frame({"v": 1, "type": "ping", "fw": "0.1.0"})
        r1 = loopback.recv_frame(timeout=2.0)
        r2 = loopback.recv_frame(timeout=2.0)
        r3 = loopback.recv_frame(timeout=2.0)
        assert [r1["type"], r2["type"], r3["type"]] == [
            "heartbeat",
            "job_state",
            "stats",
        ]
        assert r1["default_mode"] == "conservative"
        assert r2["state"] == "idle"
        assert r2["default_mode"] == "conservative"
        assert r3["total_jobs"] == 1
        assert r3["total_chars"] == len("离线期间完成改写")

        _recv_ws_until(
            ws,
            lambda m: m["event"] == "device_status"
            and m["display_connected"] is True,
        )
        assert client.get("/api/health").json()["display_connected"] is True


def test_e2e_transport_agnostic_wifi_name_and_workbench_mode_push(
    tmp_path: Path,
) -> None:
    cfg = _make_config(tmp_path)
    engine = FakeInferenceEngine(chunk_delay_s=0.002)
    # Non-serial transport name proves DisplayLinkManager is transport-agnostic (ADR-0002)
    loopback = LoopbackDisplayTransport(name="wifi_lan")
    app = create_app(config=cfg, engine=engine, display_transport=loopback)

    with TestClient(app) as client:
        loopback.inject_frame({"v": 1, "type": "ping", "fw": "0.2.0"})
        hb = loopback.recv_frame(timeout=2.0)
        assert hb["type"] == "heartbeat"
        assert hb["transport"] == "wifi_lan"
        _recv_until(loopback, lambda f: f["type"] == "stats")

        assert client.get("/api/health").json()["display_transport"] == "wifi_lan"

        # Switching mode from Web workbench immediately pushes updated default_mode to display
        assert client.put("/api/mode", json={"mode": "deep"}).status_code == 200
        js, _ = _recv_until(
            loopback,
            lambda f: f["type"] == "job_state" and f["default_mode"] == "deep",
        )
        assert js["state"] == "idle"
        assert js["default_mode"] == "deep"
