from __future__ import annotations

import asyncio
import json
import threading
import time
from abc import ABC, abstractmethod
from collections import deque
from typing import Any


class DisplayTransport(ABC):
    """Transport-agnostic byte stream abstraction for the Display Terminal (ADR-0002).

    Implementations (USB Serial today, LAN Wi-Fi in Phase 2, or in-memory loopback in
    Testing Seam 1) expose a uniform async chunk-oriented byte interface so the
    JSON-Lines protocol and DisplayLinkManager stay completely decoupled from hardware.
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """Transport channel identifier reported in protocol frames (e.g. `usb_serial`)."""

    @property
    @abstractmethod
    def is_open(self) -> bool:
        """Whether the underlying channel is currently open and ready for I/O."""

    @abstractmethod
    async def open(self) -> None:
        """Open (or passively discover and lock) the underlying transport channel."""

    @abstractmethod
    async def close(self) -> None:
        """Close the transport channel cleanly."""

    @abstractmethod
    async def read_chunk(self, max_bytes: int = 1024) -> bytes:
        """Read next available raw bytes from the display terminal (empty if timed out/closed)."""

    @abstractmethod
    async def write_bytes(self, data: bytes) -> None:
        """Write raw encoded bytes to the display terminal."""


class LoopbackDisplayTransport(DisplayTransport):
    """Thread-safe in-memory bidirectional async transport for Testing Seam 1.

    Supports both cross-thread synchronous test code (FastAPI `TestClient`) and native
    `pytest-asyncio` tests:
      - Display-side -> Inference node: `inject_bytes`, `inject_line`, `inject_frame`
      - Inference node -> Display-side: `recv_raw_line`, `recv_frame`, `drain_frames`, `arecv_frame`
    """

    def __init__(self, *, name: str = "usb_serial") -> None:
        self._name = name
        self._open = False
        self._lock = threading.Lock()
        self._tx_cond = threading.Condition(self._lock)

        # RX (display terminal -> inference node)
        self._rx_chunks: deque[bytes] = deque()
        self._rx_loop: asyncio.AbstractEventLoop | None = None
        self._rx_event: asyncio.Event | None = None

        # TX (inference node -> display terminal)
        self._tx_buf = bytearray()
        self._tx_history: list[bytes] = []

    @property
    def name(self) -> str:
        return self._name

    @property
    def is_open(self) -> bool:
        with self._lock:
            return self._open

    @property
    def tx_history(self) -> list[bytes]:
        with self._lock:
            return list(self._tx_history)

    async def open(self) -> None:
        loop = asyncio.get_running_loop()
        event = asyncio.Event()
        with self._lock:
            self._open = True
            self._rx_loop = loop
            self._rx_event = event
            if self._rx_chunks:
                event.set()

    async def close(self) -> None:
        with self._lock:
            self._open = False
            loop = self._rx_loop
            event = self._rx_event
        if loop is not None and event is not None and loop.is_running():
            loop.call_soon_threadsafe(event.set)

    async def read_chunk(self, max_bytes: int = 1024) -> bytes:
        while True:
            with self._lock:
                if self._rx_chunks:
                    chunk = self._rx_chunks.popleft()
                    if len(chunk) > max_bytes:
                        self._rx_chunks.appendleft(chunk[max_bytes:])
                        return chunk[:max_bytes]
                    return chunk
                if not self._open:
                    return b""
                event = self._rx_event
                if event is None:
                    event = asyncio.Event()
                    self._rx_event = event
                    self._rx_loop = asyncio.get_running_loop()
                event.clear()

            await event.wait()

    async def write_bytes(self, data: bytes) -> None:
        if not data:
            return
        raw = bytes(data)
        with self._tx_cond:
            if not self._open:
                raise OSError("LoopbackDisplayTransport is closed")
            self._tx_buf.extend(raw)
            self._tx_history.append(raw)
            self._tx_cond.notify_all()

    # --- Display-terminal (test harness) side helpers ---

    def inject_bytes(self, data: bytes) -> None:
        """Push raw bytes as if transmitted by the ESP32-C3 display terminal."""
        if not data:
            return
        with self._lock:
            self._rx_chunks.append(bytes(data))
            loop = self._rx_loop
            event = self._rx_event
        if loop is not None and event is not None and loop.is_running():
            loop.call_soon_threadsafe(event.set)

    def inject_line(self, line: str) -> None:
        """Push a UTF-8 text line (appending `\n` if missing)."""
        if not line.endswith("\n"):
            line = line + "\n"
        self.inject_bytes(line.encode("utf-8"))

    def inject_frame(self, payload: dict[str, Any]) -> None:
        """Encode and inject a compact JSON-Lines frame from the display terminal."""
        raw = (
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
        ).encode("utf-8")
        self.inject_bytes(raw)

    def recv_raw_line(self, timeout: float = 2.0) -> bytes:
        """Block until a `\n`-terminated raw line written by the inference node arrives."""
        deadline = time.monotonic() + timeout
        with self._tx_cond:
            while True:
                nl_idx = self._tx_buf.find(b"\n")
                if nl_idx != -1:
                    line = bytes(self._tx_buf[: nl_idx + 1])
                    del self._tx_buf[: nl_idx + 1]
                    return line
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(
                        f"Timed out waiting for display TX line after {timeout:.2f}s"
                    )
                self._tx_cond.wait(timeout=remaining)

    def recv_frame(self, timeout: float = 2.0) -> dict[str, Any]:
        """Block until the next JSON-Lines frame written by the inference node arrives."""
        line = self.recv_raw_line(timeout=timeout)
        parsed = json.loads(line.decode("utf-8"))
        if not isinstance(parsed, dict):
            raise ValueError(f"Expected JSON object frame, got {type(parsed).__name__}")
        return parsed

    def drain_frames(self) -> list[dict[str, Any]]:
        """Non-blocking drain of all complete JSON-Lines frames currently buffered in TX."""
        frames: list[dict[str, Any]] = []
        with self._tx_cond:
            while True:
                nl_idx = self._tx_buf.find(b"\n")
                if nl_idx == -1:
                    break
                line = bytes(self._tx_buf[: nl_idx + 1])
                del self._tx_buf[: nl_idx + 1]
                parsed = json.loads(line.decode("utf-8"))
                if isinstance(parsed, dict):
                    frames.append(parsed)
        return frames

    async def arecv_frame(self, timeout: float = 2.0) -> dict[str, Any]:
        """Async wrapper around `recv_frame` for `pytest-asyncio` tests."""
        return await asyncio.to_thread(self.recv_frame, timeout)
