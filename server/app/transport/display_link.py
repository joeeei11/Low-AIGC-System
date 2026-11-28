from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from app.arbitrator import TransitionTrigger
from app.models import EngineState, ModeChangeSource
from app.transport.base import DisplayTransport
from app.transport.jsonl_protocol import (
    CmdFrame,
    DisplayFrame,
    JsonlLineFramer,
    PingFrame,
    encode_ack,
    encode_heartbeat,
    encode_job_state,
    encode_stats,
)

if TYPE_CHECKING:
    from app.orchestrator import DisplaySnapshot, Orchestrator

logger = logging.getLogger(__name__)

_ACTION_TO_TRIGGER: dict[str, TransitionTrigger] = {
    "pause": TransitionTrigger.PAUSE,
    "resume": TransitionTrigger.RESUME,
    "cancel": TransitionTrigger.CANCEL,
}


class DisplayLinkManager:
    """Bidirectional JSON-Lines link state machine running over any `DisplayTransport`.

    Responsibilities (spec.md §12 & `protocol/display-jsonl-v1.md`):
      - 2s downlink `heartbeat`, 6s uplink offline timeout -> updates Orchestrator `device_status`.
      - Strict separation between link state (`display_connected`) and `engine_state`
        (`ready` / `loading` / `error`).
      - Full snapshot (`heartbeat` -> `job_state` -> `stats`) immediately on initial pairing
        or reconnect after offline.
      - Immediate `job_state` on status / segment transitions; throttled (`<= 1 / 250ms`)
        during streaming `token_delta`; `stats` on job completion.
      - Routes uplink `cmd` (`pause`/`resume`/`cancel`/`set_mode`) through Orchestrator's
        unique arbitration entry point, replies immediately with `ack`, and pushes an
        authoritative `job_state` whenever `ack.ok` is `False`.
    """

    def __init__(
        self,
        *,
        orchestrator: Orchestrator,
        transport: DisplayTransport,
        heartbeat_interval_s: float = 2.0,
        offline_timeout_s: float = 6.0,
        job_state_throttle_s: float = 0.25,
        reconnect_retry_s: float = 0.25,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._orchestrator = orchestrator
        self._transport = transport
        self._heartbeat_interval_s = max(0.02, heartbeat_interval_s)
        self._offline_timeout_s = max(0.05, offline_timeout_s)
        self._job_state_throttle_s = max(0.01, job_state_throttle_s)
        self._reconnect_retry_s = max(0.02, reconnect_retry_s)
        self._clock = clock

        self._framer = JsonlLineFramer()
        self._tx_lock = asyncio.Lock()
        self._event_queue: asyncio.Queue[tuple[str, dict[str, Any]]] = asyncio.Queue()

        self._link_online: bool = False
        self._last_valid_rx_at: float | None = None
        self._last_heartbeat_sent_at: float = 0.0
        self._last_job_state_sent_at: float = 0.0
        self._last_sent_engine_state: EngineState | None = None

        self._stopping: bool = False
        self._rx_task: asyncio.Task[None] | None = None
        self._watchdog_task: asyncio.Task[None] | None = None
        self._event_task: asyncio.Task[None] | None = None
        self._throttle_task: asyncio.Task[None] | None = None

    @property
    def link_online(self) -> bool:
        return self._link_online

    @property
    def transport(self) -> DisplayTransport:
        return self._transport

    async def start(self) -> None:
        self._stopping = False
        self._link_online = False
        self._last_valid_rx_at = None
        self._last_sent_engine_state = None
        self._framer.reset()

        await self._orchestrator.update_device_status(
            display_connected=False,
            display_transport=self._transport.name,
        )
        self._orchestrator.add_event_listener(self._on_orchestrator_event)

        self._rx_task = asyncio.create_task(
            self._rx_loop(), name="display-link-rx"
        )
        self._watchdog_task = asyncio.create_task(
            self._heartbeat_and_watchdog_loop(), name="display-link-watchdog"
        )
        self._event_task = asyncio.create_task(
            self._event_loop(), name="display-link-events"
        )

    async def stop(self) -> None:
        self._stopping = True
        self._orchestrator.remove_event_listener(self._on_orchestrator_event)
        self._cancel_throttle_task()

        tasks = [
            t
            for t in (self._rx_task, self._watchdog_task, self._event_task)
            if t is not None
        ]
        for task in tasks:
            task.cancel()
        with contextlib.suppress(Exception):
            await self._transport.close()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._rx_task = None
        self._watchdog_task = None
        self._event_task = None

    def _on_orchestrator_event(self, event: str, payload: dict[str, Any]) -> None:
        """Non-blocking listener registered on EventHub (runs inside state_lock)."""
        if self._stopping:
            return
        try:
            self._event_queue.put_nowait((event, payload))
        except asyncio.QueueFull:
            pass

    def _cancel_throttle_task(self) -> None:
        if self._throttle_task is not None and not self._throttle_task.done():
            self._throttle_task.cancel()
        self._throttle_task = None

    # --- Wire writing helpers (serialized via _tx_lock) ---

    async def _write_raw(self, data: bytes) -> bool:
        if not self._transport.is_open:
            return False
        async with self._tx_lock:
            if not self._transport.is_open:
                return False
            try:
                await self._transport.write_bytes(data)
                return True
            except OSError:
                logger.warning("Display transport write failed; closing channel for reconnect")
                with contextlib.suppress(Exception):
                    await self._transport.close()
                return False

    async def _push_heartbeat(self, snap: DisplaySnapshot | None = None) -> bool:
        cur = snap or await self._orchestrator.get_display_snapshot()
        raw = encode_heartbeat(
            engine_state=cur.engine_state,
            transport=self._transport.name,
            node_ip=cur.node_ip,
            default_mode=cur.default_mode,
        )
        ok = await self._write_raw(raw)
        if ok:
            self._last_heartbeat_sent_at = self._clock()
            self._last_sent_engine_state = cur.engine_state
        return ok

    async def _push_job_state_snapshot(self, snap: DisplaySnapshot | None = None) -> bool:
        cur = snap or await self._orchestrator.get_display_snapshot()
        raw = encode_job_state(
            state=cur.state,
            queue_len=cur.queue_len,
            seg_done=cur.seg_done,
            seg_total=cur.seg_total,
            progress_pct=cur.progress_pct,
            tok_per_sec_est=cur.tok_per_sec_est,
            job_mode=cur.job_mode,
            default_mode=cur.default_mode,
        )
        ok = await self._write_raw(raw)
        if ok:
            self._last_job_state_sent_at = self._clock()
        return ok

    async def _push_stats_snapshot(self, snap: DisplaySnapshot | None = None) -> bool:
        cur = snap or await self._orchestrator.get_display_snapshot()
        raw = encode_stats(
            total_jobs=cur.stats.total_jobs,
            total_chars=cur.stats.total_chars,
            avg_tok_per_sec=cur.stats.avg_tok_per_sec,
            last_duration_s=cur.stats.last_duration_s,
        )
        return await self._write_raw(raw)

    async def _push_full_snapshot(self) -> None:
        """Send full pairing/reconnect snapshot in exact protocol order: heartbeat -> job_state -> stats."""
        snap = await self._orchestrator.get_display_snapshot()
        self._cancel_throttle_task()
        hb_raw = encode_heartbeat(
            engine_state=snap.engine_state,
            transport=self._transport.name,
            node_ip=snap.node_ip,
            default_mode=snap.default_mode,
        )
        js_raw = encode_job_state(
            state=snap.state,
            queue_len=snap.queue_len,
            seg_done=snap.seg_done,
            seg_total=snap.seg_total,
            progress_pct=snap.progress_pct,
            tok_per_sec_est=snap.tok_per_sec_est,
            job_mode=snap.job_mode,
            default_mode=snap.default_mode,
        )
        st_raw = encode_stats(
            total_jobs=snap.stats.total_jobs,
            total_chars=snap.stats.total_chars,
            avg_tok_per_sec=snap.stats.avg_tok_per_sec,
            last_duration_s=snap.stats.last_duration_s,
        )
        async with self._tx_lock:
            if not self._transport.is_open:
                return
            try:
                await self._transport.write_bytes(hb_raw)
                await self._transport.write_bytes(js_raw)
                await self._transport.write_bytes(st_raw)
            except OSError:
                logger.warning("Display transport write failed during full snapshot")
                with contextlib.suppress(Exception):
                    await self._transport.close()
                return
            now = self._clock()
            self._last_heartbeat_sent_at = now
            self._last_job_state_sent_at = now
            self._last_sent_engine_state = snap.engine_state

    # --- RX loop & uplink command handling ---

    async def _rx_loop(self) -> None:
        while not self._stopping:
            if not self._transport.is_open:
                try:
                    await self._transport.open()
                    self._framer.reset()
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001
                    logger.debug(
                        "Display transport open retry in %.2fs", self._reconnect_retry_s
                    )
                    await asyncio.sleep(self._reconnect_retry_s)
                    continue

            try:
                chunk = await self._transport.read_chunk(1024)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                logger.warning("Display transport read failed; closing for reconnect")
                with contextlib.suppress(Exception):
                    await self._transport.close()
                await asyncio.sleep(self._reconnect_retry_s)
                continue

            if not chunk:
                if not self._transport.is_open:
                    await asyncio.sleep(self._reconnect_retry_s)
                else:
                    await asyncio.sleep(0.01)
                continue

            frames = self._framer.feed(chunk)
            for frame in frames:
                await self._handle_rx_frame(frame)

    async def _handle_rx_frame(self, frame: DisplayFrame) -> None:
        if not isinstance(frame, (PingFrame, CmdFrame)):
            return

        self._last_valid_rx_at = self._clock()
        if not self._link_online:
            self._link_online = True
            logger.info("Display terminal paired/online via %s", self._transport.name)
            # Push full snapshot first so initial frames are strictly heartbeat -> job_state -> stats
            await self._push_full_snapshot()
            await self._orchestrator.update_device_status(
                display_connected=True,
                display_transport=self._transport.name,
            )

        if isinstance(frame, CmdFrame):
            await self._handle_cmd(frame)

    async def _handle_cmd(self, cmd: CmdFrame) -> None:
        if cmd.action == "set_mode":
            if cmd.mode is None:
                return
            await self._orchestrator.set_default_mode(
                cmd.mode, source=ModeChangeSource.DISPLAY_TERMINAL
            )
            snap = await self._orchestrator.get_display_snapshot()
            ack_raw = encode_ack(
                cmd_id=cmd.cmd_id,
                ok=True,
                state=snap.state,
                job_mode=snap.job_mode,
                default_mode=snap.default_mode,
            )
            await self._write_raw(ack_raw)
            return

        trigger = _ACTION_TO_TRIGGER.get(cmd.action)
        if trigger is None:
            return

        outcome = await self._orchestrator.control_active_job_for_display(trigger)
        ack_raw = encode_ack(
            cmd_id=cmd.cmd_id,
            ok=outcome.ok,
            state=outcome.state,
            job_mode=outcome.job_mode,
            default_mode=outcome.default_mode,
        )
        await self._write_raw(ack_raw)

        # Protocol §2.4: on ok=false, immediately follow up with authoritative job_state
        if not outcome.ok:
            self._cancel_throttle_task()
            await self._push_job_state_snapshot()

    # --- Heartbeat (2s) & Offline Watchdog (6s) ---

    async def _heartbeat_and_watchdog_loop(self) -> None:
        tick = min(
            0.05,
            self._heartbeat_interval_s / 4.0,
            self._offline_timeout_s / 6.0,
        )
        tick = max(0.01, tick)
        while not self._stopping:
            await asyncio.sleep(tick)
            if self._stopping or not self._link_online:
                continue

            now = self._clock()
            if (
                self._last_valid_rx_at is not None
                and (now - self._last_valid_rx_at) >= self._offline_timeout_s
            ):
                self._link_online = False
                self._last_sent_engine_state = None
                self._cancel_throttle_task()
                logger.info("Display terminal offline timeout reached")
                await self._orchestrator.update_device_status(
                    display_connected=False,
                    display_transport=self._transport.name,
                )
                continue

            if (
                self._transport.is_open
                and (now - self._last_heartbeat_sent_at) >= self._heartbeat_interval_s
            ):
                await self._push_heartbeat()

    # --- Orchestrator Event Forwarding & 250ms Streaming Throttle ---

    async def _event_loop(self) -> None:
        while not self._stopping:
            event, payload = await self._event_queue.get()
            if self._stopping or not self._link_online or not self._transport.is_open:
                continue

            if event == "job_updated":
                self._cancel_throttle_task()
                snap = await self._orchestrator.get_display_snapshot()
                if snap.state in ("running", "pausing", "paused"):
                    await self._push_job_state_snapshot(snap)
                else:
                    job_info = payload.get("job")
                    if isinstance(job_info, dict) and job_info.get("status") in (
                        "completed",
                        "cancelled",
                        "failed",
                    ):
                        raw = encode_job_state(
                            state=str(job_info["status"]),
                            queue_len=int(payload.get("queue_len", snap.queue_len)),
                            seg_done=int(job_info.get("seg_done", 0)),
                            seg_total=int(job_info.get("seg_total", 0)),
                            progress_pct=int(job_info.get("progress_pct", 0)),
                            tok_per_sec_est=0.0,
                            job_mode=str(job_info.get("mode", "")),
                            default_mode=snap.default_mode,
                        )
                        if await self._write_raw(raw):
                            self._last_job_state_sent_at = self._clock()
                    else:
                        await self._push_job_state_snapshot(snap)

            elif event == "segment_done":
                snap = await self._orchestrator.get_display_snapshot()
                # When a segment finishes and the job continues running, push updated seg_done immediately.
                # If the job transitioned to paused/completed, the paired `job_updated` handles it.
                if snap.state in ("running", "pausing"):
                    self._cancel_throttle_task()
                    await self._push_job_state_snapshot(snap)

            elif event == "token_delta":
                elapsed = self._clock() - self._last_job_state_sent_at
                if elapsed >= self._job_state_throttle_s:
                    self._cancel_throttle_task()
                    snap = await self._orchestrator.get_display_snapshot()
                    if snap.state in ("running", "pausing"):
                        await self._push_job_state_snapshot(snap)
                elif self._throttle_task is None or self._throttle_task.done():
                    delay = max(0.005, self._job_state_throttle_s - elapsed)
                    self._throttle_task = asyncio.create_task(
                        self._delayed_job_state_flush(delay),
                        name="display-job-state-throttle",
                    )

            elif event == "stats_updated":
                stats_dict = payload.get("stats")
                if isinstance(stats_dict, dict):
                    raw = encode_stats(
                        total_jobs=int(stats_dict.get("total_jobs", 0)),
                        total_chars=int(stats_dict.get("total_chars", 0)),
                        avg_tok_per_sec=float(stats_dict.get("avg_tok_per_sec", 0.0)),
                        last_duration_s=float(stats_dict.get("last_duration_s", 0.0)),
                    )
                    await self._write_raw(raw)
                else:
                    await self._push_stats_snapshot()

            elif event == "mode_changed":
                if payload.get("source") != ModeChangeSource.DISPLAY_TERMINAL.value:
                    self._cancel_throttle_task()
                    await self._push_job_state_snapshot()

            elif event == "device_status":
                new_engine = payload.get("engine_state")
                if (
                    isinstance(new_engine, str)
                    and self._last_sent_engine_state is not None
                    and new_engine != self._last_sent_engine_state.value
                ):
                    await self._push_heartbeat()

    async def _delayed_job_state_flush(self, delay_s: float) -> None:
        try:
            await asyncio.sleep(delay_s)
            if self._stopping or not self._link_online or not self._transport.is_open:
                return
            snap = await self._orchestrator.get_display_snapshot()
            if snap.state in ("running", "pausing"):
                await self._push_job_state_snapshot(snap)
        except asyncio.CancelledError:
            pass
