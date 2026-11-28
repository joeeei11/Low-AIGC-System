from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable, Iterable
from typing import Any

import serial
from serial.tools import list_ports

from app.transport.base import DisplayTransport
from app.transport.jsonl_protocol import JsonlLineFramer, PingFrame

try:
    import termios as _POSIX_TERMIOS  # type: ignore[import-not-found]
except ImportError:  # Windows / non-POSIX platforms
    _POSIX_TERMIOS = None

logger = logging.getLogger(__name__)

_USB_DEVICE_MARKERS = (
    "ttyUSB",
    "ttyACM",
    "ttyESP",
    "/dev/serial/by-id/",
    "cu.usb",
    "cu.wchusb",
)


def _is_usb_serial_candidate(port_info: Any) -> bool:
    """Identify candidate USB-to-UART serial devices without hardcoding any single VID:PID or node."""
    device = str(getattr(port_info, "device", "") or "")
    if not device:
        return False
    if getattr(port_info, "vid", None) is not None:
        return True
    hwid = str(getattr(port_info, "hwid", "") or "").lower()
    desc = str(getattr(port_info, "description", "") or "").lower()
    if "usb" in hwid or "usb" in desc:
        return True
    return any(marker in device for marker in _USB_DEVICE_MARKERS)


def _disable_hupcl(ser: Any, termios_mod: Any) -> None:
    """Clear POSIX termios HUPCL so closing the fd does not toggle DTR/RTS and reset ESP32-C3."""
    if termios_mod is None:
        return
    hupcl = getattr(termios_mod, "HUPCL", None)
    tcsanow = getattr(termios_mod, "TCSANOW", None)
    fileno_fn = getattr(ser, "fileno", None)
    if hupcl is None or tcsanow is None or not callable(fileno_fn):
        return
    try:
        fd = fileno_fn()
        if not isinstance(fd, int) or fd < 0:
            return
        attrs = termios_mod.tcgetattr(fd)
        attrs[2] = attrs[2] & ~hupcl
        termios_mod.tcsetattr(fd, tcsanow, attrs)
    except Exception:
        logger.debug("Unable to clear termios HUPCL on serial fd", exc_info=True)


