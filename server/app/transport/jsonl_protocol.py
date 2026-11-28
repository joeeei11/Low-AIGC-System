from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Any

from app.models import EngineState, RewriteMode

PROTOCOL_VERSION = 1
MAX_FRAME_BYTES = 512
UART_RX_LINE_MAX = 1024

VALID_FRAME_TYPES: frozenset[str] = frozenset(
    {"heartbeat", "job_state", "stats", "ack", "ping", "cmd"}
)
VALID_DISPLAY_STATES: frozenset[str] = frozenset(
    {
        "idle",
        "queued",
        "running",
        "pausing",
        "paused",
        "completed",
        "cancelled",
        "failed",
    }
)
VALID_ENGINE_STATES: frozenset[str] = frozenset({e.value for e in EngineState})
VALID_MODES: frozenset[str] = frozenset({m.value for m in RewriteMode})
VALID_ACTIONS: frozenset[str] = frozenset({"pause", "resume", "cancel", "set_mode"})


@dataclass(frozen=True, slots=True)
class PingFrame:
    fw: str


@dataclass(frozen=True, slots=True)
class CmdFrame:
    cmd_id: int
    action: str
    mode: RewriteMode | None = None


@dataclass(frozen=True, slots=True)
class HeartbeatFrame:
    engine_state: EngineState
    transport: str
    node_ip: str
    default_mode: RewriteMode


@dataclass(frozen=True, slots=True)
class JobStateFrame:
    state: str
    queue_len: int
    seg_done: int
    seg_total: int
    progress_pct: int
    tok_per_sec_est: float
    job_mode: str
    default_mode: RewriteMode


@dataclass(frozen=True, slots=True)
class StatsFrame:
    total_jobs: int
    total_chars: int
    avg_tok_per_sec: float
    last_duration_s: float


@dataclass(frozen=True, slots=True)
class AckFrame:
    cmd_id: int
    ok: bool
    state: str
    job_mode: str
    default_mode: RewriteMode


DisplayFrame = (
    PingFrame | CmdFrame | HeartbeatFrame | JobStateFrame | StatsFrame | AckFrame
)


def _is_strict_int(val: Any) -> bool:
    return type(val) is int


def _is_non_neg_int(val: Any) -> bool:
    return type(val) is int and val >= 0


def _is_positive_int(val: Any) -> bool:
    return type(val) is int and val >= 1


def _is_non_neg_number(val: Any) -> bool:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return False
    return math.isfinite(val) and val >= 0.0


def _normalize_number(value: float) -> int | float:
    val = float(value)
    if not math.isfinite(val) or val <= 0.0:
        return 0
    rounded = round(val, 2)
    return 0 if rounded == 0.0 else rounded


def _encode_compact_line(payload: dict[str, Any]) -> bytes:
    """Serialize compact UTF-8 JSON line (`\n`-terminated, strictly <= 512 bytes)."""
    raw = (
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
    ).encode("utf-8")
    if len(raw) > MAX_FRAME_BYTES:
        raise ValueError(
            f"Encoded display frame exceeds {MAX_FRAME_BYTES} bytes: {len(raw)}"
        )
    return raw


# ---------------------------------------------------------------------------
# Downlink encoders (Inference Node -> Display Terminal, ADR-0003: status only)
# ---------------------------------------------------------------------------


def encode_heartbeat(
    *,
    engine_state: EngineState | str,
    transport: str,
    node_ip: str,
    default_mode: RewriteMode | str,
) -> bytes:
    eng = engine_state.value if isinstance(engine_state, EngineState) else engine_state
    mode = default_mode.value if isinstance(default_mode, RewriteMode) else default_mode
    if eng not in VALID_ENGINE_STATES:
        raise ValueError(f"Invalid engine_state: {eng!r}")
    if mode not in VALID_MODES:
        raise ValueError(f"Invalid default_mode: {mode!r}")
    if not transport:
        raise ValueError("transport must be non-empty")
    return _encode_compact_line(
        {
            "v": PROTOCOL_VERSION,
            "type": "heartbeat",
            "engine_state": eng,
            "transport": transport,
            "node_ip": node_ip,
            "default_mode": mode,
        }
    )


