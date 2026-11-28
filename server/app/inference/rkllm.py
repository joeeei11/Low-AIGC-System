from __future__ import annotations

import asyncio
import ctypes
import json
import logging
import os
import queue
import threading
import time
from collections.abc import AsyncIterator, Iterator, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from app.inference.base import (
    EngineContextInfo,
    InferenceEngine,
    RewriteRequest,
    StreamDeltaEvent,
    StreamEndEvent,
    StreamEvent,
    build_prompt_text_for_counting,
    estimate_tokens,
)
from app.inference.llamacpp import (
    _extract_n_ctx_from_props,
    _extract_nonneg_int,
    _parse_health_status_text,
    build_chat_messages,
)
from app.inference.thinking_filter import ThinkingFilter
from app.models import MODE_PRESETS, BudgetSource, EngineState, RewriteMode

logger = logging.getLogger(__name__)

DEFAULT_RKLLM_MODEL_NAME = "qwen3-merged-aigc_zhv3-rk3576-w4a16.rkllm"
DEFAULT_RKLLM_BASE_URL = "http://127.0.0.1:8182"

# Qwen3 ChatML delimiter constants used with rkllm_set_chat_template.
# Note: Calling rkllm_set_chat_template disables RKLLM's internal chat_template
# parser (including enable_thinking=False), so we MUST emit Qwen3's canonical
# empty <think> block when thinking is disabled.
QWEN3_PROMPT_PREFIX = "<|im_start|>user\n"
QWEN3_PROMPT_POSTFIX_NO_THINK = "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"
QWEN3_PROMPT_POSTFIX_THINK = "<|im_end|>\n<|im_start|>assistant\n"


# =============================================================================
# 1. RKLLM v1.3.1 C ABI Structures (aligned strictly with official rkllm.h)
# =============================================================================


class LLMCallState:
    RKLLM_RUN_NORMAL = 0
    RKLLM_RUN_WAITING = 1
    RKLLM_RUN_FINISH = 2
    RKLLM_RUN_ERROR = 3


class RKLLMInputType:
    RKLLM_INPUT_PROMPT = 0
    RKLLM_INPUT_TOKEN = 1
    RKLLM_INPUT_EMBED = 2
    RKLLM_INPUT_MULTIMODAL = 3


class RKLLMInferMode:
    RKLLM_INFER_GENERATE = 0
    RKLLM_INFER_GET_LAST_HIDDEN_LAYER = 1
    RKLLM_INFER_GET_LOGITS = 2


class RKLLMExtendParam(ctypes.Structure):
    _fields_ = [
        ("base_domain_id", ctypes.c_int32),
        ("embed_flash", ctypes.c_int8),
        ("enabled_cpus_num", ctypes.c_int8),
        ("enabled_cpus_mask", ctypes.c_uint32),
        ("n_batch", ctypes.c_uint8),
        ("use_cross_attn", ctypes.c_int8),
        ("reserved", ctypes.c_uint8 * 104),
    ]


class RKLLMParam(ctypes.Structure):
    _fields_ = [
        ("model_path", ctypes.c_char_p),
        ("max_context_len", ctypes.c_int32),
        ("max_new_tokens", ctypes.c_int32),
        ("top_k", ctypes.c_int32),
        ("n_keep", ctypes.c_int32),
        ("top_p", ctypes.c_float),
        ("temperature", ctypes.c_float),
        ("repeat_penalty", ctypes.c_float),
        ("frequency_penalty", ctypes.c_float),
        ("presence_penalty", ctypes.c_float),
        ("mirostat", ctypes.c_int32),
        ("mirostat_tau", ctypes.c_float),
        ("mirostat_eta", ctypes.c_float),
        ("skip_special_token", ctypes.c_bool),
        ("ignore_eos_token", ctypes.c_bool),
        ("is_async", ctypes.c_bool),
        ("extend_param", RKLLMExtendParam),
    ]


