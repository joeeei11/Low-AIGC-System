from __future__ import annotations

import asyncio
import secrets
import time
from collections.abc import Callable
from typing import Any

from app.models import SnapshotData

EventListener = Callable[[str, dict[str, Any]], None]


def generate_boot_id() -> str:
    """Generate a unique boot identifier per process startup (e.g. b_1795709000_ab12)."""
    return f"b_{int(time.time())}_{secrets.token_hex(2)}"


class EventHub:
    """In-memory WebSocket broadcast hub with monotonic seq and snapshot-first ordering.

    All mutating methods (`register_with_snapshot_locked`, `broadcast_locked`,
    `unregister_locked`) are designed to be invoked while holding the Orchestrator's
    single async state lock so snapshot generation, client registration, and seq
    assignment share one atomic critical section.
    """

    def __init__(self, *, boot_id: str | None = None, max_queue_size: int = 1024) -> None:
        self.boot_id: str = boot_id or generate_boot_id()
        self._seq: int = 1
        self._max_queue_size = max_queue_size
        self._clients: set[asyncio.Queue[dict[str, Any] | None]] = set()
        self._listeners: list[EventListener] = []

    def add_listener(self, listener: EventListener) -> None:
        if listener not in self._listeners:
            self._listeners.append(listener)

    def remove_listener(self, listener: EventListener) -> None:
        if listener in self._listeners:
            self._listeners.remove(listener)

    @property
    def current_seq(self) -> int:
        return self._seq

    @property
    def client_count(self) -> int:
        return len(self._clients)

    def register_with_snapshot_locked(
        self, snapshot_data: SnapshotData
    ) -> asyncio.Queue[dict[str, Any] | None]:
        """Register a new client and enqueue its initial `snapshot` message atomically.

        MUST be called inside the state critical section so no broadcast event can
        interleave ahead of the snapshot or get missed after the snapshot.
        """
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue(
            maxsize=self._max_queue_size
        )
        snapshot_msg: dict[str, Any] = {
            "seq": self._seq,
            "event": "snapshot",
            "boot_id": self.boot_id,
            "data": snapshot_data.model_dump(mode="json"),
        }
        queue.put_nowait(snapshot_msg)
        self._clients.add(queue)
        return queue

    def unregister_locked(self, queue: asyncio.Queue[dict[str, Any] | None]) -> None:
        self._clients.discard(queue)

    def broadcast_locked(self, event: str, payload: dict[str, Any]) -> int:
        """Increment seq monotonically and enqueue event for all connected clients.

        MUST be called inside the state critical section.
        Slow clients whose queue overflows are disconnected (sent None sentinel) so
        they reconnect and recover cleanly via a fresh snapshot.
        """
        self._seq += 1
        message: dict[str, Any] = {"seq": self._seq, "event": event, **payload}
        overflowed: list[asyncio.Queue[dict[str, Any] | None]] = []
        for queue in list(self._clients):
            try:
                queue.put_nowait(message)
            except asyncio.QueueFull:
                overflowed.append(queue)
        for queue in overflowed:
            self._clients.discard(queue)
            # Drain one slot if needed to deliver disconnect sentinel
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
            try:
                queue.put_nowait(None)
            except asyncio.QueueFull:
                pass
        for listener in list(self._listeners):
            listener(event, payload)
        return self._seq

    def close_all_locked(self) -> None:
        """Signal all connected WS loops to terminate gracefully on shutdown."""
        for queue in list(self._clients):
            self._clients.discard(queue)
            try:
                queue.put_nowait(None)
            except asyncio.QueueFull:
                pass
