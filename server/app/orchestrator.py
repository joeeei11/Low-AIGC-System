from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from app.arbitrator import (
    TransitionTrigger,
    arbitrate_segment_completion,
    arbitrate_transition,
)
from app.budget import (
    ContextBudgetManager,
    SubRequestPlan,
    dedup_anchor_prefix,
    extract_context_anchor,
)
from app.config import AppConfig
from app.db import JobRecord, SQLiteRepository, compute_progress_pct
from app.inference.base import (
    InferenceEngine,
    RewriteRequest,
    StreamDeltaEvent,
    StreamEndEvent,
)
from app.models import (
    TERMINAL_STATUSES,
    ActiveJobSnapshot,
    BudgetSource,
    ClearHistoryTextsResponse,
    CreateJobResponse,
    EngineState,
    HealthResponse,
    JobControlResponse,
    JobDetail,
    JobsListResponse,
    JobStatus,
    ModeChangeSource,
    QualityWarning,
    RewriteMode,
    SegmentUpdateResponse,
    SetModeResponse,
    SnapshotData,
    SnapshotResponse,
    StatsResponse,
    WarningType,
)
from app.quality import detect_quality_warnings
from app.segmenter import compute_input_hash, reassemble_segments, trim_segment_output
from app.ws import EventHub, EventListener

logger = logging.getLogger(__name__)


class EmptyTextError(ValueError):
    pass


class TextTooLongError(ValueError):
    pass


class QueueFullError(RuntimeError):
    pass


class JobNotFoundError(KeyError):
    pass


class SegmentNotFoundError(KeyError):
    pass


class SegmentActionConflictError(RuntimeError):
    pass


class FirstTokenTimeoutError(TimeoutError):
    pass


class InterTokenTimeoutError(TimeoutError):
    pass


