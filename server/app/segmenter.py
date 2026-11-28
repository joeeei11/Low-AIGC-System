from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass

# Split on newline runs (including blank lines that contain only spaces/tabs)
_PARAGRAPH_SPLIT_RE = re.compile(r"(\n(?:[ \t]*\n)*)")
# Sentence-ending punctuation with optional trailing closing quotes/brackets
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?；;…])[”’\"'」』》）】\)]*")
# Secondary clause punctuation for over-long sentences
_CLAUSE_SPLIT_RE = re.compile(r"(?<=[，,、：:])[”’\"'」』》）】\)]*")


@dataclass(frozen=True, slots=True)
class SegmentDraft:
    """Unsaved text segment produced by segmentation, with structure metadata."""

    input_text: str
    input_hash: str
    separator_after: str


def compute_input_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def trim_segment_output(raw: str) -> str:
    """Trim leading and trailing whitespace only, preserving internal newlines."""
    normalized = raw.replace("\r\n", "\n").replace("\r", "\n")
    return normalized.strip()


def reassemble_segments(segments: Sequence[tuple[str, str]]) -> str:
    """Reassemble (output_text, separator_after) pairs in order.

    Restores exact paragraph/blank-line/intra-paragraph separators between adjacent
    completed segments without appending a dangling separator after the last piece.
    """
    if not segments:
        return ""
    parts: list[str] = []
    last_idx = len(segments) - 1
    for idx, (text, sep) in enumerate(segments):
        parts.append(text)
        if idx < last_idx:
            parts.append(sep)
    return "".join(parts)


def _split_keeping_delimiters(text: str, pattern: re.Pattern[str]) -> list[str]:
    pieces: list[str] = []
    start = 0
    for match in pattern.finditer(text):
        end = match.end()
        if end > start:
            pieces.append(text[start:end])
            start = end
    if start < len(text):
        pieces.append(text[start:])
    return pieces


def _pack_units(units: Sequence[str], max_chars: int) -> list[str]:
    chunks: list[str] = []
    current = ""
    for unit in units:
        if not unit:
            continue
        if len(unit) > max_chars:
            if current:
                chunks.append(current)
                current = ""
            # Hard-slice overly long indivisible unit
            for i in range(0, len(unit), max_chars):
                chunks.append(unit[i : i + max_chars])
            continue
        if not current:
            current = unit
        elif len(current) + len(unit) <= max_chars:
            current += unit
        else:
            chunks.append(current)
            current = unit
    if current:
        chunks.append(current)
    return chunks


def split_sentences(text: str) -> list[str]:
    """Split text into sentences keeping Chinese/English sentence-ending punctuation."""
    return _split_keeping_delimiters(text, _SENTENCE_SPLIT_RE)


def split_text_to_max_chars(text: str, max_chars: int) -> list[str]:
    """Split a single text block along sentence -> clause -> hard-length boundaries."""
    if max_chars <= 0:
        raise ValueError("max_chars must be positive")
    return _split_long_paragraph(text, max_chars=max_chars)


def _split_long_paragraph(paragraph: str, max_chars: int) -> list[str]:
    if len(paragraph) <= max_chars:
        return [paragraph]

    # Step 1: sentence boundaries
    sentences = _split_keeping_delimiters(paragraph, _SENTENCE_SPLIT_RE)
    expanded: list[str] = []
    for sent in sentences:
        if len(sent) <= max_chars:
            expanded.append(sent)
        else:
            # Step 2: clause boundaries
            clauses = _split_keeping_delimiters(sent, _CLAUSE_SPLIT_RE)
            expanded.extend(clauses)

    # Step 3: greedy packing with safe hard-slice fallback
    return _pack_units(expanded, max_chars)


def segment_text(text: str, max_chars: int = 300) -> list[SegmentDraft]:
    """Segment Chinese text by natural paragraphs -> sentence punctuation -> safe length.

    Preserves exact separator_after ('\\n\\n', '\\n', or '' for intra-paragraph splits)
    so reassembly restores the original paragraph and blank-line layout.
    """
    if max_chars <= 0:
        raise ValueError("max_chars must be positive")

    normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return []

    tokens = _PARAGRAPH_SPLIT_RE.split(normalized)
    paragraphs: list[tuple[str, str]] = []

    idx = 0
    while idx < len(tokens):
        body = tokens[idx].strip()
        raw_sep = tokens[idx + 1] if idx + 1 < len(tokens) else ""
        # Normalize blank lines with spaces/tabs to pure newline runs
        sep = "\n" * raw_sep.count("\n") if raw_sep else ""
        if body:
            paragraphs.append((body, sep))
        idx += 2

    if not paragraphs:
        return []

    # Ensure last paragraph carries no trailing separator
    last_body, _ = paragraphs[-1]
    paragraphs[-1] = (last_body, "")

    drafts: list[SegmentDraft] = []
    for para_body, para_sep in paragraphs:
        pieces = _split_long_paragraph(para_body, max_chars=max_chars)
        last_piece_idx = len(pieces) - 1
        for p_idx, piece in enumerate(pieces):
            sep_after = para_sep if p_idx == last_piece_idx else ""
            drafts.append(
                SegmentDraft(
                    input_text=piece,
                    input_hash=compute_input_hash(piece),
                    separator_after=sep_after,
                )
            )
    return drafts
