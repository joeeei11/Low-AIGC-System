from __future__ import annotations

import re
from collections.abc import Iterable
from difflib import SequenceMatcher

from app.models import QualityWarning, WarningType

# Date expressions: Chinese full/partial dates and ISO/slash/dotted dates.
# Ordered longest-first so e.g. `2025年3月1日` matches as a single span before `2025年3月` or `3月1日`.
_DATE_RE = re.compile(
    r"(?:"
    r"\d{4}\s*年\s*(?:0?[1-9]|1[0-2])\s*月\s*(?:0?[1-9]|[12]\d|3[01])\s*[日号]"
    r"|\d{4}\s*年\s*(?:0?[1-9]|1[0-2])\s*月"
    r"|(?:0?[1-9]|1[0-2])\s*月\s*(?:0?[1-9]|[12]\d|3[01])\s*[日号]"
    r"|(?<![A-Za-z0-9_.-])\d{4}[-/](?:0?[1-9]|1[0-2])(?:[-/](?:0?[1-9]|[12]\d|3[01]))?(?![A-Za-z0-9_.-])"
    r"|(?<![A-Za-z0-9_.-])\d{4}\.(?:0?[1-9]|1[0-2])\.(?:0?[1-9]|[12]\d|3[01])(?![A-Za-z0-9_.-])"
    r")"
)

# Alphanumeric tokens potentially joined by '.' or '-' (filtered to require >= 1 ASCII letter).
_ALNUM_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_])[A-Za-z0-9_]+(?:[.-][A-Za-z0-9_]+)*(?![A-Za-z0-9_])"
)

# Standalone Arabic numbers, decimals, thousand-grouped numbers, and percentages.
_NUMBER_RE = re.compile(r"(?<!\d)\d+(?:,\d{3})*(?:\.\d+)?(?:[%％‰])?")

# Chinese book-title marks and Chinese/ASCII quotation marks.
_QUOTE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"《([^《》\n]+)》"),
    re.compile(r"“([^“”\n]+)”"),
    re.compile(r"「([^「」\n]+)」"),
    re.compile(r"『([^『』\n]+)』"),
    re.compile(r'"([^"\n]+)"'),
)

_LOW_CHANGE_THRESHOLD = 0.95


def _dedupe_preserve_order(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


def _diff_items(
    source_items: list[str], output_items: list[str]
) -> tuple[list[str], list[str]]:
    src_ordered = _dedupe_preserve_order(source_items)
    out_ordered = _dedupe_preserve_order(output_items)
    src_set = set(src_ordered)
    out_set = set(out_ordered)
    missing = [item for item in src_ordered if item not in out_set]
    added = [item for item in out_ordered if item not in src_set]
    return missing, added


def _mask_spans(text: str, spans: list[tuple[int, int]]) -> str:
    if not spans:
        return text
    chars = list(text)
    for start, end in spans:
        for i in range(start, end):
            chars[i] = " "
    return "".join(chars)


def _extract_dates(text: str) -> tuple[list[str], list[tuple[int, int]]]:
    items: list[str] = []
    spans: list[tuple[int, int]] = []
    for m in _DATE_RE.finditer(text):
        normalized = re.sub(r"\s+", "", m.group(0))
        items.append(normalized)
        spans.append(m.span())
    return items, spans


def _extract_latin(text: str) -> tuple[list[str], list[tuple[int, int]]]:
    items: list[str] = []
    spans: list[tuple[int, int]] = []
    for m in _ALNUM_TOKEN_RE.finditer(text):
        token = m.group(0)
        if any(ch.isascii() and ch.isalpha() for ch in token):
            items.append(token)
            spans.append(m.span())
    return items, spans


def _extract_numbers(
    text: str, *, excluded_spans: list[tuple[int, int]]
) -> list[str]:
    masked = _mask_spans(text, excluded_spans)
    items: list[str] = []
    for m in _NUMBER_RE.finditer(masked):
        raw = m.group(0).replace("％", "%")
        items.append(raw)
    return items


def _extract_quoted(text: str) -> list[str]:
    matches: list[tuple[int, str]] = []
    for pattern in _QUOTE_PATTERNS:
        for m in pattern.finditer(text):
            inner = m.group(1).strip()
            if inner:
                matches.append((m.start(), inner))
    matches.sort(key=lambda pair: pair[0])
    return [inner for _, inner in matches]


def _compute_similarity(source_text: str, output_text: str) -> float:
    norm_src = "".join(source_text.split())
    norm_out = "".join(output_text.split())
    if not norm_src or not norm_out:
        return 0.0
    return SequenceMatcher(None, norm_src, norm_out).ratio()


def detect_quality_warnings(
    source_text: str,
    output_text: str,
    *,
    low_change_threshold: float = _LOW_CHANGE_THRESHOLD,
) -> list[QualityWarning]:
    """Compare source and rewritten segment text and produce non-blocking quality warnings.

    Detects (spec.md Section 8):
      - `number`: Arabic numbers, decimals, percentages (outside date/latin tokens)
      - `date`: Chinese & ISO/slash/dotted date expressions
      - `latin`: English words, acronyms, model identifiers
      - `quoted`: phrases inside 《...》, “...”, 「...」, 『...』, "..."
      - `low_change`: source/output similarity >= 95% (`missing=[]`, `added=[]`)

    Quality warnings NEVER trigger automatic retries.
    """
    if not source_text or not output_text:
        return []

    warnings: list[QualityWarning] = []

    src_dates, src_date_spans = _extract_dates(source_text)
    out_dates, out_date_spans = _extract_dates(output_text)

    src_latin, src_latin_spans = _extract_latin(source_text)
    out_latin, out_latin_spans = _extract_latin(output_text)

    src_numbers = _extract_numbers(
        source_text, excluded_spans=src_date_spans + src_latin_spans
    )
    out_numbers = _extract_numbers(
        output_text, excluded_spans=out_date_spans + out_latin_spans
    )

    src_quoted = _extract_quoted(source_text)
    out_quoted = _extract_quoted(output_text)

    for wtype, src_items, out_items in (
        (WarningType.NUMBER, src_numbers, out_numbers),
        (WarningType.DATE, src_dates, out_dates),
        (WarningType.LATIN, src_latin, out_latin),
        (WarningType.QUOTED, src_quoted, out_quoted),
    ):
        missing, added = _diff_items(src_items, out_items)
        if missing or added:
            warnings.append(QualityWarning(type=wtype, missing=missing, added=added))

    if _compute_similarity(source_text, output_text) >= low_change_threshold:
        warnings.append(
            QualityWarning(type=WarningType.LOW_CHANGE, missing=[], added=[])
        )

    return warnings