class RKLLMEmbedInput(ctypes.Structure):
    _fields_ = [
        ("embed", ctypes.POINTER(ctypes.c_float)),
        ("n_tokens", ctypes.c_size_t),
    ]


class RKLLMTokenInput(ctypes.Structure):
    _fields_ = [
        ("input_ids", ctypes.POINTER(ctypes.c_int32)),
        ("n_tokens", ctypes.c_size_t),
    ]


class RKLLMImageInput(ctypes.Structure):
    _fields_ = [
        ("image_embed", ctypes.POINTER(ctypes.c_float)),
        ("n_image_tokens", ctypes.c_size_t),
        ("n_image", ctypes.c_size_t),
        ("image_start", ctypes.c_char_p),
        ("image_end", ctypes.c_char_p),
        ("image_content", ctypes.c_char_p),
        ("image_width", ctypes.c_size_t),
        ("image_height", ctypes.c_size_t),
    ]


class RKLLMVideoInput(ctypes.Structure):
    _fields_ = [
        ("video_embed", ctypes.POINTER(ctypes.c_float)),
        ("n_frame_tokens", ctypes.c_size_t),
        ("n_frame_per_video", ctypes.c_size_t),
        ("n_video", ctypes.c_size_t),
        ("video_start", ctypes.c_char_p),
        ("video_end", ctypes.c_char_p),
        ("video_content", ctypes.c_char_p),
        ("frame_width", ctypes.c_size_t),
        ("frame_height", ctypes.c_size_t),
    ]


class RKLLMAudioInput(ctypes.Structure):
    _fields_ = [
        ("audio_embed", ctypes.POINTER(ctypes.c_float)),
        ("n_audio_tokens", ctypes.c_size_t),
        ("n_audio", ctypes.c_size_t),
        ("audio_start", ctypes.c_char_p),
        ("audio_end", ctypes.c_char_p),
        ("audio_content", ctypes.c_char_p),
    ]


class RKLLMMultiModalInput(ctypes.Structure):
    _fields_ = [
        ("prompt", ctypes.c_char_p),
        ("image", RKLLMImageInput),
        ("video", RKLLMVideoInput),
        ("audio", RKLLMAudioInput),
    ]


class RKLLMInputUnion(ctypes.Union):
    _fields_ = [
        ("prompt_input", ctypes.c_char_p),
        ("embed_input", RKLLMEmbedInput),
        ("token_input", RKLLMTokenInput),
        ("multimodal_input", RKLLMMultiModalInput),
    ]


class RKLLMInput(ctypes.Structure):
    _anonymous_ = ("input_data",)
    _fields_ = [
        ("role", ctypes.c_char_p),
        ("enable_thinking", ctypes.c_bool),
        ("input_type", ctypes.c_int),
        ("input_data", RKLLMInputUnion),
    ]


class RKLLMLoraParam(ctypes.Structure):
    _fields_ = [("lora_adapter_name", ctypes.c_char_p)]


class RKLLMPromptCacheParam(ctypes.Structure):
    _fields_ = [
        ("save_prompt_cache", ctypes.c_int),
        ("prompt_cache_path", ctypes.c_char_p),
    ]


class RKLLMSamplingParam(ctypes.Structure):
    _fields_ = [
        ("top_k", ctypes.c_int32),
        ("top_p", ctypes.c_float),
        ("temperature", ctypes.c_float),
        ("repeat_penalty", ctypes.c_float),
        ("frequency_penalty", ctypes.c_float),
        ("presence_penalty", ctypes.c_float),
        ("mirostat", ctypes.c_int32),
        ("mirostat_tau", ctypes.c_float),
        ("mirostat_eta", ctypes.c_float),
    ]


