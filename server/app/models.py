from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from pydantic import BaseModel, Field


class RewriteMode(str, Enum):
    CONSERVATIVE = "conservative"
    STANDARD = "standard"
    DEEP = "deep"


class PowerProfile(str, Enum):
    ECO = "eco"
    BALANCED = "balanced"
    PERFORMANCE = "performance"


class JobStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    PAUSING = "pausing"
    PAUSED = "paused"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    FAILED = "failed"


TERMINAL_STATUSES: frozenset[JobStatus] = frozenset(
    {JobStatus.COMPLETED, JobStatus.CANCELLED, JobStatus.FAILED}
)
ACTIVE_STATUSES: frozenset[JobStatus] = frozenset(
    {JobStatus.RUNNING, JobStatus.PAUSING, JobStatus.PAUSED}
)


class SegmentStatus(str, Enum):
    PENDING = "pending"
    DONE = "done"


class EngineState(str, Enum):
    READY = "ready"
    LOADING = "loading"
    ERROR = "error"


class BudgetSource(str, Enum):
    ENGINE = "engine"
    ESTIMATE = "estimate"


class WarningType(str, Enum):
    NUMBER = "number"
    DATE = "date"
    LATIN = "latin"
    QUOTED = "quoted"
    LOW_CHANGE = "low_change"
    DEDUP_PREFIX = "dedup_prefix"


class ModeChangeSource(str, Enum):
    WORKBENCH = "workbench"
    DISPLAY_TERMINAL = "display_terminal"


@dataclass(frozen=True, slots=True)
class ModePreset:
    mode: RewriteMode
    temperature: float
    top_p: float
    frequency_penalty: float
    presence_penalty: float
    system_prompt: str


_FACT_CONSTRAINT = (
    "严格保留原文中的数字、小数、百分比、日期、专有名词、型号与核心事实结论，"
    "禁止编造或篡改任何事实信息；仅输出改写后的正文，不要附加解释或思考过程。"
)

MODE_PRESETS: dict[RewriteMode, ModePreset] = {
    RewriteMode.CONSERVATIVE: ModePreset(
        mode=RewriteMode.CONSERVATIVE,
        temperature=0.35,
        top_p=0.85,
        frequency_penalty=0.1,
        presence_penalty=0.0,
        system_prompt=(
            "你是一位中文润色编辑。请对给定文本进行轻度、克制的语言润色，"
            "尽量保持原句结构与表达习惯，只优化生硬或重复的措辞。" + _FACT_CONSTRAINT
        ),
    ),
    RewriteMode.STANDARD: ModePreset(
        mode=RewriteMode.STANDARD,
        temperature=0.62,
        top_p=0.9,
        frequency_penalty=0.2,
        presence_penalty=0.0,
        system_prompt=(
            "你是一位专业的中文写作润色助手。请将给定文本改写得更自然、地道、流畅，"
            "减少机械化和模板化表达，同时完整传达原意。" + _FACT_CONSTRAINT
        ),
    ),
    RewriteMode.DEEP: ModePreset(
        mode=RewriteMode.DEEP,
        temperature=0.72,
        top_p=0.9,
        frequency_penalty=0.3,
        presence_penalty=0.0,
        system_prompt=(
            "你是一位资深中文文字编辑。请对给定文本进行深度重写：主动调整语序、"
            "拆分或合并长短句、替换套话和模板化衔接词，使行文节奏自然鲜活且不失原意。"
            + _FACT_CONSTRAINT
        ),
    ),
}


def make_source_preview(source_text: str | None, max_len: int = 40) -> str:
    if not source_text:
        return ""
    flat = " ".join(source_text.replace("\r", "\n").splitlines()).strip()
    if len(flat) <= max_len:
        return flat
    return flat[:max_len] + "..."


class QualityWarning(BaseModel):
    type: WarningType
    missing: list[str] = Field(default_factory=list)
    added: list[str] = Field(default_factory=list)


class JobSummary(BaseModel):
    job_id: str
    status: JobStatus
    mode: RewriteMode
    control_version: int
    source_preview: str
    source_chars: int
    output_chars: int
    seg_done: int
    seg_total: int
    progress_pct: int
    generated_tokens: int
    avg_tok_per_sec: float
    duration_s: float
    warnings_count: int
    has_text: bool
    queue_position: int | None
    error: str | None
    created_at: int
    started_at: int | None
    finished_at: int | None


