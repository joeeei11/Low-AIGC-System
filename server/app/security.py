from __future__ import annotations

import ipaddress
import logging
from collections.abc import Sequence
from typing import Any

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

logger = logging.getLogger(__name__)

FORBIDDEN_DETAIL = "访问来源不被允许"
WS_POLICY_VIOLATION_CODE = 1008

_LOOPBACK_IPV4 = ipaddress.IPv4Address("127.0.0.1")
_LOOPBACK_IPV6 = ipaddress.IPv6Address("::1")
_NetworkType = ipaddress.IPv4Network | ipaddress.IPv6Network


class NetworkAllowlist:
    """CIDR allowlist checking client source IPs against `security.allowed_networks`."""

    def __init__(self, allowed_networks: Sequence[str]) -> None:
        self._networks: list[_NetworkType] = []
        self._allow_testclient_literal = False
        for raw in allowed_networks:
            entry = raw.strip()
            if not entry:
                continue
            if entry.lower() == "testclient":
                self._allow_testclient_literal = True
                continue
            self._networks.append(ipaddress.ip_network(entry, strict=False))

    @property
    def networks(self) -> tuple[_NetworkType, ...]:
        return tuple(self._networks)

    def _allows_loopback(self) -> bool:
        return any(
            (
                isinstance(net, ipaddress.IPv4Network)
                and _LOOPBACK_IPV4 in net
            )
            or (
                isinstance(net, ipaddress.IPv6Network)
                and _LOOPBACK_IPV6 in net
            )
            for net in self._networks
        )

    def is_allowed(self, client_host: str | None) -> bool:
        """Return True iff `client_host` matches at least one configured CIDR network."""
        if not client_host:
            return False

        host = client_host.strip()
        if not host:
            return False

        lowered = host.lower()
        if lowered == "testclient":
            return self._allow_testclient_literal or self._allows_loopback()
        if lowered == "localhost":
            return self._allows_loopback()

        # Strip IPv6 zone identifier if present (e.g. fe80::1%eth0)
        if "%" in host:
            host = host.split("%", 1)[0]

        try:
            addr = ipaddress.ip_address(host)
        except ValueError:
            return False

        candidates: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = [addr]
        if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
            candidates.append(addr.ipv4_mapped)

        for candidate in candidates:
            for net in self._networks:
                if candidate.version == net.version and candidate in net:
                    return True
        return False


class NetworkAllowlistMiddleware:
    """Pure ASGI middleware enforcing `security.allowed_networks` for HTTP and WebSocket."""

    def __init__(self, app: ASGIApp, *, allowlist: NetworkAllowlist) -> None:
        self.app = app
        self._allowlist = allowlist

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        scope_type = scope.get("type")
        if scope_type not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        client: Any = scope.get("client")
        client_host = str(client[0]) if client and len(client) >= 1 and client[0] else None

        if self._allowlist.is_allowed(client_host):
            await self.app(scope, receive, send)
            return

        logger.warning(
            "Rejected disallowed client scope_type=%s client_host=%s",
            scope_type,
            client_host or "unknown",
        )

        if scope_type == "http":
            response = JSONResponse(
                {"detail": FORBIDDEN_DETAIL},
                status_code=403,
            )
            await response(scope, receive, send)
            return

        # WebSocket rejection with policy violation code 1008
        await send(
            {
                "type": "websocket.close",
                "code": WS_POLICY_VIOLATION_CODE,
                "reason": FORBIDDEN_DETAIL,
            }
        )