class UsbSerialDisplayTransport(DisplayTransport):
    """USB-to-UART DisplayTransport (`115200 8N1`) obeying ADR-0004 non-reset & passive discovery.

    Invariants (ADR-0004 & `protocol/display-jsonl-v1.md` §0.2):
      - Instantiates serial handle with `port=None`, `rtscts=False`, `dsrdtr=False`,
        explicitly sets `dtr=False` and `rts=False` BEFORE `open()`, and clears POSIX
        `termios.HUPCL` so ESP32-C3's auto-download circuit never resets the MCU.
      - Prefers configured fixed path (e.g. `/dev/ttyESP32` or `/dev/serial/by-id/...`).
      - Auto-discovery never hardcodes `/dev/ttyACM0` or a single VID:PID, and NEVER
        writes any probe bytes to candidate ports—it only passively listens for a valid
        JSON-Lines `ping` frame.
    """

    def __init__(
        self,
        *,
        port: str | None = None,
        baudrate: int = 115200,
        read_timeout_s: float = 0.05,
        write_timeout_s: float = 1.0,
        discovery_listen_s: float = 2.5,
        serial_factory: Callable[..., Any] | None = None,
        list_ports_fn: Callable[[], Iterable[Any]] | None = None,
        termios_module: Any = _POSIX_TERMIOS,
    ) -> None:
        normalized_port = (
            None
            if port is None or port.strip() == "" or port.strip().lower() == "auto"
            else port.strip()
        )
        self._configured_port: str | None = normalized_port
        self._active_port: str | None = None
        self._baudrate = baudrate
        self._read_timeout_s = read_timeout_s
        self._write_timeout_s = write_timeout_s
        self._discovery_listen_s = discovery_listen_s
        self._serial_factory = serial_factory or serial.Serial
        self._list_ports_fn = list_ports_fn or list_ports.comports
        self._termios = termios_module

        self._ser: Any | None = None
        self._prefetched = bytearray()

    @property
    def name(self) -> str:
        return "usb_serial"

    @property
    def is_open(self) -> bool:
        return self._ser is not None and bool(getattr(self._ser, "is_open", False))

    @property
    def active_port(self) -> str | None:
        return self._active_port

    def _open_port_non_reset(self, port_path: str) -> Any:
        ser = self._serial_factory(
            port=None,
            baudrate=self._baudrate,
            bytesize=8,
            parity="N",
            stopbits=1,
            timeout=self._read_timeout_s,
            write_timeout=self._write_timeout_s,
            rtscts=False,
            dsrdtr=False,
        )
        ser.port = port_path
        # MUST preset DTR=False and RTS=False BEFORE open() (ADR-0004)
        ser.dtr = False
        ser.rts = False
        ser.open()
        _disable_hupcl(ser, self._termios)
        return ser

    def _close_port_non_reset(self, ser: Any) -> None:
        with contextlib.suppress(Exception):
            ser.dtr = False
        with contextlib.suppress(Exception):
            ser.rts = False
        _disable_hupcl(ser, self._termios)
        with contextlib.suppress(Exception):
            ser.close()

    def _open_sync(self) -> None:
        if self.is_open:
            return
        self._prefetched.clear()

        if self._configured_port is not None:
            ser = self._open_port_non_reset(self._configured_port)
            self._ser = ser
            self._active_port = self._configured_port
            logger.info(
                "Opened fixed USB serial display port=%s baud=%d",
                self._active_port,
                self._baudrate,
            )
            return

        # Passive auto-discovery: open USB candidates without reset and listen ONLY for valid ping
        candidates = [
            str(info.device)
            for info in self._list_ports_fn()
            if _is_usb_serial_candidate(info)
        ]
        if not candidates:
            raise OSError("No candidate USB serial ports found for display terminal")

        opened: list[tuple[str, Any, JsonlLineFramer, bytearray]] = []
        for path in candidates:
            try:
                ser = self._open_port_non_reset(path)
                opened.append((path, ser, JsonlLineFramer(), bytearray()))
            except Exception:  # noqa: BLE001
                logger.debug("Skipping unavailable serial candidate port=%s", path)

        if not opened:
            raise OSError("Failed to open any candidate USB serial port")

        matched: tuple[str, Any, bytearray] | None = None
        deadline = time.monotonic() + max(0.05, self._discovery_listen_s)
        try:
            while time.monotonic() < deadline and matched is None:
                for path, ser, framer, raw_buf in opened:
                    try:
                        chunk = ser.read(256)
                    except Exception:  # noqa: BLE001
                        logger.debug(
                            "Ignoring read error on serial candidate port=%s", path
                        )
                        continue
                    if not chunk:
                        continue
                    raw_buf.extend(chunk)
                    # Keep bounded tail of raw buffer so prefetched ping is preserved
                    if len(raw_buf) > 4096:
                        del raw_buf[:-4096]
                    frames = framer.feed(chunk)
                    if any(isinstance(frame, PingFrame) for frame in frames):
                        matched = (path, ser, raw_buf)
                        break
        finally:
            matched_ser = matched[1] if matched is not None else None
            for _, ser, _, _ in opened:
                if ser is not matched_ser:
                    self._close_port_non_reset(ser)

        if matched is None:
            raise OSError(
                "No display terminal detected during passive USB serial discovery"
            )

        matched_path, matched_ser, matched_raw = matched
        self._ser = matched_ser
        self._active_port = matched_path
        self._prefetched.extend(matched_raw)
        logger.info(
            "Passively paired USB serial display port=%s baud=%d",
            self._active_port,
            self._baudrate,
        )

    def _close_sync(self) -> None:
        ser = self._ser
        self._ser = None
        self._active_port = None
        self._prefetched.clear()
        if ser is not None:
            self._close_port_non_reset(ser)

    def _read_sync(self, max_bytes: int) -> bytes:
        if self._prefetched:
            chunk = bytes(self._prefetched[:max_bytes])
            del self._prefetched[:max_bytes]
            return chunk
        ser = self._ser
        if ser is None or not getattr(ser, "is_open", False):
            return b""
        data = ser.read(max_bytes)
        return bytes(data) if data else b""

    def _write_sync(self, data: bytes) -> None:
        ser = self._ser
        if ser is None or not getattr(ser, "is_open", False):
            raise OSError("USB serial display transport is not open")
        ser.write(data)
        flush_fn = getattr(ser, "flush", None)
        if callable(flush_fn):
            flush_fn()

    async def open(self) -> None:
        await asyncio.to_thread(self._open_sync)

    async def close(self) -> None:
        await asyncio.to_thread(self._close_sync)

    async def read_chunk(self, max_bytes: int = 1024) -> bytes:
        return await asyncio.to_thread(self._read_sync, max_bytes)

    async def write_bytes(self, data: bytes) -> None:
        if not data:
            return
        await asyncio.to_thread(self._write_sync, data)
