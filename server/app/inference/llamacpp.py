from __future__ import annotations

import json
import logging
import time
from collections.abc import AsyncIterator, Sequence
from typing import Any

import httpx

from app.inference.base import (
    EngineContextInfo,
    InferenceEngine,
    RewriteRequest,
    StreamDeltaEvent,
    StreamEndEvent,
    StreamEvent,
    build_user_message,
    estimate_tokens,
)
from app.inference.thinking_filter import ThinkingFilter
from app.models import MODE_PRESETS, BudgetSource, EngineState, RewriteMode

logger = logging.getLogger(__name__)

DEFAULT_MODEL_NAME = "qwen3-merged-aigc_zhv3-Q4_K_M.gguf"


def build_chat_messages(
    mode: RewriteMode,
    text: str,
    context_anchor: str | None = None,
) -> list[dict[str, str]]:
    """Build OpenAI-compatible chat messages shared by /apply-template and /v1/chat/completions."""
    preset = MODE_PRESETS[mode]
    return [
        {"role": "system", "content": preset.system_prompt},
        {"role": "user", "content": build_user_message(text, context_anchor)},
    ]


def _extract_n_ctx_from_props(payload: Any) -> int | None:
    """Extract positive integer n_ctx from llama-server /props JSON payload."""
    if not isinstance(payload, dict):
        return None
    dgs = payload.get("default_generation_settings")
    if isinstance(dgs, dict):
        val = dgs.get("n_ctx")
        if isinstance(val, int) and not isinstance(val, bool) and val > 0:
            return val
    val = payload.get("n_ctx")
    if isinstance(val, int) and not isinstance(val, bool) and val > 0:
        return val
    return None


def _extract_nonneg_int(mapping: Any, key: str) -> int | None:
    if not isinstance(mapping, dict):
        return None
    val = mapping.get(key)
    if isinstance(val, int) and not isinstance(val, bool) and val >= 0:
        return val
    return None


def _parse_health_status_text(response: httpx.Response) -> str:
    try:
        data = response.json()
    except ValueError:
        return response.text.strip().lower()
    if isinstance(data, dict):
        status = data.get("status")
        if isinstance(status, str):
            return status.strip().lower()
        err = data.get("error")
        if isinstance(err, dict):
            msg = err.get("message")
            if isinstance(msg, str):
                return msg.strip().lower()
        elif isinstance(err, str):
            return err.strip().lower()
    return ""


