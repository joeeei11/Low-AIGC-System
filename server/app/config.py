from __future__ import annotations

import os
from dataclasses import dataclass, field

_DISABLED_SERIAL_PORT_VALUES = frozenset({"", "disabled", "none", "off"})


def _normalize_display_serial_port(value: str | None) -> str | None:
    """Normalize serial port env/config values; map empty/disabled/none/off to None."""
    if value is None:
        return None
    stripped = value.strip()
    if stripped.lower() in _DISABLED_SERIAL_PORT_VALUES:
        return None
    return stripped


@dataclass(slots=True)
class AppConfig:
    """Centralized configuration for the inference node orchestration service."""

    db_path: str = "data/rewriter.db"
    node_ip: str = "127.0.0.1"
    node_name: str = "泰山派 3M-RK3576"
    http_port: int = 8000
    default_mode: str = "standard"

    # Context budget defaults (spec.md Section 2)
    n_ctx: int = 2048
    quality_window_tokens: int = 1024
    safety_margin_tokens: int = 64
    min_output_tokens: int = 128
    output_ratio: float = 1.5
    heuristic_segment_chars: int = 300

    # Context anchor (spec.md Section 6, disabled by default)
    context_anchor_enabled: bool = False
    context_anchor_max_chars: int = 50
    context_anchor_dedup_min_chars: int = 10

    # Queue, history, limits & security (spec.md Section 10)
    max_pending_jobs: int = 10
    max_finished_jobs: int = 20
    max_retained_bodies: int = 20
    max_input_chars: int = 20000
    allowed_networks: list[str] = field(
        default_factory=lambda: [
            "127.0.0.0/8",
            "::1/128",
            "10.0.0.0/8",
            "172.16.0.0/12",
            "192.168.0.0/16",
        ]
    )

    # Timeouts, speed estimation & maintenance
    first_token_timeout_s: float = 30.0
    inter_token_timeout_s: float = 15.0
    speed_window_s: float = 3.0
    cold_start_tok_per_char: float = 0.7
    checkpoint_interval_s: float = 600.0

    # Inference engine & display transport defaults
    engine_type: str = "llamacpp"
    llama_base_url: str = "http://127.0.0.1:8181"
    llama_model_name: str = "qwen3-merged-aigc_zhv3-Q4_K_M.gguf"
    rkllm_base_url: str = "http://127.0.0.1:8182"
    rkllm_model_name: str = "qwen3-merged-aigc_zhv3-rk3576-w4a16.rkllm"
    engine_health_poll_interval_s: float = 2.0
    display_transport: str = "usb_serial"
    display_serial_port: str | None = None
    display_baudrate: int = 115200
    display_heartbeat_interval_s: float = 2.0
    display_offline_timeout_s: float = 6.0
    display_job_state_throttle_s: float = 0.25
    display_discovery_listen_s: float = 2.5
    display_connected: bool = False
    web_dir: str | None = None

    # LAN discovery & hardware telemetry (ADR-0005)
    discovery_enabled: bool = True
    discovery_port: int = 8001
    stm32_serial_port: str = "/dev/ttySTM32"

    def __post_init__(self) -> None:
        self.max_pending_jobs = max(0, self.max_pending_jobs)
        self.max_finished_jobs = max(0, self.max_finished_jobs)
        self.max_retained_bodies = max(
            0, min(self.max_retained_bodies, self.max_finished_jobs)
        )
        self.max_input_chars = max(1, self.max_input_chars)
        self.display_serial_port = _normalize_display_serial_port(
            self.display_serial_port
        )

    @property
    def idle_token_timeout_s(self) -> float:
        return self.inter_token_timeout_s

    @classmethod
    def from_env(cls) -> AppConfig:
        """Load configuration overrides from environment variables."""
        defaults = cls()
        anchor_env = os.getenv("AIGC_CONTEXT_ANCHOR_ENABLED")
        anchor_enabled = (
            anchor_env.strip().lower() in ("1", "true", "yes", "on")
            if anchor_env is not None
            else defaults.context_anchor_enabled
        )
        allowed_env = os.getenv("AIGC_ALLOWED_NETWORKS")
        allowed_networks = (
            [item.strip() for item in allowed_env.split(",") if item.strip()]
            if allowed_env is not None
            else list(defaults.allowed_networks)
        )
        discovery_env = os.getenv("AIGC_DISCOVERY_ENABLED")
        discovery_enabled = (
            discovery_env.strip().lower() in ("1", "true", "yes", "on")
            if discovery_env is not None
            else defaults.discovery_enabled
        )
        inter_timeout_raw = os.getenv(
            "AIGC_INTER_TOKEN_TIMEOUT_S",
            os.getenv("AIGC_IDLE_TOKEN_TIMEOUT_S", str(defaults.inter_token_timeout_s)),
        )
        return cls(
            db_path=os.getenv("AIGC_DB_PATH", defaults.db_path),
            node_ip=os.getenv("AIGC_NODE_IP", defaults.node_ip),
            node_name=os.getenv("AIGC_NODE_NAME", defaults.node_name),
            http_port=int(os.getenv("AIGC_HTTP_PORT", str(defaults.http_port))),
            default_mode=os.getenv("AIGC_DEFAULT_MODE", defaults.default_mode),
            n_ctx=int(os.getenv("AIGC_N_CTX", str(defaults.n_ctx))),
            quality_window_tokens=int(
                os.getenv(
                    "AIGC_QUALITY_WINDOW_TOKENS", str(defaults.quality_window_tokens)
                )
            ),
            safety_margin_tokens=int(
                os.getenv(
                    "AIGC_SAFETY_MARGIN_TOKENS", str(defaults.safety_margin_tokens)
                )
            ),
            min_output_tokens=int(
                os.getenv("AIGC_MIN_OUTPUT_TOKENS", str(defaults.min_output_tokens))
            ),
            output_ratio=float(
                os.getenv("AIGC_OUTPUT_RATIO", str(defaults.output_ratio))
            ),
            heuristic_segment_chars=int(
                os.getenv(
                    "AIGC_HEURISTIC_SEGMENT_CHARS",
                    str(defaults.heuristic_segment_chars),
                )
            ),
            context_anchor_enabled=anchor_enabled,
            max_pending_jobs=int(
                os.getenv("AIGC_MAX_PENDING_JOBS", str(defaults.max_pending_jobs))
            ),
            max_finished_jobs=int(
                os.getenv("AIGC_MAX_FINISHED_JOBS", str(defaults.max_finished_jobs))
            ),
            max_retained_bodies=int(
                os.getenv(
                    "AIGC_MAX_RETAINED_BODIES", str(defaults.max_retained_bodies)
                )
            ),
            max_input_chars=int(
                os.getenv("AIGC_MAX_INPUT_CHARS", str(defaults.max_input_chars))
            ),
            allowed_networks=allowed_networks,
            first_token_timeout_s=float(
                os.getenv(
                    "AIGC_FIRST_TOKEN_TIMEOUT_S", str(defaults.first_token_timeout_s)
                )
            ),
            inter_token_timeout_s=float(inter_timeout_raw),
            engine_type=os.getenv("AIGC_ENGINE", defaults.engine_type).strip().lower(),
            llama_base_url=os.getenv("AIGC_LLAMA_BASE_URL", defaults.llama_base_url),
            llama_model_name=os.getenv(
                "AIGC_LLAMA_MODEL_NAME", defaults.llama_model_name
            ),
            rkllm_base_url=os.getenv("AIGC_RKLLM_BASE_URL", defaults.rkllm_base_url),
            rkllm_model_name=os.getenv(
                "AIGC_RKLLM_MODEL_NAME", defaults.rkllm_model_name
            ),
            engine_health_poll_interval_s=float(
                os.getenv(
                    "AIGC_ENGINE_HEALTH_POLL_INTERVAL_S",
                    str(defaults.engine_health_poll_interval_s),
                )
            ),
            display_transport=os.getenv(
                "AIGC_DISPLAY_TRANSPORT", defaults.display_transport
            ),
            display_serial_port=_normalize_display_serial_port(
                os.getenv("AIGC_DISPLAY_SERIAL_PORT", defaults.display_serial_port)
            ),
            display_baudrate=int(
                os.getenv("AIGC_DISPLAY_BAUDRATE", str(defaults.display_baudrate))
            ),
            web_dir=os.getenv("AIGC_WEB_DIR", defaults.web_dir),
            discovery_enabled=discovery_enabled,
            discovery_port=int(
                os.getenv("AIGC_DISCOVERY_PORT", str(defaults.discovery_port))
            ),
            stm32_serial_port=os.getenv(
                "AIGC_TELEMETRY_SERIAL_PORT", defaults.stm32_serial_port
            ),
        )
