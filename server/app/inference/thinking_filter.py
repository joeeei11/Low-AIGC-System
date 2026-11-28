from __future__ import annotations

from collections.abc import Sequence
from enum import Enum


class FilterState(str, Enum):
    """Streaming state machine states for ThinkingFilter (spec.md Section 3)."""

    NORMAL = "NORMAL"
    PENDING_TAG = "PENDING_TAG"
    THINKING = "THINKING"


class ThinkingFilter:
    """Stateful streaming filter that strips thinking tag blocks across arbitrary chunks.

    Each segment/sub-request MUST use its own ThinkingFilter instance. Never performs
    per-frame regex replacement: partial tags split across SSE chunks (e.g. `<thi` + `nk>`,
    `</thi` + `nk>`) are buffered in `PENDING_TAG` or matched incrementally in `THINKING`.
    Orphan closing tags, unclosed thinking blocks, and trailing partial `<...` tags are
    discarded and never emitted to callers.
    """

    def __init__(
        self,
        tag_names: Sequence[str] = ("think", "thinking"),
        *,
        case_sensitive: bool = False,
    ) -> None:
        self._case_sensitive = case_sensitive
        normalized = tuple(
            (name if case_sensitive else name.lower())
            for name in tag_names
            if name and name.strip()
        )
        self._open_tags: dict[str, str] = {f"<{name}>": name for name in normalized}
        self._close_tags: dict[str, str] = {f"</{name}>": name for name in normalized}
        self._valid_prefixes: set[str] = set()
        for tag in (*self._open_tags.keys(), *self._close_tags.keys()):
            for end in range(1, len(tag)):
                self._valid_prefixes.add(tag[:end])

        self._state: FilterState = FilterState.NORMAL
        self._pending_buf: str = ""
        self._active_close_tag: str | None = None
        self._close_buf: str = ""

    @property
    def state(self) -> FilterState:
        return self._state

    def _norm(self, text: str) -> str:
        return text if self._case_sensitive else text.lower()

    def feed(self, chunk: str) -> str:
        """Consume an incremental text chunk and return only safe non-thinking text."""
        if not chunk:
            return ""
        if not self._open_tags:
            return chunk

        out: list[str] = []
        pos = 0
        length = len(chunk)

        while pos < length:
            if self._state == FilterState.NORMAL:
                lt_idx = chunk.find("<", pos)
                if lt_idx == -1:
                    out.append(chunk[pos:])
                    break
                if lt_idx > pos:
                    out.append(chunk[pos:lt_idx])
                self._pending_buf = "<"
                self._state = FilterState.PENDING_TAG
                pos = lt_idx + 1

            elif self._state == FilterState.PENDING_TAG:
                ch = chunk[pos]
                pos += 1
                if ch == "<":
                    # Previous '<...' could not be a valid tag; flush it and start a new candidate
                    out.append(self._pending_buf)
                    self._pending_buf = "<"
                    continue

                candidate = self._pending_buf + ch
                norm_cand = self._norm(candidate)

                if norm_cand in self._open_tags:
                    tag_name = self._open_tags[norm_cand]
                    self._active_close_tag = f"</{tag_name}>"
                    self._pending_buf = ""
                    self._close_buf = ""
                    self._state = FilterState.THINKING
                elif norm_cand in self._close_tags:
                    # Orphan closing tag in NORMAL flow -> discard silently
                    self._pending_buf = ""
                    self._state = FilterState.NORMAL
                elif norm_cand in self._valid_prefixes:
                    self._pending_buf = candidate
                else:
                    # Confirmed not a thinking tag -> flush verbatim
                    out.append(candidate)
                    self._pending_buf = ""
                    self._state = FilterState.NORMAL

            else:  # FilterState.THINKING
                target = self._active_close_tag
                if not target:
                    self._state = FilterState.NORMAL
                    continue

                if not self._close_buf:
                    lt_idx = chunk.find("<", pos)
                    if lt_idx == -1:
                        break
                    self._close_buf = "<"
                    pos = lt_idx + 1
                else:
                    ch = chunk[pos]
                    pos += 1
                    if ch == "<":
                        self._close_buf = "<"
                        continue

                    candidate = self._close_buf + ch
                    norm_cand = self._norm(candidate)
                    if norm_cand == target:
                        self._close_buf = ""
                        self._active_close_tag = None
                        self._state = FilterState.NORMAL
                    elif target.startswith(norm_cand):
                        self._close_buf = candidate
                    else:
                        self._close_buf = ""

        return "".join(out)

    def finalize(self) -> str:
        """Flush stream end. Discards any incomplete tag prefix or unclosed thinking block."""
        self._pending_buf = ""
        self._close_buf = ""
        self._active_close_tag = None
        self._state = FilterState.NORMAL
        return ""