def encode_job_state(
    *,
    state: str,
    queue_len: int,
    seg_done: int,
    seg_total: int,
    progress_pct: int,
    tok_per_sec_est: float,
    job_mode: RewriteMode | str,
    default_mode: RewriteMode | str,
) -> bytes:
    if state not in VALID_DISPLAY_STATES:
        raise ValueError(f"Invalid display job state: {state!r}")
    jmode = job_mode.value if isinstance(job_mode, RewriteMode) else job_mode
    if jmode != "" and jmode not in VALID_MODES:
        raise ValueError(f"Invalid job_mode: {jmode!r}")
    dmode = default_mode.value if isinstance(default_mode, RewriteMode) else default_mode
    if dmode not in VALID_MODES:
        raise ValueError(f"Invalid default_mode: {dmode!r}")
    return _encode_compact_line(
        {
            "v": PROTOCOL_VERSION,
            "type": "job_state",
            "state": state,
            "queue_len": max(0, int(queue_len)),
            "seg_done": max(0, int(seg_done)),
            "seg_total": max(0, int(seg_total)),
            "progress_pct": max(0, min(100, int(progress_pct))),
            "tok_per_sec_est": _normalize_number(tok_per_sec_est),
            "job_mode": jmode,
            "default_mode": dmode,
        }
    )


def encode_stats(
    *,
    total_jobs: int,
    total_chars: int,
    avg_tok_per_sec: float,
    last_duration_s: float,
) -> bytes:
    return _encode_compact_line(
        {
            "v": PROTOCOL_VERSION,
            "type": "stats",
            "total_jobs": max(0, int(total_jobs)),
            "total_chars": max(0, int(total_chars)),
            "avg_tok_per_sec": _normalize_number(avg_tok_per_sec),
            "last_duration_s": _normalize_number(last_duration_s),
        }
    )


def encode_ack(
    *,
    cmd_id: int,
    ok: bool,
    state: str,
    job_mode: RewriteMode | str,
    default_mode: RewriteMode | str,
) -> bytes:
    if not _is_positive_int(cmd_id):
        raise ValueError(f"Invalid cmd_id: {cmd_id!r}")
    if state not in VALID_DISPLAY_STATES:
        raise ValueError(f"Invalid ack state: {state!r}")
    jmode = job_mode.value if isinstance(job_mode, RewriteMode) else job_mode
    if jmode != "" and jmode not in VALID_MODES:
        raise ValueError(f"Invalid job_mode: {jmode!r}")
    dmode = default_mode.value if isinstance(default_mode, RewriteMode) else default_mode
    if dmode not in VALID_MODES:
        raise ValueError(f"Invalid default_mode: {dmode!r}")
    return _encode_compact_line(
        {
            "v": PROTOCOL_VERSION,
            "type": "ack",
            "cmd_id": cmd_id,
            "ok": bool(ok),
            "state": state,
            "job_mode": jmode,
            "default_mode": dmode,
        }
    )


# ---------------------------------------------------------------------------
# Decoder & incremental line framer (protocol/display-jsonl-v1.md §0.1)
# ---------------------------------------------------------------------------