class CreateJobRequest(BaseModel):
    text: str
    mode: RewriteMode | None = None


class CreateJobResponse(JobSummary):
    budget_source: BudgetSource


class ActiveJobSnapshot(JobSummary):
    budget_source: BudgetSource
    tok_per_sec_est: float
    output_text: str
    current_segment_text: str


class SegmentDetail(BaseModel):
    seg_index: int
    seg_status: SegmentStatus
    input_text: str | None = None
    output_text: str | None = None
    output_chars: int
    generated_tokens: int
    finish_reason: str | None
    retry_count: int
    warnings: list[QualityWarning] = Field(default_factory=list)


class SegmentRetryRequest(BaseModel):
    mode: RewriteMode | None = None


class SegmentUpdateResponse(BaseModel):
    ok: bool
    job_id: str
    seg_index: int
    segment: SegmentDetail
    output_text: str
    output_chars: int
    warnings_count: int


class JobDetail(BaseModel):
    job_id: str
    status: JobStatus
    mode: RewriteMode
    control_version: int
    budget_source: BudgetSource
    source_text: str | None
    output_text: str | None
    source_chars: int
    output_chars: int
    seg_done: int
    seg_total: int
    generated_tokens: int
    avg_tok_per_sec: float
    duration_s: float
    warnings_count: int
    has_text: bool
    error: str | None
    created_at: int
    started_at: int | None
    finished_at: int | None
    segments: list[SegmentDetail]


class StatsResponse(BaseModel):
    total_jobs: int
    total_chars: int
    total_generated_tokens: int
    avg_tok_per_sec: float
    last_duration_s: float


class HealthResponse(BaseModel):
    ok: bool
    boot_id: str
    node_id: str | None = None
    node_name: str | None = None
    engine_state: EngineState
    n_ctx: int
    effective_context_tokens: int
    tokenizer_source: BudgetSource
    display_connected: bool
    display_transport: str
    node_ip: str
    default_mode: RewriteMode
    warnings: list[str] = Field(default_factory=list)


class SystemMetricsResponse(BaseModel):
    available: bool
    soc_temp_c: float = 0.0
    npu_temp_c: float = 0.0
    cpu_temp_c: float = 0.0
    npu_freq_mhz: int = 0
    npu_busy: bool = False
    cpu_load_pct: int = 0
    mem_used_mb: int = 0
    mem_total_mb: int = 0
    wifi_rssi_dbm: int = 0
    uptime_s: int = 0
    stm32_detected: bool = False
    stm32_port: str = "/dev/ttySTM32"
    power_profile: PowerProfile = PowerProfile.BALANCED
    npu_governor: str = ""
    npu_max_freq_mhz: int = 0


class SetPowerProfileRequest(BaseModel):
    profile: PowerProfile


class PowerProfileResponse(BaseModel):
    ok: bool
    profile: PowerProfile
    npu_governor: str
    npu_max_freq_mhz: int
    npu_cur_freq_mhz: int
    cooldown_s: float
    applied_to_hardware: bool


class SnapshotData(BaseModel):
    engine_state: EngineState
    display_connected: bool
    display_transport: str
    node_ip: str
    default_mode: RewriteMode
    active_job: ActiveJobSnapshot | None
    queue: list[JobSummary]
    recent_jobs: list[JobSummary]
    stats: StatsResponse


class SnapshotResponse(SnapshotData):
    boot_id: str
    seq: int


class JobsListResponse(BaseModel):
    active_job: JobSummary | None
    queue: list[JobSummary]
    recent_jobs: list[JobSummary]


class JobControlResponse(BaseModel):
    ok: bool
    job_id: str
    status: JobStatus
    control_version: int


class SetModeRequest(BaseModel):
    mode: RewriteMode


class SetModeResponse(BaseModel):
    ok: bool
    default_mode: RewriteMode


class ClearHistoryTextsResponse(BaseModel):
    ok: bool
    cleared_jobs: int
