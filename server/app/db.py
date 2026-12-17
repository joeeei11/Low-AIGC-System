from __future__ import annotations

import json
import secrets
import sqlite3
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from app.arbitrator import arbitrate_segment_completion
from app.models import (
    ACTIVE_STATUSES,
    TERMINAL_STATUSES,
    BudgetSource,
    JobDetail,
    JobStatus,
    JobSummary,
    PowerProfile,
    QualityWarning,
    RewriteMode,
    SegmentDetail,
    SegmentStatus,
    StatsResponse,
    make_source_preview,
)
from app.segmenter import reassemble_segments

SCHEMA_VERSION = 1


def compute_duration_s(inference_ms: int) -> float:
    if inference_ms <= 0:
        return 0.0
    return round(inference_ms / 1000.0, 3)


def compute_avg_tok_per_sec(generated_tokens: int, inference_ms: int) -> float:
    if generated_tokens <= 0 or inference_ms <= 0:
        return 0.0
    return round(generated_tokens / (inference_ms / 1000.0), 2)


def compute_progress_pct(seg_done: int, seg_total: int) -> int:
    if seg_total <= 0:
        return 0
    return int(seg_done * 100 // seg_total)


@dataclass(slots=True)
class JobRecord:
    job_id: str
    status: JobStatus
    mode: RewriteMode
    control_version: int
    budget_source: BudgetSource
    source_text: str | None
    source_chars: int
    seg_total: int
    seg_done: int
    output_chars: int
    generated_tokens: int
    inference_ms: int
    warnings_count: int
    error: str | None
    has_text: bool
    created_at: int
    started_at: int | None
    finished_at: int | None

    def to_summary(self, queue_position: int | None = None) -> JobSummary:
        return JobSummary(
            job_id=self.job_id,
            status=self.status,
            mode=self.mode,
            control_version=self.control_version,
            source_preview=make_source_preview(self.source_text),
            source_chars=self.source_chars,
            output_chars=self.output_chars,
            seg_done=self.seg_done,
            seg_total=self.seg_total,
            progress_pct=compute_progress_pct(self.seg_done, self.seg_total),
            generated_tokens=self.generated_tokens,
            avg_tok_per_sec=compute_avg_tok_per_sec(
                self.generated_tokens, self.inference_ms
            ),
            duration_s=compute_duration_s(self.inference_ms),
            warnings_count=self.warnings_count,
            has_text=self.has_text,
            queue_position=queue_position,
            error=self.error,
            created_at=self.created_at,
            started_at=self.started_at,
            finished_at=self.finished_at,
        )


@dataclass(slots=True)
class SegmentRecord:
    seg_id: int
    job_id: str
    seg_index: int
    seg_status: SegmentStatus
    input_text: str | None
    input_hash: str
    separator_after: str
    output_text: str | None
    output_chars: int
    generated_tokens: int
    inference_ms: int
    finish_reason: str | None
    retry_count: int
    warnings: list[QualityWarning]
    completed_at: int | None

    def to_detail(self) -> SegmentDetail:
        return SegmentDetail(
            seg_index=self.seg_index,
            seg_status=self.seg_status,
            input_text=self.input_text,
            output_text=self.output_text,
            output_chars=self.output_chars,
            generated_tokens=self.generated_tokens,
            finish_reason=self.finish_reason,
            retry_count=self.retry_count,
            warnings=self.warnings,
        )


@dataclass(slots=True)
class CommitSegmentResult:
    already_done: bool
    job: JobRecord
    output_text: str
    status_changed: bool
    stats: StatsResponse | None
    discarded: bool = False


def _default_segment_arbitration(
    current_status: JobStatus, seg_done: int, seg_total: int
) -> JobStatus:
    return arbitrate_segment_completion(current_status, seg_done, seg_total).next_status


class SQLiteRepository:
    """Single-writer SQLite persistence layer (WAL, foreign_keys, user_version migrations)."""

    def __init__(
        self,
        db_path: str | Path,
        *,
        default_mode: RewriteMode = RewriteMode.STANDARD,
    ) -> None:
        self.db_path = Path(db_path) if str(db_path) != ":memory:" else db_path
        self._default_mode = default_mode
        self._conn: sqlite3.Connection | None = None

    def initialize(self) -> None:
        if isinstance(self.db_path, Path):
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(
            str(self.db_path),
            isolation_level=None,
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        conn.execute("PRAGMA foreign_keys=ON;")
        self._conn = conn
        self._migrate()

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    @property
    def conn(self) -> sqlite3.Connection:
        if self._conn is None:
            raise RuntimeError("SQLiteRepository has not been initialized")
        return self._conn

    def get_pragma(self, name: str) -> str:
        row = self.conn.execute(f"PRAGMA {name};").fetchone()
        return str(row[0]) if row is not None else ""

    def checkpoint_passive(self) -> tuple[int, int, int]:
        row = self.conn.execute("PRAGMA wal_checkpoint(PASSIVE);").fetchone()
        if row is None:
            return (0, 0, 0)
        return (int(row[0]), int(row[1]), int(row[2]))

    def _migrate(self) -> None:
        current_version = int(self.conn.execute("PRAGMA user_version;").fetchone()[0])
        if current_version < 1:
            self._apply_v1_migration()

    def _apply_v1_migration(self) -> None:
        conn = self.conn
        ddl_statements = (
            """
            CREATE TABLE IF NOT EXISTS jobs (
                job_id TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                mode TEXT NOT NULL,
                control_version INTEGER NOT NULL DEFAULT 1,
                budget_source TEXT NOT NULL,
                source_text TEXT,
                source_chars INTEGER NOT NULL,
                seg_total INTEGER NOT NULL,
                seg_done INTEGER NOT NULL DEFAULT 0,
                output_chars INTEGER NOT NULL DEFAULT 0,
                generated_tokens INTEGER NOT NULL DEFAULT 0,
                inference_ms INTEGER NOT NULL DEFAULT 0,
                warnings_count INTEGER NOT NULL DEFAULT 0,
                error TEXT,
                has_text INTEGER NOT NULL DEFAULT 1,
                created_at INTEGER NOT NULL,
                started_at INTEGER,
                finished_at INTEGER
            );
            """,
            """
            CREATE INDEX IF NOT EXISTS idx_jobs_status_created
                ON jobs(status, created_at);
            """,
            """
            CREATE INDEX IF NOT EXISTS idx_jobs_finished
                ON jobs(finished_at DESC);
            """,
            """
            CREATE TABLE IF NOT EXISTS job_segments (
                seg_id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
                seg_index INTEGER NOT NULL,
                seg_status TEXT NOT NULL DEFAULT 'pending',
                input_text TEXT,
                input_hash TEXT NOT NULL,
                separator_after TEXT NOT NULL DEFAULT '',
                output_text TEXT,
                output_chars INTEGER NOT NULL DEFAULT 0,
                generated_tokens INTEGER NOT NULL DEFAULT 0,
                inference_ms INTEGER NOT NULL DEFAULT 0,
                finish_reason TEXT,
                retry_count INTEGER NOT NULL DEFAULT 0,
                warnings TEXT NOT NULL DEFAULT '[]',
                completed_at INTEGER,
                UNIQUE(job_id, seg_index)
            );
            """,
            """
            CREATE TABLE IF NOT EXISTS stats_totals (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                total_jobs INTEGER NOT NULL DEFAULT 0,
                total_chars INTEGER NOT NULL DEFAULT 0,
                total_generated_tokens INTEGER NOT NULL DEFAULT 0,
                total_inference_ms INTEGER NOT NULL DEFAULT 0,
                last_duration_s REAL NOT NULL DEFAULT 0.0
            );
            """,
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """,
        )
        conn.execute("BEGIN IMMEDIATE;")
        try:
            for stmt in ddl_statements:
                conn.execute(stmt)
            conn.execute(
                """
                INSERT OR IGNORE INTO stats_totals
                    (id, total_jobs, total_chars, total_generated_tokens, total_inference_ms, last_duration_s)
                VALUES (1, 0, 0, 0, 0, 0.0);
                """
            )
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES ('default_mode', ?);",
                (self._default_mode.value,),
            )
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION};")
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

    # --- Settings ---

    def get_default_mode(self) -> RewriteMode:
        row = self.conn.execute(
            "SELECT value FROM settings WHERE key = 'default_mode';"
        ).fetchone()
        if row is None:
            return self._default_mode
        return RewriteMode(row["value"])

    def set_default_mode(self, mode: RewriteMode) -> None:
        conn = self.conn
        conn.execute("BEGIN IMMEDIATE;")
        try:
            conn.execute(
                """
                INSERT INTO settings (key, value) VALUES ('default_mode', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value;
                """,
                (mode.value,),
            )
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

    def get_power_profile(self) -> PowerProfile:
        row = self.conn.execute(
            "SELECT value FROM settings WHERE key = 'power_profile';"
        ).fetchone()
        if row is None:
            return PowerProfile.BALANCED
        try:
            return PowerProfile(row["value"])
        except ValueError:
            return PowerProfile.BALANCED

    def set_power_profile(self, profile: PowerProfile) -> None:
        conn = self.conn
        conn.execute("BEGIN IMMEDIATE;")
        try:
            conn.execute(
                """
                INSERT INTO settings (key, value) VALUES ('power_profile', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value;
                """,
                (profile.value,),
            )
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

    def get_or_create_node_id(self) -> str:
        """Return persistent node_id from SQLite settings, generating one on first run."""
        row = self.conn.execute(
            "SELECT value FROM settings WHERE key = 'node_id';"
        ).fetchone()
        if row is not None and str(row["value"]).strip():
            return str(row["value"]).strip()

        new_id = f"nd_rk3576_{secrets.token_hex(4)}"
        conn = self.conn
        conn.execute("BEGIN IMMEDIATE;")
        try:
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES ('node_id', ?);",
                (new_id,),
            )
            row = conn.execute(
                "SELECT value FROM settings WHERE key = 'node_id';"
            ).fetchone()
            conn.execute("COMMIT;")
            return str(row["value"]).strip() if row is not None else new_id
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

    # --- Job ID generation ---

    def next_job_id(self, now_ts: int | None = None) -> str:
        ts = now_ts if now_ts is not None else int(time.time())
        date_str = time.strftime("%Y%m%d", time.localtime(ts))
        prefix = f"job_{date_str}_"
        row = self.conn.execute(
            "SELECT job_id FROM jobs WHERE job_id LIKE ? ORDER BY job_id DESC LIMIT 1;",
            (prefix + "%",),
        ).fetchone()
        next_num = 1
        if row is not None:
            suffix = str(row["job_id"])[len(prefix) :]
            if suffix.isdigit():
                next_num = int(suffix) + 1
        return f"{prefix}{next_num:03d}"

    # --- Atomic job creation ---

    def create_job_with_segments(
        self,
        *,
        job_id: str,
        mode: RewriteMode,
        budget_source: BudgetSource,
        source_text: str,
        segments: Sequence[tuple[str, str, str]],
        created_at: int,
    ) -> JobRecord:
        """Atomically insert a job row and all segment rows in one transaction."""
        conn = self.conn
        conn.execute("BEGIN IMMEDIATE;")
        try:
            conn.execute(
                """
                INSERT INTO jobs (
                    job_id, status, mode, control_version, budget_source,
                    source_text, source_chars, seg_total, seg_done, output_chars,
                    generated_tokens, inference_ms, warnings_count, error,
                    has_text, created_at, started_at, finished_at
                ) VALUES (?, ?, ?, 1, ?, ?, ?, ?, 0, 0, 0, 0, 0, NULL, 1, ?, NULL, NULL);
                """,
                (
                    job_id,
                    JobStatus.QUEUED.value,
                    mode.value,
                    budget_source.value,
                    source_text,
                    len(source_text),
                    len(segments),
                    created_at,
                ),
            )
            conn.executemany(
                """
                INSERT INTO job_segments (
                    job_id, seg_index, seg_status, input_text, input_hash, separator_after
                ) VALUES (?, ?, 'pending', ?, ?, ?);
                """,
                [
                    (job_id, idx, input_text, input_hash, sep_after)
                    for idx, (input_text, input_hash, sep_after) in enumerate(segments)
                ],
            )
            job = self._fetch_job_row(job_id)
            conn.execute("COMMIT;")
            assert job is not None
            return job
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

    # --- Atomic pre-execution re-segmentation ---

    def replace_pending_segments_for_rebudget(
        self,
        *,
        job_id: str,
        segments: Sequence[tuple[str, str, str]],
        budget_source: BudgetSource,
    ) -> JobRecord | None:
        """Atomically replace all pending segments and update seg_total/budget_source.

        Refuses to mutate if any segment is already marked done (`seg_done > 0`).
        """
        if not segments:
            return None
        conn = self.conn
        conn.execute("BEGIN IMMEDIATE;")
        try:
            job = self._fetch_job_row(job_id)
            if job is None or job.seg_done > 0:
                conn.execute("ROLLBACK;")
                return None

            done_row = conn.execute(
                """
                SELECT COUNT(*) FROM job_segments
                WHERE job_id = ? AND seg_status = 'done';
                """,
                (job_id,),
            ).fetchone()
            if done_row is not None and int(done_row[0]) > 0:
                conn.execute("ROLLBACK;")
                return None

            conn.execute("DELETE FROM job_segments WHERE job_id = ?;", (job_id,))
            conn.executemany(
                """
                INSERT INTO job_segments (
                    job_id, seg_index, seg_status, input_text, input_hash, separator_after
                ) VALUES (?, ?, 'pending', ?, ?, ?);
                """,
                [
                    (job_id, idx, input_text, input_hash, sep_after)
                    for idx, (input_text, input_hash, sep_after) in enumerate(segments)
                ],
            )
            conn.execute(
                """
                UPDATE jobs
                SET seg_total = ?, budget_source = ?
                WHERE job_id = ?;
                """,
                (len(segments), budget_source.value, job_id),
            )
            updated = self._fetch_job_row(job_id)
            conn.execute("COMMIT;")
            return updated
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

    # --- Status transitions ---

    def transition_job_status(
        self,
        *,
        job_id: str,
        new_status: JobStatus,
        started_at: int | None = None,
        finished_at: int | None = None,
        error: str | None = None,
    ) -> JobRecord:
        """Persist a state transition and increment control_version atomically."""
        conn = self.conn
        conn.execute("BEGIN IMMEDIATE;")
        try:
            current = self._fetch_job_row(job_id)
            if current is None:
                raise KeyError(f"Job not found: {job_id}")
            new_version = (
                current.control_version + 1
                if new_status != current.status
                else current.control_version
            )
            final_started = started_at if started_at is not None else current.started_at
            final_finished = (
                finished_at if finished_at is not None else current.finished_at
            )
            final_error = error if error is not None else current.error

            conn.execute(
                """
                UPDATE jobs
                SET status = ?, control_version = ?, started_at = ?, finished_at = ?, error = ?
                WHERE job_id = ?;
                """,
                (
                    new_status.value,
                    new_version,
                    final_started,
                    final_finished,
                    final_error,
                    job_id,
                ),
            )
            updated = self._fetch_job_row(job_id)
            conn.execute("COMMIT;")
            assert updated is not None
            return updated
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

    # --- Atomic idempotent segment commit ---

    def commit_segment(
        self,
        *,
        job_id: str,
        seg_index: int,
        output_text: str,
        generated_tokens: int,
        inference_ms: int,
        finish_reason: str,
        retry_count: int,
        warnings: Sequence[QualityWarning],
        completed_at: int,
        arbitrate_fn: Callable[[JobStatus, int, int], JobStatus] | None = None,
    ) -> CommitSegmentResult:
        """Atomically and idempotently commit one finished segment.

        Steps inside a single BEGIN IMMEDIATE transaction (spec.md Section 9):
          1. Mark segment done with output & stats (if already done -> no-op, idempotent).
          2. Update jobs aggregates (seg_done, output_chars, generated_tokens, inference_ms, warnings_count).
          3. Arbitrate next status & control_version and persist.
          4. If transitioning to completed, update stats_totals in the same transaction.
        Any failure rolls back all four steps atomically.
        """
        arb = arbitrate_fn or _default_segment_arbitration
        conn = self.conn
        conn.execute("BEGIN IMMEDIATE;")
        try:
            job = self._fetch_job_row(job_id)
            if job is None:
                raise KeyError(f"Job not found: {job_id}")

            seg_row = conn.execute(
                """
                SELECT seg_status FROM job_segments
                WHERE job_id = ? AND seg_index = ?;
                """,
                (job_id, seg_index),
            ).fetchone()
            if seg_row is None:
                raise KeyError(f"Segment not found: {job_id}[{seg_index}]")

            if seg_row["seg_status"] == SegmentStatus.DONE.value:
                assembled = self._assemble_done_output(job_id)
                conn.execute("COMMIT;")
                return CommitSegmentResult(
                    already_done=True,
                    job=job,
                    output_text=assembled,
                    status_changed=False,
                    stats=None,
                )

            # Defense-in-depth: reject late segment commits if job was already cancelled/terminal/paused
            pre_decision = arbitrate_segment_completion(
                job.status, job.seg_done + 1, job.seg_total
            )
            if not pre_decision.ok:
                assembled = self._assemble_done_output(job_id)
                conn.execute("COMMIT;")
                return CommitSegmentResult(
                    already_done=False,
                    job=job,
                    output_text=assembled,
                    status_changed=False,
                    stats=None,
                    discarded=True,
                )

            warnings_json = json.dumps(
                [w.model_dump(mode="json") for w in warnings], ensure_ascii=False
            )
            seg_output_chars = len(output_text)

            # Step 1: persist segment result
            conn.execute(
                """
                UPDATE job_segments
                SET seg_status = 'done',
                    output_text = ?,
                    output_chars = ?,
                    generated_tokens = ?,
                    inference_ms = ?,
                    finish_reason = ?,
                    retry_count = ?,
                    warnings = ?,
                    completed_at = ?
                WHERE job_id = ? AND seg_index = ?;
                """,
                (
                    output_text,
                    seg_output_chars,
                    generated_tokens,
                    inference_ms,
                    finish_reason,
                    retry_count,
                    warnings_json,
                    completed_at,
                    job_id,
                    seg_index,
                ),
            )

            # Step 2: recompute job aggregates & assembled output
            done_segments = self._fetch_segments(job_id, only_done=True)
            assembled = reassemble_segments(
                [(s.output_text or "", s.separator_after) for s in done_segments]
            )
            seg_done = len(done_segments)
            total_output_chars = len(assembled)
            total_gen_tokens = sum(s.generated_tokens for s in done_segments)
            total_inference_ms = sum(s.inference_ms for s in done_segments)
            total_warnings = sum(len(s.warnings) for s in done_segments)

            # Step 3: arbitrate next status & control_version
            next_status = arb(job.status, seg_done, job.seg_total)
            status_changed = next_status != job.status
            new_version = (
                job.control_version + 1 if status_changed else job.control_version
            )
            finished_at = (
                completed_at
                if next_status in TERMINAL_STATUSES and job.finished_at is None
                else job.finished_at
            )

            conn.execute(
                """
                UPDATE jobs
                SET status = ?,
                    control_version = ?,
                    seg_done = ?,
                    output_chars = ?,
                    generated_tokens = ?,
                    inference_ms = ?,
                    warnings_count = ?,
                    finished_at = ?
                WHERE job_id = ?;
                """,
                (
                    next_status.value,
                    new_version,
                    seg_done,
                    total_output_chars,
                    total_gen_tokens,
                    total_inference_ms,
                    total_warnings,
                    finished_at,
                    job_id,
                ),
            )

            # Step 4: if newly completed, update stats_totals in the SAME transaction
            stats_out: StatsResponse | None = None
            if next_status == JobStatus.COMPLETED and job.status != JobStatus.COMPLETED:
                last_duration_s = compute_duration_s(total_inference_ms)
                conn.execute(
                    """
                    UPDATE stats_totals
                    SET total_jobs = total_jobs + 1,
                        total_chars = total_chars + ?,
                        total_generated_tokens = total_generated_tokens + ?,
                        total_inference_ms = total_inference_ms + ?,
                        last_duration_s = ?
                    WHERE id = 1;
                    """,
                    (
                        total_output_chars,
                        total_gen_tokens,
                        total_inference_ms,
                        last_duration_s,
                    ),
                )
                stats_out = self._fetch_stats()

            updated_job = self._fetch_job_row(job_id)
            conn.execute("COMMIT;")
            assert updated_job is not None
            return CommitSegmentResult(
                already_done=False,
                job=updated_job,
                output_text=assembled,
                status_changed=status_changed,
                stats=stats_out,
            )
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

    def get_segment(self, job_id: str, seg_index: int) -> SegmentRecord | None:
        row = self.conn.execute(
            "SELECT * FROM job_segments WHERE job_id = ? AND seg_index = ?;",
            (job_id, seg_index),
        ).fetchone()
        if row is None:
            return None
        return self._row_to_segment(row)

    def replace_segment_output(
        self,
        *,
        job_id: str,
        seg_index: int,
        output_text: str,
        generated_tokens: int,
        inference_ms: int,
        finish_reason: str,
        retry_count: int,
        warnings: Sequence[QualityWarning],
        completed_at: int,
    ) -> tuple[JobRecord, SegmentRecord, str]:
        """Atomically overwrite one segment's output (for local retry or revert)."""
        conn = self.conn
        conn.execute("BEGIN IMMEDIATE;")
        try:
            job = self._fetch_job_row(job_id)
            if job is None:
                raise KeyError(f"Job not found: {job_id}")
            warnings_json = json.dumps(
                [w.model_dump(mode="json") for w in warnings], ensure_ascii=False
            )
            cur = conn.execute(
                """
                UPDATE job_segments
                SET seg_status = 'done',
                    output_text = ?,
                    output_chars = ?,
                    generated_tokens = ?,
                    inference_ms = ?,
                    finish_reason = ?,
                    retry_count = ?,
                    warnings = ?,
                    completed_at = ?
                WHERE job_id = ? AND seg_index = ?;
                """,
                (
                    output_text,
                    len(output_text),
                    generated_tokens,
                    inference_ms,
                    finish_reason,
                    retry_count,
                    warnings_json,
                    completed_at,
                    job_id,
                    seg_index,
                ),
            )
            if cur.rowcount == 0:
                raise KeyError(f"Segment not found: {job_id}#{seg_index}")

            done_segments = self._fetch_segments(job_id, only_done=True)
            assembled = reassemble_segments(
                [(s.output_text or "", s.separator_after) for s in done_segments]
            )
            total_output_chars = len(assembled)
            total_warnings = sum(len(s.warnings) for s in done_segments)
            conn.execute(
                """
                UPDATE jobs
                SET output_chars = ?,
                    warnings_count = ?
                WHERE job_id = ?;
                """,
                (total_output_chars, total_warnings, job_id),
            )
            updated_job = self._fetch_job_row(job_id)
            seg_row = conn.execute(
                "SELECT * FROM job_segments WHERE job_id = ? AND seg_index = ?;",
                (job_id, seg_index),
            ).fetchone()
            conn.execute("COMMIT;")
            assert updated_job is not None and seg_row is not None
            return updated_job, self._row_to_segment(seg_row), assembled
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

    # --- Queries ---

    def get_job(self, job_id: str) -> JobRecord | None:
        return self._fetch_job_row(job_id)

    def get_active_job(self) -> JobRecord | None:
        placeholders = ",".join("?" for _ in ACTIVE_STATUSES)
        row = self.conn.execute(
            f"""
            SELECT * FROM jobs
            WHERE status IN ({placeholders})
            ORDER BY created_at ASC, rowid ASC
            LIMIT 1;
            """,
            tuple(s.value for s in ACTIVE_STATUSES),
        ).fetchone()
        return self._row_to_job(row) if row is not None else None

    def get_recoverable_jobs(self) -> list[JobRecord]:
        """Return any jobs persisted in `running` or `pausing` for startup recovery."""
        rows = self.conn.execute(
            """
            SELECT * FROM jobs
            WHERE status IN ('running', 'pausing')
            ORDER BY created_at ASC, rowid ASC;
            """
        ).fetchall()
        return [self._row_to_job(r) for r in rows]

    def get_queued_jobs(self) -> list[JobRecord]:
        rows = self.conn.execute(
            """
            SELECT * FROM jobs
            WHERE status = 'queued'
            ORDER BY created_at ASC, rowid ASC;
            """
        ).fetchall()
        return [self._row_to_job(r) for r in rows]

    def get_recent_finished_jobs(self, limit: int = 20) -> list[JobRecord]:
        placeholders = ",".join("?" for _ in TERMINAL_STATUSES)
        rows = self.conn.execute(
            f"""
            SELECT * FROM jobs
            WHERE status IN ({placeholders})
            ORDER BY finished_at DESC, rowid DESC
            LIMIT ?;
            """,
            (*tuple(s.value for s in TERMINAL_STATUSES), limit),
        ).fetchall()
        return [self._row_to_job(r) for r in rows]

    def get_queue_position(self, job_id: str) -> int | None:
        queued = self.get_queued_jobs()
        for idx, job in enumerate(queued, start=1):
            if job.job_id == job_id:
                return idx
        return None

    def get_pending_segments(self, job_id: str) -> list[SegmentRecord]:
        rows = self.conn.execute(
            """
            SELECT * FROM job_segments
            WHERE job_id = ? AND seg_status = 'pending'
            ORDER BY seg_index ASC;
            """,
            (job_id,),
        ).fetchall()
        return [self._row_to_segment(r) for r in rows]

    def get_previous_segment_output(self, job_id: str, seg_index: int) -> str | None:
        if seg_index <= 0:
            return None
        row = self.conn.execute(
            """
            SELECT output_text FROM job_segments
            WHERE job_id = ? AND seg_index = ? AND seg_status = 'done';
            """,
            (job_id, seg_index - 1),
        ).fetchone()
        if row is None:
            return None
        return row["output_text"]

    def get_assembled_output(self, job_id: str) -> str:
        return self._assemble_done_output(job_id)

    def get_job_detail(self, job_id: str) -> JobDetail | None:
        job = self._fetch_job_row(job_id)
        if job is None:
            return None
        segments = self._fetch_segments(job_id, only_done=False)
        if job.has_text:
            done_pairs = [
                (s.output_text or "", s.separator_after)
                for s in segments
                if s.seg_status == SegmentStatus.DONE
            ]
            assembled_output: str | None = reassemble_segments(done_pairs)
        else:
            assembled_output = None

        return JobDetail(
            job_id=job.job_id,
            status=job.status,
            mode=job.mode,
            control_version=job.control_version,
            budget_source=job.budget_source,
            source_text=job.source_text if job.has_text else None,
            output_text=assembled_output,
            source_chars=job.source_chars,
            output_chars=job.output_chars,
            seg_done=job.seg_done,
            seg_total=job.seg_total,
            generated_tokens=job.generated_tokens,
            avg_tok_per_sec=compute_avg_tok_per_sec(
                job.generated_tokens, job.inference_ms
            ),
            duration_s=compute_duration_s(job.inference_ms),
            warnings_count=job.warnings_count,
            has_text=job.has_text,
            error=job.error,
            created_at=job.created_at,
            started_at=job.started_at,
            finished_at=job.finished_at,
            segments=[s.to_detail() for s in segments],
        )

    def get_stats(self) -> StatsResponse:
        return self._fetch_stats()

    # --- History pruning & privacy cleanup (spec.md Section 10) ---

    def prune_finished_jobs(
        self,
        *,
        max_finished_jobs: int,
        max_retained_bodies: int,
    ) -> tuple[int, int]:
        """Enforce history retention limits on terminal jobs without touching stats_totals.

        Returns (deleted_jobs_count, stripped_bodies_count).
        """
        safe_max_finished = max(0, max_finished_jobs)
        safe_max_bodies = max(0, min(max_retained_bodies, safe_max_finished))
        terminal_vals = tuple(s.value for s in TERMINAL_STATUSES)
        placeholders = ",".join("?" for _ in terminal_vals)

        conn = self.conn
        conn.execute("BEGIN IMMEDIATE;")
        try:
            rows = conn.execute(
                f"""
                SELECT job_id, has_text
                FROM jobs
                WHERE status IN ({placeholders})
                ORDER BY finished_at DESC, rowid DESC;
                """,
                terminal_vals,
            ).fetchall()

            to_delete = [str(r["job_id"]) for r in rows[safe_max_finished:]]
            remaining = rows[:safe_max_finished]
            to_strip = [
                str(r["job_id"])
                for r in remaining[safe_max_bodies:]
                if bool(r["has_text"])
            ]

            if to_delete:
                del_ph = ",".join("?" for _ in to_delete)
                conn.execute(
                    f"DELETE FROM jobs WHERE job_id IN ({del_ph});",
                    tuple(to_delete),
                )

            if to_strip:
                strip_ph = ",".join("?" for _ in to_strip)
                conn.execute(
                    f"""
                    UPDATE job_segments
                    SET input_text = NULL, output_text = NULL
                    WHERE job_id IN ({strip_ph});
                    """,
                    tuple(to_strip),
                )
                conn.execute(
                    f"""
                    UPDATE jobs
                    SET source_text = NULL, has_text = 0
                    WHERE job_id IN ({strip_ph});
                    """,
                    tuple(to_strip),
                )

            conn.execute("COMMIT;")
            return len(to_delete), len(to_strip)
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

    def clear_finished_job_texts(self) -> int:
        """Clear source & segment text ONLY for terminal jobs; never touch active/queued jobs.

        Returns the number of terminal jobs whose texts were cleared.
        """
        terminal_vals = tuple(s.value for s in TERMINAL_STATUSES)
        placeholders = ",".join("?" for _ in terminal_vals)

        conn = self.conn
        conn.execute("BEGIN IMMEDIATE;")
        try:
            rows = conn.execute(
                f"""
                SELECT job_id FROM jobs
                WHERE status IN ({placeholders})
                  AND (
                      has_text = 1
                      OR source_text IS NOT NULL
                      OR EXISTS (
                          SELECT 1 FROM job_segments js
                          WHERE js.job_id = jobs.job_id
                            AND (js.input_text IS NOT NULL OR js.output_text IS NOT NULL)
                      )
                  );
                """,
                terminal_vals,
            ).fetchall()

            target_ids = [str(r["job_id"]) for r in rows]
            if target_ids:
                id_ph = ",".join("?" for _ in target_ids)
                conn.execute(
                    f"""
                    UPDATE job_segments
                    SET input_text = NULL, output_text = NULL
                    WHERE job_id IN ({id_ph});
                    """,
                    tuple(target_ids),
                )
                conn.execute(
                    f"""
                    UPDATE jobs
                    SET source_text = NULL, has_text = 0
                    WHERE job_id IN ({id_ph});
                    """,
                    tuple(target_ids),
                )

            conn.execute("COMMIT;")
            return len(target_ids)
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

    # --- Internal helpers ---

    def _fetch_job_row(self, job_id: str) -> JobRecord | None:
        row = self.conn.execute(
            "SELECT * FROM jobs WHERE job_id = ?;", (job_id,)
        ).fetchone()
        return self._row_to_job(row) if row is not None else None

    def _fetch_segments(
        self, job_id: str, *, only_done: bool = False
    ) -> list[SegmentRecord]:
        if only_done:
            rows = self.conn.execute(
                """
                SELECT * FROM job_segments
                WHERE job_id = ? AND seg_status = 'done'
                ORDER BY seg_index ASC;
                """,
                (job_id,),
            ).fetchall()
        else:
            rows = self.conn.execute(
                """
                SELECT * FROM job_segments
                WHERE job_id = ?
                ORDER BY seg_index ASC;
                """,
                (job_id,),
            ).fetchall()
        return [self._row_to_segment(r) for r in rows]

    def _assemble_done_output(self, job_id: str) -> str:
        done = self._fetch_segments(job_id, only_done=True)
        return reassemble_segments(
            [(s.output_text or "", s.separator_after) for s in done]
        )

    def _fetch_stats(self) -> StatsResponse:
        row = self.conn.execute("SELECT * FROM stats_totals WHERE id = 1;").fetchone()
        if row is None:
            return StatsResponse(
                total_jobs=0,
                total_chars=0,
                total_generated_tokens=0,
                avg_tok_per_sec=0.0,
                last_duration_s=0.0,
            )
        total_tokens = int(row["total_generated_tokens"])
        total_ms = int(row["total_inference_ms"])
        return StatsResponse(
            total_jobs=int(row["total_jobs"]),
            total_chars=int(row["total_chars"]),
            total_generated_tokens=total_tokens,
            avg_tok_per_sec=compute_avg_tok_per_sec(total_tokens, total_ms),
            last_duration_s=float(row["last_duration_s"]),
        )

    @staticmethod
    def _row_to_job(row: sqlite3.Row) -> JobRecord:
        return JobRecord(
            job_id=str(row["job_id"]),
            status=JobStatus(row["status"]),
            mode=RewriteMode(row["mode"]),
            control_version=int(row["control_version"]),
            budget_source=BudgetSource(row["budget_source"]),
            source_text=row["source_text"],
            source_chars=int(row["source_chars"]),
            seg_total=int(row["seg_total"]),
            seg_done=int(row["seg_done"]),
            output_chars=int(row["output_chars"]),
            generated_tokens=int(row["generated_tokens"]),
            inference_ms=int(row["inference_ms"]),
            warnings_count=int(row["warnings_count"]),
            error=row["error"],
            has_text=bool(row["has_text"]),
            created_at=int(row["created_at"]),
            started_at=row["started_at"],
            finished_at=row["finished_at"],
        )

    @staticmethod
    def _row_to_segment(row: sqlite3.Row) -> SegmentRecord:
        raw_warnings = json.loads(row["warnings"] or "[]")
        warnings = [QualityWarning.model_validate(w) for w in raw_warnings]
        return SegmentRecord(
            seg_id=int(row["seg_id"]),
            job_id=str(row["job_id"]),
            seg_index=int(row["seg_index"]),
            seg_status=SegmentStatus(row["seg_status"]),
            input_text=row["input_text"],
            input_hash=str(row["input_hash"]),
            separator_after=str(row["separator_after"]),
            output_text=row["output_text"],
            output_chars=int(row["output_chars"]),
            generated_tokens=int(row["generated_tokens"]),
            inference_ms=int(row["inference_ms"]),
            finish_reason=row["finish_reason"],
            retry_count=int(row["retry_count"]),
            warnings=warnings,
            completed_at=row["completed_at"],
        )