def decode_frame(line: str) -> DisplayFrame | None:
    """Strictly parse and validate a single JSON-Lines frame.

    Enforces every filtering/drop rule in `protocol/display-jsonl-v1.md` §0.1:
      - Never raises on malformed, noisy, unknown, or out-of-enum input; returns None.
    """
    if "\x00" in line:
        return None
    stripped = line.strip()
    if len(stripped) < 2 or not (stripped.startswith("{") and stripped.endswith("}")):
        return None

    try:
        obj = json.loads(stripped)
    except (ValueError, TypeError):
        return None

    if not isinstance(obj, dict):
        return None

    # Common header validation: exact int v == 1 and string type in allowed set
    if not _is_strict_int(obj.get("v")) or obj.get("v") != PROTOCOL_VERSION:
        return None
    frame_type = obj.get("type")
    if not isinstance(frame_type, str) or frame_type not in VALID_FRAME_TYPES:
        return None

    # Validate any shared enum fields whenever present (§0.1 rule 4)
    if "action" in obj and (
        not isinstance(obj["action"], str) or obj["action"] not in VALID_ACTIONS
    ):
        return None
    if "mode" in obj and (
        not isinstance(obj["mode"], str) or obj["mode"] not in VALID_MODES
    ):
        return None
    if "state" in obj and (
        not isinstance(obj["state"], str) or obj["state"] not in VALID_DISPLAY_STATES
    ):
        return None
    if "engine_state" in obj and (
        not isinstance(obj["engine_state"], str)
        or obj["engine_state"] not in VALID_ENGINE_STATES
    ):
        return None

    if frame_type == "ping":
        fw = obj.get("fw")
        if not isinstance(fw, str) or not fw:
            return None
        return PingFrame(fw=fw)

    if frame_type == "cmd":
        cmd_id = obj.get("cmd_id")
        action = obj.get("action")
        if not _is_positive_int(cmd_id):
            return None
        if not isinstance(action, str) or action not in VALID_ACTIONS:
            return None
        mode_val: RewriteMode | None = None
        if action == "set_mode":
            raw_mode = obj.get("mode")
            if not isinstance(raw_mode, str) or raw_mode not in VALID_MODES:
                return None
            mode_val = RewriteMode(raw_mode)
        elif "mode" in obj:
            raw_mode = obj["mode"]
            if not isinstance(raw_mode, str) or raw_mode not in VALID_MODES:
                return None
            mode_val = RewriteMode(raw_mode)
        return CmdFrame(cmd_id=cmd_id, action=action, mode=mode_val)

    if frame_type == "heartbeat":
        engine_state = obj.get("engine_state")
        transport = obj.get("transport")
        node_ip = obj.get("node_ip")
        default_mode = obj.get("default_mode")
        if (
            not isinstance(engine_state, str)
            or engine_state not in VALID_ENGINE_STATES
            or not isinstance(transport, str)
            or not transport
            or not isinstance(node_ip, str)
            or not isinstance(default_mode, str)
            or default_mode not in VALID_MODES
        ):
            return None
        return HeartbeatFrame(
            engine_state=EngineState(engine_state),
            transport=transport,
            node_ip=node_ip,
            default_mode=RewriteMode(default_mode),
        )

    if frame_type == "job_state":
        state = obj.get("state")
        queue_len = obj.get("queue_len")
        seg_done = obj.get("seg_done")
        seg_total = obj.get("seg_total")
        progress_pct = obj.get("progress_pct")
        tok_per_sec_est = obj.get("tok_per_sec_est")
        job_mode = obj.get("job_mode")
        default_mode = obj.get("default_mode")
        if (
            not isinstance(state, str)
            or state not in VALID_DISPLAY_STATES
            or not _is_non_neg_int(queue_len)
            or not _is_non_neg_int(seg_done)
            or not _is_non_neg_int(seg_total)
            or not _is_non_neg_int(progress_pct)
            or not _is_non_neg_number(tok_per_sec_est)
            or not isinstance(job_mode, str)
            or (job_mode != "" and job_mode not in VALID_MODES)
            or not isinstance(default_mode, str)
            or default_mode not in VALID_MODES
        ):
            return None
        return JobStateFrame(
            state=state,
            queue_len=queue_len,
            seg_done=seg_done,
            seg_total=seg_total,
            progress_pct=progress_pct,
            tok_per_sec_est=float(tok_per_sec_est),
            job_mode=job_mode,
            default_mode=RewriteMode(default_mode),
        )

    if frame_type == "stats":
        total_jobs = obj.get("total_jobs")
        total_chars = obj.get("total_chars")
        avg_tok_per_sec = obj.get("avg_tok_per_sec")
        last_duration_s = obj.get("last_duration_s")
        if (
            not _is_non_neg_int(total_jobs)
            or not _is_non_neg_int(total_chars)
            or not _is_non_neg_number(avg_tok_per_sec)
            or not _is_non_neg_number(last_duration_s)
        ):
            return None
        return StatsFrame(
            total_jobs=total_jobs,
            total_chars=total_chars,
            avg_tok_per_sec=float(avg_tok_per_sec),
            last_duration_s=float(last_duration_s),
        )

    if frame_type == "ack":
        cmd_id = obj.get("cmd_id")
        ok = obj.get("ok")
        state = obj.get("state")
        job_mode = obj.get("job_mode")
        default_mode = obj.get("default_mode")
        if (
            not _is_positive_int(cmd_id)
            or not isinstance(ok, bool)
            or not isinstance(state, str)
            or state not in VALID_DISPLAY_STATES
            or not isinstance(job_mode, str)
            or (job_mode != "" and job_mode not in VALID_MODES)
            or not isinstance(default_mode, str)
            or default_mode not in VALID_MODES
        ):
            return None
        return AckFrame(
            cmd_id=cmd_id,
            ok=ok,
            state=state,
            job_mode=job_mode,
            default_mode=RewriteMode(default_mode),
        )

    return None


