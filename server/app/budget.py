from __future__ import annotations

import logging
import math
from dataclasses import dataclass

from app.config import AppConfig
from app.inference.base import (
    InferenceEngine,
    build_prompt_text_for_counting,
    estimate_tokens,
)
from app.models import BudgetSource, EngineState, RewriteMode
from app.segmenter import (
    SegmentDraft,
    compute_input_hash,
    segment_text,
    split_sentences,
    split_text_to_max_chars,
)

logger = logging.getLogger(__name__)

_DEFAULT_ESTIMATE_WARNING = "推理引擎分词计数不可用，当前已降级为保守 Token 估算（estimate）"


class BudgetUnsatisfiableError(ValueError):
    """Raised when the effective context window cannot fit even a 1-char request."""


@dataclass(frozen=True, slots=True)
class BudgetStatus:
    """Snapshot of context window parameters, tokenizer source, and fallback warnings."""

    engine_state: EngineState
    n_ctx: int
    effective_context_tokens: int
    tokenizer_source: BudgetSource
    warnings: list[str]


@dataclass(frozen=True, slots=True)
class BudgetCheck:
    """Result of evaluating a single text piece against the context budget formula."""

    fits: bool
    input_tokens: int
    request_tokens: int
    max_tokens: int
    effective_context_tokens: int
    budget_source: BudgetSource


@dataclass(frozen=True, slots=True)
class SubRequestPlan:
    """Single inference call planned for a segment (or one of its internal sub-requests)."""

    text: str
    max_tokens: int
    context_anchor: str | None
    separator_after: str
    input_tokens: int
    request_tokens: int


@dataclass(frozen=True, slots=True)
class SegmentationPlan:
    """Result of budget-validated segmentation (submit-time or pre-execution re-check)."""

    drafts: list[SegmentDraft]
    budget_source: BudgetSource
    status: BudgetStatus


def extract_context_anchor(
    prev_output: str | None, *, max_chars: int = 50
) -> str | None:
    """Extract the last sentence (<= max_chars) of the previous segment's rewritten output.

    Returns None when prev_output is empty or max_chars <= 0.
    Never returns multi-sentence full previous segment content (spec.md Section 6).
    """
    if not prev_output or max_chars <= 0:
        return None

    normalized = prev_output.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return None

    lines = [line.strip() for line in normalized.splitlines() if line.strip()]
    if not lines:
        return None
    tail_line = lines[-1]

    sentences = [s.strip() for s in split_sentences(tail_line) if s.strip()]
    last_sentence = sentences[-1] if sentences else tail_line
    if len(last_sentence) > max_chars:
        last_sentence = last_sentence[-max_chars:]
    return last_sentence or None


def _longest_suffix_prefix_overlap(reference: str, target: str) -> int:
    """Return length of the longest suffix of `reference` that is a prefix of `target`."""
    max_len = min(len(reference), len(target))
    for length in range(max_len, 0, -1):
        if reference.endswith(target[:length]):
            return length
    return 0


def _longest_prefix_in_reference(reference: str, target: str, min_overlap: int) -> int:
    """Return length of the longest prefix of `target` appearing contiguously in `reference`."""
    max_len = min(len(reference), len(target))
    if max_len < min_overlap:
        return 0
    for length in range(max_len, min_overlap - 1, -1):
        if target[:length] in reference:
            return length
    return 0


def dedup_anchor_prefix(
    output: str,
    *,
    anchor: str | None = None,
    prev_output: str | None = None,
    min_overlap: int = 10,
) -> tuple[str, bool]:
    """Strip duplicated prefix (>= min_overlap consecutive chars) matching anchor or prev ending.

    Returns (cleaned_output, was_deduped).
    """
    if not output or min_overlap <= 0:
        return output, False

    best_overlap = 0

    if anchor:
        clean_anchor = anchor.strip()
        if clean_anchor:
            best_overlap = max(
                best_overlap,
                _longest_suffix_prefix_overlap(clean_anchor, output),
                _longest_prefix_in_reference(clean_anchor, output, min_overlap),
            )

    if prev_output:
        clean_prev = prev_output.strip()
        if clean_prev:
            best_overlap = max(
                best_overlap,
                _longest_suffix_prefix_overlap(clean_prev, output),
            )

    if best_overlap < min_overlap:
        return output, False

    cleaned = output[best_overlap:].lstrip(" \t\r\n")
    return cleaned, True


