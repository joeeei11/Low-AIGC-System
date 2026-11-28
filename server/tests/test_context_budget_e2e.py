from __future__ import annotations

import asyncio
import math
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.budget import (
    ContextBudgetManager,
    dedup_anchor_prefix,
    extract_context_anchor,
)
from app.config import AppConfig
from app.inference.base import (
    EngineContextInfo,
    FakeInferenceEngine,
    RewriteRequest,
    estimate_tokens,
)
from app.main import create_app
from app.models import BudgetSource, EngineState, RewriteMode


def _make_config(tmp_path: Path, **overrides: Any) -> AppConfig:
    defaults: dict[str, Any] = {
        "db_path": str(tmp_path / "budget_test.db"),
        "node_ip": "192.168.1.50",
        "display_transport": "usb_serial",
        "display_connected": False,
        "checkpoint_interval_s": 600.0,
    }
    defaults.update(overrides)
    return AppConfig(**defaults)


def _wait_for_job_terminal(
    client: TestClient, job_id: str, timeout_s: float = 5.0
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_s
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        resp = client.get(f"/api/jobs/{job_id}")
        assert resp.status_code == 200
        last = resp.json()
        if last["status"] in ("completed", "cancelled", "failed"):
            return last
        time.sleep(0.02)
    raise AssertionError(f"Job {job_id} did not reach terminal state in time; last={last}")


class _FailingPropsEngine(FakeInferenceEngine):
    """Fake engine whose get_context_info() raises to simulate /props failure."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.fail_props = True

    async def get_context_info(self) -> EngineContextInfo:
        if self.fail_props:
            raise RuntimeError("connection refused on /props")
        return await super().get_context_info()


def test_health_effective_context_uses_min_and_ignores_n_batch(tmp_path: Path) -> None:
    # Case 1: n_ctx (480) < quality_window_tokens (1024), n_batch (64) must be ignored
    engine = FakeInferenceEngine(
        engine_state=EngineState.READY,
        n_ctx=480,
        tokenizer_source=BudgetSource.ENGINE,
    )
    engine.n_batch = 64  # type: ignore[attr-defined]
    cfg = _make_config(
        tmp_path,
        n_ctx=2048,
        quality_window_tokens=1024,
        safety_margin_tokens=64,
        min_output_tokens=128,
        output_ratio=1.5,
    )
    app = create_app(config=cfg, engine=engine)

    with TestClient(app) as client:
        h = client.get("/api/health").json()
        assert h["n_ctx"] == 480
        assert h["effective_context_tokens"] == 480
        assert h["tokenizer_source"] == "engine"
        assert h["warnings"] == []

        # Submit a 260-char Chinese paragraph (fits heuristic 300 chars, but exceeds n_ctx=480)
        sentence = "这是用于验证上下文预算上限的测试句子。"  # 19 chars
        text = sentence * 14  # 266 chars
        r = client.post("/api/jobs", json={"text": text, "mode": "standard"})
        assert r.status_code == 201
        created = r.json()
        assert created["budget_source"] == "engine"
        # Must split beyond heuristic 1 segment because T_context=480 cannot fit 266 chars + prompt + 128 + 64
        assert created["seg_total"] >= 2

        detail = _wait_for_job_terminal(client, created["job_id"])
        assert detail["status"] == "completed"
        assert len(engine.calls) == created["seg_total"]

        # Verify EVERY call obeys T_request + max_tokens + safety_margin_tokens <= T_context
        for call in engine.calls:
            assert call.max_tokens is not None
            assert call.max_tokens >= cfg.min_output_tokens
            req_tokens = asyncio.run(
                engine.count_prompt_tokens(call.mode, call.text, call.context_anchor)
            )
            assert req_tokens + call.max_tokens + cfg.safety_margin_tokens <= 480

    # Case 2: n_ctx (4096) > quality_window_tokens (1024) -> effective is 1024
    engine2 = FakeInferenceEngine(n_ctx=4096, tokenizer_source=BudgetSource.ENGINE)
    app2 = create_app(config=cfg, engine=engine2)
    with TestClient(app2) as client2:
        h2 = client2.get("/api/health").json()
        assert h2["n_ctx"] == 4096
        assert h2["effective_context_tokens"] == 1024


def test_health_surfaces_props_fallback_and_degraded_tokenizer_warnings(
    tmp_path: Path,
) -> None:
    engine = _FailingPropsEngine(
        engine_state=EngineState.READY,
        n_ctx=512,
        tokenizer_source=BudgetSource.ENGINE,
    )
    cfg = _make_config(tmp_path, n_ctx=2048, quality_window_tokens=1024)
    app = create_app(config=cfg, engine=engine)

    with TestClient(app) as client:
        # /props fails -> falls back to config.n_ctx=2048, effective=1024, tokenizer_source=estimate, non-empty warnings
        h = client.get("/api/health").json()
        assert h["n_ctx"] == 2048
        assert h["effective_context_tokens"] == 1024
        assert h["tokenizer_source"] == "estimate"
        assert len(h["warnings"]) >= 1

        # Engine recovers -> health surfaces real n_ctx=512, effective=512, engine tokenizer, no warnings
        engine.fail_props = False
        h2 = client.get("/api/health").json()
        assert h2["n_ctx"] == 512
        assert h2["effective_context_tokens"] == 512
        assert h2["tokenizer_source"] == "engine"
        assert h2["warnings"] == []

        # Engine reports explicit /props warning with estimate mode -> surfaced verbatim
        engine.tokenizer_source = BudgetSource.ESTIMATE
        engine.warnings = ["/props 读取失败，已改用配置 n_ctx"]
        h3 = client.get("/api/health").json()
        assert h3["tokenizer_source"] == "estimate"
        assert "/props 读取失败，已改用配置 n_ctx" in h3["warnings"]


def test_budget_formula_clamp_and_estimate_fallback_at_submit(tmp_path: Path) -> None:
    # Verify conservative estimate rule: non-ASCII 1 tok/char, ASCII 0.5 tok/char
    assert estimate_tokens("中文测试") == 4
    assert estimate_tokens("abcd") == 2
    assert estimate_tokens("abc") == 2  # ceil(1.5)
    assert estimate_tokens("中文abc12") == 2 + math.ceil(5 * 0.5)

    # Engine degraded to estimate at submit time AND stays degraded during execution
    engine = FakeInferenceEngine(
        engine_state=EngineState.READY,
        n_ctx=2048,
        tokenizer_source=BudgetSource.ESTIMATE,
    )
    cfg = _make_config(
        tmp_path,
        quality_window_tokens=1024,
        safety_margin_tokens=64,
        min_output_tokens=128,
        output_ratio=1.5,
    )
    app = create_app(config=cfg, engine=engine)

    with TestClient(app) as client:
        # Short text (10 Chinese chars): ceil(10 * 1.5) = 15 -> clamped UP to min_output_tokens=128
        r_short = client.post("/api/jobs", json={"text": "短文本十个字测试啦。"})
        assert r_short.status_code == 201
        created_short = r_short.json()
        assert created_short["budget_source"] == "estimate"
        detail_short = _wait_for_job_terminal(client, created_short["job_id"])
        assert detail_short["status"] == "completed"
        assert detail_short["budget_source"] == "estimate"
        assert engine.calls[0].max_tokens == 128

        # Medium text (200 Chinese chars): ceil(200 * 1.5) = 300 -> within [128, available], so max_tokens == 300
        med_text = "中" * 200
        r_med = client.post("/api/jobs", json={"text": med_text})
        assert r_med.status_code == 201
        detail_med = _wait_for_job_terminal(client, r_med.json()["job_id"])
        assert detail_med["status"] == "completed"
        assert engine.calls[1].max_tokens == 300


def test_pre_execution_resegment_for_estimate_job_updates_seg_total_and_emits_job_updated(
    tmp_path: Path,
) -> None:
    job1_started = asyncio.Event()
    release_job1 = asyncio.Event()
    use_heavy_tokenizer = False

    def custom_count_tokens(text: str) -> int:
        if use_heavy_tokenizer:
            # 3 tokens per char so a 240-char paragraph (~720 input tokens + prompt) cannot fit T_context=1024
            return len(text) * 3
        return estimate_tokens(text)

    async def hook(req: RewriteRequest, chunk_idx: int, chunk: str) -> None:
        if req.seg_index == 0 and chunk_idx == 0 and not job1_started.is_set():
            job1_started.set()
            await release_job1.wait()

    engine = FakeInferenceEngine(
        engine_state=EngineState.READY,
        n_ctx=2048,
        tokenizer_source=BudgetSource.ESTIMATE,
        rewrite_fn=lambda req: [f"改写:{req.text}"],
        before_chunk_hook=hook,
        count_tokens_fn=custom_count_tokens,
    )
    cfg = _make_config(tmp_path, quality_window_tokens=1024)
    app = create_app(config=cfg, engine=engine)

    with TestClient(app) as client:
        # Submit Job 1 to occupy the single FIFO worker while engine is in estimate mode
        r1 = client.post("/api/jobs", json={"text": "占位任务第一篇。"})
        assert r1.status_code == 201
        j1 = r1.json()["job_id"]
        client.portal.call(job1_started.wait)  # type: ignore[attr-defined]

        # Submit Job 2 while engine is STILL in estimate mode:
        # 240 Chinese chars fits in 1 segment under conservative estimate (1 tok/char)
        sent = "这是用于测试执行前精确重切的句子。"  # 17 chars
        j2_text = f"开头短段。\n\n{sent * 14}"  # 5 chars + \n\n + 238 chars -> 2 segments under estimate
        r2 = client.post("/api/jobs", json={"text": j2_text})
        assert r2.status_code == 201
        j2_created = r2.json()
        j2 = j2_created["job_id"]
        assert j2_created["budget_source"] == "estimate"
        assert j2_created["seg_total"] == 2

        # Now engine recovers to exact tokenizer mode BEFORE Job 2 begins executing!
        use_heavy_tokenizer = True
        engine.tokenizer_source = BudgetSource.ENGINE

        with client.websocket_connect("/ws") as ws:
            snap = ws.receive_json()
            assert snap["event"] == "snapshot"

            # Release Job 1 so Job 2 starts and triggers pre-execution re-check
            client.portal.call(release_job1.set)  # type: ignore[attr-defined]

            j2_updates: list[dict[str, Any]] = []
            while True:
                msg = ws.receive_json()
                if msg["event"] == "job_updated" and msg["job"]["job_id"] == j2:
                    j2_updates.append(msg["job"])
                    if msg["job"]["status"] == "completed":
                        break

        detail2 = client.get(f"/api/jobs/{j2}").json()
        assert detail2["status"] == "completed"
        # Re-segmented with exact engine counting: seg_total increased beyond 2 & budget_source updated to engine
        assert detail2["budget_source"] == "engine"
        assert detail2["seg_total"] > 2
        assert detail2["seg_done"] == detail2["seg_total"]
        assert len(detail2["segments"]) == detail2["seg_total"]

        # job_updated WS events must reflect the updated seg_total before completion
        updated_totals = [u["seg_total"] for u in j2_updates]
        assert detail2["seg_total"] in updated_totals

        # Every call for Job 2 strictly respected T_context=1024 under exact engine counter
        j2_calls = [c for c in engine.calls if c.job_id == j2]
        assert len(j2_calls) == detail2["seg_total"]
        for call in j2_calls:
            assert call.max_tokens is not None
            req_tokens = asyncio.run(
                engine.count_prompt_tokens(call.mode, call.text, call.context_anchor)
            )
            assert req_tokens + call.max_tokens + cfg.safety_margin_tokens <= 1024

        # Verify paragraph blank-line fidelity after re-segmentation
        assert detail2["output_text"].startswith("改写:开头短段。\n\n")


def test_over_budget_segment_splits_into_subrequests_preserving_seg_total(
    tmp_path: Path,
) -> None:
    seg0_done_gate = asyncio.Event()
    release_seg1_prep = asyncio.Event()

    async def hook(req: RewriteRequest, chunk_idx: int, chunk: str) -> None:
        if req.seg_index == 0 and chunk_idx == 0:
            # While seg 0 is running, shrink engine n_ctx so seg 1 (already persisted)
            # will exceed budget at pre-request re-check!
            seg0_done_gate.set()
            await release_seg1_prep.wait()

    engine = FakeInferenceEngine(
        engine_state=EngineState.READY,
        n_ctx=2048,
        tokenizer_source=BudgetSource.ENGINE,
        rewrite_fn=lambda req: [f"[{req.text}]"],
        tokens_fn=lambda output, req: 15,
        before_chunk_hook=hook,
    )
    cfg = _make_config(
        tmp_path,
        quality_window_tokens=1024,
        safety_margin_tokens=64,
        min_output_tokens=128,
    )
    app = create_app(config=cfg, engine=engine)

    with TestClient(app) as client:
        p1 = "第一段较短正文。"
        sent = "第二段用于触发分片子请求拆分的中文句子。"  # 20 chars
        p2 = sent * 12  # 240 chars -> fits in 1 segment when T_context=1024
        r = client.post("/api/jobs", json={"text": f"{p1}\n\n{p2}"})
        assert r.status_code == 201
        created = r.json()
        job_id = created["job_id"]
        assert created["seg_total"] == 2

        client.portal.call(seg0_done_gate.wait)  # type: ignore[attr-defined]
        # Shrink n_ctx to 460 before seg 1 starts:
        # T_context=460, T_margin=64, min_output=128 -> max T_request = 268.
        # Prompt (~136) + seg1 (240) = 376 > 268 -> seg 1 MUST split into >= 2 sub-requests!
        engine.n_ctx = 460
        client.portal.call(release_seg1_prep.set)  # type: ignore[attr-defined]

        detail = _wait_for_job_terminal(client, job_id)
        assert detail["status"] == "completed"
        # seg_total and segment numbering MUST remain unchanged!
        assert detail["seg_total"] == 2
        assert detail["seg_done"] == 2
        assert [s["seg_index"] for s in detail["segments"]] == [0, 1]

        # Engine must have received >= 2 sub-requests for seg_index=1
        seg1_calls = [c for c in engine.calls if c.seg_index == 1]
        assert len(seg1_calls) >= 2
        for call in seg1_calls:
            assert call.max_tokens is not None
            assert call.max_tokens >= cfg.min_output_tokens
            req_tokens = asyncio.run(
                engine.count_prompt_tokens(call.mode, call.text, call.context_anchor)
            )
            assert req_tokens + call.max_tokens + cfg.safety_margin_tokens <= 460

        # Sub-request outputs concatenated seamlessly, and tokens summed (15 * sub_count)
        expected_seg1 = "".join(f"[{c.text}]" for c in seg1_calls)
        assert detail["output_text"] == f"[{p1}]\n\n{expected_seg1}"
        assert detail["segments"][1]["generated_tokens"] == 15 * len(seg1_calls)


def test_paragraph_and_blank_line_preservation_under_tight_budget(tmp_path: Path) -> None:
    engine = FakeInferenceEngine(
        n_ctx=440,
        tokenizer_source=BudgetSource.ENGINE,
        rewrite_fn=lambda req: [req.text],  # identity rewrite verifies exact round-trip
    )
    cfg = _make_config(tmp_path, quality_window_tokens=1024)
    app = create_app(config=cfg, engine=engine)

    p1 = "第一自然段，后面跟双换行。"
    p2 = "第二自然段包含多句长内容，将被预算管理器进一步细切。" * 10  # 260 chars
    p3 = "第三自然段紧跟单换行。"
    source = f"{p1}\n\n{p2}\n{p3}"

    with TestClient(app) as client:
        r = client.post("/api/jobs", json={"text": source})
        assert r.status_code == 201
        created = r.json()
        assert created["seg_total"] >= 5  # p2 splits into >= 3 pieces under n_ctx=440
        detail = _wait_for_job_terminal(client, created["job_id"])
        assert detail["status"] == "completed"
        assert detail["output_text"] == source


def test_context_anchor_disabled_by_default(tmp_path: Path) -> None:
    repeated_text = "这段文字超过十个字且在两段中完全重复出现。"
    engine = FakeInferenceEngine(
        n_ctx=2048,
        rewrite_fn=lambda req: [repeated_text],
    )
    cfg = _make_config(tmp_path)
    assert cfg.context_anchor_enabled is False
    app = create_app(config=cfg, engine=engine)

    with TestClient(app) as client:
        r = client.post("/api/jobs", json={"text": "第一段内容。\n\n第二段内容。"})
        assert r.status_code == 201
        detail = _wait_for_job_terminal(client, r.json()["job_id"])
        assert detail["status"] == "completed"

        # No context anchor passed to any segment
        assert len(engine.calls) == 2
        assert engine.calls[0].context_anchor is None
        assert engine.calls[1].context_anchor is None

        # No dedup stripping or warning when anchor is disabled
        assert detail["output_text"] == f"{repeated_text}\n\n{repeated_text}"
        assert detail["warnings_count"] == 0
        assert detail["segments"][1]["warnings"] == []


def test_context_anchor_enabled_extraction_budget_accounting_and_subrequest_split(
    tmp_path: Path,
) -> None:
    # Verify pure anchor extraction rules first: last 1 sentence, <= 50 chars
    multi = "第一句内容很长用于干扰提取。第二句才是应该提取的最后一句语气参考！"
    assert extract_context_anchor(multi) == "第二句才是应该提取的最后一句语气参考！"

    over_50 = "第一句。" + "这是一句超过五十个字的超长末尾句子用于验证截断边界不会超过五十个汉字限制并且保留最末端的文字内容。"
    anchor_50 = extract_context_anchor(over_50)
    assert anchor_50 is not None
    assert len(anchor_50) <= 50
    assert over_50.endswith(anchor_50)

    # Now test E2E through Testing Seam 1:
    # Choose n_ctx so seg1 fits WITHOUT anchor at submit time, but EXCEEDS budget WITH anchor at execution time!
    # Prompt overhead (standard) ~ 136 tokens; margin=64, min_output=128 -> overhead_total = 328.
    # seg1 = 150 Chinese chars -> without anchor: 136 + 150 = 286, 286 + 128 + 64 = 478 <= 510 (fits in 1 seg!).
    # With anchor (~40 chars + wrapper ~26 chars = ~66 tokens): 286 + 66 = 352, 352 + 128 + 64 = 544 > 510 -> splits into sub-requests!
    seg0_last_sentence = "边缘计算让本地离线写作既私密又流畅。"  # 18 chars
    seg0_output = f"前文背景说明非常详尽，包含多条铺垫信息。{seg0_last_sentence}"

    def custom_rewrite(req: RewriteRequest) -> list[str]:
        if req.seg_index == 0:
            return [seg0_output]
        return [f"新段：{req.text}"]

    engine = FakeInferenceEngine(
        n_ctx=510,
        tokenizer_source=BudgetSource.ENGINE,
        rewrite_fn=custom_rewrite,
    )
    cfg = _make_config(
        tmp_path,
        quality_window_tokens=1024,
        safety_margin_tokens=64,
        min_output_tokens=128,
        context_anchor_enabled=True,
    )
    app = create_app(config=cfg, engine=engine)

    p1 = "第一段短原文。"
    p2 = "这是第二段的一句话用于测试上文锚点计入预算。" * 7  # 154 chars
    with TestClient(app) as client:
        r = client.post("/api/jobs", json={"text": f"{p1}\n\n{p2}"})
        assert r.status_code == 201
        created = r.json()
        assert created["seg_total"] == 2

        detail = _wait_for_job_terminal(client, created["job_id"])
        assert detail["status"] == "completed"
        # seg_total remains 2 even though seg 1 had to split internally due to anchor tokens!
        assert detail["seg_total"] == 2
        assert detail["seg_done"] == 2

        assert engine.calls[0].context_anchor is None
        seg1_calls = [c for c in engine.calls if c.seg_index == 1]
        assert len(seg1_calls) >= 2
        # First sub-request receives ONLY the last sentence of seg 0 (NOT the whole seg 0 output)
        assert seg1_calls[0].context_anchor == seg0_last_sentence
        assert seg0_output != seg1_calls[0].context_anchor

        # Every call obeys T_request(including anchor!) + max_tokens + margin <= 510
        for call in engine.calls:
            assert call.max_tokens is not None
            req_tokens = asyncio.run(
                engine.count_prompt_tokens(call.mode, call.text, call.context_anchor)
            )
            assert req_tokens + call.max_tokens + cfg.safety_margin_tokens <= 510


def test_context_anchor_dedup_prefix_strips_repetition_and_records_warning(
    tmp_path: Path,
) -> None:
    # Direct boundary check for < 10 chars vs >= 10 chars overlap
    cleaned_short, hit_short = dedup_anchor_prefix(
        "重复不到十个字新的正文内容。",
        anchor="前文结尾重复不到十",
        min_overlap=10,
    )
    assert hit_short is False
    assert cleaned_short == "重复不到十个字新的正文内容。"

    cleaned_long, hit_long = dedup_anchor_prefix(
        "人工智能正在深刻改变日常写作方式。接下来讨论实测效果。",
        anchor="人工智能正在深刻改变日常写作方式。",
        min_overlap=10,
    )
    assert hit_long is True
    assert cleaned_long == "接下来讨论实测效果。"

    # E2E via FastAPI + SQLite + WebSocket
    anchor_sentence = "本地离线推理兼顾隐私与流畅体验。"  # 16 chars (>= 10)
    seg0_out = f"开篇引言介绍整体背景。{anchor_sentence}"
    seg1_real_body = "在后续架构设计中，我们采用统一引擎抽象。"
    seg2_no_dup_body = "最后总结了全部验收指标与部署经验。"

    def rewrite_with_echo(req: RewriteRequest) -> list[str]:
        if req.seg_index == 0:
            return [seg0_out]
        if req.seg_index == 1:
            # Echoes the full 16-char anchor sentence at the beginning!
            return [f"{anchor_sentence}{seg1_real_body}"]
        # seg_index == 2: no >= 10 char overlap -> must NOT trigger warning
        return [seg2_no_dup_body]

    engine = FakeInferenceEngine(
        n_ctx=2048,
        rewrite_fn=rewrite_with_echo,
    )
    cfg = _make_config(tmp_path, context_anchor_enabled=True)
    app = create_app(config=cfg, engine=engine)

    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        assert ws.receive_json()["event"] == "snapshot"
        r = client.post(
            "/api/jobs",
            json={"text": "第一段原文。\n\n第二段原文。\n\n第三段原文。"},
        )
        assert r.status_code == 201
        job_id = r.json()["job_id"]

        seg_done_events: list[dict[str, Any]] = []
        while True:
            msg = ws.receive_json()
            if msg["event"] == "segment_done":
                seg_done_events.append(msg)
            if msg["event"] == "stats_updated":
                break

        detail = client.get(f"/api/jobs/{job_id}").json()
        assert detail["status"] == "completed"
        # Duplicated prefix stripped cleanly from seg 1
        assert detail["output_text"] == f"{seg0_out}\n\n{seg1_real_body}\n\n{seg2_no_dup_body}"
        assert detail["warnings_count"] == 1
        assert detail["segments"][0]["warnings"] == []
        assert detail["segments"][1]["warnings"] == [
            {"type": "dedup_prefix", "missing": [], "added": []}
        ]
        assert detail["segments"][2]["warnings"] == []

        # Verify segment_done WS event for seg 1 also carries dedup_prefix warning & clean output
        seg1_evt = seg_done_events[1]
        assert seg1_evt["seg_index"] == 1
        assert seg1_evt["warnings"] == [
            {"type": "dedup_prefix", "missing": [], "added": []}
        ]
        assert seg1_evt["output_text"] == f"{seg0_out}\n\n{seg1_real_body}"


def test_context_budget_no_user_text_or_anchor_in_logs(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    secret_p1 = "机密第一段锚点绝不入日志_SECRET_ANCHOR_111。"
    secret_p2 = "机密第二段正文绝不入日志_SECRET_BODY_222。"
    engine = FakeInferenceEngine(
        n_ctx=2048,
        rewrite_fn=lambda req: [
            secret_p1 if req.seg_index == 0 else f"{secret_p1}{secret_p2}"
        ],
    )
    cfg = _make_config(tmp_path, context_anchor_enabled=True)
    app = create_app(config=cfg, engine=engine)

    with caplog.at_level("DEBUG"), TestClient(app) as client:
        r = client.post("/api/jobs", json={"text": f"{secret_p1}\n\n{secret_p2}"})
        assert r.status_code == 201
        detail = _wait_for_job_terminal(client, r.json()["job_id"])
        assert detail["status"] == "completed"

    all_logs = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "SECRET_ANCHOR_111" not in all_logs
    assert "SECRET_BODY_222" not in all_logs


def test_budget_upper_clamp_and_runtime_count_tokens_fallback(tmp_path: Path) -> None:
    # 1. Verify upper clamp: ceil(T_input * 1.5) > available_output >= min_output_tokens
    # Standard prompt ~136 tokens, margin=64, T_context=500 -> available_for_input_and_out = 300.
    # For input = 150 Chinese chars: T_request ~ 286, available_output = 500 - 286 - 64 = 150.
    # desired_output = ceil(150 * 1.5) = 225 > 150 >= 128 -> max_tokens MUST be clamped to 150!
    engine = FakeInferenceEngine(n_ctx=500, tokenizer_source=BudgetSource.ENGINE)
    cfg = _make_config(
        tmp_path,
        quality_window_tokens=1024,
        safety_margin_tokens=64,
        min_output_tokens=128,
        output_ratio=1.5,
    )
    mgr = ContextBudgetManager(engine=engine, config=cfg)
    status = asyncio.run(mgr.refresh_status())
    assert status.effective_context_tokens == 500

    text_150 = "字" * 150
    check = asyncio.run(
        mgr.evaluate_budget(
            text_150,
            RewriteMode.STANDARD,
            use_engine=True,
            effective_context=500,
        )
    )
    assert check.fits is True
    expected_avail = 500 - check.request_tokens - 64
    assert expected_avail >= 128
    assert math.ceil(check.input_tokens * 1.5) > expected_avail
    assert check.max_tokens == expected_avail
    assert check.request_tokens + check.max_tokens + 64 == 500

    # 2. Verify runtime count_tokens exception at submit falls back gracefully to estimate
    def failing_counter(text: str) -> int:
        raise RuntimeError("/tokenize 503 unavailable")

    flaky_engine = FakeInferenceEngine(
        n_ctx=2048,
        tokenizer_source=BudgetSource.ENGINE,
        count_tokens_fn=failing_counter,
    )
    app = create_app(config=cfg, engine=flaky_engine)
    with TestClient(app) as client:
        r = client.post("/api/jobs", json={"text": "计数接口临时故障时应优雅降级为估算模式。"})
        assert r.status_code == 201
        created = r.json()
        assert created["budget_source"] == "estimate"
        detail = _wait_for_job_terminal(client, created["job_id"])
        assert detail["status"] == "completed"


def test_estimate_job_with_seg_done_gt_zero_does_not_resegment_whole_job(
    tmp_path: Path,
) -> None:
    """When seg_done > 0 on an estimate job, whole-job re-segmentation MUST NOT run;
    instead pending segments use internal sub-requests while keeping seg_total unchanged.
    """
    from app.db import SQLiteRepository
    from app.models import JobStatus
    from app.segmenter import compute_input_hash

    db_path = tmp_path / "partial_estimate.db"
    # Pre-seed an estimate job with seg 0 already done and seg 1 pending
    repo = SQLiteRepository(db_path, default_mode=RewriteMode.STANDARD)
    repo.initialize()
    try:
        p1 = "已完成的第一段。"
        p2 = "未完成的第二段测试句子。" * 15  # 180 chars
        repo.create_job_with_segments(
            job_id="job_20261128_001",
            mode=RewriteMode.STANDARD,
            budget_source=BudgetSource.ESTIMATE,
            source_text=f"{p1}\n\n{p2}",
            segments=[
                (p1, compute_input_hash(p1), "\n\n"),
                (p2, compute_input_hash(p2), ""),
            ],
            created_at=1795710000,
        )
        repo.transition_job_status(
            job_id="job_20261128_001",
            new_status=JobStatus.RUNNING,
            started_at=1795710001,
        )
        repo.commit_segment(
            job_id="job_20261128_001",
            seg_index=0,
            output_text="改写第一段。",
            generated_tokens=10,
            inference_ms=100,
            finish_reason="stop",
            retry_count=0,
            warnings=[],
            completed_at=1795710002,
        )
    finally:
        repo.close()

    # Engine is now READY with exact tokenizer counting 3 tokens/char (so seg 1 exceeds T_context=1024)
    engine = FakeInferenceEngine(
        n_ctx=2048,
        tokenizer_source=BudgetSource.ENGINE,
        count_tokens_fn=lambda s: len(s) * 3,
        rewrite_fn=lambda req: [f"<{req.text}>"],
    )
    cfg = _make_config(tmp_path, db_path=str(db_path), quality_window_tokens=1024)
    app = create_app(config=cfg, engine=engine)

    with TestClient(app) as client:
        # Startup crash recovery transitions interrupted running job to paused; resume it
        resume_resp = client.post("/api/jobs/job_20261128_001/resume")
        assert resume_resp.status_code == 200
        assert resume_resp.json()["status"] == "running"
        detail = _wait_for_job_terminal(client, "job_20261128_001")
        assert detail["status"] == "completed"
        # Whole job was NOT re-segmented: seg_total remains 2 and budget_source stays estimate
        assert detail["seg_total"] == 2
        assert detail["seg_done"] == 2
        assert detail["budget_source"] == "estimate"
        # Segment 0 was NOT re-executed; Segment 1 was executed via >= 2 internal sub-requests!
        assert all(c.seg_index == 1 for c in engine.calls)
        assert len(engine.calls) >= 2
        for call in engine.calls:
            assert call.max_tokens is not None
            req_tokens = asyncio.run(
                engine.count_prompt_tokens(call.mode, call.text, call.context_anchor)
            )
            assert req_tokens + call.max_tokens + cfg.safety_margin_tokens <= 1024

