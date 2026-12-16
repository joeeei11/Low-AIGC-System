from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)


class _DiscoveryProtocol(asyncio.DatagramProtocol):
    def __init__(self, payload_provider: Callable[[], dict[str, Any]]) -> None:
        self._payload_provider = payload_provider
        self._transport: asyncio.DatagramTransport | None = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self._transport = transport  # type: ignore[assignment]

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        if self._transport is None:
            return
        try:
            msg = json.loads(data.decode("utf-8", errors="ignore"))
        except json.JSONDecodeError:
            return
        if not isinstance(msg, dict) or msg.get("type") != "aigc_discover":
            return
        try:
            response = self._payload_provider()
            raw = json.dumps(response, ensure_ascii=False).encode("utf-8")
            self._transport.sendto(raw, addr)
        except Exception:  # pragma: no cover - defensive guard
            logger.exception("Failed to send UDP discovery response to %s", addr)


class UdpDiscoveryResponder:
    """Built-in UDP broadcast discovery responder (default port 8001)."""

    def __init__(
        self,
        *,
        port: int,
        payload_provider: Callable[[], dict[str, Any]],
        host: str = "0.0.0.0",
    ) -> None:
        self._host = host
        self._port = port
        self._payload_provider = payload_provider
        self._transport: asyncio.DatagramTransport | None = None
        self.bound_port: int | None = None

    async def start(self) -> None:
        loop = asyncio.get_running_loop()
        try:
            transport, _ = await loop.create_datagram_endpoint(
                lambda: _DiscoveryProtocol(self._payload_provider),
                local_addr=(self._host, self._port),
                allow_broadcast=True,
            )
            self._transport = transport
            sockname = transport.get_extra_info("sockname")
            if isinstance(sockname, tuple) and len(sockname) >= 2:
                self.bound_port = int(sockname[1])
            logger.info(
                "UDP LAN discovery listening on %s:%s", self._host, self.bound_port
            )
        except OSError as exc:
            logger.warning(
                "UDP LAN discovery failed to bind %s:%d (%s); continuing without UDP discovery",
                self._host,
                self._port,
                exc,
            )

    async def stop(self) -> None:
        if self._transport is not None:
            self._transport.close()
            self._transport = None
            self.bound_port = None
