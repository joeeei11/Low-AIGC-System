from __future__ import annotations

import asyncio
import logging
import sqlite3
import threading
import time
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.config import AppConfig
from app.inference.base import (
    EngineContextInfo,
    FakeInferenceEngine,
    InferenceEngine,
    RewriteRequest,
    StreamDeltaEvent,
    StreamEndEvent,
    StreamEvent,
    estimate_tokens,
)
from app.main import create_app
from app.models import BudgetSource, EngineState, WarningType
from app.quality import detect_quality_warnings
from app.security import NetworkAllowlist


def _make_config(tmp_path: Path, **overrides: Any) -> AppConfig:
    defaults: dict[str, Any] = {
        "db_path": str(tmp_path / "rewriter.db"),
        "node_ip": "192.168.1.50",
        "display_transport": "usb_serial",
        "display_connected": False,
        "checkpoint_interval_s": 600.0,
    }
    defaults.update(overrides)
    return AppConfig(**defaults)


def _wait_for_status(
    client: TestClient,
    job_id: str,
    target_statuses: set[str],
    timeout_s: float = 5.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_s
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        resp = client.get(f"/api/jobs/{job_id}")
        assert resp.status_code == 200
        last = resp.json()
        if last["status"] in target_statuses:
            return last
        time.sleep(0.015)
    raise AssertionError(
        f"Job {job_id} did not reach {target_statuses} in time; last={last}"
    )


class ScriptedStreamEngine(InferenceEngine):
    """Controllable async streaming engine for timeout, empty-output & truncation tests."""

    def __init__(
        self,
        *,
        n_ctx: int = 2048,
        handler: Callable[[RewriteRequest, int], AsyncIterator[StreamEvent]],
    ) -> None:
        self.n_ctx = n_ctx
        self._handler = handler
        self.calls: list[RewriteRequest] = []
        self.closed = False

    async def stream_rewrite(self, request: RewriteRequest) -> AsyncIterator[StreamEvent]:
        call_idx = len(self.calls)
        self.calls.append(request)
        async for ev in self._handler(request, call_idx):
            yield ev

    async def count_tokens(self, text: str) -> int:
        return estimate_tokens(text)

    async def get_context_info(self) -> EngineContextInfo:
        return EngineContextInfo(
            n_ctx=self.n_ctx,
            tokenizer_source=BudgetSource.ENGINE,
            warnings=[],
        )

    async def check_health(self) -> EngineState:
        return EngineState.READY

    async def close(self) -> None:
        self.closed = True


# =============================================================================
# 1. Timeouts: First-token & Inter-token idle -> direct failed (NO retry) + queue advances
# =============================================================================


def test_first_token_timeout_fails_immediately_without_retry_and_advances_queue(
    tmp_path: Path,
) -> None:
    seg_calls: dict[tuple[str | None, int | None], int] = {}

    async def handler(req: RewriteRequest, _idx: int) -> AsyncIterator[StreamEvent]:
        key = (req.job_id, req.seg_index)
        seg_calls[key] = seg_calls.get(key, 0) + 1
        # First job, segment 1 stalls before first token
        if req.text.startswith("第二段触发首字超时"):
            await asyncio.sleep(5.0)
            yield StreamDeltaEvent(delta="太晚了", timestamp=time.monotonic())
            yield StreamEndEvent("stop", 3, time.monotonic())
            return

        out = f"润色完成：{req.text}"
        yield StreamDeltaEvent(delta=out, timestamp=time.monotonic())
        yield StreamEndEvent("stop", max(1, estimate_tokens(out)), time.monotonic())

    engine = ScriptedStreamEngine(handler=handler)
    cfg = _make_config(
        tmp_path,
        first_token_timeout_s=0.08,
        inter_token_timeout_s=0.5,
    )
    app = create_app(config=cfg, engine=engine)

    with TestClient(app) as client:
        r1 = client.post(
            "/api/jobs",
            json={"text": "第一段正常完成。\n\n第二段触发首字超时测试。"},
        )
        assert r1.status_code == 201
        job1_id = r1.json()["job_id"]

        r2 = client.post("/api/jobs", json={"text": "排队中的第二篇稿件。"})
        assert r2.status_code == 201
        job2_id = r2.json()["job_id"]

        detail1 = _wait_for_status(client, job1_id, {"failed"})
        assert detail1["status"] == "failed"
        assert detail1["error"]
        # Segment 0 must be preserved, segment 1 stays pending (not committed)
        assert detail1["seg_done"] == 1
        assert detail1["seg_total"] == 2
        assert detail1["segments"][0]["seg_status"] == "done"
        assert detail1["segments"][1]["seg_status"] == "pending"
        assert detail1["output_text"] is not None
        assert "第一段正常完成" in detail1["output_text"]

        # Strictly NO retry on first-token timeout
        assert seg_calls[(job1_id, 1)] == 1

        # Queue must advance and complete job 2
        detail2 = _wait_for_status(client, job2_id, {"completed"})
        assert detail2["status"] == "completed"
        assert detail2["seg_done"] == 1


def test_inter_token_idle_timeout_fails_immediately_without_retry_and_advances_queue(
    tmp_path: Path,
) -> None:
    seg_calls: dict[tuple[str | None, int | None], int] = {}

    async def handler(req: RewriteRequest, _idx: int) -> AsyncIterator[StreamEvent]:
        key = (req.job_id, req.seg_index)
        seg_calls[key] = seg_calls.get(key, 0) + 1
        if req.text.startswith("第二段触发字间超时"):
            # Deliver first token quickly, then stall before next token
            yield StreamDeltaEvent(delta="先出一句", timestamp=time.monotonic())
            await asyncio.sleep(5.0)
            yield StreamDeltaEvent(delta="永远到不了", timestamp=time.monotonic())
            yield StreamEndEvent("stop", 10, time.monotonic())
            return

        out = f"润色完成：{req.text}"
        yield StreamDeltaEvent(delta=out, timestamp=time.monotonic())
        yield StreamEndEvent("stop", max(1, estimate_tokens(out)), time.monotonic())

    engine = ScriptedStreamEngine(handler=handler)
    cfg = _make_config(
        tmp_path,
        first_token_timeout_s=1.0,
        inter_token_timeout_s=0.08,
    )
    app = create_app(config=cfg, engine=engine)

    with TestClient(app) as client:
        r1 = client.post(
            "/api/jobs",
            json={"text": "第一段正常完成。\n\n第二段触发字间超时测试。"},
        )
        assert r1.status_code == 201
        job1_id = r1.json()["job_id"]

        r2 = client.post("/api/jobs", json={"text": "后续排队的稿件内容。"})
        assert r2.status_code == 201
        job2_id = r2.json()["job_id"]

        detail1 = _wait_for_status(client, job1_id, {"failed"})
        assert detail1["status"] == "failed"
        assert detail1["error"]
        assert detail1["seg_done"] == 1
        assert detail1["segments"][0]["seg_status"] == "done"
        assert detail1["segments"][1]["seg_status"] == "pending"
        # Strictly NO retry on inter-token idle timeout
        assert seg_calls[(job1_id, 1)] == 1

        # Queue advances cleanly
        detail2 = _wait_for_status(client, job2_id, {"completed"})
        assert detail2["status"] == "completed"


# =============================================================================
# 2. Empty Output & Truncation (finish_reason == "length") Retries (max 1)
# =============================================================================


def test_empty_output_retries_once_with_original_params_and_persists_retry_count(
    tmp_path: Path,
) -> None:
    attempts = 0

    async def handler(req: RewriteRequest, _idx: int) -> AsyncIterator[StreamEvent]:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            # Whitespace-only / empty output after thinking filter
            yield StreamDeltaEvent(delta="   \n\t  ", timestamp=time.monotonic())
            yield StreamEndEvent("stop", 2, time.monotonic())
            return
        out = "重试后得到的自然改写结果。"
        yield StreamDeltaEvent(delta=out, timestamp=time.monotonic())
        yield StreamEndEvent("stop", 14, time.monotonic())

    engine = ScriptedStreamEngine(handler=handler)
    cfg = _make_config(tmp_path)
    app = create_app(config=cfg, engine=engine)

    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        assert ws.receive_json()["event"] == "snapshot"
        r = client.post("/api/jobs", json={"text": "这是用来验证空输出自动重试的原文。"})
        assert r.status_code == 201
        job_id = r.json()["job_id"]

        seg_done_events: list[dict[str, Any]] = []
        while True:
            msg = ws.receive_json()
            if msg["event"] == "segment_done":
                seg_done_events.append(msg)
            if msg["event"] == "stats_updated":
                break

        assert attempts == 2
        # Retry uses identical original params (text, mode, max_tokens)
        assert len(engine.calls) == 2
        assert engine.calls[1].text == engine.calls[0].text
        assert engine.calls[1].mode == engine.calls[0].mode
        assert engine.calls[1].max_tokens == engine.calls[0].max_tokens

        assert len(seg_done_events) == 1
        assert seg_done_events[0]["retry_count"] == 1

        detail = client.get(f"/api/jobs/{job_id}").json()
        assert detail["status"] == "completed"
        assert detail["output_text"] == "重试后得到的自然改写结果。"
        assert detail["segments"][0]["retry_count"] == 1


def test_segment_retry_emits_empty_token_delta_reset_before_attempt_1(
    tmp_path: Path,
) -> None:
    attempts = 0

    async def handler(req: RewriteRequest, _idx: int) -> AsyncIterator[StreamEvent]:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            yield StreamDeltaEvent(delta="被截断的废弃前缀", timestamp=time.monotonic())
            yield StreamEndEvent("length", 12, time.monotonic())
            return
        yield StreamDeltaEvent(delta="重试后的完整改写。", timestamp=time.monotonic())
        yield StreamEndEvent("stop", 14, time.monotonic())

    engine = ScriptedStreamEngine(handler=handler)
    cfg = _make_config(tmp_path)
    app = create_app(config=cfg, engine=engine)

    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        assert ws.receive_json()["event"] == "snapshot"
        r = client.post("/api/jobs", json={"text": "验证分片重试时清空流式预览的原文。"})
        assert r.status_code == 201
        job_id = r.json()["job_id"]

        token_deltas: list[dict[str, Any]] = []
        while True:
            msg = ws.receive_json()
            if msg["event"] == "token_delta" and msg["job_id"] == job_id:
                token_deltas.append(msg)
            if msg["event"] == "stats_updated":
                break

    assert attempts == 2
    assert [m["delta"] for m in token_deltas] == [
        "被截断的废弃前缀",
        "",
        "重试后的完整改写。",
    ]
    reset_evt = token_deltas[1]
    assert set(reset_evt.keys()) == {
        "seq",
        "event",
        "job_id",
        "seg_index",
        "delta",
        "tok_per_sec_est",
    }
    assert reset_evt["seg_index"] == 0
    assert reset_evt["tok_per_sec_est"] == 0.0


def test_empty_output_retry_exhausted_fails_preserves_completed_and_advances_queue(
    tmp_path: Path,
) -> None:
    seg_attempts: dict[int, int] = {}

    async def handler(req: RewriteRequest, _idx: int) -> AsyncIterator[StreamEvent]:
        if req.text.startswith("第二段持续空输出"):
            seg_attempts[1] = seg_attempts.get(1, 0) + 1
            yield StreamEndEvent("stop", 0, time.monotonic())
            return
        out = f"顺畅改写：{req.text}"
        yield StreamDeltaEvent(delta=out, timestamp=time.monotonic())
        yield StreamEndEvent("stop", 15, time.monotonic())

    engine = ScriptedStreamEngine(handler=handler)
    cfg = _make_config(tmp_path)
    app = create_app(config=cfg, engine=engine)

    with TestClient(app) as client:
        r1 = client.post(
            "/api/jobs",
            json={"text": "第一段成功改写。\n\n第二段持续空输出测试。"},
        )
        assert r1.status_code == 201
        job1_id = r1.json()["job_id"]

        r2 = client.post("/api/jobs", json={"text": "第二篇正常排队的文章。"})
        assert r2.status_code == 201
        job2_id = r2.json()["job_id"]

        d1 = _wait_for_status(client, job1_id, {"failed"})
        assert d1["status"] == "failed"
        assert d1["error"]
        # At most 1 retry => exactly 2 total calls for segment 1
        assert seg_attempts[1] == 2
        # Completed segment 0 preserved
        assert d1["seg_done"] == 1
        assert d1["segments"][0]["seg_status"] == "done"
        assert d1["segments"][1]["seg_status"] == "pending"

        # Queue advances to job 2
        d2 = _wait_for_status(client, job2_id, {"completed"})
        assert d2["status"] == "completed"


def test_truncation_retry_increases_max_tokens_when_budget_allows(
    tmp_path: Path,
) -> None:
    attempts = 0

    async def handler(req: RewriteRequest, _idx: int) -> AsyncIterator[StreamEvent]:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            yield StreamDeltaEvent(delta="被截断的半截输出", timestamp=time.monotonic())
            yield StreamEndEvent("length", 128, time.monotonic())
            return
        out = "调大输出预算后完整生成的流畅文本。"
        yield StreamDeltaEvent(delta=out, timestamp=time.monotonic())
        yield StreamEndEvent("stop", 32, time.monotonic())

    engine = ScriptedStreamEngine(n_ctx=1024, handler=handler)
    cfg = _make_config(tmp_path, n_ctx=1024, quality_window_tokens=1024)
    app = create_app(config=cfg, engine=engine)

    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        assert ws.receive_json()["event"] == "snapshot"
        r = client.post("/api/jobs", json={"text": "这是一段较短的测试文本用于验证截断时调大输出上限。"})
        assert r.status_code == 201
        job_id = r.json()["job_id"]

        seg_done_events: list[dict[str, Any]] = []
        while True:
            msg = ws.receive_json()
            if msg["event"] == "segment_done":
                seg_done_events.append(msg)
            if msg["event"] == "stats_updated":
                break

        assert attempts == 2
        assert len(engine.calls) == 2
        first_call, retry_call = engine.calls[0], engine.calls[1]
        assert first_call.max_tokens is not None
        assert retry_call.max_tokens is not None
        # Budget had plenty of headroom -> retry increases max_tokens on the same text
        assert retry_call.text == first_call.text
        assert retry_call.max_tokens > first_call.max_tokens

        # Retry still obeys context budget formula: T_request + max_tokens + margin <= effective_ctx
        req_tokens = asyncio.run(
            engine.count_prompt_tokens(retry_call.mode, retry_call.text, retry_call.context_anchor)
        )
        assert req_tokens + retry_call.max_tokens + cfg.safety_margin_tokens <= 1024

        assert seg_done_events[0]["retry_count"] == 1
        detail = client.get(f"/api/jobs/{job_id}").json()
        assert detail["status"] == "completed"
        assert detail["seg_total"] == 1
        assert detail["segments"][0]["retry_count"] == 1
        assert detail["segments"][0]["finish_reason"] == "stop"


def test_truncation_retry_splits_into_two_subrequests_when_budget_has_no_headroom(
    tmp_path: Path,
) -> None:
    # Choose tight n_ctx so initial max_tokens is clamped to available_output (no room to increase!).
    # Standard prompt overhead ~ 136 tokens, safety_margin = 64, min_output = 128.
    # For text of 140 Chinese chars: T_request ~ 276, desired_output = ceil(140 * 1.5) = 210.
    # With n_ctx = 490: available_output = 490 - 276 - 64 = 150 (< 210, >= 128).
    # So attempt 0 gets max_tokens == available_output == 150 (ZERO remaining headroom!).
    text = (
        "这是第一句用于测试预算吃满后截断拆分能力的完整中文句子。"
        "这是第二句用于测试预算吃满后截断拆分能力的完整中文句子。"
        "这是第三句用于测试预算吃满后截断拆分能力的完整中文句子。"
        "这是第四句用于测试预算吃满后截断拆分能力的完整中文句子。"
        "这是第五句用于测试预算吃满后截断拆分能力的完整中文句子。"
    )  # 140 chars

    async def handler(req: RewriteRequest, call_idx: int) -> AsyncIterator[StreamEvent]:
        if call_idx == 0:
            yield StreamDeltaEvent(delta="首次调用发生截断", timestamp=time.monotonic())
            yield StreamEndEvent("length", req.max_tokens or 150, time.monotonic())
            return
        out = f"子片改写（{len(req.text)}字）"
        yield StreamDeltaEvent(delta=out, timestamp=time.monotonic())
        yield StreamEndEvent("stop", 20, time.monotonic())

    engine = ScriptedStreamEngine(n_ctx=490, handler=handler)
    cfg = _make_config(
        tmp_path,
        n_ctx=490,
        quality_window_tokens=1024,
        safety_margin_tokens=64,
        min_output_tokens=128,
    )
    app = create_app(config=cfg, engine=engine)

    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        assert ws.receive_json()["event"] == "snapshot"
        r = client.post("/api/jobs", json={"text": text})
        assert r.status_code == 201
        created = r.json()
        assert created["seg_total"] == 1
        job_id = created["job_id"]

        seg_done_events: list[dict[str, Any]] = []
        while True:
            msg = ws.receive_json()
            if msg["event"] == "segment_done":
                seg_done_events.append(msg)
            if msg["event"] == "stats_updated":
                break

        # Call 0 = initial attempt (truncated); Calls 1 & 2 = 2 split sub-requests!
        assert len(engine.calls) == 3
        assert engine.calls[0].text == text
        sub0, sub1 = engine.calls[1], engine.calls[2]
        assert sub0.text + sub1.text == text
        assert len(sub0.text) > 0 and len(sub1.text) > 0
        assert sub0.seg_index == 0 and sub1.seg_index == 0

        # seg_total remains 1!
        assert len(seg_done_events) == 1
        assert seg_done_events[0]["seg_total"] == 1
        assert seg_done_events[0]["retry_count"] == 1

        detail = client.get(f"/api/jobs/{job_id}").json()
        assert detail["status"] == "completed"
        assert detail["seg_total"] == 1
        assert detail["segments"][0]["retry_count"] == 1
        assert detail["output_text"] == f"子片改写（{len(sub0.text)}字）子片改写（{len(sub1.text)}字）"


def test_truncation_retry_exhausted_fails_preserves_completed_and_advances_queue(
    tmp_path: Path,
) -> None:
    seg1_calls = 0

    async def handler(req: RewriteRequest, _idx: int) -> AsyncIterator[StreamEvent]:
        nonlocal seg1_calls
        if req.text.startswith("第二段持续截断"):
            seg1_calls += 1
            yield StreamDeltaEvent(delta="持续被截断", timestamp=time.monotonic())
            yield StreamEndEvent("length", 64, time.monotonic())
            return
        out = f"正常完成：{req.text}"
        yield StreamDeltaEvent(delta=out, timestamp=time.monotonic())
        yield StreamEndEvent("stop", 16, time.monotonic())

    engine = ScriptedStreamEngine(n_ctx=1024, handler=handler)
    cfg = _make_config(tmp_path, n_ctx=1024)
    app = create_app(config=cfg, engine=engine)

    with TestClient(app) as client:
        r1 = client.post(
            "/api/jobs",
            json={"text": "第一段顺利通过。\n\n第二段持续截断测试文本。"},
        )
        assert r1.status_code == 201
        job1_id = r1.json()["job_id"]

        r2 = client.post("/api/jobs", json={"text": "排队等待执行的第三段文本。"})
        assert r2.status_code == 201
        job2_id = r2.json()["job_id"]

        d1 = _wait_for_status(client, job1_id, {"failed"})
        assert d1["status"] == "failed"
        assert d1["error"]
        assert seg1_calls == 2
        assert d1["seg_done"] == 1
        assert d1["segments"][0]["seg_status"] == "done"
        assert d1["segments"][1]["seg_status"] == "pending"

        d2 = _wait_for_status(client, job2_id, {"completed"})
        assert d2["status"] == "completed"


# =============================================================================
# 3. Quality Warnings: All 5 types detected, persisted, emitted, NEVER retry
# =============================================================================


def test_detect_quality_warnings_all_five_types_and_clean_text() -> None:
    # 1. number (decimals, percentages, integers)
    w_num = detect_quality_warnings(
        "去年总营收达到100.5亿元，同比增速为3.5%，覆盖2025家门店。",
        "去年总营收达到10.5亿元，同比增速为35%，覆盖2024家门店。",
    )
    assert [w.type for w in w_num] == [WarningType.NUMBER]
    assert w_num[0].missing == ["100.5", "3.5%", "2025"]
    assert w_num[0].added == ["10.5", "35%", "2024"]

    # 2. date (Chinese & ISO / slash expressions; no duplicate number warning)
    w_date = detect_quality_warnings(
        "项目于2025年3月1日立项，2025年3月评审，3月15日联调，并在2025-04-01和2025/05/01交付。",
        "项目于2024年3月1日立项，2024年3月评审，3月16日联调，并在2025-04-02和2025/05/09交付。",
    )
    assert [w.type for w in w_date] == [WarningType.DATE]
    assert w_date[0].missing == [
        "2025年3月1日",
        "2025年3月",
        "3月15日",
        "2025-04-01",
        "2025/05/01",
    ]
    assert w_date[0].added == [
        "2024年3月1日",
        "2024年3月",
        "3月16日",
        "2025-04-02",
        "2025/05/09",
    ]

    # 3. latin (English words, acronyms, model numbers; no duplicate number warning)
    w_latin = detect_quality_warnings(
        "我们在RK3576开发板上部署Qwen3-1.7B模型，通过ESP32-C3与API通信。",
        "我们在RK3588开发板上部署Qwen2-7B模型，通过ESP32-S3与SDK通信。",
    )
    assert [w.type for w in w_latin] == [WarningType.LATIN]
    assert w_latin[0].missing == ["RK3576", "Qwen3-1.7B", "ESP32-C3", "API"]
    assert w_latin[0].added == ["RK3588", "Qwen2-7B", "ESP32-S3", "SDK"]

    # 4. quoted (《...》, “...”, 「...」, "...")
    w_quoted = detect_quality_warnings(
        '参考《边缘计算白皮书》，围绕“低延迟”与「离线部署」以及"本地隐私"展开说明。',
        '参考《云计算指南》，围绕“高吞吐”与「云端部署」以及"远程托管"展开说明。',
    )
    assert [w.type for w in w_quoted] == [WarningType.QUOTED]
    assert w_quoted[0].missing == ["边缘计算白皮书", "低延迟", "离线部署", "本地隐私"]
    assert w_quoted[0].added == ["云计算指南", "高吞吐", "云端部署", "远程托管"]

    # 5. low_change (>= 95% similarity)
    same_src = "这是一段用于验证极低改动比例检测逻辑的完整中文示例文本内容。"
    w_low = detect_quality_warnings(same_src, same_src)
    assert [w.type for w in w_low] == [WarningType.LOW_CHANGE]
    assert w_low[0].missing == []
    assert w_low[0].added == []

    # 6. Clean faithful rewrite -> zero warnings
    w_clean = detect_quality_warnings(
        "在2025年3月1日，基于RK3576与Qwen3-1.7B的《离线系统》测试提速3.5%。",
        "到了2025年3月1日，依托RK3576和Qwen3-1.7B打造的《离线系统》经实测性能提升3.5%。",
    )
    assert w_clean == []


def test_quality_warnings_persisted_emitted_via_ws_and_never_trigger_retry(
    tmp_path: Path,
) -> None:
    seg0_src = '2025年3月1日，基于RK3576的《测试报告》显示增幅为3.5%，调用API完成。'
    seg0_out = '2024年3月1日，基于RK3588的《评估手册》显示增幅为35%，调用SDK完成。'
    seg1_src = "这一自然段几乎完全保留原文内容不做实质改动用于触发低改动提示。"
    seg1_out = "这一自然段几乎完全保留原文内容不做实质改动用于触发低改动提示。"

    def custom_rewrite(req: RewriteRequest) -> list[str]:
        if req.seg_index == 0:
            return [seg0_out]
        return [seg1_out]

    engine = FakeInferenceEngine(rewrite_fn=custom_rewrite)
    cfg = _make_config(tmp_path)
    app = create_app(config=cfg, engine=engine)

    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        assert ws.receive_json()["event"] == "snapshot"
        r = client.post("/api/jobs", json={"text": f"{seg0_src}\n\n{seg1_src}"})
        assert r.status_code == 201
        job_id = r.json()["job_id"]

        seg_done_events: list[dict[str, Any]] = []
        while True:
            msg = ws.receive_json()
            if msg["event"] == "segment_done":
                seg_done_events.append(msg)
            if msg["event"] == "stats_updated":
                break

        # Quality warnings MUST NEVER trigger retries -> exactly 1 call per segment!
        assert len(engine.calls) == 2

        assert len(seg_done_events) == 2
        ev0_types = {w["type"] for w in seg_done_events[0]["warnings"]}
        assert ev0_types == {"number", "date", "latin", "quoted"}
        assert seg_done_events[0]["retry_count"] == 0

        assert seg_done_events[1]["warnings"] == [
            {"type": "low_change", "missing": [], "added": []}
        ]
        assert seg_done_events[1]["retry_count"] == 0

        detail = client.get(f"/api/jobs/{job_id}").json()
        assert detail["status"] == "completed"
        assert detail["warnings_count"] == 5
        assert {w["type"] for w in detail["segments"][0]["warnings"]} == {
            "number",
            "date",
            "latin",
            "quoted",
        }
        assert detail["segments"][1]["warnings"] == [
            {"type": "low_change", "missing": [], "added": []}
        ]
        assert detail["segments"][0]["retry_count"] == 0
        assert detail["segments"][1]["retry_count"] == 0


# =============================================================================
# 4. Queue Capacity (429), Input Length (413), Paused Blocking Head, Queue Positions & Modes
# =============================================================================


def test_limits_413_max_pending_429_paused_head_does_not_count_and_queue_positions(
    tmp_path: Path,
) -> None:
    seg0_started = threading.Event()
    allow_seg0_finish = threading.Event()

    async def before_chunk(req: RewriteRequest, idx: int, _chunk: str) -> None:
        if req.seg_index == 0 and idx == 0:
            seg0_started.set()
            await asyncio.to_thread(allow_seg0_finish.wait, 5.0)

    engine = FakeInferenceEngine(
        chunk_size=6,
        before_chunk_hook=before_chunk,
        rewrite_fn=lambda req: [f"改写文本：{req.text[:4]}"],
    )
    cfg = _make_config(
        tmp_path,
        max_input_chars=100,
        max_pending_jobs=2,
    )
    app = create_app(config=cfg, engine=engine)

    with TestClient(app) as client:
        # 413 when input exceeds max_input_chars
        too_long = client.post("/api/jobs", json={"text": "字" * 101})
        assert too_long.status_code == 413
        assert too_long.json() == {"detail": "文本超过单次最大长度限制"}

        # Job 1 starts running with 2 segments -> pause at boundary so it enters `paused`
        r1 = client.post(
            "/api/jobs",
            json={"text": "第一段内容。\n\n第二段内容。", "mode": "standard"},
        )
        assert r1.status_code == 201
        job1_id = r1.json()["job_id"]
        assert seg0_started.wait(timeout=3.0)

        p = client.post(f"/api/jobs/{job1_id}/pause")
        assert p.status_code == 200
        assert p.json()["status"] == "pausing"
        allow_seg0_finish.set()
        _wait_for_status(client, job1_id, {"paused"})

        # Job 1 is PAUSED at queue head: it blocks queued jobs, yet must NOT count toward max_pending_jobs=2!
        r2 = client.post(
            "/api/jobs", json={"text": "排队任务一。", "mode": "conservative"}
        )
        assert r2.status_code == 201
        j2 = r2.json()
        assert j2["status"] == "queued"
        assert j2["queue_position"] == 1
        assert j2["mode"] == "conservative"

        r3 = client.post("/api/jobs", json={"text": "排队任务二。", "mode": "deep"})
        assert r3.status_code == 201
        j3 = r3.json()
        assert j3["status"] == "queued"
        assert j3["queue_position"] == 2
        assert j3["mode"] == "deep"

        # 3rd queued job hits max_pending_jobs=2 -> 429
        r4 = client.post("/api/jobs", json={"text": "超出队列容量的任务。"})
        assert r4.status_code == 429
        assert r4.json() == {"detail": "任务队列已满，请稍后再试"}

        # Snapshot and /api/jobs confirm paused active job + accurate 1-based queue_position & locked modes
        snap = client.get("/api/snapshot").json()
        assert snap["active_job"]["job_id"] == job1_id
        assert snap["active_job"]["status"] == "paused"
        assert snap["active_job"]["queue_position"] is None
        assert [(q["job_id"], q["queue_position"], q["mode"]) for q in snap["queue"]] == [
            (j2["job_id"], 1, "conservative"),
            (j3["job_id"], 2, "deep"),
        ]

        jobs_list = client.get("/api/jobs").json()
        assert [
            (q["job_id"], q["queue_position"], q["mode"]) for q in jobs_list["queue"]
        ] == [
            (j2["job_id"], 1, "conservative"),
            (j3["job_id"], 2, "deep"),
        ]

        # Cancel queued job 2 -> queue shrinks to 1, job 3 moves to position 1, and job 4 is now accepted!
        c2 = client.post(f"/api/jobs/{j2['job_id']}/cancel")
        assert c2.status_code == 200
        assert c2.json()["status"] == "cancelled"

        r4_retry = client.post("/api/jobs", json={"text": "补位排队任务。"})
        assert r4_retry.status_code == 201
        assert r4_retry.json()["queue_position"] == 2

        jobs_list2 = client.get("/api/jobs").json()
        assert [
            (q["job_id"], q["queue_position"]) for q in jobs_list2["queue"]
        ] == [
            (j3["job_id"], 1),
            (r4_retry.json()["job_id"], 2),
        ]

        # Cancel paused job 1 -> queue unblocks and finishes remaining jobs
        client.post(f"/api/jobs/{job1_id}/cancel")
        _wait_for_status(client, j3["job_id"], {"completed"})
        _wait_for_status(client, r4_retry.json()["job_id"], {"completed"})


# =============================================================================
# 5. History Pruning (max_finished_jobs & max_retained_bodies) + stats_totals Preserved
# =============================================================================


def test_history_pruning_deletes_oldest_clears_older_bodies_and_preserves_stats_totals(
    tmp_path: Path,
) -> None:
    engine = FakeInferenceEngine(
        rewrite_fn=lambda req: [f"精简改写结果：{len(req.text)}字。"],
        tokens_fn=lambda _out, _req: 20,
    )
    cfg = _make_config(
        tmp_path,
        max_finished_jobs=4,
        max_retained_bodies=2,
    )
    app = create_app(config=cfg, engine=engine)

    job_ids: list[str] = []
    expected_total_chars = 0
    with TestClient(app) as client:
        for i in range(6):
            r = client.post("/api/jobs", json={"text": f"第{i}篇待润色测试文稿内容。"})
            assert r.status_code == 201
            jid = r.json()["job_id"]
            job_ids.append(jid)
            d = _wait_for_status(client, jid, {"completed"})
            expected_total_chars += d["output_chars"]

        # Oldest 2 finished jobs (0, 1) must be deleted along with their cascaded segments
        for old_id in job_ids[:2]:
            assert client.get(f"/api/jobs/{old_id}").status_code == 404

        # Next 2 older finished jobs (2, 3) retain metadata/tokens, but bodies cleared (has_text=False)
        for stripped_id in job_ids[2:4]:
            detail = client.get(f"/api/jobs/{stripped_id}").json()
            assert detail["status"] == "completed"
            assert detail["has_text"] is False
            assert detail["source_text"] is None
            assert detail["output_text"] is None
            assert detail["source_chars"] > 0
            assert detail["output_chars"] > 0
            assert detail["generated_tokens"] == 20
            assert len(detail["segments"]) == 1
            assert detail["segments"][0]["generated_tokens"] == 20

        # Newest 2 finished jobs (4, 5) retain full bodies (has_text=True)
        for retained_id in job_ids[4:]:
            detail = client.get(f"/api/jobs/{retained_id}").json()
            assert detail["status"] == "completed"
            assert detail["has_text"] is True
            assert detail["source_text"] is not None
            assert detail["output_text"] is not None

        # stats_totals MUST remain unaffected by pruning (all 6 completed jobs counted!)
        stats = client.get("/api/stats").json()
        assert stats["total_jobs"] == 6
        assert stats["total_chars"] == expected_total_chars
        assert stats["total_generated_tokens"] == 120

        # Verify directly in SQLite: only 4 jobs & 4 segment rows exist, stripped segments have NULL text
        conn = sqlite3.connect(cfg.db_path)
        try:
            job_count = conn.execute("SELECT COUNT(*) FROM jobs;").fetchone()[0]
            seg_count = conn.execute("SELECT COUNT(*) FROM job_segments;").fetchone()[0]
            assert job_count == 4
            assert seg_count == 4

            for stripped_id in job_ids[2:4]:
                seg_row = conn.execute(
                    "SELECT input_text, output_text FROM job_segments WHERE job_id = ?;",
                    (stripped_id,),
                ).fetchone()
                assert seg_row == (None, None)
        finally:
            conn.close()


# =============================================================================
# 6. DELETE /api/history/texts: clears ONLY terminal jobs, NEVER active/queued
# =============================================================================


def test_delete_history_texts_clears_only_terminal_jobs_and_preserves_active_and_queued(
    tmp_path: Path,
) -> None:
    pause_seg0_started = threading.Event()
    allow_pause_seg0_done = threading.Event()

    async def handler(req: RewriteRequest, _idx: int) -> AsyncIterator[StreamEvent]:
        if req.text.startswith("触发失败任务"):
            raise RuntimeError("simulated engine failure")
        if req.text.startswith("暂停任务第一段"):
            pause_seg0_started.set()
            await asyncio.to_thread(allow_pause_seg0_done.wait, 5.0)
        out = f"润色结果：{req.text[:6]}"
        yield StreamDeltaEvent(delta=out, timestamp=time.monotonic())
        yield StreamEndEvent("stop", 18, time.monotonic())

    engine = ScriptedStreamEngine(handler=handler)
    cfg = _make_config(tmp_path)
    app = create_app(config=cfg, engine=engine)

    with TestClient(app) as client:
        # 1. Completed job
        r_done = client.post("/api/jobs", json={"text": "已完成任务的正文内容。"})
        done_id = r_done.json()["job_id"]
        _wait_for_status(client, done_id, {"completed"})

        # 2. Failed job
        r_fail = client.post("/api/jobs", json={"text": "触发失败任务的正文内容。"})
        fail_id = r_fail.json()["job_id"]
        _wait_for_status(client, fail_id, {"failed"})

        # 3. Active (paused) job with 2 segments + 4. Queued job + 5. Cancelled job
        r_paused = client.post(
            "/api/jobs", json={"text": "暂停任务第一段。\n\n暂停任务第二段。"}
        )
        paused_id = r_paused.json()["job_id"]
        assert pause_seg0_started.wait(timeout=3.0)
        client.post(f"/api/jobs/{paused_id}/pause")
        allow_pause_seg0_done.set()
        _wait_for_status(client, paused_id, {"paused"})

        r_queued = client.post("/api/jobs", json={"text": "排队中任务的正文绝对不能清空。"})
        queued_id = r_queued.json()["job_id"]

        r_cancel = client.post("/api/jobs", json={"text": "已取消任务的正文内容。"})
        cancel_id = r_cancel.json()["job_id"]
        client.post(f"/api/jobs/{cancel_id}/cancel")

        stats_before = client.get("/api/stats").json()

        # Execute DELETE /api/history/texts
        del_resp = client.delete("/api/history/texts")
        assert del_resp.status_code == 200
        assert del_resp.json() == {"ok": True, "cleared_jobs": 3}

        # Calling again clears 0
        del_resp2 = client.delete("/api/history/texts")
        assert del_resp2.status_code == 200
        assert del_resp2.json() == {"ok": True, "cleared_jobs": 0}

        # Terminal jobs (completed / failed / cancelled) have texts cleared & metadata preserved
        for tid in (done_id, fail_id, cancel_id):
            d = client.get(f"/api/jobs/{tid}").json()
            assert d["has_text"] is False
            assert d["source_text"] is None
            assert d["output_text"] is None
            assert d["source_chars"] > 0

        # Non-terminal jobs (paused & queued) are completely untouched!
        d_paused = client.get(f"/api/jobs/{paused_id}").json()
        assert d_paused["has_text"] is True
        assert d_paused["source_text"] == "暂停任务第一段。\n\n暂停任务第二段。"
        assert d_paused["output_text"] is not None

        d_queued = client.get(f"/api/jobs/{queued_id}").json()
        assert d_queued["has_text"] is True
        assert d_queued["source_text"] == "排队中任务的正文绝对不能清空。"

        # Verify SQLite segments directly
        conn = sqlite3.connect(cfg.db_path)
        try:
            for tid in (done_id, fail_id, cancel_id):
                rows = conn.execute(
                    "SELECT input_text, output_text FROM job_segments WHERE job_id = ?;",
                    (tid,),
                ).fetchall()
                assert all(r == (None, None) for r in rows)
            q_rows = conn.execute(
                "SELECT input_text FROM job_segments WHERE job_id = ?;", (queued_id,)
            ).fetchall()
            assert q_rows == [("排队中任务的正文绝对不能清空。",)]
        finally:
            conn.close()

        # stats_totals unaffected
        assert client.get("/api/stats").json() == stats_before

        # Resume paused job -> both paused and queued jobs still execute & complete cleanly!
        client.post(f"/api/jobs/{paused_id}/resume")
        _wait_for_status(client, paused_id, {"completed"})
        _wait_for_status(client, queued_id, {"completed"})


# =============================================================================
# 7. Access Control: security.allowed_networks -> HTTP 403 / WS 1008
# =============================================================================


def test_network_allowlist_unit_and_http_403_ws_1008(tmp_path: Path) -> None:
    allowlist = NetworkAllowlist(["127.0.0.0/8", "::1/128", "192.168.1.0/24"])
    assert allowlist.is_allowed("127.0.0.1") is True
    assert allowlist.is_allowed("::1") is True
    assert allowlist.is_allowed("testclient") is True
    assert allowlist.is_allowed("192.168.1.88") is True
    assert allowlist.is_allowed("::ffff:192.168.1.88") is True
    assert allowlist.is_allowed("192.168.2.1") is False
    assert allowlist.is_allowed("203.0.113.5") is False
    assert allowlist.is_allowed(None) is False
    assert allowlist.is_allowed("not-an-ip") is False

    # When loopback is NOT in allowed_networks, testclient is rejected too
    lan_only = NetworkAllowlist(["192.168.10.0/24"])
    assert lan_only.is_allowed("192.168.10.5") is True
    assert lan_only.is_allowed("testclient") is False
    assert lan_only.is_allowed("127.0.0.1") is False

    # E2E HTTP 403 & WS 1008 check
    engine = FakeInferenceEngine()
    cfg = _make_config(
        tmp_path,
        allowed_networks=["127.0.0.0/8", "::1/128", "192.168.1.0/24"],
    )
    app = create_app(config=cfg, engine=engine)

    # Disallowed public client IP -> 403 on all HTTP endpoints & 1008 on WS
    with TestClient(app, client=("203.0.113.99", 50000)) as blocked_client:
        for method, path, kwargs in (
            ("GET", "/api/health", {}),
            ("GET", "/api/snapshot", {}),
            ("POST", "/api/jobs", {"json": {"text": "不允许来源提交"}}),
            ("DELETE", "/api/history/texts", {}),
        ):
            resp = blocked_client.request(method, path, **kwargs)
            assert resp.status_code == 403
            assert resp.json() == {"detail": "访问来源不被允许"}

        with (
            pytest.raises(WebSocketDisconnect) as exc_info,
            blocked_client.websocket_connect("/ws"),
        ):
            pass
        assert exc_info.value.code == 1008

    # Allowed LAN client IP -> succeeds cleanly
    with TestClient(app, client=("192.168.1.42", 50000)) as lan_client:
        assert lan_client.get("/api/health").status_code == 200
        with lan_client.websocket_connect("/ws") as ws:
            assert ws.receive_json()["event"] == "snapshot"


# =============================================================================
# 8. Log Privacy: User source text & rewritten output NEVER appear in runtime logs
# =============================================================================


def test_runtime_logs_never_leak_source_or_output_text(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    secret_source = '机密原文令牌XYZ987654，于2025年3月1日发布《机密白皮书》，增长3.5%。'
    secret_output = '机密改写令牌ABC123456，于2024年3月1日发布《变更手册》，增长35%。'

    attempts = 0

    async def handler(req: RewriteRequest, _idx: int) -> AsyncIterator[StreamEvent]:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            # Trigger empty-output retry path
            yield StreamEndEvent("stop", 0, time.monotonic())
            return
        if "触发超时秘文" in req.text:
            await asyncio.sleep(5.0)
        yield StreamDeltaEvent(delta=secret_output, timestamp=time.monotonic())
        yield StreamEndEvent("stop", 22, time.monotonic())

    engine = ScriptedStreamEngine(handler=handler)
    cfg = _make_config(
        tmp_path,
        first_token_timeout_s=0.06,
        max_finished_jobs=2,
        max_retained_bodies=1,
    )
    app = create_app(config=cfg, engine=engine)

    with caplog.at_level(logging.DEBUG), TestClient(app) as client:
        r1 = client.post("/api/jobs", json={"text": secret_source})
        assert r1.status_code == 201
        _wait_for_status(client, r1.json()["job_id"], {"completed"})

        r2 = client.post("/api/jobs", json={"text": "触发超时秘文SECRET_TIMEOUT_BODY"})
        assert r2.status_code == 201
        _wait_for_status(client, r2.json()["job_id"], {"failed"})

        client.delete("/api/history/texts")

    all_logs = "\n".join(rec.getMessage() for rec in caplog.records)
    for forbidden in (
        "机密原文令牌",
        "XYZ987654",
        "机密改写令牌",
        "ABC123456",
        "机密白皮书",
        "变更手册",
        "SECRET_TIMEOUT_BODY",
        "触发超时秘文",
    ):
        assert forbidden not in all_logs


def test_config_from_env_and_delete_history_texts_preserves_running_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AIGC_ALLOWED_NETWORKS", "127.0.0.0/8, 192.168.50.0/24")
    monkeypatch.setenv("AIGC_MAX_PENDING_JOBS", "5")
    monkeypatch.setenv("AIGC_MAX_FINISHED_JOBS", "6")
    monkeypatch.setenv("AIGC_MAX_RETAINED_BODIES", "12")
    monkeypatch.setenv("AIGC_MAX_INPUT_CHARS", "5000")
    monkeypatch.setenv("AIGC_FIRST_TOKEN_TIMEOUT_S", "12.5")
    monkeypatch.setenv("AIGC_INTER_TOKEN_TIMEOUT_S", "4.5")
    loaded = AppConfig.from_env()
    assert loaded.allowed_networks == ["127.0.0.0/8", "192.168.50.0/24"]
    assert loaded.max_pending_jobs == 5
    assert loaded.max_finished_jobs == 6
    # max_retained_bodies clamped to <= max_finished_jobs
    assert loaded.max_retained_bodies == 6
    assert loaded.max_input_chars == 5000
    assert loaded.first_token_timeout_s == 12.5
    assert loaded.inter_token_timeout_s == 4.5
    assert loaded.idle_token_timeout_s == 4.5

    running_started = threading.Event()
    allow_finish = threading.Event()

    async def before_chunk(req: RewriteRequest, idx: int, _chunk: str) -> None:
        if req.text.startswith("正在运行中的任务") and idx == 0:
            running_started.set()
            await asyncio.to_thread(allow_finish.wait, 5.0)

    engine = FakeInferenceEngine(
        before_chunk_hook=before_chunk,
        rewrite_fn=lambda req: [f"改写完毕：{req.text[:4]}"],
    )
    cfg = _make_config(tmp_path)
    app = create_app(config=cfg, engine=engine)

    with TestClient(app) as client:
        r_done = client.post("/api/jobs", json={"text": "先完成的历史正文。"})
        done_id = r_done.json()["job_id"]
        _wait_for_status(client, done_id, {"completed"})

        r_run = client.post("/api/jobs", json={"text": "正在运行中的任务正文不可被清除。"})
        run_id = r_run.json()["job_id"]
        assert running_started.wait(timeout=3.0)

        resp = client.delete("/api/history/texts")
        assert resp.status_code == 200
        assert resp.json() == {"ok": True, "cleared_jobs": 1}

        # Running job's text stays intact
        d_run = client.get(f"/api/jobs/{run_id}").json()
        assert d_run["status"] == "running"
        assert d_run["has_text"] is True
        assert d_run["source_text"] == "正在运行中的任务正文不可被清除。"

        allow_finish.set()
        d_run_done = _wait_for_status(client, run_id, {"completed"})
        assert d_run_done["has_text"] is True
        assert d_run_done["output_text"] is not None