class RKLLMInferParam(ctypes.Structure):
    _fields_ = [
        ("mode", ctypes.c_int),
        ("lora_params", ctypes.POINTER(RKLLMLoraParam)),
        ("prompt_cache_params", ctypes.POINTER(RKLLMPromptCacheParam)),
        ("sampling_params", ctypes.POINTER(RKLLMSamplingParam)),
        ("keep_history", ctypes.c_int),
        ("max_new_tokens", ctypes.c_int32),
    ]


class RKLLMResultLastHiddenLayer(ctypes.Structure):
    _fields_ = [
        ("hidden_states", ctypes.POINTER(ctypes.c_float)),
        ("embd_size", ctypes.c_int),
        ("num_tokens", ctypes.c_int),
    ]


class RKLLMResultLogits(ctypes.Structure):
    _fields_ = [
        ("logits", ctypes.POINTER(ctypes.c_float)),
        ("vocab_size", ctypes.c_int),
        ("num_tokens", ctypes.c_int),
    ]


class RKLLMPerfStat(ctypes.Structure):
    _fields_ = [
        ("prefill_time_ms", ctypes.c_float),
        ("prefill_tokens", ctypes.c_int),
        ("generate_time_ms", ctypes.c_float),
        ("generate_tokens", ctypes.c_int),
        ("memory_usage_mb", ctypes.c_float),
    ]


class RKLLMResult(ctypes.Structure):
    _fields_ = [
        ("text", ctypes.c_char_p),
        ("token_id", ctypes.c_int32),
        ("last_hidden_layer", RKLLMResultLastHiddenLayer),
        ("logits", RKLLMResultLogits),
        ("perf", RKLLMPerfStat),
    ]


LLMResultCallbackType = ctypes.CFUNCTYPE(
    ctypes.c_int, ctypes.POINTER(RKLLMResult), ctypes.c_void_p, ctypes.c_int
)
LLMTokenizerCallbackType = ctypes.CFUNCTYPE(
    ctypes.c_int,
    ctypes.c_void_p,
    ctypes.c_char_p,
    ctypes.c_int32,
    ctypes.POINTER(ctypes.c_int32),
    ctypes.c_int32,
)
LLMGetEmbedCallbackType = ctypes.CFUNCTYPE(
    ctypes.c_int,
    ctypes.c_void_p,
    ctypes.POINTER(ctypes.c_int32),
    ctypes.c_uint64,
    ctypes.c_void_p,
    ctypes.c_uint64,
)


class RKLLMCallback(ctypes.Structure):
    _fields_ = [
        ("result_callback", LLMResultCallbackType),
        ("result_userdata", ctypes.c_void_p),
        ("tokenizer_callback", LLMTokenizerCallbackType),
        ("tokenizer_userdata", ctypes.c_void_p),
        ("embed_callback", LLMGetEmbedCallbackType),
        ("embed_userdata", ctypes.c_void_p),
    ]


# =============================================================================
# 2. On-Device RKLLM Runtime Protocol & ctypes Implementation
# =============================================================================


@dataclass(slots=True)
class RKLLMStreamChunk:
    """Single item yielded by an RKLLM runtime stream."""

    delta: str = ""
    done: bool = False
    error: str | None = None
    finish_reason: str = "stop"
    generated_tokens: int | None = None
    prefill_tokens: int | None = None


class RKLLMRuntime(Protocol):
    """Abstract runtime contract used by rkllm_server.py (injectable for tests)."""

    @property
    def ready(self) -> bool: ...

    @property
    def n_ctx(self) -> int: ...

    @property
    def model_name(self) -> str: ...

    def generate_stream(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.62,
        top_p: float = 0.9,
        frequency_penalty: float = 0.2,
        presence_penalty: float = 0.0,
        max_new_tokens: int = 1024,
        enable_thinking: bool = False,
    ) -> Iterator[RKLLMStreamChunk]: ...

    def abort(self) -> None: ...

    def close(self) -> None: ...