class SpeedTracker:
    """3-second sliding window speed estimator with real tok/char calibration (spec.md §5)."""

    def __init__(
        self,
        *,
        window_s: float = 3.0,
        cold_start_ratio: float = 0.7,
        min_window_s: float = 0.05,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._window_s = window_s
        self._cold_start_ratio = cold_start_ratio
        self._min_window_s = min_window_s
        self._clock = clock
        self._tok_per_char_ratio: float = cold_start_ratio
        self._samples: deque[tuple[float, int]] = deque()
        self._segment_start_ts: float | None = None

    @property
    def tok_per_char_ratio(self) -> float:
        return self._tok_per_char_ratio

    def reset_window(self) -> None:
        self._samples.clear()
        self._segment_start_ts = None

    def reset_all(self) -> None:
        self._samples.clear()
        self._segment_start_ts = None
        self._tok_per_char_ratio = self._cold_start_ratio

    def start_segment(self, timestamp: float | None = None) -> None:
        ts = timestamp if timestamp is not None else self._clock()
        self._samples.clear()
        self._segment_start_ts = ts

    def record_delta(self, chars: int, timestamp: float | None = None) -> None:
        if chars <= 0:
            return
        ts = timestamp if timestamp is not None else self._clock()
        if self._segment_start_ts is None:
            self._segment_start_ts = ts
        self._samples.append((ts, chars))
        self._prune(ts)

    def estimate(self, timestamp: float | None = None) -> float:
        ts = timestamp if timestamp is not None else self._clock()
        self._prune(ts)
        if not self._samples:
            return 0.0
        total_chars = sum(c for _, c in self._samples)
        start_ts = self._segment_start_ts if self._segment_start_ts is not None else ts
        elapsed = ts - start_ts
        window_duration = min(self._window_s, max(elapsed, self._min_window_s))
        est = (total_chars * self._tok_per_char_ratio) / window_duration
        return round(est, 2)

    def record_segment_completed(
        self, *, output_chars: int, generated_tokens: int
    ) -> None:
        if output_chars > 0 and generated_tokens > 0:
            self._tok_per_char_ratio = generated_tokens / output_chars
        self._samples.clear()
        self._segment_start_ts = None

    def _prune(self, now_ts: float) -> None:
        cutoff = now_ts - self._window_s
        while self._samples and self._samples[0][0] <= cutoff:
            self._samples.popleft()


@dataclass(slots=True)
class _ActiveRuntime:
    job_id: str
    current_segment_text: str = ""
    tok_per_sec_est: float = 0.0


@dataclass(slots=True)
class _StreamSegmentResult:
    output_text: str
    finish_reason: str
    generated_tokens: int
    elapsed_s: float
    truncated_sub_indices: set[int]


@dataclass(frozen=True, slots=True)
class ArbitrationResult:
    ok: bool
    job: JobRecord
    changed: bool
    previous_status: JobStatus
    abort_stream: bool
    queue_len: int


@dataclass(frozen=True, slots=True)
class DisplaySnapshot:
    """Authoritative status-only snapshot for the Display Terminal (ADR-0003)."""

    engine_state: EngineState
    node_ip: str
    default_mode: RewriteMode
    state: str
    queue_len: int
    seg_done: int
    seg_total: int
    progress_pct: int
    tok_per_sec_est: float
    job_mode: str
    stats: StatsResponse


@dataclass(frozen=True, slots=True)
class DisplayControlOutcome:
    """Result of arbitrating a Display Terminal `cmd` (`pause`/`resume`/`cancel`)."""

    ok: bool
    state: str
    job_mode: str
    default_mode: RewriteMode


class Orchestrator:
    """Single-worker rewrite orchestrator owning the async state lock, DB, engine & EventHub."""

    def __init__(
        self,
        *,
        config: AppConfig,
        repo: SQLiteRepository,
        engine: InferenceEngine,
        event_hub: EventHub | None = None,
        budget_manager: ContextBudgetManager | None = None,
        after_stream_hook: Callable[[str, int], Awaitable[None]] | None = None,
    ) -> None:
        self.config = config
        self.repo = repo
        self.engine = engine
        self.event_hub = event_hub or EventHub()
        self.budget_manager = budget_manager or ContextBudgetManager(
            engine=engine, config=config
        )
        self.state_lock = asyncio.Lock()
        self.after_stream_hook = after_stream_hook

        self._speed_tracker = SpeedTracker(
            window_s=config.speed_window_s,
            cold_start_ratio=config.cold_start_tok_per_char,
        )
        self._active_runtime: _ActiveRuntime | None = None
        self._active_stream_task: asyncio.Task[_StreamSegmentResult] | None = None
        self._active_stream_job_id: str | None = None

        self._engine_state: EngineState = EngineState.READY
        self._display_connected: bool = config.display_connected
        self._display_transport: str = config.display_transport
        self._node_ip: str = config.node_ip
        self._node_id: str | None = None

        self._job_available = asyncio.Event()
        self._worker_task: asyncio.Task[None] | None = None
        self._checkpoint_task: asyncio.Task[None] | None = None
        self._health_poll_task: asyncio.Task[None] | None = None
        self._stopping = False
        self.checkpoint_count: int = 0

    async def start(self) -> None:
        self.repo.initialize()
        self._node_id = self.repo.get_or_create_node_id()
        status = await self.budget_manager.refresh_status()
        self._engine_state = status.engine_state
        self._stopping = False

        # Startup crash recovery: arbitrate any persisted running/pausing jobs to paused
        async with self.state_lock:
            for stale in self.repo.get_recoverable_jobs():
                res = self._arbitrate_locked(
                    job_id=stale.job_id,
                    trigger=TransitionTrigger.STARTUP_RECOVER,
                    broadcast=False,
                )
                logger.info(
                    "Recovered interrupted job job_id=%s from=%s to=%s control_version=%d",
                    res.job.job_id,
                    res.previous_status.value,
                    res.job.status.value,
                    res.job.control_version,
                )

            if self.repo.get_queued_jobs() and self.repo.get_active_job() is None:
                self._job_available.set()

        self._worker_task = asyncio.create_task(
            self._worker_loop(), name="rewriter-fifo-worker"
        )
        self._checkpoint_task = asyncio.create_task(
            self._checkpoint_loop(), name="sqlite-wal-checkpoint"
        )
        self._health_poll_task = asyncio.create_task(
            self._engine_health_poll_loop(), name="engine-health-poll"
        )

    async def stop(self) -> None:
        self._stopping = True
        self._job_available.set()

        async with self.state_lock:
            self.event_hub.close_all_locked()
            stream_task = self._active_stream_task

        tasks: list[asyncio.Task[Any]] = [
            t
            for t in (
                stream_task,
                self._worker_task,
                self._checkpoint_task,
                self._health_poll_task,
            )
            if t is not None
        ]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

        await self.engine.close()
        self.repo.close()

    # --- Unique Single-Lock State Arbitration Entry Point ---

    def _arbitrate_locked(
        self,
        *,
        job_id: str,
        trigger: TransitionTrigger,
        error: str | None = None,
        broadcast: bool = True,
    ) -> ArbitrationResult:
        """Authoritative single-lock state transition arbiter (spec.md Section 4).

        MUST ONLY be invoked while holding `self.state_lock`.
        Performs strictly micro critical-section work: read authoritative row -> validate
        against transition table -> increment & persist control_version + status ->
        trigger immediate stream abort / worker wakeup -> broadcast `job_updated`.
        """
        job = self.repo.get_job(job_id)
        if job is None:
            raise JobNotFoundError(job_id)

        decision = arbitrate_transition(job.status, trigger)
        if not decision.changed:
            return ArbitrationResult(
                ok=decision.ok,
                job=job,
                changed=False,
                previous_status=job.status,
                abort_stream=False,
                queue_len=len(self.repo.get_queued_jobs()),
            )

        now_ts = int(time.time())
        started_at = (
            now_ts
            if decision.next_status == JobStatus.RUNNING and job.started_at is None
            else None
        )
        finished_at = (
            now_ts
            if decision.next_status in TERMINAL_STATUSES and job.finished_at is None
            else None
        )

        updated = self.repo.transition_job_status(
            job_id=job_id,
            new_status=decision.next_status,
            started_at=started_at,
            finished_at=finished_at,
            error=error,
        )

        if decision.next_status == JobStatus.RUNNING:
            if (
                self._active_runtime is None
                or self._active_runtime.job_id != job_id
            ):
                self._speed_tracker.reset_window()
                self._active_runtime = _ActiveRuntime(job_id=job_id)
        elif decision.next_status == JobStatus.PAUSED:
            if (
                self._active_runtime is not None
                and self._active_runtime.job_id == job_id
            ):
                self._active_runtime.current_segment_text = ""
                self._active_runtime.tok_per_sec_est = 0.0
        elif (
            decision.next_status in TERMINAL_STATUSES
            and self._active_runtime is not None
            and self._active_runtime.job_id == job_id
        ):
            self._active_runtime = None

        if (
            decision.abort_stream
            and self._active_stream_task is not None
            and self._active_stream_job_id == job_id
            and not self._active_stream_task.done()
        ):
            self._active_stream_task.cancel()

        if decision.should_wake_worker:
            self._job_available.set()

        queue_len = len(self.repo.get_queued_jobs())
        if broadcast:
            queue_pos = (
                self.repo.get_queue_position(job_id)
                if updated.status == JobStatus.QUEUED
                else None
            )
            self.event_hub.broadcast_locked(
                "job_updated",
                {
                    "job": updated.to_summary(queue_position=queue_pos).model_dump(
                        mode="json"
                    ),
                    "queue_len": queue_len,
                },
            )

        logger.info(
            "Arbitrated job_id=%s trigger=%s %s->%s control_version=%d",
            job_id,
            trigger.value,
            job.status.value,
            updated.status.value,
            updated.control_version,
        )
        if updated.status in TERMINAL_STATUSES:
            self._prune_history_locked()

        return ArbitrationResult(
            ok=True,
            job=updated,
            changed=True,
            previous_status=job.status,
            abort_stream=decision.abort_stream,
            queue_len=queue_len,
        )

    def _prune_history_locked(self) -> None:
        """Enforce finished-job count & body-retention bounds under state_lock."""
        deleted, stripped = self.repo.prune_finished_jobs(
            max_finished_jobs=self.config.max_finished_jobs,
            max_retained_bodies=self.config.max_retained_bodies,
        )
        if deleted > 0 or stripped > 0:
            logger.info(
                "Pruned finished history deleted_jobs=%d stripped_bodies=%d",
                deleted,
                stripped,
            )

    def _set_engine_state_locked(self, engine_state: EngineState) -> bool:
        """Update `_engine_state` under `state_lock` and broadcast `device_status` on change."""
        if engine_state == self._engine_state:
            return False
        self._engine_state = engine_state
        self.event_hub.broadcast_locked(
            "device_status",
            {
                "engine_state": self._engine_state.value,
                "display_connected": self._display_connected,
                "display_transport": self._display_transport,
                "node_ip": self._node_ip,
            },
        )
        return True

    @property
    def node_id(self) -> str:
        if self._node_id is None:
            self._node_id = self.repo.get_or_create_node_id()
        return self._node_id

    def get_discovery_payload(self) -> dict[str, Any]:
        return {
            "type": "aigc_node",
            "version": 1,
            "node_id": self.node_id,
            "node_name": self.config.node_name,
            "http_port": self.config.http_port,
            "node_ip": self._node_ip,
            "engine_state": self._engine_state.value,
            "display_connected": self._display_connected,
        }

    # --- Public query APIs ---

    async def get_health(self) -> HealthResponse:
        status = await self.budget_manager.refresh_status()
        async with self.state_lock:
            self._set_engine_state_locked(status.engine_state)
            return HealthResponse(
                ok=True,
                boot_id=self.event_hub.boot_id,
                node_id=self.node_id,
                node_name=self.config.node_name,
                engine_state=status.engine_state,
                n_ctx=status.n_ctx,
                effective_context_tokens=status.effective_context_tokens,
                tokenizer_source=status.tokenizer_source,
                display_connected=self._display_connected,
                display_transport=self._display_transport,
                node_ip=self._node_ip,
                default_mode=self.repo.get_default_mode(),
                warnings=list(status.warnings),
            )

    async def get_snapshot(self) -> SnapshotResponse:
        async with self.state_lock:
            data = self._build_snapshot_data_locked()
            return SnapshotResponse(
                boot_id=self.event_hub.boot_id,
                seq=self.event_hub.current_seq,
                **data.model_dump(),
            )

    async def register_ws_client(self) -> asyncio.Queue[dict[str, Any] | None]:
        """Atomically snapshot state and register a WS subscriber under state_lock."""
        async with self.state_lock:
            data = self._build_snapshot_data_locked()
            return self.event_hub.register_with_snapshot_locked(data)

    async def unregister_ws_client(
        self, queue: asyncio.Queue[dict[str, Any] | None]
    ) -> None:
        async with self.state_lock:
            self.event_hub.unregister_locked(queue)

    def unregister_ws_client_nowait(
        self, queue: asyncio.Queue[dict[str, Any] | None]
    ) -> None:
        """Synchronously unregister a WS client queue without awaiting the state lock."""
        self.event_hub.unregister_locked(queue)

    async def get_jobs_list(self, limit: int = 20) -> JobsListResponse:
        safe_limit = max(1, min(limit, 100))
        async with self.state_lock:
            active_rec = self.repo.get_active_job()
            queued = self.repo.get_queued_jobs()
            recent = self.repo.get_recent_finished_jobs(limit=safe_limit)
            return JobsListResponse(
                active_job=active_rec.to_summary() if active_rec is not None else None,
                queue=[
                    job.to_summary(queue_position=idx)
                    for idx, job in enumerate(queued, start=1)
                ],
                recent_jobs=[job.to_summary() for job in recent],
            )

    async def get_job_detail(self, job_id: str) -> JobDetail | None:
        async with self.state_lock:
            return self.repo.get_job_detail(job_id)

    async def revert_segment(
        self, job_id: str, seg_index: int
    ) -> SegmentUpdateResponse:
        """Restore a single segment's output back to its original input text."""
        async with self.state_lock:
            job = self.repo.get_job(job_id)
            if job is None:
                raise JobNotFoundError(job_id)
            seg = self.repo.get_segment(job_id, seg_index)
            if seg is None:
                raise SegmentNotFoundError(f"{job_id}#{seg_index}")
            if not seg.input_text:
                raise SegmentActionConflictError("该分片原文已清空，无法还原")

            updated_job, updated_seg, assembled = self.repo.replace_segment_output(
                job_id=job_id,
                seg_index=seg_index,
                output_text=seg.input_text,
                generated_tokens=0,
                inference_ms=0,
                finish_reason="reverted",
                retry_count=seg.retry_count,
                warnings=[],
                completed_at=int(time.time()),
            )
            queue_len = len(self.repo.get_queued_jobs())
            self.event_hub.broadcast_locked(
                "job_updated",
                {
                    "job": updated_job.to_summary().model_dump(mode="json"),
                    "queue_len": queue_len,
                },
            )
            return SegmentUpdateResponse(
                ok=True,
                job_id=job_id,
                seg_index=seg_index,
                segment=updated_seg.to_detail(),
                output_text=assembled,
                output_chars=updated_job.output_chars,
                warnings_count=updated_job.warnings_count,
            )

    async def retry_segment(
        self,
        job_id: str,
        seg_index: int,
        *,
        mode: RewriteMode | None = None,
    ) -> SegmentUpdateResponse:
        """Locally re-rewrite a single segment and reassemble the job output."""
        async with self.state_lock:
            active = self.repo.get_active_job()
            if active is not None and active.status in (
                JobStatus.RUNNING,
                JobStatus.PAUSING,
            ):
                raise SegmentActionConflictError("当前有任务正在推理，请稍后再局部重改")

            job = self.repo.get_job(job_id)
            if job is None:
                raise JobNotFoundError(job_id)
            seg = self.repo.get_segment(job_id, seg_index)
            if seg is None:
                raise SegmentNotFoundError(f"{job_id}#{seg_index}")
            if not seg.input_text:
                raise SegmentActionConflictError("该分片原文已清空，无法局部重改")

            use_mode = mode if mode is not None else job.mode
            source_text = seg.input_text
            next_retry_count = seg.retry_count + 1

        # Stream a single segment outside state_lock so health/status stays responsive
        start_t = time.monotonic()
        chunks: list[str] = []
        finish_reason = "stop"
        generated_tokens = 0
        request = RewriteRequest(
            text=source_text,
            mode=use_mode,
            max_tokens=max(
                self.config.min_output_tokens,
                int(len(source_text) * self.config.output_ratio) + 64,
            ),
            job_id=job_id,
            seg_index=seg_index,
        )
        stream = self.engine.stream_rewrite(request)
        async for event in stream:
            if isinstance(event, StreamDeltaEvent):
                if event.delta:
                    chunks.append(event.delta)
            elif isinstance(event, StreamEndEvent):
                finish_reason = event.finish_reason
                generated_tokens = event.generated_tokens

        raw_out = "".join(chunks)
        trimmed = trim_segment_output(raw_out)
        if not trimmed:
            raise SegmentActionConflictError("局部重改返回为空，请重试")

        elapsed_ms = max(1, round((time.monotonic() - start_t) * 1000.0))
        warnings = detect_quality_warnings(source_text, trimmed)

        async with self.state_lock:
            updated_job, updated_seg, assembled = self.repo.replace_segment_output(
                job_id=job_id,
                seg_index=seg_index,
                output_text=trimmed,
                generated_tokens=generated_tokens,
                inference_ms=elapsed_ms,
                finish_reason=finish_reason,
                retry_count=next_retry_count,
                warnings=warnings,
                completed_at=int(time.time()),
            )
            queue_len = len(self.repo.get_queued_jobs())
            self.event_hub.broadcast_locked(
                "job_updated",
                {
                    "job": updated_job.to_summary().model_dump(mode="json"),
                    "queue_len": queue_len,
                },
            )
            return SegmentUpdateResponse(
                ok=True,
                job_id=job_id,
                seg_index=seg_index,
                segment=updated_seg.to_detail(),
                output_text=assembled,
                output_chars=updated_job.output_chars,
                warnings_count=updated_job.warnings_count,
            )

    async def get_stats(self) -> StatsResponse:
        async with self.state_lock:
            return self.repo.get_stats()

    # --- Public mutation & control APIs ---

    async def submit_job(
        self, text: str, mode: RewriteMode | None = None
    ) -> CreateJobResponse:
        if not text or not text.strip():
            raise EmptyTextError("文本不能为空")
        if len(text) > self.config.max_input_chars:
            raise TextTooLongError("文本超过单次最大长度限制")

        async with self.state_lock:
            if len(self.repo.get_queued_jobs()) >= self.config.max_pending_jobs:
                raise QueueFullError("任务队列已满，请稍后再试")
            locked_mode = mode if mode is not None else self.repo.get_default_mode()

        # Stage 1: heuristic segmentation validated with available counter (outside state_lock)
        plan = await self.budget_manager.segment_for_submit(text, mode=locked_mode)
        if not plan.drafts:
            raise EmptyTextError("文本不能为空")

        now_ts = int(time.time())
        async with self.state_lock:
            if len(self.repo.get_queued_jobs()) >= self.config.max_pending_jobs:
                raise QueueFullError("任务队列已满，请稍后再试")
            self._set_engine_state_locked(plan.status.engine_state)
            job_id = self.repo.next_job_id(now_ts)
            job = self.repo.create_job_with_segments(
                job_id=job_id,
                mode=locked_mode,
                budget_source=plan.budget_source,
                source_text=text,
                segments=[
                    (d.input_text, d.input_hash, d.separator_after) for d in plan.drafts
                ],
                created_at=now_ts,
            )
            queued = self.repo.get_queued_jobs()
            queue_pos = next(
                (i for i, q in enumerate(queued, start=1) if q.job_id == job.job_id),
                None,
            )
            summary = job.to_summary(queue_position=queue_pos)
            self.event_hub.broadcast_locked(
                "job_updated",
                {
                    "job": summary.model_dump(mode="json"),
                    "queue_len": len(queued),
                },
            )
            self._job_available.set()
            logger.info(
                "Job submitted job_id=%s mode=%s seg_total=%d budget_source=%s",
                job.job_id,
                job.mode.value,
                job.seg_total,
                job.budget_source.value,
            )
            return CreateJobResponse(
                **summary.model_dump(),
                budget_source=job.budget_source,
            )

    async def clear_history_texts(self) -> ClearHistoryTextsResponse:
        """Clear source & rewritten bodies ONLY for terminal jobs (spec.md Section 10)."""
        async with self.state_lock:
            cleared = self.repo.clear_finished_job_texts()
            logger.info("Cleared finished history texts cleared_jobs=%d", cleared)
        if cleared > 0:
            await self._run_passive_checkpoint()
        return ClearHistoryTextsResponse(ok=True, cleared_jobs=cleared)

    async def control_job(
        self, job_id: str, trigger: TransitionTrigger
    ) -> JobControlResponse:
        """Arbitrate a control command (`pause` / `resume` / `cancel`) for a specific job."""
        async with self.state_lock:
            res = self._arbitrate_locked(job_id=job_id, trigger=trigger)
            needs_checkpoint = res.changed and res.job.status in TERMINAL_STATUSES

        if needs_checkpoint:
            await self._run_passive_checkpoint()

        return JobControlResponse(
            ok=res.ok,
            job_id=res.job.job_id,
            status=res.job.status,
            control_version=res.job.control_version,
        )

    async def pause_job(self, job_id: str) -> JobControlResponse:
        return await self.control_job(job_id, TransitionTrigger.PAUSE)

    async def resume_job(self, job_id: str) -> JobControlResponse:
        return await self.control_job(job_id, TransitionTrigger.RESUME)

    async def cancel_job(self, job_id: str) -> JobControlResponse:
        return await self.control_job(job_id, TransitionTrigger.CANCEL)

    async def control_active_job(
        self, trigger: TransitionTrigger
    ) -> JobControlResponse | None:
        """Arbitrate a control command against the currently active job (for Display Terminal)."""
        async with self.state_lock:
            active = self.repo.get_active_job()
            if active is None:
                return None
            res = self._arbitrate_locked(job_id=active.job_id, trigger=trigger)
            needs_checkpoint = res.changed and res.job.status in TERMINAL_STATUSES

        if needs_checkpoint:
            await self._run_passive_checkpoint()

        return JobControlResponse(
            ok=res.ok,
            job_id=res.job.job_id,
            status=res.job.status,
            control_version=res.job.control_version,
        )

    def add_event_listener(self, listener: EventListener) -> None:
        self.event_hub.add_listener(listener)

    def remove_event_listener(self, listener: EventListener) -> None:
        self.event_hub.remove_listener(listener)

    async def get_display_snapshot(self) -> DisplaySnapshot:
        """Build an authoritative status-only snapshot for the Display Terminal (ADR-0003)."""
        async with self.state_lock:
            active = self.repo.get_active_job()
            queued = self.repo.get_queued_jobs()
            default_mode = self.repo.get_default_mode()
            stats = self.repo.get_stats()

            if active is not None:
                runtime = (
                    self._active_runtime
                    if self._active_runtime is not None
                    and self._active_runtime.job_id == active.job_id
                    else None
                )
                tok_est = (
                    runtime.tok_per_sec_est
                    if runtime is not None
                    and active.status in (JobStatus.RUNNING, JobStatus.PAUSING)
                    else 0.0
                )
                return DisplaySnapshot(
                    engine_state=self._engine_state,
                    node_ip=self._node_ip,
                    default_mode=default_mode,
                    state=active.status.value,
                    queue_len=len(queued),
                    seg_done=active.seg_done,
                    seg_total=active.seg_total,
                    progress_pct=compute_progress_pct(active.seg_done, active.seg_total),
                    tok_per_sec_est=tok_est,
                    job_mode=active.mode.value,
                    stats=stats,
                )

            if queued:
                head = queued[0]
                return DisplaySnapshot(
                    engine_state=self._engine_state,
                    node_ip=self._node_ip,
                    default_mode=default_mode,
                    state=JobStatus.QUEUED.value,
                    queue_len=len(queued),
                    seg_done=0,
                    seg_total=head.seg_total,
                    progress_pct=0,
                    tok_per_sec_est=0.0,
                    job_mode=head.mode.value,
                    stats=stats,
                )

            return DisplaySnapshot(
                engine_state=self._engine_state,
                node_ip=self._node_ip,
                default_mode=default_mode,
                state="idle",
                queue_len=0,
                seg_done=0,
                seg_total=0,
                progress_pct=0,
                tok_per_sec_est=0.0,
                job_mode="",
                stats=stats,
            )

    async def control_active_job_for_display(
        self, trigger: TransitionTrigger
    ) -> DisplayControlOutcome:
        """Arbitrate a Display Terminal `cmd` via the single-lock arbiter and return ack fields."""
        async with self.state_lock:
            default_mode = self.repo.get_default_mode()
            active = self.repo.get_active_job()
            if active is None:
                queued = self.repo.get_queued_jobs()
                if queued:
                    return DisplayControlOutcome(
                        ok=False,
                        state=JobStatus.QUEUED.value,
                        job_mode=queued[0].mode.value,
                        default_mode=default_mode,
                    )
                return DisplayControlOutcome(
                    ok=False,
                    state="idle",
                    job_mode="",
                    default_mode=default_mode,
                )
            res = self._arbitrate_locked(job_id=active.job_id, trigger=trigger)
            needs_checkpoint = res.changed and res.job.status in TERMINAL_STATUSES
            outcome = DisplayControlOutcome(
                ok=res.ok,
                state=res.job.status.value,
                job_mode=res.job.mode.value,
                default_mode=default_mode,
            )

        if needs_checkpoint:
            await self._run_passive_checkpoint()
        return outcome

    async def set_default_mode(
        self,
        mode: RewriteMode,
        *,
        source: ModeChangeSource = ModeChangeSource.WORKBENCH,
    ) -> SetModeResponse:
        """Persist `default_mode` and broadcast `mode_changed` without mutating existing jobs."""
        async with self.state_lock:
            self.repo.set_default_mode(mode)
            self.event_hub.broadcast_locked(
                "mode_changed",
                {
                    "default_mode": mode.value,
                    "source": source.value,
                },
            )
            logger.info(
                "Default mode updated default_mode=%s source=%s",
                mode.value,
                source.value,
            )
        return SetModeResponse(ok=True, default_mode=mode)

    async def update_device_status(
        self,
        *,
        engine_state: EngineState | None = None,
        display_connected: bool | None = None,
        display_transport: str | None = None,
        node_ip: str | None = None,
    ) -> None:
        """Update device/engine status under state_lock and broadcast `device_status`."""
        async with self.state_lock:
            changed = False
            if engine_state is not None and engine_state != self._engine_state:
                self._engine_state = engine_state
                changed = True
            if (
                display_connected is not None
                and display_connected != self._display_connected
            ):
                self._display_connected = display_connected
                changed = True
            if (
                display_transport is not None
                and display_transport != self._display_transport
            ):
                self._display_transport = display_transport
                changed = True
            if node_ip is not None and node_ip != self._node_ip:
                self._node_ip = node_ip
                changed = True

            if changed:
                self.event_hub.broadcast_locked(
                    "device_status",
                    {
                        "engine_state": self._engine_state.value,
                        "display_connected": self._display_connected,
                        "display_transport": self._display_transport,
                        "node_ip": self._node_ip,
                    },
                )

    # --- Snapshot builder (called under state_lock) ---

    def _build_snapshot_data_locked(self) -> SnapshotData:
        active_rec = self.repo.get_active_job()
        active_snap: ActiveJobSnapshot | None = None
        if active_rec is not None:
            assembled = self.repo.get_assembled_output(active_rec.job_id)
            runtime = (
                self._active_runtime
                if self._active_runtime is not None
                and self._active_runtime.job_id == active_rec.job_id
                else None
            )
            active_snap = ActiveJobSnapshot(
                **active_rec.to_summary(queue_position=None).model_dump(),
                budget_source=active_rec.budget_source,
                tok_per_sec_est=runtime.tok_per_sec_est if runtime else 0.0,
                output_text=assembled,
                current_segment_text=runtime.current_segment_text if runtime else "",
            )

        queued = self.repo.get_queued_jobs()
        recent = self.repo.get_recent_finished_jobs(limit=self.config.max_finished_jobs)
        return SnapshotData(
            engine_state=self._engine_state,
            display_connected=self._display_connected,
            display_transport=self._display_transport,
            node_ip=self._node_ip,
            default_mode=self.repo.get_default_mode(),
            active_job=active_snap,
            queue=[
                job.to_summary(queue_position=idx)
                for idx, job in enumerate(queued, start=1)
            ],
            recent_jobs=[job.to_summary() for job in recent],
            stats=self.repo.get_stats(),
        )

    # --- Single FIFO Worker ---

    async def _worker_loop(self) -> None:
        while not self._stopping:
            await self._job_available.wait()
            if self._stopping:
                break

            job_to_run: JobRecord | None = None
            async with self.state_lock:
                active = self.repo.get_active_job()
                if active is not None:
                    if active.status == JobStatus.RUNNING:
                        job_to_run = active
                    else:
                        # paused / pausing occupies queue head and blocks queued jobs
                        self._job_available.clear()
                        continue
                else:
                    queued = self.repo.get_queued_jobs()
                    if not queued:
                        self._job_available.clear()
                        continue
                    head = queued[0]
                    res = self._arbitrate_locked(
                        job_id=head.job_id,
                        trigger=TransitionTrigger.SCHEDULE,
                    )
                    if res.ok and res.job.status == JobStatus.RUNNING:
                        job_to_run = res.job

            if job_to_run is not None:
                await self._execute_job(job_to_run.job_id)

    async def _stream_segment(
        self,
        *,
        sub_plans: list[SubRequestPlan],
        mode: RewriteMode,
        job_id: str,
        seg_index: int,
    ) -> _StreamSegmentResult:
        """Run streaming inference for 1..N sub-requests strictly OUTSIDE `state_lock` with timeout & cancel cleanup."""
        seg_start_mono = time.monotonic()
        self._speed_tracker.start_segment(seg_start_mono)
        sub_outputs: list[tuple[str, str]] = []
        finish_reason = "stop"
        generated_tokens = 0
        aborted = False
        truncated_sub_indices: set[int] = set()

        for sub_idx, sub_plan in enumerate(sub_plans):
            if sub_idx > 0 and (
                self._active_runtime is None
                or self._active_runtime.job_id != job_id
            ):
                break

            sub_chunks: list[str] = []
            sub_finish_reason = "stop"
            sub_tokens = 0
            request = RewriteRequest(
                text=sub_plan.text,
                mode=mode,
                max_tokens=sub_plan.max_tokens,
                context_anchor=sub_plan.context_anchor,
                job_id=job_id,
                seg_index=seg_index,
            )

            stream = self.engine.stream_rewrite(request)
            aiter = stream.__aiter__()
            got_first_token = False
            first_token_deadline = time.monotonic() + self.config.first_token_timeout_s

            try:
                while True:
                    if not got_first_token:
                        timeout = max(0.0, first_token_deadline - time.monotonic())
                    else:
                        timeout = self.config.inter_token_timeout_s

                    try:
                        event = await asyncio.wait_for(
                            aiter.__anext__(), timeout=timeout
                        )
                    except StopAsyncIteration:
                        break
                    except TimeoutError as exc:
                        if not got_first_token:
                            raise FirstTokenTimeoutError(
                                f"推理首字超时（超过 {self.config.first_token_timeout_s:g} 秒未收到输出）"
                            ) from exc
                        raise InterTokenTimeoutError(
                            f"推理字间空闲超时（超过 {self.config.inter_token_timeout_s:g} 秒无新输出）"
                        ) from exc

                    if isinstance(event, StreamDeltaEvent):
                        if not event.delta:
                            continue
                        got_first_token = True
                        sub_chunks.append(event.delta)
                        self._speed_tracker.record_delta(
                            len(event.delta), timestamp=event.timestamp
                        )
                        tok_est = self._speed_tracker.estimate(event.timestamp)
                        async with self.state_lock:
                            if (
                                self._active_runtime is None
                                or self._active_runtime.job_id != job_id
                            ):
                                # Job was cancelled concurrently; stop emitting stale deltas
                                aborted = True
                                break
                            self._active_runtime.current_segment_text += event.delta
                            self._active_runtime.tok_per_sec_est = tok_est
                            self.event_hub.broadcast_locked(
                                "token_delta",
                                {
                                    "job_id": job_id,
                                    "seg_index": seg_index,
                                    "delta": event.delta,
                                    "tok_per_sec_est": tok_est,
                                },
                            )
                    elif isinstance(event, StreamEndEvent):
                        sub_finish_reason = event.finish_reason
                        sub_tokens = event.generated_tokens
            finally:
                aclose = getattr(stream, "aclose", None)
                if callable(aclose):
                    with contextlib.suppress(Exception):
                        await aclose()

            if aborted:
                break

            sub_outputs.append(
                (trim_segment_output("".join(sub_chunks)), sub_plan.separator_after)
            )
            generated_tokens += sub_tokens
            if sub_finish_reason == "length":
                finish_reason = "length"
                truncated_sub_indices.add(sub_idx)
            elif finish_reason != "length":
                finish_reason = sub_finish_reason

        return _StreamSegmentResult(
            output_text=reassemble_segments(sub_outputs),
            finish_reason=finish_reason,
            generated_tokens=generated_tokens,
            elapsed_s=time.monotonic() - seg_start_mono,
            truncated_sub_indices=truncated_sub_indices,
        )

    async def _rebudget_estimate_job_if_needed(self, job_id: str) -> None:
        """Stage 2a: re-segment `estimate` job with exact engine counting when seg_done==0."""
        async with self.state_lock:
            job = self.repo.get_job(job_id)
            if (
                job is None
                or job.status not in (JobStatus.RUNNING, JobStatus.PAUSING)
                or job.budget_source != BudgetSource.ESTIMATE
                or job.seg_done > 0
                or not job.source_text
            ):
                return
            source_text = job.source_text
            job_mode = job.mode

        rebudget = await self.budget_manager.resegment_for_execution(
            source_text, mode=job_mode
        )
        if rebudget is None or not rebudget.drafts:
            return

        async with self.state_lock:
            current = self.repo.get_job(job_id)
            if (
                current is None
                or current.status not in (JobStatus.RUNNING, JobStatus.PAUSING)
                or current.seg_done > 0
                or current.budget_source != BudgetSource.ESTIMATE
            ):
                return
            self._set_engine_state_locked(rebudget.status.engine_state)
            updated_job = self.repo.replace_pending_segments_for_rebudget(
                job_id=job_id,
                segments=[
                    (d.input_text, d.input_hash, d.separator_after)
                    for d in rebudget.drafts
                ],
                budget_source=rebudget.budget_source,
            )
            if updated_job is not None:
                queue_len = len(self.repo.get_queued_jobs())
                self.event_hub.broadcast_locked(
                    "job_updated",
                    {
                        "job": updated_job.to_summary().model_dump(mode="json"),
                        "queue_len": queue_len,
                    },
                )
                logger.info(
                    "Job re-budgeted job_id=%s seg_total=%d budget_source=%s",
                    job_id,
                    updated_job.seg_total,
                    updated_job.budget_source.value,
                )

    async def _execute_job(self, job_id: str) -> None:
        last_seen_version: int | None = None
        try:
            await self._rebudget_estimate_job_if_needed(job_id)

            while not self._stopping:
                # ------------------------------------------------------------------
                # Checkpoint 4 (启动下一分片前): re-read authoritative state & version
                # ------------------------------------------------------------------
                hash_failed = False
                settled_completed = False
                async with self.state_lock:
                    job = self.repo.get_job(job_id)
                    if job is None:
                        return
                    if (
                        last_seen_version is not None
                        and job.control_version != last_seen_version
                    ):
                        logger.debug(
                            "Worker observed control_version change before segment start "
                            "job_id=%s old=%d new=%d status=%s",
                            job_id,
                            last_seen_version,
                            job.control_version,
                            job.status.value,
                        )
                    last_seen_version = job.control_version

                    if job.status in TERMINAL_STATUSES or job.status in (
                        JobStatus.PAUSED,
                        JobStatus.QUEUED,
                    ):
                        return

                    pending = self.repo.get_pending_segments(job_id)

                    if job.status == JobStatus.PAUSING:
                        # No segment is in flight; settle directly at segment boundary
                        boundary_trigger = (
                            TransitionTrigger.SEGMENT_DONE_LAST
                            if not pending
                            else TransitionTrigger.SEGMENT_DONE_MORE
                        )
                        res = self._arbitrate_locked(
                            job_id=job_id, trigger=boundary_trigger
                        )
                        settled_completed = res.job.status == JobStatus.COMPLETED
                        if not settled_completed:
                            return
                    elif not pending:
                        res = self._arbitrate_locked(
                            job_id=job_id, trigger=TransitionTrigger.SEGMENT_DONE_LAST
                        )
                        settled_completed = res.job.status == JobStatus.COMPLETED
                        if not settled_completed:
                            return
                    else:
                        # Verify input_hash integrity of pending segments before inference
                        for p_seg in pending:
                            if (
                                p_seg.input_text is None
                                or compute_input_hash(p_seg.input_text)
                                != p_seg.input_hash
                            ):
                                self._arbitrate_locked(
                                    job_id=job_id,
                                    trigger=TransitionTrigger.FAIL,
                                    error=(
                                        f"文本分片 {p_seg.seg_index} 完整性校验失败"
                                        "（input_hash 不匹配）"
                                    ),
                                )
                                hash_failed = True
                                break

                        if not hash_failed:
                            seg = pending[0]
                            job_mode = job.mode
                            expected_version = job.control_version
                            prev_output = (
                                self.repo.get_previous_segment_output(
                                    job_id, seg.seg_index
                                )
                                if (
                                    self.config.context_anchor_enabled
                                    and seg.seg_index > 0
                                )
                                else None
                            )
                            if (
                                self._active_runtime is None
                                or self._active_runtime.job_id != job_id
                            ):
                                self._active_runtime = _ActiveRuntime(job_id=job_id)
                            self._active_runtime.current_segment_text = ""

                if hash_failed or settled_completed:
                    await self._run_passive_checkpoint()
                    return

                # Stage 2b: exact pre-request budget check & optional context anchor (outside state_lock)
                context_anchor = (
                    extract_context_anchor(
                        prev_output, max_chars=self.config.context_anchor_max_chars
                    )
                    if (self.config.context_anchor_enabled and prev_output)
                    else None
                )
                sub_plans = await self.budget_manager.plan_segment_subrequests(
                    text=seg.input_text or "",
                    mode=job_mode,
                    context_anchor=context_anchor,
                )
                if len(sub_plans) > 1:
                    logger.info(
                        "Segment split into sub-requests job_id=%s seg_index=%d sub_count=%d",
                        job_id,
                        seg.seg_index,
                        len(sub_plans),
                    )

                # Register cancellable stream task & run with at most 1 retry on empty/truncation
                retry_count = 0
                total_elapsed_s = 0.0
                trimmed_output = ""
                was_deduped = False
                stream_result: _StreamSegmentResult | None = None
                recheck_boundary = False
                retry_exhausted_error: str | None = None

                for attempt in range(2):
                    async with self.state_lock:
                        job_pre_stream = self.repo.get_job(job_id)
                        if (
                            job_pre_stream is None
                            or job_pre_stream.status in TERMINAL_STATUSES
                            or job_pre_stream.status
                            in (JobStatus.PAUSED, JobStatus.QUEUED)
                        ):
                            return
                        if attempt == 0 and job_pre_stream.status == JobStatus.PAUSING:
                            # Pause arrived while planning sub-requests before inference started
                            recheck_boundary = True
                            break

                        expected_version = job_pre_stream.control_version
                        last_seen_version = job_pre_stream.control_version
                        if (
                            self._active_runtime is None
                            or self._active_runtime.job_id != job_id
                        ):
                            self._active_runtime = _ActiveRuntime(job_id=job_id)
                        self._active_runtime.current_segment_text = ""
                        if attempt > 0:
                            self._active_runtime.tok_per_sec_est = 0.0
                            self.event_hub.broadcast_locked(
                                "token_delta",
                                {
                                    "job_id": job_id,
                                    "seg_index": seg.seg_index,
                                    "delta": "",
                                    "tok_per_sec_est": 0.0,
                                },
                            )

                        stream_task = asyncio.create_task(
                            self._stream_segment(
                                sub_plans=sub_plans,
                                mode=job_mode,
                                job_id=job_id,
                                seg_index=seg.seg_index,
                            ),
                            name=f"stream-{job_id}-{seg.seg_index}-a{attempt}",
                        )
                        self._active_stream_task = stream_task
                        self._active_stream_job_id = job_id

                    # Perform streaming inference strictly OUTSIDE state_lock
                    try:
                        stream_result = await stream_task
                    except asyncio.CancelledError:
                        if self._stopping:
                            raise
                        async with self.state_lock:
                            current_job = self.repo.get_job(job_id)
                        if (
                            current_job is None
                            or current_job.status == JobStatus.CANCELLED
                        ):
                            return
                        raise
                    finally:
                        if self._active_stream_task is stream_task:
                            self._active_stream_task = None
                            self._active_stream_job_id = None

                    total_elapsed_s += stream_result.elapsed_s

                    if self.after_stream_hook is not None:
                        await self.after_stream_hook(job_id, seg.seg_index)

                    # ------------------------------------------------------------------
                    # Checkpoint 1 (分片生成结束): check control_version & re-read state
                    # ------------------------------------------------------------------
                    async with self.state_lock:
                        job_after_gen = self.repo.get_job(job_id)
                        if job_after_gen is None:
                            return
                        if job_after_gen.control_version != expected_version:
                            if job_after_gen.status not in (
                                JobStatus.RUNNING,
                                JobStatus.PAUSING,
                            ):
                                if (
                                    self._active_runtime is not None
                                    and self._active_runtime.job_id == job_id
                                ):
                                    self._active_runtime = None
                                return
                            expected_version = job_after_gen.control_version
                        elif job_after_gen.status not in (
                            JobStatus.RUNNING,
                            JobStatus.PAUSING,
                        ):
                            return

                    trimmed_output = stream_result.output_text
                    was_deduped = False
                    if (
                        self.config.context_anchor_enabled
                        and seg.seg_index > 0
                        and (context_anchor or prev_output)
                    ):
                        trimmed_output, was_deduped = dedup_anchor_prefix(
                            trimmed_output,
                            anchor=context_anchor,
                            prev_output=prev_output,
                            min_overlap=self.config.context_anchor_dedup_min_chars,
                        )

                    is_truncated = stream_result.finish_reason == "length"
                    is_empty = not trimmed_output.strip()

                    if not is_truncated and not is_empty:
                        break

                    if attempt == 0:
                        retry_count = 1
                        reason = "length" if is_truncated else "empty_output"
                        logger.warning(
                            "Segment requires retry job_id=%s seg_index=%d reason=%s",
                            job_id,
                            seg.seg_index,
                            reason,
                        )
                        if is_truncated:
                            sub_plans = await self.budget_manager.plan_truncation_retry_subrequests(
                                mode=job_mode,
                                previous_plans=sub_plans,
                                truncated_sub_indices=stream_result.truncated_sub_indices,
                            )
                        continue

                    retry_exhausted_error = (
                        f"文本分片 {seg.seg_index} 重试后仍发生截断（finish_reason=length）"
                        if is_truncated
                        else f"文本分片 {seg.seg_index} 重试后仍输出为空"
                    )

                if recheck_boundary:
                    continue

                if retry_exhausted_error is not None:
                    needs_checkpoint = False
                    async with self.state_lock:
                        try:
                            res = self._arbitrate_locked(
                                job_id=job_id,
                                trigger=TransitionTrigger.FAIL,
                                error=retry_exhausted_error,
                            )
                            needs_checkpoint = res.changed
                        except JobNotFoundError:
                            pass
                    if needs_checkpoint:
                        await self._run_passive_checkpoint()
                    return

                assert stream_result is not None
                seg_inference_ms = max(1, round(total_elapsed_s * 1000))

                warnings: list[QualityWarning] = []
                if was_deduped:
                    warnings.append(
                        QualityWarning(
                            type=WarningType.DEDUP_PREFIX,
                            missing=[],
                            added=[],
                        )
                    )
                    logger.info(
                        "Context anchor prefix deduplicated job_id=%s seg_index=%d",
                        job_id,
                        seg.seg_index,
                    )

                # Non-blocking quality warnings (spec.md Section 8; NEVER trigger retries)
                warnings.extend(
                    detect_quality_warnings(seg.input_text or "", trimmed_output)
                )

                self._speed_tracker.record_segment_completed(
                    output_chars=len(trimmed_output),
                    generated_tokens=stream_result.generated_tokens,
                )

                # ------------------------------------------------------------------
                # Checkpoint 2 (分片落盘前) & Checkpoint 3 (状态迁移前)
                # ------------------------------------------------------------------
                job_finished = False
                job_paused = False
                warnings_payload = [w.model_dump(mode="json") for w in warnings]
                async with self.state_lock:
                    job_before_commit = self.repo.get_job(job_id)
                    if job_before_commit is None:
                        return
                    if job_before_commit.control_version != expected_version:
                        if job_before_commit.status not in (
                            JobStatus.RUNNING,
                            JobStatus.PAUSING,
                        ):
                            if (
                                self._active_runtime is not None
                                and self._active_runtime.job_id == job_id
                            ):
                                self._active_runtime = None
                            return
                        expected_version = job_before_commit.control_version
                    elif job_before_commit.status not in (
                        JobStatus.RUNNING,
                        JobStatus.PAUSING,
                    ):
                        return

                    # Checkpoint 3: validate transition via pure arbitrator before commit
                    pre_decision = arbitrate_segment_completion(
                        job_before_commit.status,
                        job_before_commit.seg_done + 1,
                        job_before_commit.seg_total,
                    )
                    if not pre_decision.ok:
                        return

                    commit_res = self.repo.commit_segment(
                        job_id=job_id,
                        seg_index=seg.seg_index,
                        output_text=trimmed_output,
                        generated_tokens=stream_result.generated_tokens,
                        inference_ms=seg_inference_ms,
                        finish_reason=stream_result.finish_reason,
                        retry_count=retry_count,
                        warnings=warnings,
                        completed_at=int(time.time()),
                        arbitrate_fn=lambda st, done, total: arbitrate_segment_completion(
                            st, done, total
                        ).next_status,
                    )
                    if commit_res.discarded:
                        return

                    if (
                        self._active_runtime is not None
                        and self._active_runtime.job_id == job_id
                    ):
                        self._active_runtime.current_segment_text = ""

                    last_seen_version = commit_res.job.control_version

                    if not commit_res.already_done:
                        updated = commit_res.job
                        self.event_hub.broadcast_locked(
                            "segment_done",
                            {
                                "job_id": job_id,
                                "seg_index": seg.seg_index,
                                "seg_done": updated.seg_done,
                                "seg_total": updated.seg_total,
                                "progress_pct": compute_progress_pct(
                                    updated.seg_done, updated.seg_total
                                ),
                                "generated_tokens": stream_result.generated_tokens,
                                "retry_count": retry_count,
                                "warnings": warnings_payload,
                                "output_text": commit_res.output_text,
                            },
                        )

                        if commit_res.status_changed:
                            queue_len = len(self.repo.get_queued_jobs())
                            if updated.status == JobStatus.COMPLETED:
                                self._active_runtime = None
                                job_finished = True
                            elif updated.status == JobStatus.PAUSED:
                                if (
                                    self._active_runtime is not None
                                    and self._active_runtime.job_id == job_id
                                ):
                                    self._active_runtime.current_segment_text = ""
                                    self._active_runtime.tok_per_sec_est = 0.0
                                job_paused = True

                            self.event_hub.broadcast_locked(
                                "job_updated",
                                {
                                    "job": updated.to_summary().model_dump(mode="json"),
                                    "queue_len": queue_len,
                                },
                            )
                            if commit_res.stats is not None:
                                self.event_hub.broadcast_locked(
                                    "stats_updated",
                                    {
                                        "stats": commit_res.stats.model_dump(
                                            mode="json"
                                        )
                                    },
                                )
                            if updated.status == JobStatus.COMPLETED:
                                self._prune_history_locked()
                        logger.info(
                            "Segment done job_id=%s seg_index=%d seg_done=%d/%d tokens=%d ms=%d retry_count=%d warnings=%d status=%s control_version=%d",
                            job_id,
                            seg.seg_index,
                            updated.seg_done,
                            updated.seg_total,
                            stream_result.generated_tokens,
                            seg_inference_ms,
                            retry_count,
                            len(warnings),
                            updated.status.value,
                            updated.control_version,
                        )

                if job_finished:
                    await self._run_passive_checkpoint()
                    self._job_available.set()
                    return

                if job_paused:
                    return

        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Job failed job_id=%s err_type=%s",
                job_id,
                type(exc).__name__,
            )
            error_msg = (
                str(exc)
                if isinstance(exc, (FirstTokenTimeoutError, InterTokenTimeoutError))
                else f"推理失败（{type(exc).__name__}）"
            )
            needs_checkpoint = False
            async with self.state_lock:
                try:
                    res = self._arbitrate_locked(
                        job_id=job_id,
                        trigger=TransitionTrigger.FAIL,
                        error=error_msg,
                    )
                    needs_checkpoint = res.changed
                except JobNotFoundError:
                    pass
            if needs_checkpoint:
                await self._run_passive_checkpoint()

    # --- Periodic & end-of-job WAL checkpoint ---

    async def _run_passive_checkpoint(self) -> None:
        async with self.state_lock:
            self.repo.checkpoint_passive()
            self.checkpoint_count += 1

    async def _checkpoint_loop(self) -> None:
        interval = max(0.01, self.config.checkpoint_interval_s)
        while not self._stopping:
            await asyncio.sleep(interval)
            if self._stopping:
                break
            try:
                await self._run_passive_checkpoint()
            except Exception:
                logger.exception("Periodic wal_checkpoint(PASSIVE) failed")

    # --- Periodic engine /health polling (spec.md Section 2 & 12) ---

    async def _poll_engine_health_once(self) -> None:
        try:
            new_state = await self.engine.check_health()
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Engine health poll error; mapping to error state err=%s",
                type(exc).__name__,
            )
            new_state = EngineState.ERROR

        prev_state = self._engine_state
        if new_state == EngineState.READY and prev_state != EngineState.READY:
            # Engine recovered to READY -> re-read /props for real n_ctx
            status = await self.budget_manager.refresh_status()
            new_state = status.engine_state
            logger.info(
                "Engine recovered to ready; refreshed context n_ctx=%d effective=%d warnings=%d",
                status.n_ctx,
                status.effective_context_tokens,
                len(status.warnings),
            )
        elif new_state != prev_state:
            self.budget_manager.update_engine_state(new_state)

        if new_state != prev_state:
            await self.update_device_status(engine_state=new_state)

    async def _engine_health_poll_loop(self) -> None:
        interval = max(0.01, self.config.engine_health_poll_interval_s)
        while not self._stopping:
            await asyncio.sleep(interval)
            if self._stopping:
                break
            try:
                await self._poll_engine_health_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Periodic engine health poll failed")
