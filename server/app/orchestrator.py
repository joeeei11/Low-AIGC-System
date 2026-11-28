from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.budget import (
    ContextBudgetManager,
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
    ActiveJobSnapshot,
    BudgetSource,
    CreateJobResponse,
    EngineState,
    HealthResponse,
    JobDetail,
    JobsListResponse,
    JobStatus,
    QualityWarning,
    RewriteMode,
    SnapshotData,
    SnapshotResponse,
    StatsResponse,
    WarningType,
)
from app.segmenter import reassemble_segments, trim_segment_output
from app.ws import EventHub

logger = logging.getLogger(__name__)


class EmptyTextError(ValueError):
    pass


class TextTooLongError(ValueError):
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

    def record_segment_completed(self, *, output_chars: int, generated_tokens: int) -> None:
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
    ) -> None:
        self.config = config
        self.repo = repo
        self.engine = engine
        self.event_hub = event_hub or EventHub()
        self.budget_manager = budget_manager or ContextBudgetManager(
            engine=engine, config=config
        )
        self.state_lock = asyncio.Lock()

        self._speed_tracker = SpeedTracker(
            window_s=config.speed_window_s,
            cold_start_ratio=config.cold_start_tok_per_char,
        )
        self._active_runtime: _ActiveRuntime | None = None
        self._engine_state: EngineState = EngineState.READY
        self._display_connected: bool = config.display_connected
        self._display_transport: str = config.display_transport
        self._node_ip: str = config.node_ip

        self._job_available = asyncio.Event()
        self._worker_task: asyncio.Task[None] | None = None
        self._checkpoint_task: asyncio.Task[None] | None = None
        self._stopping = False
        self.checkpoint_count: int = 0

    async def start(self) -> None:
        self.repo.initialize()
        status = await self.budget_manager.refresh_status()
        self._engine_state = status.engine_state
        self._stopping = False

        if self.repo.get_queued_jobs():
            self._job_available.set()

        self._worker_task = asyncio.create_task(
            self._worker_loop(), name="rewriter-fifo-worker"
        )
        self._checkpoint_task = asyncio.create_task(
            self._checkpoint_loop(), name="sqlite-wal-checkpoint"
        )

    async def stop(self) -> None:
        self._stopping = True
        self._job_available.set()

        async with self.state_lock:
            self.event_hub.close_all_locked()

        tasks = [t for t in (self._worker_task, self._checkpoint_task) if t is not None]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

        await self.engine.close()
        self.repo.close()

    # --- Public query APIs ---

    async def get_health(self) -> HealthResponse:
        status = await self.budget_manager.refresh_status()
        async with self.state_lock:
            self._engine_state = status.engine_state
            return HealthResponse(
                ok=True,
                boot_id=self.event_hub.boot_id,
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

    async def get_stats(self) -> StatsResponse:
        async with self.state_lock:
            return self.repo.get_stats()

    # --- Public mutation APIs ---

    async def submit_job(
        self, text: str, mode: RewriteMode | None = None
    ) -> CreateJobResponse:
        if not text or not text.strip():
            raise EmptyTextError("文本不能为空")
        if len(text) > self.config.max_input_chars:
            raise TextTooLongError("文本超过单次最大长度限制")

        if mode is not None:
            locked_mode = mode
        else:
            async with self.state_lock:
                locked_mode = self.repo.get_default_mode()

        # Stage 1: heuristic segmentation validated with available counter (outside state_lock)
        plan = await self.budget_manager.segment_for_submit(text, mode=locked_mode)
        if not plan.drafts:
            raise EmptyTextError("文本不能为空")

        now_ts = int(time.time())
        async with self.state_lock:
            self._engine_state = plan.status.engine_state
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
                    job_to_run = self.repo.transition_job_status(
                        job_id=head.job_id,
                        new_status=JobStatus.RUNNING,
                        started_at=int(time.time()),
                    )
                    self._speed_tracker.reset_window()
                    self._active_runtime = _ActiveRuntime(job_id=job_to_run.job_id)
                    remaining_queue_len = max(0, len(queued) - 1)
                    self.event_hub.broadcast_locked(
                        "job_updated",
                        {
                            "job": job_to_run.to_summary().model_dump(mode="json"),
                            "queue_len": remaining_queue_len,
                        },
                    )

            if job_to_run is not None:
                await self._execute_job(job_to_run.job_id)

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
        try:
            await self._rebudget_estimate_job_if_needed(job_id)

            while not self._stopping:
                async with self.state_lock:
                    job = self.repo.get_job(job_id)
                    if job is None or job.status not in (
                        JobStatus.RUNNING,
                        JobStatus.PAUSING,
                    ):
                        return
                    pending = self.repo.get_pending_segments(job_id)
                    if not pending:
                        return
                    seg = pending[0]
                    job_mode = job.mode
                    prev_output = (
                        self.repo.get_previous_segment_output(job_id, seg.seg_index)
                        if (self.config.context_anchor_enabled and seg.seg_index > 0)
                        else None
                    )
                    if self._active_runtime is None or self._active_runtime.job_id != job_id:
                        self._active_runtime = _ActiveRuntime(job_id=job_id)
                    self._active_runtime.current_segment_text = ""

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

                # Perform streaming inference strictly OUTSIDE state_lock
                seg_start_mono = time.monotonic()
                self._speed_tracker.start_segment(seg_start_mono)
                sub_outputs: list[tuple[str, str]] = []
                finish_reason = "stop"
                generated_tokens = 0

                for sub_plan in sub_plans:
                    sub_chunks: list[str] = []
                    sub_finish_reason = "stop"
                    sub_tokens = 0
                    request = RewriteRequest(
                        text=sub_plan.text,
                        mode=job_mode,
                        max_tokens=sub_plan.max_tokens,
                        context_anchor=sub_plan.context_anchor,
                        job_id=job_id,
                        seg_index=seg.seg_index,
                    )

                    async for event in self.engine.stream_rewrite(request):
                        if isinstance(event, StreamDeltaEvent):
                            sub_chunks.append(event.delta)
                            self._speed_tracker.record_delta(
                                len(event.delta), timestamp=event.timestamp
                            )
                            tok_est = self._speed_tracker.estimate(event.timestamp)
                            async with self.state_lock:
                                if (
                                    self._active_runtime is not None
                                    and self._active_runtime.job_id == job_id
                                ):
                                    self._active_runtime.current_segment_text += (
                                        event.delta
                                    )
                                    self._active_runtime.tok_per_sec_est = tok_est
                                self.event_hub.broadcast_locked(
                                    "token_delta",
                                    {
                                        "job_id": job_id,
                                        "seg_index": seg.seg_index,
                                        "delta": event.delta,
                                        "tok_per_sec_est": tok_est,
                                    },
                                )
                        elif isinstance(event, StreamEndEvent):
                            sub_finish_reason = event.finish_reason
                            sub_tokens = event.generated_tokens

                    sub_outputs.append(
                        (trim_segment_output("".join(sub_chunks)), sub_plan.separator_after)
                    )
                    generated_tokens += sub_tokens
                    if sub_finish_reason == "length":
                        finish_reason = "length"
                    elif finish_reason != "length":
                        finish_reason = sub_finish_reason

                elapsed_s = time.monotonic() - seg_start_mono
                seg_inference_ms = max(1, round(elapsed_s * 1000))
                trimmed_output = reassemble_segments(sub_outputs)

                warnings: list[QualityWarning] = []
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

                self._speed_tracker.record_segment_completed(
                    output_chars=len(trimmed_output),
                    generated_tokens=generated_tokens,
                )

                job_finished = False
                warnings_payload = [w.model_dump(mode="json") for w in warnings]
                async with self.state_lock:
                    commit_res = self.repo.commit_segment(
                        job_id=job_id,
                        seg_index=seg.seg_index,
                        output_text=trimmed_output,
                        generated_tokens=generated_tokens,
                        inference_ms=seg_inference_ms,
                        finish_reason=finish_reason,
                        retry_count=0,
                        warnings=warnings,
                        completed_at=int(time.time()),
                    )
                    if (
                        self._active_runtime is not None
                        and self._active_runtime.job_id == job_id
                    ):
                        self._active_runtime.current_segment_text = ""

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
                                "generated_tokens": generated_tokens,
                                "retry_count": 0,
                                "warnings": warnings_payload,
                                "output_text": commit_res.output_text,
                            },
                        )

                        if commit_res.status_changed:
                            queue_len = len(self.repo.get_queued_jobs())
                            if updated.status == JobStatus.COMPLETED:
                                self._active_runtime = None
                                job_finished = True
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
                        logger.info(
                            "Segment done job_id=%s seg_index=%d seg_done=%d/%d tokens=%d ms=%d status=%s",
                            job_id,
                            seg.seg_index,
                            updated.seg_done,
                            updated.seg_total,
                            generated_tokens,
                            seg_inference_ms,
                            updated.status.value,
                        )

                if job_finished:
                    await self._run_passive_checkpoint()
                    self._job_available.set()
                    return

        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Job failed job_id=%s err=%s", job_id, type(exc).__name__)
            async with self.state_lock:
                failed_job = self.repo.transition_job_status(
                    job_id=job_id,
                    new_status=JobStatus.FAILED,
                    finished_at=int(time.time()),
                    error=f"{type(exc).__name__}: {exc}",
                )
                self._active_runtime = None
                queue_len = len(self.repo.get_queued_jobs())
                self.event_hub.broadcast_locked(
                    "job_updated",
                    {
                        "job": failed_job.to_summary().model_dump(mode="json"),
                        "queue_len": queue_len,
                    },
                )
            await self._run_passive_checkpoint()
            self._job_available.set()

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