def _default_cpu_mask_for_platform(platform: str) -> int:
    # RK3576 (4xA53 + 4xA72) and RK3588: big cores are CPU 4-7 (ADR-0004)
    if platform.strip().lower() in ("rk3576", "rk3588"):
        return (1 << 4) | (1 << 5) | (1 << 6) | (1 << 7)
    return (1 << 0) | (1 << 1) | (1 << 2) | (1 << 3)


class RKLLMRuntimeBinding:
    """Thread-safe ctypes wrapper around Rockchip librkllmrt.so (v1.3.1)."""

    def __init__(
        self,
        *,
        model_path: str,
        lib_path: str = "librkllmrt.so",
        platform: str = "rk3576",
        max_context_len: int = 2048,
        max_new_tokens: int = 1024,
        cpu_mask: int | None = None,
        enabled_cpus_num: int = 4,
    ) -> None:
        self._model_path = model_path
        self._model_name = os.path.basename(model_path) or DEFAULT_RKLLM_MODEL_NAME
        self._n_ctx = max_context_len
        self._default_max_new_tokens = max_new_tokens
        self._ready = False
        self._run_lock = threading.Lock()
        self._active_queue: queue.Queue[RKLLMStreamChunk] | None = None
        self._utf8_buf = bytearray()
        self._aborted = False
        self._last_template_key: tuple[str, bool] | None = None

        self._lib = ctypes.CDLL(lib_path)
        self._handle = ctypes.c_void_p()

        self._bind_symbols()

        self._cb_fn = LLMResultCallbackType(self._on_result)
        self._cb_struct = RKLLMCallback()
        self._cb_struct.result_callback = self._cb_fn
        self._cb_struct.result_userdata = None
        self._cb_struct.tokenizer_callback = LLMTokenizerCallbackType()
        self._cb_struct.tokenizer_userdata = None
        self._cb_struct.embed_callback = LLMGetEmbedCallbackType()
        self._cb_struct.embed_userdata = None

        param = self._create_default_param()
        param.model_path = model_path.encode("utf-8")
        param.max_context_len = max_context_len
        param.max_new_tokens = max_new_tokens
        param.top_k = 20
        param.top_p = 0.9
        param.temperature = 0.62
        param.repeat_penalty = 1.05
        param.frequency_penalty = 0.2
        param.presence_penalty = 0.0
        param.n_keep = 0
        param.skip_special_token = True
        param.ignore_eos_token = False
        param.is_async = False
        param.extend_param.base_domain_id = 0
        param.extend_param.embed_flash = 1
        param.extend_param.n_batch = 1
        param.extend_param.use_cross_attn = 0
        param.extend_param.enabled_cpus_num = enabled_cpus_num
        param.extend_param.enabled_cpus_mask = (
            cpu_mask
            if cpu_mask is not None
            else _default_cpu_mask_for_platform(platform)
        )

        ret = self._rkllm_init(
            ctypes.byref(self._handle),
            ctypes.byref(param),
            ctypes.byref(self._cb_struct),
        )
        if ret != 0:
            raise RuntimeError(
                f"rkllm_init failed with code {ret} for model={model_path}"
            )
        self._ready = True
        logger.info(
            "RKLLM runtime initialized model=%s n_ctx=%d platform=%s cpu_mask=0x%x",
            self._model_name,
            self._n_ctx,
            platform,
            param.extend_param.enabled_cpus_mask,
        )

    def _bind_symbols(self) -> None:
        self._create_default_param = self._lib.rkllm_createDefaultParam
        self._create_default_param.argtypes = []
        self._create_default_param.restype = RKLLMParam

        self._rkllm_init = self._lib.rkllm_init
        self._rkllm_init.argtypes = [
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(RKLLMParam),
            ctypes.POINTER(RKLLMCallback),
        ]
        self._rkllm_init.restype = ctypes.c_int

        self._rkllm_run = self._lib.rkllm_run
        self._rkllm_run.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(RKLLMInput),
            ctypes.POINTER(RKLLMInferParam),
            ctypes.c_void_p,
        ]
        self._rkllm_run.restype = ctypes.c_int

        self._rkllm_abort = self._lib.rkllm_abort
        self._rkllm_abort.argtypes = [ctypes.c_void_p]
        self._rkllm_abort.restype = ctypes.c_int

        self._rkllm_clear_kv = self._lib.rkllm_clear_kv_cache
        self._rkllm_clear_kv.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_int),
        ]
        self._rkllm_clear_kv.restype = ctypes.c_int

        self._rkllm_set_chat_template = self._lib.rkllm_set_chat_template
        self._rkllm_set_chat_template.argtypes = [
            ctypes.c_void_p,
            ctypes.c_char_p,
            ctypes.c_char_p,
            ctypes.c_char_p,
        ]
        self._rkllm_set_chat_template.restype = ctypes.c_int

        self._rkllm_destroy = self._lib.rkllm_destroy
        self._rkllm_destroy.argtypes = [ctypes.c_void_p]
        self._rkllm_destroy.restype = ctypes.c_int

    @property
    def ready(self) -> bool:
        return self._ready

    @property
    def n_ctx(self) -> int:
        return self._n_ctx

    @property
    def model_name(self) -> str:
        return self._model_name

    def _on_result(
        self,
        result_ptr: Any,
        _userdata: Any,
        state: int,
    ) -> int:
        q = self._active_queue
        if q is None:
            return 0

        if state == LLMCallState.RKLLM_RUN_NORMAL:
            raw_bytes = result_ptr.contents.text if result_ptr else None
            if raw_bytes:
                self._utf8_buf.extend(raw_bytes)
                try:
                    decoded = self._utf8_buf.decode("utf-8")
                    self._utf8_buf.clear()
                except UnicodeDecodeError:
                    decoded = ""
                if decoded:
                    q.put(RKLLMStreamChunk(delta=decoded))
        elif state == LLMCallState.RKLLM_RUN_FINISH:
            leftover = ""
            if self._utf8_buf:
                leftover = self._utf8_buf.decode("utf-8", errors="replace")
                self._utf8_buf.clear()
            perf = result_ptr.contents.perf if result_ptr else None
            gen_tokens = (
                int(perf.generate_tokens)
                if perf is not None and perf.generate_tokens >= 0
                else None
            )
            prefill_tokens = (
                int(perf.prefill_tokens)
                if perf is not None and perf.prefill_tokens >= 0
                else None
            )
            q.put(
                RKLLMStreamChunk(
                    delta=leftover,
                    done=True,
                    finish_reason="aborted" if self._aborted else "stop",
                    generated_tokens=gen_tokens,
                    prefill_tokens=prefill_tokens,
                )
            )
        elif state == LLMCallState.RKLLM_RUN_ERROR:
            self._utf8_buf.clear()
            q.put(
                RKLLMStreamChunk(
                    done=True,
                    error="RKLLM runtime reported RKLLM_RUN_ERROR",
                    finish_reason="error",
                )
            )
        return 0

    def generate_stream(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.62,
        top_p: float = 0.9,
        frequency_penalty: float = 0.2,
        presence_penalty: float = 0.0,
        max_new_tokens: int = 1024,
        enable_thinking: bool = False,
    ) -> Iterator[RKLLMStreamChunk]:
        with self._run_lock:
            chunk_q: queue.Queue[RKLLMStreamChunk] = queue.Queue()
            self._active_queue = chunk_q
            self._utf8_buf.clear()
            self._aborted = False

            template_key = (system_prompt, bool(enable_thinking))
            if template_key != self._last_template_key:
                sys_wrapped = f"<|im_start|>system\n{system_prompt}<|im_end|>\n"
                postfix = (
                    QWEN3_PROMPT_POSTFIX_THINK
                    if enable_thinking
                    else QWEN3_PROMPT_POSTFIX_NO_THINK
                )
                self._rkllm_set_chat_template(
                    self._handle,
                    sys_wrapped.encode("utf-8"),
                    QWEN3_PROMPT_PREFIX.encode("utf-8"),
                    postfix.encode("utf-8"),
                )
                self._last_template_key = template_key

            # Always start each rewrite segment from clean KV cache
            self._rkllm_clear_kv(self._handle, 0, None, None)

            sampling = RKLLMSamplingParam()
            sampling.top_k = 20
            sampling.top_p = float(top_p)
            sampling.temperature = float(temperature)
            sampling.repeat_penalty = 1.05
            sampling.frequency_penalty = float(frequency_penalty)
            sampling.presence_penalty = float(presence_penalty)
            sampling.mirostat = 0
            sampling.mirostat_tau = 5.0
            sampling.mirostat_eta = 0.1

            infer_param = RKLLMInferParam()
            ctypes.memset(ctypes.byref(infer_param), 0, ctypes.sizeof(RKLLMInferParam))
            infer_param.mode = RKLLMInferMode.RKLLM_INFER_GENERATE
            infer_param.sampling_params = ctypes.pointer(sampling)
            infer_param.keep_history = 0
            infer_param.max_new_tokens = int(
                max_new_tokens if max_new_tokens > 0 else self._default_max_new_tokens
            )

            role_bytes = b"user"
            prompt_bytes = user_prompt.encode("utf-8")
            rk_input = RKLLMInput()
            rk_input.role = role_bytes
            rk_input.enable_thinking = ctypes.c_bool(bool(enable_thinking))
            rk_input.input_type = RKLLMInputType.RKLLM_INPUT_PROMPT
            rk_input.prompt_input = prompt_bytes

            def _worker() -> None:
                try:
                    rc = self._rkllm_run(
                        self._handle,
                        ctypes.byref(rk_input),
                        ctypes.byref(infer_param),
                        None,
                    )
                    if rc != 0 and not self._aborted:
                        chunk_q.put(
                            RKLLMStreamChunk(
                                done=True,
                                error=f"rkllm_run returned error code {rc}",
                                finish_reason="error",
                            )
                        )
                except (OSError, RuntimeError, ValueError, TypeError) as exc:  # pragma: no cover
                    chunk_q.put(
                        RKLLMStreamChunk(
                            done=True,
                            error=f"rkllm_run raised {type(exc).__name__}: {exc}",
                            finish_reason="error",
                        )
                    )

            worker_thread = threading.Thread(target=_worker, daemon=True)
            worker_thread.start()

            try:
                while True:
                    try:
                        item = chunk_q.get(timeout=0.2)
                    except queue.Empty:
                        if not worker_thread.is_alive():
                            break
                        continue
                    yield item
                    if item.done:
                        break
            finally:
                if worker_thread.is_alive():
                    self.abort()
                    worker_thread.join(timeout=5.0)
                self._active_queue = None

    def abort(self) -> None:
        self._aborted = True
        if self._ready and self._handle:
            try:
                self._rkllm_abort(self._handle)
            except (OSError, RuntimeError, ValueError) as exc:  # pragma: no cover
                logger.warning("rkllm_abort failed err=%s", type(exc).__name__)

    def close(self) -> None:
        if self._ready and self._handle:
            self._ready = False
            try:
                self._rkllm_destroy(self._handle)
            finally:
                self._handle = ctypes.c_void_p()


