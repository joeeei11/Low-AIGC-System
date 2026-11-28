from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from app.models import TERMINAL_STATUSES, JobStatus


class TransitionTrigger(str, Enum):
    """All authoritative triggers accepted by the single-lock job state arbitrator."""

    PAUSE = "pause"
    RESUME = "resume"
    CANCEL = "cancel"
    SCHEDULE = "schedule"
    SEGMENT_DONE_MORE = "segment_done_more"
    SEGMENT_DONE_LAST = "segment_done_last"
    FAIL = "fail"
    STARTUP_RECOVER = "startup_recover"


@dataclass(frozen=True, slots=True)
class TransitionDecision:
    """Pure outcome of evaluating `(current_status, trigger)` against the state table."""

    ok: bool
    current_status: JobStatus
    next_status: JobStatus
    changed: bool
    abort_stream: bool = False
    should_wake_worker: bool = False


# Explicit transition table mirroring spec.md Section 4.
# Tuple format: (ok, next_status, abort_stream, should_wake_worker)
_TRANSITION_TABLE: dict[
    tuple[JobStatus, TransitionTrigger], tuple[bool, JobStatus, bool, bool]
] = {
    # --- queued ---
    (JobStatus.QUEUED, TransitionTrigger.SCHEDULE): (
        True,
        JobStatus.RUNNING,
        False,
        False,
    ),
    (JobStatus.QUEUED, TransitionTrigger.CANCEL): (
        True,
        JobStatus.CANCELLED,
        False,
        False,
    ),
    (JobStatus.QUEUED, TransitionTrigger.PAUSE): (
        False,
        JobStatus.QUEUED,
        False,
        False,
    ),
    (JobStatus.QUEUED, TransitionTrigger.RESUME): (
        False,
        JobStatus.QUEUED,
        False,
        False,
    ),
    # --- running ---
    (JobStatus.RUNNING, TransitionTrigger.PAUSE): (
        True,
        JobStatus.PAUSING,
        False,
        False,
    ),
    (JobStatus.RUNNING, TransitionTrigger.RESUME): (
        True,
        JobStatus.RUNNING,
        False,
        False,
    ),
    (JobStatus.RUNNING, TransitionTrigger.CANCEL): (
        True,
        JobStatus.CANCELLED,
        True,
        True,
    ),
    (JobStatus.RUNNING, TransitionTrigger.SEGMENT_DONE_MORE): (
        True,
        JobStatus.RUNNING,
        False,
        False,
    ),
    (JobStatus.RUNNING, TransitionTrigger.SEGMENT_DONE_LAST): (
        True,
        JobStatus.COMPLETED,
        False,
        True,
    ),
    (JobStatus.RUNNING, TransitionTrigger.FAIL): (
        True,
        JobStatus.FAILED,
        False,
        True,
    ),
    (JobStatus.RUNNING, TransitionTrigger.STARTUP_RECOVER): (
        True,
        JobStatus.PAUSED,
        False,
        False,
    ),
    # --- pausing ---
    (JobStatus.PAUSING, TransitionTrigger.PAUSE): (
        True,
        JobStatus.PAUSING,
        False,
        False,
    ),
    (JobStatus.PAUSING, TransitionTrigger.RESUME): (
        True,
        JobStatus.RUNNING,
        False,
        False,
    ),
    (JobStatus.PAUSING, TransitionTrigger.CANCEL): (
        True,
        JobStatus.CANCELLED,
        True,
        True,
    ),
    (JobStatus.PAUSING, TransitionTrigger.SEGMENT_DONE_MORE): (
        True,
        JobStatus.PAUSED,
        False,
        False,
    ),
    # Completion takes strict priority over pending pause (spec.md Section 4)
    (JobStatus.PAUSING, TransitionTrigger.SEGMENT_DONE_LAST): (
        True,
        JobStatus.COMPLETED,
        False,
        True,
    ),
    (JobStatus.PAUSING, TransitionTrigger.FAIL): (
        True,
        JobStatus.FAILED,
        False,
        True,
    ),
    (JobStatus.PAUSING, TransitionTrigger.STARTUP_RECOVER): (
        True,
        JobStatus.PAUSED,
        False,
        False,
    ),
    # --- paused ---
    (JobStatus.PAUSED, TransitionTrigger.PAUSE): (
        True,
        JobStatus.PAUSED,
        False,
        False,
    ),
    (JobStatus.PAUSED, TransitionTrigger.RESUME): (
        True,
        JobStatus.RUNNING,
        False,
        True,
    ),
    (JobStatus.PAUSED, TransitionTrigger.CANCEL): (
        True,
        JobStatus.CANCELLED,
        False,
        True,
    ),
}


def arbitrate_transition(
    current_status: JobStatus, trigger: TransitionTrigger
) -> TransitionDecision:
    """Evaluate a job state transition strictly according to spec.md Section 4.

    Priority invariants:
      - Terminal states (`completed`, `cancelled`, `failed`) are strictly immutable.
      - `cancel` overrides `running`/`pausing` and signals immediate stream abort.
      - Final segment completion overrides `pausing` and transitions directly to `completed`.
      - Repeated commands on non-terminal states are idempotent (`ok=True, changed=False`).
    """
    if current_status in TERMINAL_STATUSES:
        return TransitionDecision(
            ok=False,
            current_status=current_status,
            next_status=current_status,
            changed=False,
            abort_stream=False,
            should_wake_worker=False,
        )

    entry = _TRANSITION_TABLE.get((current_status, trigger))
    if entry is None:
        return TransitionDecision(
            ok=False,
            current_status=current_status,
            next_status=current_status,
            changed=False,
            abort_stream=False,
            should_wake_worker=False,
        )

    ok, next_status, abort_stream, should_wake_worker = entry
    return TransitionDecision(
        ok=ok,
        current_status=current_status,
        next_status=next_status,
        changed=(ok and next_status != current_status),
        abort_stream=abort_stream,
        should_wake_worker=should_wake_worker,
    )


def segment_completion_trigger(seg_done: int, seg_total: int) -> TransitionTrigger:
    """Select the appropriate segment completion trigger based on remaining segments."""
    if seg_done >= seg_total:
        return TransitionTrigger.SEGMENT_DONE_LAST
    return TransitionTrigger.SEGMENT_DONE_MORE


def arbitrate_segment_completion(
    current_status: JobStatus, seg_done: int, seg_total: int
) -> TransitionDecision:
    """Arbitrate the status outcome when a segment completes."""
    trigger = segment_completion_trigger(seg_done, seg_total)
    return arbitrate_transition(current_status, trigger)