def _dedupe_warnings(warnings: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for w in warnings:
        if w and w not in seen:
            seen.add(w)
            result.append(w)
    return result


class ContextBudgetManager:
    """Engine-agnostic context window budget planner & two-stage validator (spec.md §2).

    Depends strictly on `InferenceEngine` (`check_health`, `get_context_info`,
    `count_tokens`, `count_prompt_tokens`) and `AppConfig`. Never reads `n_batch`.
    """

    def __init__(self, *, engine: InferenceEngine, config: AppConfig) -> None:
        self._engine = engine
        self._config = config
        self._cached_status = BudgetStatus(
            engine_state=EngineState.READY,
            n_ctx=config.n_ctx,
            effective_context_tokens=self._effective_context(config.n_ctx),
            tokenizer_source=BudgetSource.ENGINE,
            warnings=[],
        )

    def _effective_context(self, n_ctx: int) -> int:
        return min(n_ctx, self._config.quality_window_tokens)

    def get_cached_status(self) -> BudgetStatus:
        return self._cached_status

    def update_engine_state(self, engine_state: EngineState) -> BudgetStatus:
        """Update cached engine state on non-ready transitions without calling /props."""
        cur = self._cached_status
        tokenizer_source = (
            cur.tokenizer_source
            if engine_state == EngineState.READY
            else BudgetSource.ESTIMATE
        )
        warnings = list(cur.warnings)
        if tokenizer_source == BudgetSource.ESTIMATE and not warnings:
            warnings.append(_DEFAULT_ESTIMATE_WARNING)
        status = BudgetStatus(
            engine_state=engine_state,
            n_ctx=cur.n_ctx,
            effective_context_tokens=cur.effective_context_tokens,
            tokenizer_source=tokenizer_source,
            warnings=_dedupe_warnings(warnings),
        )
        self._cached_status = status
        return status

    async def refresh_status(self) -> BudgetStatus:
        """Query engine health & context info, applying safe fallbacks and warnings."""
        warnings: list[str] = []

        try:
            engine_state = await self._engine.check_health()
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Engine health check failed; degrading budget to estimate err=%s",
                type(exc).__name__,
            )
            engine_state = EngineState.ERROR
            warnings.append("推理引擎健康检查失败，已回退至配置上下文与保守估算")

        n_ctx = self._config.n_ctx
        tokenizer_source = BudgetSource.ESTIMATE

        try:
            ctx_info = await self._engine.get_context_info()
            warnings.extend(ctx_info.warnings)
            if ctx_info.n_ctx > 0:
                n_ctx = ctx_info.n_ctx
            else:
                warnings.append("推理引擎返回无效 n_ctx，已回退至配置值")
            tokenizer_source = ctx_info.tokenizer_source
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Engine get_context_info failed; falling back to config n_ctx err=%s",
                type(exc).__name__,
            )
            warnings.append(
                "无法从推理引擎读取 /props 上下文信息，已回退至配置 n_ctx 与保守估算"
            )
            tokenizer_source = BudgetSource.ESTIMATE

        if engine_state != EngineState.READY:
            tokenizer_source = BudgetSource.ESTIMATE

        if tokenizer_source == BudgetSource.ESTIMATE and not warnings:
            warnings.append(_DEFAULT_ESTIMATE_WARNING)

        status = BudgetStatus(
            engine_state=engine_state,
            n_ctx=n_ctx,
            effective_context_tokens=self._effective_context(n_ctx),
            tokenizer_source=tokenizer_source,
            warnings=_dedupe_warnings(warnings),
        )
        self._cached_status = status
        return status

    def _record_runtime_degradation(self, warning: str) -> None:
        cur = self._cached_status
        warnings = _dedupe_warnings([*cur.warnings, warning])
        self._cached_status = BudgetStatus(
            engine_state=cur.engine_state,
            n_ctx=cur.n_ctx,
            effective_context_tokens=cur.effective_context_tokens,
            tokenizer_source=BudgetSource.ESTIMATE,
            warnings=warnings,
        )

    async def _count_input_and_request_tokens(
        self,
        *,
        text: str,
        mode: RewriteMode,
        context_anchor: str | None,
        use_engine: bool,
        require_engine: bool = False,
    ) -> tuple[int, int, BudgetSource]:
        if use_engine:
            try:
                input_tokens = await self._engine.count_tokens(text)
                request_tokens = await self._engine.count_prompt_tokens(
                    mode, text, context_anchor
                )
                return input_tokens, request_tokens, BudgetSource.ENGINE
            except Exception as exc:
                logger.warning(
                    "Engine token count failed; falling back to estimate err=%s",
                    type(exc).__name__,
                )
                self._record_runtime_degradation(
                    "推理引擎 Token 计数失败，已降级为保守估算（estimate）"
                )
                if require_engine:
                    raise

        input_tokens = estimate_tokens(text)
        prompt_text = build_prompt_text_for_counting(mode, text, context_anchor)
        request_tokens = estimate_tokens(prompt_text)
        return input_tokens, request_tokens, BudgetSource.ESTIMATE

    async def evaluate_budget(
        self,
        text: str,
        mode: RewriteMode,
        *,
        context_anchor: str | None = None,
        use_engine: bool = True,
        effective_context: int | None = None,
        require_engine: bool = False,
    ) -> BudgetCheck:
        """Apply T_request + T_output + T_margin <= T_context with clamped T_output."""
        t_context = (
            effective_context
            if effective_context is not None
            else self._cached_status.effective_context_tokens
        )
        t_input, t_request, source = await self._count_input_and_request_tokens(
            text=text,
            mode=mode,
            context_anchor=context_anchor,
            use_engine=use_engine,
            require_engine=require_engine,
        )
        available_output = t_context - t_request - self._config.safety_margin_tokens
        min_out = self._config.min_output_tokens

        if available_output < min_out:
            return BudgetCheck(
                fits=False,
                input_tokens=t_input,
                request_tokens=t_request,
                max_tokens=0,
                effective_context_tokens=t_context,
                budget_source=source,
            )

        desired_output = math.ceil(t_input * self._config.output_ratio)
        t_output = max(min_out, min(desired_output, available_output))
        return BudgetCheck(
            fits=True,
            input_tokens=t_input,
            request_tokens=t_request,
            max_tokens=t_output,
            effective_context_tokens=t_context,
            budget_source=source,
        )

    def _split_over_budget_text(self, text: str, check: BudgetCheck) -> list[str]:
        """Split a single over-budget text block strictly smaller along natural boundaries."""
        if len(text) <= 1:
            raise BudgetUnsatisfiableError(
                f"Effective context ({check.effective_context_tokens} tokens) "
                "cannot fit prompt, safety margin, and min_output_tokens"
            )

        available_output = (
            check.effective_context_tokens
            - check.request_tokens
            - self._config.safety_margin_tokens
        )
        excess = max(1, self._config.min_output_tokens - available_output)
        if check.input_tokens > 0:
            allowed_input_tokens = max(1, check.input_tokens - excess)
            ratio = allowed_input_tokens / check.input_tokens
            target_chars = max(1, min(len(text) - 1, int(len(text) * ratio * 0.9)))
        else:
            target_chars = max(1, len(text) // 2)

        pieces = split_text_to_max_chars(text, max_chars=target_chars)
        if len(pieces) <= 1:
            mid = max(1, len(text) // 2)
            pieces = [text[:mid], text[mid:]]
        return [p for p in pieces if p]

    async def _refine_drafts_to_budget(
        self,
        drafts: list[SegmentDraft],
        *,
        mode: RewriteMode,
        use_engine: bool,
        effective_context: int,
        require_engine: bool = False,
    ) -> tuple[list[SegmentDraft], BudgetSource]:
        """Validate every heuristic draft and recursively split any piece over budget."""
        refined: list[SegmentDraft] = []
        active_use_engine = use_engine
        used_source = BudgetSource.ENGINE if use_engine else BudgetSource.ESTIMATE

        # Iterative worklist preserves exact order and separator_after
        worklist: list[tuple[str, str]] = [
            (d.input_text, d.separator_after) for d in drafts
        ]
        while worklist:
            piece_text, sep_after = worklist.pop(0)
            check = await self.evaluate_budget(
                piece_text,
                mode,
                context_anchor=None,
                use_engine=active_use_engine,
                effective_context=effective_context,
                require_engine=require_engine,
            )
            if check.budget_source == BudgetSource.ESTIMATE:
                active_use_engine = False
                used_source = BudgetSource.ESTIMATE

            if check.fits:
                refined.append(
                    SegmentDraft(
                        input_text=piece_text,
                        input_hash=compute_input_hash(piece_text),
                        separator_after=sep_after,
                    )
                )
            else:
                sub_pieces = self._split_over_budget_text(piece_text, check)
                # Push sub-pieces back to front in order; only the last keeps sep_after
                last_idx = len(sub_pieces) - 1
                to_prepend = [
                    (sub, sep_after if idx == last_idx else "")
                    for idx, sub in enumerate(sub_pieces)
                ]
                worklist = to_prepend + worklist

        return refined, used_source

    async def segment_for_submit(
        self, text: str, *, mode: RewriteMode
    ) -> SegmentationPlan:
        """Stage 1: heuristic segmentation (~300 chars) validated with available counter."""
        status = await self.refresh_status()
        drafts = segment_text(text, max_chars=self._config.heuristic_segment_chars)
        if not drafts:
            return SegmentationPlan(
                drafts=[],
                budget_source=status.tokenizer_source,
                status=status,
            )

        use_engine = status.tokenizer_source == BudgetSource.ENGINE
        refined, budget_source = await self._refine_drafts_to_budget(
            drafts,
            mode=mode,
            use_engine=use_engine,
            effective_context=status.effective_context_tokens,
            require_engine=False,
        )
        return SegmentationPlan(
            drafts=refined,
            budget_source=budget_source,
            status=self._cached_status,
        )

    async def resegment_for_execution(
        self, text: str, *, mode: RewriteMode
    ) -> SegmentationPlan | None:
        """Stage 2a: re-segment an `estimate` job with exact engine counting before seg 0.

        Returns None when exact engine counting is still unavailable or fails.
        """
        status = await self.refresh_status()
        if (
            status.engine_state != EngineState.READY
            or status.tokenizer_source != BudgetSource.ENGINE
        ):
            return None

        drafts = segment_text(text, max_chars=self._config.heuristic_segment_chars)
        if not drafts:
            return None

        try:
            refined, budget_source = await self._refine_drafts_to_budget(
                drafts,
                mode=mode,
                use_engine=True,
                effective_context=status.effective_context_tokens,
                require_engine=True,
            )
        except BudgetUnsatisfiableError:
            raise
        except Exception:  # noqa: BLE001
            return None

        if budget_source != BudgetSource.ENGINE:
            return None

        return SegmentationPlan(
            drafts=refined,
            budget_source=BudgetSource.ENGINE,
            status=self._cached_status,
        )

    async def plan_segment_subrequests(
        self,
        *,
        text: str,
        mode: RewriteMode,
        context_anchor: str | None = None,
    ) -> list[SubRequestPlan]:
        """Stage 2b: verify exact budget before a segment request; split into sub-requests if needed.

        Keeps job `seg_total` and `seg_index` untouched by returning >= 1 sequential
        SubRequestPlans whose outputs are concatenated into the single segment.
        """
        status = await self.refresh_status()
        use_engine = status.tokenizer_source == BudgetSource.ENGINE
        t_context = status.effective_context_tokens

        plans: list[SubRequestPlan] = []
        # Queue of (piece_text, separator_after, piece_anchor)
        worklist: list[tuple[str, str, str | None]] = [(text, "", context_anchor)]

        while worklist:
            piece_text, sep_after, piece_anchor = worklist.pop(0)
            check = await self.evaluate_budget(
                piece_text,
                mode,
                context_anchor=piece_anchor,
                use_engine=use_engine,
                effective_context=t_context,
                require_engine=False,
            )
            if check.budget_source == BudgetSource.ESTIMATE:
                use_engine = False

            if check.fits:
                plans.append(
                    SubRequestPlan(
                        text=piece_text,
                        max_tokens=check.max_tokens,
                        context_anchor=piece_anchor,
                        separator_after=sep_after,
                        input_tokens=check.input_tokens,
                        request_tokens=check.request_tokens,
                    )
                )
            else:
                if len(piece_text) <= 1 and piece_anchor is not None:
                    # Drop anchor only as a last resort if a 1-char piece + anchor cannot fit
                    worklist.insert(0, (piece_text, sep_after, None))
                    continue

                sub_pieces = self._split_over_budget_text(piece_text, check)
                last_idx = len(sub_pieces) - 1
                to_prepend: list[tuple[str, str, str | None]] = []
                for idx, sub in enumerate(sub_pieces):
                    sub_anchor = piece_anchor if idx == 0 else None
                    sub_sep = sep_after if idx == last_idx else ""
                    to_prepend.append((sub, sub_sep, sub_anchor))
                worklist = to_prepend + worklist

        return plans

    @staticmethod
    def _split_into_two_halves(text: str) -> tuple[str, str]:
        """Split a text piece into 2 non-empty balanced halves along sentence boundaries if possible."""
        if len(text) <= 1:
            return text, ""
        sentences = [s for s in split_sentences(text) if s]
        if len(sentences) >= 2:
            target = len(text) / 2.0
            best_split = 1
            best_dist = float("inf")
            acc = 0
            for idx in range(1, len(sentences)):
                acc += len(sentences[idx - 1])
                dist = abs(acc - target)
                if dist < best_dist:
                    best_dist = dist
                    best_split = idx
            left = "".join(sentences[:best_split])
            right = "".join(sentences[best_split:])
            if left and right:
                return left, right
        mid = max(1, len(text) // 2)
        return text[:mid], text[mid:]

    async def plan_truncation_retry_subrequests(
        self,
        *,
        mode: RewriteMode,
        previous_plans: list[SubRequestPlan],
        truncated_sub_indices: set[int] | None = None,
    ) -> list[SubRequestPlan]:
        """Plan the single allowed retry after a `finish_reason=length` truncation (spec.md §4).

        For each truncated sub-request:
          - If remaining context budget permits increasing `max_tokens` strictly above the
            previous value (`available_output > prev.max_tokens`), raise `max_tokens` to
            `available_output`.
          - Otherwise split that sub-request into 2 balanced sub-requests (keeping job
            `seg_total` untouched) and evaluate budgets for each half.
        """
        status = await self.refresh_status()
        use_engine = status.tokenizer_source == BudgetSource.ENGINE
        t_context = status.effective_context_tokens
        margin = self._config.safety_margin_tokens

        target_indices = (
            truncated_sub_indices
            if truncated_sub_indices
            else set(range(len(previous_plans)))
        )

        retry_plans: list[SubRequestPlan] = []
        for idx, prev in enumerate(previous_plans):
            if idx not in target_indices:
                retry_plans.append(prev)
                continue

            available_output = t_context - prev.request_tokens - margin
            if available_output > prev.max_tokens:
                retry_plans.append(
                    SubRequestPlan(
                        text=prev.text,
                        max_tokens=available_output,
                        context_anchor=prev.context_anchor,
                        separator_after=prev.separator_after,
                        input_tokens=prev.input_tokens,
                        request_tokens=prev.request_tokens,
                    )
                )
                continue

            # No remaining headroom to increase max_tokens -> split into 2 sub-requests
            left_text, right_text = self._split_into_two_halves(prev.text)
            if not right_text:
                retry_plans.append(prev)
                continue

            halves = [
                (left_text, "", prev.context_anchor),
                (right_text, prev.separator_after, None),
            ]
            for half_text, half_sep, half_anchor in halves:
                check = await self.evaluate_budget(
                    half_text,
                    mode,
                    context_anchor=half_anchor,
                    use_engine=use_engine,
                    effective_context=t_context,
                    require_engine=False,
                )
                if check.budget_source == BudgetSource.ESTIMATE:
                    use_engine = False
                if check.fits:
                    retry_plans.append(
                        SubRequestPlan(
                            text=half_text,
                            max_tokens=check.max_tokens,
                            context_anchor=half_anchor,
                            separator_after=half_sep,
                            input_tokens=check.input_tokens,
                            request_tokens=check.request_tokens,
                        )
                    )
                else:
                    sub_sub = await self.plan_segment_subrequests(
                        text=half_text,
                        mode=mode,
                        context_anchor=half_anchor,
                    )
                    if sub_sub:
                        for sub_idx, sp in enumerate(sub_sub):
                            is_last = sub_idx == len(sub_sub) - 1
                            retry_plans.append(
                                SubRequestPlan(
                                    text=sp.text,
                                    max_tokens=sp.max_tokens,
                                    context_anchor=sp.context_anchor,
                                    separator_after=half_sep if is_last else sp.separator_after,
                                    input_tokens=sp.input_tokens,
                                    request_tokens=sp.request_tokens,
                                )
                            )

        return retry_plans
