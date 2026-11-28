from __future__ import annotations

import pytest

from app.orchestrator import SpeedTracker
from app.segmenter import reassemble_segments, segment_text, trim_segment_output


def test_segmenter_preserves_paragraphs_blank_lines_and_intra_paragraph_splits() -> None:
    long_para = ("中文长句子用于测试句末标点切分效果。" * 25)  # 450 chars
    raw = f"第一段。\n\n{long_para}\n最后一段。"

    drafts = segment_text(raw, max_chars=200)
    assert len(drafts) >= 4
    # First paragraph preserves \n\n
    assert drafts[0].input_text == "第一段。"
    assert drafts[0].separator_after == "\n\n"
    # Last paragraph has empty separator
    assert drafts[-1].input_text == "最后一段。"
    assert drafts[-1].separator_after == ""
    # Second-to-last (end of long_para) has \n
    assert drafts[-2].separator_after == "\n"
    # Earlier pieces of long_para have empty string separator
    assert drafts[1].separator_after == ""

    # Exact lossless round-trip when outputs == inputs
    reassembled = reassemble_segments([(d.input_text, d.separator_after) for d in drafts])
    assert reassembled == raw


def test_segmenter_hard_splits_unpunctuated_long_text() -> None:
    raw = "字" * 650
    drafts = segment_text(raw, max_chars=300)
    assert [len(d.input_text) for d in drafts] == [300, 300, 50]
    assert [d.separator_after for d in drafts] == ["", "", ""]
    assert reassemble_segments([(d.input_text, d.separator_after) for d in drafts]) == raw


def test_trim_segment_output_preserves_internal_newlines() -> None:
    assert trim_segment_output("  \n行一\n行二\n  ") == "行一\n行二"
    assert trim_segment_output("\t\r\n段落内容\r\n第二行\r\n\t") == "段落内容\n第二行"


def test_speed_tracker_3s_window_and_calibration_ratio() -> None:
    now = [100.0]
    tracker = SpeedTracker(window_s=3.0, cold_start_ratio=0.7, clock=lambda: now[0])
    tracker.start_segment(now[0])

    # Cold start: 0.7 tok/char. Over 1.0s we emit 100 chars -> 100 * 0.7 / 1.0 = 70.0 tok/s
    now[0] = 100.5
    tracker.record_delta(chars=50, timestamp=now[0])
    now[0] = 101.0
    tracker.record_delta(chars=50, timestamp=now[0])
    assert tracker.estimate(now[0]) == pytest.approx(70.0, rel=1e-3)

    # Advance to t=104.0 (beyond 3s window); old entries at 100.5 and 101.0 expire!
    now[0] = 104.0
    tracker.record_delta(chars=30, timestamp=now[0])
    # Window is full 3.0s, only 30 chars inside [101.0, 104.0] -> 30 * 0.7 / 3.0 = 7.0 tok/s
    assert tracker.estimate(now[0]) == pytest.approx(7.0, rel=1e-3)

    # Complete segment with real ratio: 120 tokens / 100 chars = 1.2 tok/char
    tracker.record_segment_completed(output_chars=100, generated_tokens=120)
    assert tracker.tok_per_char_ratio == pytest.approx(1.2, rel=1e-6)

    # Next segment uses updated 1.2 calibration ratio
    now[0] = 110.0
    tracker.start_segment(now[0])
    now[0] = 111.0
    tracker.record_delta(chars=50, timestamp=now[0])
    # 50 * 1.2 / 1.0 = 60.0 tok/s
    assert tracker.estimate(now[0]) == pytest.approx(60.0, rel=1e-3)