class LlamaServerAdapter(InferenceEngine):
    """Real inference engine adapter for local llama.cpp `llama-server` (ADR-0001).

    Encapsulates:
    - 3 rewrite mode presets with anti-thinking parameters (`stream=True`, `reasoning="off"`,
      `reasoning_format="none"`, `chat_template_kwargs={"enable_thinking": False}`)
    - Direct adapter-level dropping of `reasoning_content`
    - Per-request stateful `ThinkingFilter` over SSE `content` deltas
    - Accurate completion token counting (`timings.predicted_n` -> `usage.completion_tokens`
      -> fallback `POST /tokenize` on filtered output text; never SSE frame count)
    - `/props` context size discovery with warning fallback
    - Exact prompt token counting via `POST /apply-template` + `POST /tokenize`
    - `/health` mapping (`ready` / `loading` / `error`)
    - Immediate underlying `httpx` stream closure on cancellation
    """

    def __init__(
        self,
        *,
        base_url: str = "http://127.0.0.1:8181",
        configured_n_ctx: int = 2048,
        model_name: str = DEFAULT_MODEL_NAME,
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
            "reasoning": "off",
            "reasoning_format": "none",
            "chat_template_kwargs": {"enable_thinking": False},
        }
        if request.max_tokens is not None:
            payload["max_tokens"] = request.max_tokens
        return payload

    async def stream_rewrite(self, request: RewriteRequest) -> AsyncIterator[StreamEvent]:
        """Stream filtered delta events followed by a single StreamEndEvent.

        Closes the underlying `httpx` streaming response immediately upon normal exit,
        exception, `asyncio.CancelledError`, or generator `aclose()`.
        """
        payload = self._build_chat_payload(request)
        thinking_filter = ThinkingFilter(tag_names=self._thinking_tags)
        output_parts: list[str] = []
        finish_reason = "stop"
        timings_tokens: int | None = None
        usage_tokens: int | None = None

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
                    logger.warning(
                        "Skipping malformed SSE JSON frame job_id=%s seg_index=%s",
                        request.job_id,
                        request.seg_index,
                    )
                    continue

                if not isinstance(chunk, dict):
                    continue

                # Prefer timings.predicted_n; also record usage.completion_tokens
                t_val = _extract_nonneg_int(chunk.get("timings"), "predicted_n")
                if t_val is None:
                    t_val = _extract_nonneg_int(chunk.get("timings"), "completion_tokens")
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

                # Explicitly ignore reasoning_content / reasoning at the adapter boundary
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
            if not final_text:
                generated_tokens = 0
            else:
                try:
                    generated_tokens = await self.count_tokens(final_text)
                except (
                    httpx.HTTPError,
                    OSError,
                    RuntimeError,
                    TypeError,
                    ValueError,
                ) as exc:
                    logger.warning(
                        "Fallback /tokenize failed after stream end; using estimate err=%s",
                        type(exc).__name__,
                    )
                    generated_tokens = estimate_tokens(final_text)

        yield StreamEndEvent(
            finish_reason=finish_reason,
            generated_tokens=generated_tokens,
            timestamp=time.monotonic(),
        )

    async def _tokenize_text(
        self,
        text: str,
        *,
        add_special: bool,
        parse_special: bool = False,
    ) -> int:
        if not text:
            return 0
        payload: dict[str, Any] = {
            "content": text,
            "add_special": add_special,
        }
        if parse_special:
            payload["parse_special"] = True

        response = await self._get_client().post(
            "/tokenize",
            json=payload,
            timeout=self._health_timeout_s,
        )
        response.raise_for_status()
        data = response.json()
        tokens = data.get("tokens") if isinstance(data, dict) else None
        if not isinstance(tokens, list):
            raise TypeError("llama-server /tokenize returned unexpected payload")
        return len(tokens)

    async def count_tokens(self, text: str) -> int:
        """Count tokens for raw text via POST /tokenize."""
        return await self._tokenize_text(text, add_special=False, parse_special=False)

    async def count_prompt_tokens(
        self,
        mode: RewriteMode,
        text: str,
        context_anchor: str | None = None,
    ) -> int:
        """Expand exact chat template via POST /apply-template, then count via POST /tokenize."""
        messages = build_chat_messages(mode, text, context_anchor)
        response = await self._get_client().post(
            "/apply-template",
            json={
                "messages": messages,
                "chat_template_kwargs": {"enable_thinking": False},
            },
            timeout=self._health_timeout_s,
        )
        response.raise_for_status()
        data = response.json()
        prompt = data.get("prompt") if isinstance(data, dict) else None
        if not isinstance(prompt, str):
            raise TypeError("llama-server /apply-template returned unexpected payload")
        return await self._tokenize_text(prompt, add_special=True, parse_special=True)

    async def get_context_info(self) -> EngineContextInfo:
        """Query GET /props for real n_ctx; fall back to configured_n_ctx with warning on error."""
        try:
            response = await self._get_client().get(
                "/props", timeout=self._health_timeout_s
            )
        except httpx.HTTPError as exc:
            logger.warning(
                "Failed to fetch llama-server /props; using configured n_ctx=%d err=%s",
                self.configured_n_ctx,
                type(exc).__name__,
            )
            return EngineContextInfo(
                n_ctx=self.configured_n_ctx,
                tokenizer_source=BudgetSource.ESTIMATE,
                warnings=[
                    f"读取 llama-server /props 失败，已回退至配置 n_ctx={self.configured_n_ctx}"
                ],
            )

        if response.status_code != 200:
            logger.warning(
                "llama-server /props returned HTTP %d; using configured n_ctx=%d",
                response.status_code,
                self.configured_n_ctx,
            )
            source = (
                BudgetSource.ESTIMATE
                if response.status_code == 503
                else BudgetSource.ENGINE
            )
            return EngineContextInfo(
                n_ctx=self.configured_n_ctx,
                tokenizer_source=source,
                warnings=[
                    (
                        f"读取 llama-server /props 失败（HTTP {response.status_code}），"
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
                    f"解析 llama-server /props 响应失败，已回退至配置 n_ctx={self.configured_n_ctx}"
                ],
            )

        n_ctx = _extract_n_ctx_from_props(data)
        if n_ctx is None:
            return EngineContextInfo(
                n_ctx=self.configured_n_ctx,
                tokenizer_source=BudgetSource.ENGINE,
                warnings=[
                    f"llama-server /props 未包含有效 n_ctx，已回退至配置 n_ctx={self.configured_n_ctx}"
                ],
            )

        return EngineContextInfo(
            n_ctx=n_ctx,
            tokenizer_source=BudgetSource.ENGINE,
            warnings=[],
        )

    async def check_health(self) -> EngineState:
        """Query GET /health and map to EngineState (ready / loading / error)."""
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
