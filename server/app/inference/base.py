from __future__ import annotations

import asyncio
import math
import time
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from app.models import MODE_PRESETS, BudgetSource, EngineState, RewriteMode


def format_context_anchor_prompt(anchor: str) -> str:
    """Format the reference-only context anchor instruction (spec.md Section 6)."""
    return f"【上文参考（仅作人称与语气参考，禁止输出或复述此句）】：{anchor}\n"


def build_user_message(text: str, context_anchor: str | None = None) -> str:
    """Build the user-role message carrying optional reference-only context anchor."""
    if context_anchor:
        return f"{format_context_anchor_prompt(context_anchor)}请改写以下正文：\n{text}"
    return f"请改写以下正文：\n{text}"


def build_prompt_text_for_counting(
    mode: RewriteMode,
    text: str,
    context_anchor: str | None = None,
) -> str:
    """Assemble full prompt text (system + user + optional anchor) for token counting."""
    preset = MODE_PRESETS[mode]
    user_msg = build_user_message(text, context_anchor)
    return f"{preset.system_prompt}\n{user_msg}"


def estimate_tokens(text: str) -> int:
    """Conservative fallback token estimator (spec.md Section 2).

    Non-ASCII characters count as 1 token each; ASCII characters count as 0.5 token each.
    """
    if not text:
        return 0
    ascii_chars = sum(1 for ch in text if ord(ch) < 128)
    non_ascii_chars = len(text) - ascii_chars
    return non_ascii_chars + math.ceil(ascii_chars * 0.5)


@dataclass(slots=True)
class RewriteRequest:
    """Normalized request passed from orchestrator to any InferenceEngine."""

    text: str
    mode: RewriteMode
    max_tokens: int | None = None
    context_anchor: str | None = None
    job_id: str | None = None
    seg_index: int | None = None


@dataclass(slots=True)
class StreamDeltaEvent:
    """Normalized incremental output event (already stripped of thinking/reasoning)."""

    delta: str
    timestamp: float
    delta_tokens: int | None = None


@dataclass(slots=True)
class StreamEndEvent:
    """Normalized terminal event for a single segment/sub-request stream."""

    finish_reason: str
    generated_tokens: int
    timestamp: float


StreamEvent = StreamDeltaEvent | StreamEndEvent


@dataclass(slots=True)
class EngineContextInfo:
    """Context window and tokenizer availability reported by an InferenceEngine."""

    n_ctx: int
    tokenizer_source: BudgetSource
    warnings: list[str] = field(default_factory=list)


class InferenceEngine(ABC):
    """Unified inference engine abstraction (ADR-0001).

    Concrete adapters (llama-server, future RKLLM, or FakeInferenceEngine) implement
    this interface so scheduling, persistence, and HTTP/WS layers remain engine-agnostic.
    """

    @abstractmethod
    def stream_rewrite(self, request: RewriteRequest) -> AsyncIterator[StreamEvent]:
        """Stream normalized delta events followed by a single StreamEndEvent."""

    @abstractmethod
    async def count_tokens(self, text: str) -> int:
        """Return token count for raw text using the engine's tokenizer."""

    async def count_prompt_tokens(
        self,
        mode: RewriteMode,
        text: str,
        context_anchor: str | None = None,
    ) -> int:
        """Return token count for a full formatted prompt (override for chat templates)."""
        combined = build_prompt_text_for_counting(mode, text, context_anchor)
        return await self.count_tokens(combined)

    @abstractmethod
    async def get_context_info(self) -> EngineContextInfo:
        """Return current n_ctx, tokenizer_source, and any engine warnings."""

    @abstractmethod
    async def check_health(self) -> EngineState:
        """Return current EngineState (ready / loading / error)."""

    async def close(self) -> None:
        """Release underlying resources (HTTP clients, handles, etc.)."""
        return


class FakeInferenceEngine(InferenceEngine):
    """Deterministic fake streaming engine for Testing Seam 1 and local development."""

    def __init__(
        self,
        *,
        engine_state: EngineState = EngineState.READY,
        n_ctx: int = 2048,
        tokenizer_source: BudgetSource = BudgetSource.ENGINE,
        warnings: list[str] | None = None,
        chunk_delay_s: float = 0.0,
        chunk_size: int = 4,
        finish_reason: str = "stop",
        rewrite_fn: Callable[[RewriteRequest], Sequence[str]] | None = None,
        tokens_fn: Callable[[str, RewriteRequest], int] | None = None,
        before_chunk_hook: Callable[[RewriteRequest, int, str], Any] | None = None,
        count_tokens_fn: Callable[[str], int] | None = None,
        count_prompt_tokens_fn: Callable[[RewriteMode, str, str | None], int]
        | None = None,
    ) -> None:
        self.engine_state = engine_state
        self.n_ctx = n_ctx
        self.tokenizer_source = tokenizer_source
        self.warnings = list(warnings) if warnings is not None else []
        self.chunk_delay_s = chunk_delay_s
        self.chunk_size = max(1, chunk_size)
        self.finish_reason = finish_reason
        self._rewrite_fn = rewrite_fn
        self._tokens_fn = tokens_fn
        self._before_chunk_hook = before_chunk_hook
        self._count_tokens_fn = count_tokens_fn
        self._count_prompt_tokens_fn = count_prompt_tokens_fn
        self.calls: list[RewriteRequest] = []
        self.aborted_calls: list[RewriteRequest] = []
        self.closed: bool = False

    async def stream_rewrite(self, request: RewriteRequest) -> AsyncIterator[StreamEvent]:
        self.calls.append(request)
        if self._rewrite_fn is not None:
            chunks = list(self._rewrite_fn(request))
        else:
            rewritten = f"已润色：{request.text}"
            chunks = [
                rewritten[i : i + self.chunk_size]
                for i in range(0, len(rewritten), self.chunk_size)
            ]

        collected: list[str] = []
        try:
            for idx, chunk in enumerate(chunks):
                if self._before_chunk_hook is not None:
                    res = self._before_chunk_hook(request, idx, chunk)
                    if asyncio.iscoroutine(res):
                        await res
                if self.chunk_delay_s > 0:
                    await asyncio.sleep(self.chunk_delay_s)
                collected.append(chunk)
                yield StreamDeltaEvent(
                    delta=chunk,
                    timestamp=time.monotonic(),
                    delta_tokens=None,
                )

            full_output = "".join(collected)
            if self._tokens_fn is not None:
                gen_tokens = self._tokens_fn(full_output, request)
            else:
                gen_tokens = max(1, estimate_tokens(full_output.strip()))

            yield StreamEndEvent(
                finish_reason=self.finish_reason,
                generated_tokens=gen_tokens,
                timestamp=time.monotonic(),
            )
        except (asyncio.CancelledError, GeneratorExit):
            self.aborted_calls.append(request)
            raise

    async def count_tokens(self, text: str) -> int:
        if self._count_tokens_fn is not None:
            return self._count_tokens_fn(text)
        return estimate_tokens(text)

    async def count_prompt_tokens(
        self,
        mode: RewriteMode,
        text: str,
        context_anchor: str | None = None,
    ) -> int:
        if self._count_prompt_tokens_fn is not None:
            return self._count_prompt_tokens_fn(mode, text, context_anchor)
        return await super().count_prompt_tokens(mode, text, context_anchor)

    async def get_context_info(self) -> EngineContextInfo:
        return EngineContextInfo(
            n_ctx=self.n_ctx,
            tokenizer_source=self.tokenizer_source,
            warnings=list(self.warnings),
        )

    async def check_health(self) -> EngineState:
        return self.engine_state

    async def close(self) -> None:
        self.closed = True