class JsonlLineFramer:
    """Bounded incremental `\n`-delimited line framer enforcing `UART_RX_LINE_MAX = 1024`.

    Overlong lines (> `max_line_bytes`) are discarded immediately without unbounded buffer
    growth and remain discarded until the next `\n`, after which framing recovers cleanly.
    """

    def __init__(self, *, max_line_bytes: int = UART_RX_LINE_MAX) -> None:
        self._max_line_bytes = max_line_bytes
        self._buf = bytearray()
        self._discarding_overlong = False
        self.dropped_lines: int = 0

    def reset(self) -> None:
        self._buf.clear()
        self._discarding_overlong = False

    def feed(self, chunk: bytes) -> list[DisplayFrame]:
        """Feed raw bytes and return all valid decoded frames extracted from complete lines."""
        if not chunk:
            return []

        frames: list[DisplayFrame] = []
        view = memoryview(chunk)
        pos = 0
        total = len(chunk)

        while pos < total:
            nl_idx = chunk.find(b"\n", pos)

            if self._discarding_overlong:
                if nl_idx == -1:
                    return frames
                # Found terminating newline for overlong line; resume cleanly on next byte
                self._discarding_overlong = False
                self.dropped_lines += 1
                pos = nl_idx + 1
                continue

            if nl_idx == -1:
                rem = total - pos
                if len(self._buf) + rem > self._max_line_bytes:
                    self._buf.clear()
                    self._discarding_overlong = True
                else:
                    self._buf.extend(view[pos:total])
                return frames

            seg_len = nl_idx - pos
            if len(self._buf) + seg_len > self._max_line_bytes:
                self._buf.clear()
                self.dropped_lines += 1
                pos = nl_idx + 1
                continue

            if self._buf:
                self._buf.extend(view[pos:nl_idx])
                raw_line = bytes(self._buf)
                self._buf.clear()
            else:
                raw_line = bytes(view[pos:nl_idx])

            pos = nl_idx + 1
            frame = self._decode_raw_line(raw_line)
            if frame is not None:
                frames.append(frame)
            else:
                self.dropped_lines += 1

        return frames

    @staticmethod
    def _decode_raw_line(raw_line: bytes) -> DisplayFrame | None:
        try:
            text = raw_line.decode("utf-8")
        except UnicodeDecodeError:
            return None
        return decode_frame(text)