# =============================================================================
# 3. Orchestrator-Side RKLLM InferenceEngine Adapter (ADR-0001)
# =============================================================================


class RKLLMServerAdapter(InferenceEngine):
    """InferenceEngine adapter for the local RK3576 RKLLM NPU server (ADR-0001).

    Communicates with local `rkllm_server.py` (default `http://127.0.0.1:8182`) over
    OpenAI-compatible SSE streaming, while preserving all orchestration invariants:
    - 3 rewrite mode presets with `enable_thinking=False`
    - Per-request `ThinkingFilter` defense-in-depth
    - Real NPU token count from `timings.predicted_n` / `usage.completion_tokens`
    - Immediate HTTP stream close + best-effort `POST /abort` on task cancellation
    - Graceful fallback to conservative token estimation when `/tokenize` is absent
    """

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_RKLLM_BASE_URL,
        configured_n_ctx: int = 2048,
        model_name: str = DEFAULT_RKLLM_MODEL_NAME,
        thinking_tags: Sequence[str] = ("think", "thinking"),
        request_timeout_s: float = 120.0,
        health_timeout_s: float = 5.0,
        transport: httpx.AsyncBaseTransport | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.configured_n_ctx = configured_n_ctx
        self.model_name = model_name
        self._thinking_tags = tuple(thinking_tags)
        self._request_timeout_s = request_timeout_s
        self._health_timeout_s = health_timeout_s
        self._transport = transport

        if client is not None:
            self._client: httpx.AsyncClient | None = client
            self._owns_client = False
        else:
            self._client = None
            self._owns_client = True

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            timeout = httpx.Timeout(
                connect=10.0,
                read=self._request_timeout_s,
                write=30.0,
                pool=10.0,
            )
            self._client = httpx.AsyncClient(
                base_url=self.base_url,
                timeout=timeout,
                transport=self._transport,
            )
        return self._client

    def _build_chat_payload(self, request: RewriteRequest) -> dict[str, Any]:
        preset = MODE_PRESETS[request.mode]
        payload: dict[str, Any] = {
            "model": self.model_name,
            "messages": build_chat_messages(
                request.mode, request.text, request.context_anchor
            ),
            "temperature": preset.temperature,
            "top_p": preset.top_p,
            "frequency_penalty": preset.frequency_penalty,
            "presence_penalty": preset.presence_penalty,
            "stream": True,
            "stream_options": {"include_usage": True},
            "enable_thinking": False,
            "chat_template_kwargs": {"enable_thinking": False},
        }
        if request.max_tokens is not None:
            payload["max_tokens"] = request.max_tokens
        return payload

    async def _send_abort_best_effort(self) -> None:
        try:
            await self._get_client().post("/abort", timeout=2.0)
        except (httpx.HTTPError, OSError, RuntimeError):
            pass

    async def stream_rewrite(self, request: RewriteRequest) -> AsyncIterator[StreamEvent]:
        payload = self._build_chat_payload(request)
        thinking_filter = ThinkingFilter(tag_names=self._thinking_tags)
        output_parts: list[str] = []
        finish_reason = "stop"
        timings_tokens: int | None = None
        usage_tokens: int | None = None
        completed = False

        try:
            async with self._get_client().stream(
                "POST",
                "/v1/chat/completions",
                json=payload,
                headers={"Accept": "text/event-stream"},
            ) as response:
                response.raise_for_status()
                async for raw_line in response.aiter_lines():
                    line = raw_line.strip()
                    if not line or line.startswith(":"):
                        continue
                    if not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if not data_str:
                        continue
                    if data_str == "[DONE]":
                        break

                    try:
                        chunk = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue

                    if not isinstance(chunk, dict):
                        continue

                    t_val = _extract_nonneg_int(chunk.get("timings"), "predicted_n")
                    if t_val is not None:
                        timings_tokens = t_val

                    u_val = _extract_nonneg_int(chunk.get("usage"), "completion_tokens")
                    if u_val is not None:
                        usage_tokens = u_val

                    choices = chunk.get("choices")
                    if not isinstance(choices, list) or not choices:
                        continue
                    choice = choices[0]
                    if not isinstance(choice, dict):
                        continue

                    fr = choice.get("finish_reason")
                    if isinstance(fr, str) and fr:
                        finish_reason = fr

                    delta = choice.get("delta")
                    if not isinstance(delta, dict):
                        continue

                    content = delta.get("content")
                    if isinstance(content, str) and content:
                        filtered = thinking_filter.feed(content)
                        if filtered:
                            output_parts.append(filtered)
                            yield StreamDeltaEvent(
                                delta=filtered,
                                timestamp=time.monotonic(),
                                delta_tokens=None,
                            )

            tail = thinking_filter.finalize()
            if tail:
                output_parts.append(tail)
                yield StreamDeltaEvent(
                    delta=tail,
                    timestamp=time.monotonic(),
                    delta_tokens=None,
                )

            if timings_tokens is not None:
                generated_tokens = timings_tokens
            elif usage_tokens is not None:
                generated_tokens = usage_tokens
            else:
                final_text = "".join(output_parts)
                generated_tokens = estimate_tokens(final_text) if final_text else 0

            completed = True
            yield StreamEndEvent(
                finish_reason=finish_reason,
                generated_tokens=generated_tokens,
                timestamp=time.monotonic(),
            )
        except (asyncio.CancelledError, GeneratorExit):
            if not completed:
                await asyncio.shield(self._send_abort_best_effort())
            raise

    async def count_tokens(self, text: str) -> int:
        if not text:
            return 0
        return estimate_tokens(text)

    async def count_prompt_tokens(
        self,
        mode: RewriteMode,
        text: str,
        context_anchor: str | None = None,
    ) -> int:
        combined = build_prompt_text_for_counting(mode, text, context_anchor)
        # Add small ChatML framing overhead for conservative safety
        return estimate_tokens(combined) + 16

    async def get_context_info(self) -> EngineContextInfo:
        try:
            response = await self._get_client().get(
                "/props", timeout=self._health_timeout_s
            )
        except httpx.HTTPError:
            return EngineContextInfo(
                n_ctx=self.configured_n_ctx,
                tokenizer_source=BudgetSource.ESTIMATE,
                warnings=[
                    f"读取 rkllm-server /props 失败，已回退至配置 n_ctx={self.configured_n_ctx}"
                ],
            )

        if response.status_code != 200:
            return EngineContextInfo(
                n_ctx=self.configured_n_ctx,
                tokenizer_source=BudgetSource.ESTIMATE,
                warnings=[
                    (
                        f"读取 rkllm-server /props 失败（HTTP {response.status_code}），"
                        f"已回退至配置 n_ctx={self.configured_n_ctx}"
                    )
                ],
            )

        try:
            data = response.json()
        except ValueError:
            return EngineContextInfo(
                n_ctx=self.configured_n_ctx,
                tokenizer_source=BudgetSource.ESTIMATE,
                warnings=[
                    f"解析 rkllm-server /props 响应失败，已回退至配置 n_ctx={self.configured_n_ctx}"
                ],
            )

        n_ctx = _extract_n_ctx_from_props(data) or self.configured_n_ctx
        tok_src_raw = (
            data.get("tokenizer_source") if isinstance(data, dict) else None
        )
        tok_source = (
            BudgetSource.ENGINE
            if tok_src_raw == BudgetSource.ENGINE.value
            else BudgetSource.ESTIMATE
        )
        return EngineContextInfo(
            n_ctx=n_ctx,
            tokenizer_source=tok_source,
            warnings=[],
        )

    async def check_health(self) -> EngineState:
        try:
            response = await self._get_client().get(
                "/health", timeout=self._health_timeout_s
            )
        except (httpx.HTTPError, OSError):
            return EngineState.ERROR

        status_text = _parse_health_status_text(response)
        if response.status_code == 200:
            if "loading" in status_text:
                return EngineState.LOADING
            if "error" in status_text:
                return EngineState.ERROR
            return EngineState.READY

        if response.status_code == 503:
            if "error" in status_text and "loading" not in status_text:
                return EngineState.ERROR
            return EngineState.LOADING

        return EngineState.ERROR

    async def close(self) -> None:
        if self._owns_client and self._client is not None:
            client = self._client
            self._client = None
            await client.aclose()
