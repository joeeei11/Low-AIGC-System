from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import AppConfig
from app.inference.llamacpp import LlamaServerAdapter
from app.inference.thinking_filter import FilterState, ThinkingFilter
from app.main import create_app
from app.models import EngineState, RewriteMode


def _make_config(tmp_path: Path, **overrides: Any) -> AppConfig:
    defaults: dict[str, Any] = {
        "db_path": str(tmp_path / "llama_adapter_test.db"),
        "node_ip": "192.168.1.50",
        "display_transport": "usb_serial",
        "display_connected": False,
        "checkpoint_interval_s": 600.0,
        "engine_health_poll_interval_s": 60.0,
        "n_ctx": 2048,
        "quality_window_tokens": 1024,
        "safety_margin_tokens": 64,
        "min_output_tokens": 128,
        "output_ratio": 1.5,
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
    raise AssertionError(
        f"Job {job_id} did not reach terminal state in time; last={last}"
    )


def _sse_bytes(frames: list[dict[str, Any] | str]) -> bytes:
    """Encode SSE payload lines for httpx.MockTransport playback."""
    lines: list[str] = []
    for frame in frames:
        if isinstance(frame, str):
            lines.append(f"data: {frame}\n\n")
        else:
            lines.append(f"data: {json.dumps(frame, ensure_ascii=False)}\n\n")
    return "".join(lines).encode("utf-8")


def _chat_delta_frame(
    *,
    content: str | None = None,
    reasoning_content: str | None = None,
    finish_reason: str | None = None,
    timings: dict[str, Any] | None = None,
    usage: dict[str, Any] | None = None,
) -> dict[str, Any]:
    delta: dict[str, Any] = {}
    if content is not None:
        delta["content"] = content
    if reasoning_content is not None:
        delta["reasoning_content"] = reasoning_content
    frame: dict[str, Any] = {
        "id": "chatcmpl-test",
        "object": "chat.completion.chunk",
        "choices": [
            {
                "index": 0,
                "delta": delta,
                "finish_reason": finish_reason,
            }
        ],
    }
    if timings is not None:
        frame["timings"] = timings
    if usage is not None:
        frame["usage"] = usage
    return frame


def _default_tokenize_count(text: str) -> int:
    # Deterministic mock tokenizer: 1 token per character
    return len(text)


# ---------------------------------------------------------------------------
# 1. ThinkingFilter stateful streaming unit boundary tests
# ---------------------------------------------------------------------------


def test_thinking_filter_edge_cases_unit() -> None:
    # Cross-chunk split <thi + nk> ... </thi + nk>
    flt = ThinkingFilter()
    assert flt.state == FilterState.NORMAL
    out = []
    for piece in ["开头", "<thi", "nk>这是", "思考内容", "</thi", "nk>正文"]:
        out.append(flt.feed(piece))
    out.append(flt.finalize())
    assert "".join(out) == "开头正文"
    assert flt.state == FilterState.NORMAL

    # Single-character streaming with uppercase <THINKING> variant & false-start </th inside
    flt2 = ThinkingFilter()
    stream_text = "前<THINKING>内部</th</thi推理</THINKING>后"
    out2 = [flt2.feed(ch) for ch in stream_text]
    out2.append(flt2.finalize())
    assert "".join(out2) == "前后"

    # Orphan closing tag (including cross-chunk) discarded
    flt3 = ThinkingFilter()
    out3 = [flt3.feed(p) for p in ["甲", "</thi", "nk>乙", "</THINKING>", "丙"]]
    out3.append(flt3.finalize())
    assert "".join(out3) == "甲乙丙"

    # Unclosed thinking block discarded at finalize()
    flt4 = ThinkingFilter()
    out4 = [flt4.feed("正常内容"), flt4.feed("<think>未闭合思考内容"), flt4.finalize()]
    assert "".join(out4) == "正常内容"

    # Trailing half-tag discarded at finalize()
    for trailing in ["<", "<t", "<thi", "<think", "</", "</thi"]:
        flt5 = ThinkingFilter()
        res = flt5.feed("收尾文本" + trailing) + flt5.finalize()
        assert res == "收尾文本", f"trailing={trailing!r} leaked into {res!r}"

    # Normal literal '<' expressions preserved without false drops
    flt6 = ThinkingFilter()
    literal_text = "比较 1 < 2 且 a < b，<div>标签</div> 和 <thinker>词</thinker> 以及 <<think>秘密</think>尾"
    out6 = [flt6.feed(ch) for ch in literal_text]
    out6.append(flt6.finalize())
    assert "".join(out6) == "比较 1 < 2 且 a < b，<div>标签</div> 和 <thinker>词</thinker> 以及 <尾"

    # Custom configurable tag_names
    flt7 = ThinkingFilter(tag_names=("scratchpad",))
    res7 = (
        flt7.feed("<think>保留</think><ScRaTcHpAd>隐藏</scratchpad>正文")
        + flt7.finalize()
    )
    assert res7 == "<think>保留</think>正文"


# ---------------------------------------------------------------------------
# 2. All 3 mode presets + anti-thinking parameters + no user text in logs
# ---------------------------------------------------------------------------


def test_mode_presets_and_anti_thinking_payload_all_three_modes(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    captured_chat_payloads: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/health":
            return httpx.Response(200, json={"status": "ok"})
        if path == "/props":
            return httpx.Response(
                200, json={"default_generation_settings": {"n_ctx": 2048}}
            )
        if path == "/apply-template":
            body = json.loads(request.content)
            rendered = "\n".join(m["content"] for m in body["messages"])
            return httpx.Response(200, json={"prompt": rendered})
        if path == "/tokenize":
            body = json.loads(request.content)
            n = _default_tokenize_count(body["content"])
            return httpx.Response(200, json={"tokens": list(range(n))})
        if path == "/v1/chat/completions":
            body = json.loads(request.content)
            captured_chat_payloads.append(body)
            frames = [
                _chat_delta_frame(content="改写结果2025年增长12.5%。"),
                _chat_delta_frame(
                    finish_reason="stop", timings={"predicted_n": 11}
                ),
                "[DONE]",
            ]
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                content=_sse_bytes(frames),
            )
        raise AssertionError(f"Unexpected request path: {path}")

    adapter = LlamaServerAdapter(
        base_url="http://127.0.0.1:8080",
        configured_n_ctx=2048,
        transport=httpx.MockTransport(handler),
    )
    cfg = _make_config(tmp_path)
    app = create_app(config=cfg, engine=adapter)

    secret_source = "机密原文2025年增长12.5%绝不能出现在日志中。"
    expected_presets = {
        RewriteMode.CONSERVATIVE: (0.35, 0.85, 0.1, 0.0),
        RewriteMode.STANDARD: (0.62, 0.9, 0.2, 0.0),
        RewriteMode.DEEP: (0.72, 0.9, 0.3, 0.0),
    }

    with caplog.at_level(logging.DEBUG), TestClient(app) as client:
        for mode in (
            RewriteMode.CONSERVATIVE,
            RewriteMode.STANDARD,
            RewriteMode.DEEP,
        ):
            r = client.post(
                "/api/jobs", json={"text": secret_source, "mode": mode.value}
            )
            assert r.status_code == 201
            detail = _wait_for_job_terminal(client, r.json()["job_id"])
            assert detail["status"] == "completed"
            assert detail["mode"] == mode.value

    assert len(captured_chat_payloads) == 3
    for mode, payload in zip(
        (RewriteMode.CONSERVATIVE, RewriteMode.STANDARD, RewriteMode.DEEP),
        captured_chat_payloads,
        strict=True,
    ):
        temp, top_p, freq_p, pres_p = expected_presets[mode]
        assert payload["temperature"] == pytest.approx(temp)
        assert payload["top_p"] == pytest.approx(top_p)
        assert payload["frequency_penalty"] == pytest.approx(freq_p)
        assert payload["presence_penalty"] == pytest.approx(pres_p)
        assert payload["stream"] is True
        assert payload["reasoning"] == "off"
        assert payload["reasoning_format"] == "none"
        assert payload["chat_template_kwargs"] == {"enable_thinking": False}
        assert isinstance(payload["max_tokens"], int) and payload["max_tokens"] >= 128

        sys_prompt = payload["messages"][0]["content"]
        assert payload["messages"][0]["role"] == "system"
        for keyword in ("数字", "日期", "百分比", "专有名词", "事实"):
            assert keyword in sys_prompt, f"Missing constraint {keyword!r} in {mode}"

    # Privacy guarantee: neither source text nor rewritten output appears in logs
    all_logs = "\n".join(rec.getMessage() for rec in caplog.records)
    assert secret_source not in all_logs
    assert "改写结果2025年增长12.5%" not in all_logs


# ---------------------------------------------------------------------------
# 3. E2E SSE ThinkingFilter: split <thi+nk>, orphan, unclosed, half-tag, thinking variant
# ---------------------------------------------------------------------------


def test_sse_thinking_filter_split_orphan_unclosed_half_tag_and_thinking_variant_e2e(
    tmp_path: Path,
) -> None:
    segment_streams: list[list[dict[str, Any] | str]] = [
        # Seg 0: cross-frame split <thi + nk> ... </thi + nk> + orphan </think>
        [
            _chat_delta_frame(content="<thi"),
            _chat_delta_frame(content="nk>不应该泄露的思考一"),
            _chat_delta_frame(content="</thi"),
            _chat_delta_frame(content="nk>第一段"),
            _chat_delta_frame(content="</think>干净正文。"),
            _chat_delta_frame(finish_reason="stop", timings={"predicted_n": 10}),
            "[DONE]",
        ],
        # Seg 1: uppercase <THINKING> variant split across frames + trailing half-tag <thi
        [
            _chat_delta_frame(content="<THI"),
            _chat_delta_frame(content="NKING>英文变体思考二</THINK"),
            _chat_delta_frame(content="ING>第二段正文。"),
            _chat_delta_frame(content="<thi"),
            _chat_delta_frame(finish_reason="stop", timings={"predicted_n": 9}),
            "[DONE]",
        ],
        # Seg 2: unclosed <think> block at stream end
        [
            _chat_delta_frame(content="第三段正文。"),
            _chat_delta_frame(content="<think>未闭合的敏感思考内容"),
            _chat_delta_frame(finish_reason="stop", timings={"predicted_n": 8}),
            "[DONE]",
        ],
        # Seg 3: verifies per-request ThinkingFilter isolation after seg 2's unclosed tag
        [
            _chat_delta_frame(content="第四段隔离正文。"),
            _chat_delta_frame(finish_reason="stop", timings={"predicted_n": 8}),
            "[DONE]",
        ],
    ]
    call_idx = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_idx
        path = request.url.path
        if path == "/health":
            return httpx.Response(200, json={"status": "ok"})
        if path == "/props":
            return httpx.Response(
                200, json={"default_generation_settings": {"n_ctx": 2048}}
            )
        if path == "/apply-template":
            body = json.loads(request.content)
            return httpx.Response(
                200,
                json={"prompt": "\n".join(m["content"] for m in body["messages"])},
            )
        if path == "/tokenize":
            body = json.loads(request.content)
            return httpx.Response(
                200, json={"tokens": list(range(len(body["content"])))}
            )
        if path == "/v1/chat/completions":
            frames = segment_streams[call_idx]
            call_idx += 1
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                content=_sse_bytes(frames),
            )
        raise AssertionError(f"Unexpected path: {path}")

    adapter = LlamaServerAdapter(
        base_url="http://127.0.0.1:8080",
        configured_n_ctx=2048,
        transport=httpx.MockTransport(handler),
    )
    # Heuristic 10 chars so each paragraph becomes its own segment
    cfg = _make_config(tmp_path, heuristic_segment_chars=10)
    app = create_app(config=cfg, engine=adapter)

    source = "第一段原文内容。\n\n第二段原文内容。\n\n第三段原文内容。\n\n第四段原文内容。"

    ws_deltas: list[str] = []
    with TestClient(app) as client:
        with client.websocket_connect("/ws") as ws:
            snap = ws.receive_json()
            assert snap["event"] == "snapshot"

            r = client.post("/api/jobs", json={"text": source, "mode": "standard"})
            assert r.status_code == 201
            job_id = r.json()["job_id"]
            assert r.json()["seg_total"] == 4

            while True:
                msg = ws.receive_json()
                if msg["event"] == "token_delta":
                    ws_deltas.append(msg["delta"])
                elif (
                    msg["event"] == "job_updated"
                    and msg["job"]["job_id"] == job_id
                    and msg["job"]["status"] == "completed"
                ):
                    break

        detail = client.get(f"/api/jobs/{job_id}").json()

    streamed = "".join(ws_deltas)
    for forbidden in (
        "不应该泄露",
        "英文变体思考",
        "未闭合的敏感思考",
        "<think",
        "</think",
        "<thi",
        "<THI",
    ):
        assert forbidden not in streamed
        assert forbidden not in (detail["output_text"] or "")

    assert detail["output_text"] == (
        "第一段干净正文。\n\n第二段正文。\n\n第三段正文。\n\n第四段隔离正文。"
    )


# ---------------------------------------------------------------------------
# 4. E2E reasoning_content dropped directly in adapter
# ---------------------------------------------------------------------------


def test_sse_reasoning_content_dropped_at_adapter_layer_e2e(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/health":
            return httpx.Response(200, json={"status": "ok"})
        if path == "/props":
            return httpx.Response(200, json={"n_ctx": 2048})
        if path == "/apply-template":
            body = json.loads(request.content)
            return httpx.Response(
                200,
                json={"prompt": "\n".join(m["content"] for m in body["messages"])},
            )
        if path == "/tokenize":
            body = json.loads(request.content)
            return httpx.Response(
                200, json={"tokens": list(range(len(body["content"])))}
            )
        if path == "/v1/chat/completions":
            frames = [
                _chat_delta_frame(
                    content=None, reasoning_content="隐藏思考步骤A"
                ),
                _chat_delta_frame(
                    content="", reasoning_content="隐藏思考步骤B"
                ),
                _chat_delta_frame(
                    content="自然流畅的正文。", reasoning_content="隐藏思考步骤C"
                ),
                _chat_delta_frame(finish_reason="stop", timings={"predicted_n": 9}),
                "[DONE]",
            ]
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                content=_sse_bytes(frames),
            )
        raise AssertionError(f"Unexpected path: {path}")

    adapter = LlamaServerAdapter(
        base_url="http://127.0.0.1:8080",
        configured_n_ctx=2048,
        transport=httpx.MockTransport(handler),
    )
    app = create_app(config=_make_config(tmp_path), engine=adapter)

    ws_deltas: list[str] = []
    with TestClient(app) as client:
        with client.websocket_connect("/ws") as ws:
            ws.receive_json()  # snapshot
            r = client.post("/api/jobs", json={"text": "原始段落测试。"})
            assert r.status_code == 201
            job_id = r.json()["job_id"]
            while True:
                msg = ws.receive_json()
                if msg["event"] == "token_delta":
                    ws_deltas.append(msg["delta"])
                elif (
                    msg["event"] == "job_updated"
                    and msg["job"]["job_id"] == job_id
                    and msg["job"]["status"] == "completed"
                ):
                    break
        detail = client.get(f"/api/jobs/{job_id}").json()

    assert "".join(ws_deltas) == "自然流畅的正文。"
    assert detail["output_text"] == "自然流畅的正文。"
    assert "隐藏思考" not in "".join(ws_deltas)


# ---------------------------------------------------------------------------
# 5. Multi-token merged UTF-8 chunk counting: timings -> usage -> /tokenize fallback
# ---------------------------------------------------------------------------


def test_merged_utf8_chunks_token_counting_timings_usage_and_tokenize_fallback_e2e(
    tmp_path: Path,
) -> None:
    tokenize_calls: list[str] = []
    scenarios: list[list[dict[str, Any] | str]] = [
        # Job 1: 2 merged SSE chunks, real count from timings.predicted_n = 17
        [
            _chat_delta_frame(content="多个中文词合并在第一帧里推送"),
            _chat_delta_frame(content="以及第二帧的剩余正文。"),
            _chat_delta_frame(finish_reason="stop", timings={"predicted_n": 17}),
            "[DONE]",
        ],
        # Job 2: 2 merged SSE chunks, no timings -> real count from usage.completion_tokens = 23
        [
            _chat_delta_frame(content="仅包含usage统计的第一帧"),
            _chat_delta_frame(content="以及第二帧正文。"),
            _chat_delta_frame(
                finish_reason="stop",
                usage={"prompt_tokens": 50, "completion_tokens": 23, "total_tokens": 73},
            ),
            "[DONE]",
        ],
        # Job 3: 2 merged SSE chunks, NEITHER timings NOR usage -> fallback POST /tokenize
        [
            _chat_delta_frame(content="<think>不计入正文的思考</think>降级分词的第一帧"),
            _chat_delta_frame(content="与第二帧正文。"),
            _chat_delta_frame(finish_reason="stop"),
            "[DONE]",
        ],
    ]
    scenario_idx = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal scenario_idx
        path = request.url.path
        if path == "/health":
            return httpx.Response(200, json={"status": "ok"})
        if path == "/props":
            return httpx.Response(
                200, json={"default_generation_settings": {"n_ctx": 2048}}
            )
        if path == "/apply-template":
            body = json.loads(request.content)
            return httpx.Response(
                200,
                json={"prompt": "\n".join(m["content"] for m in body["messages"])},
            )
        if path == "/tokenize":
            body = json.loads(request.content)
            content = body["content"]
            tokenize_calls.append(content)
            if content == "降级分词的第一帧与第二帧正文。":
                # Distinct token count (19) != chunk count (2) and != char count (15)
                return httpx.Response(200, json={"tokens": list(range(19))})
            return httpx.Response(200, json={"tokens": list(range(len(content)))})
        if path == "/v1/chat/completions":
            frames = scenarios[scenario_idx]
            scenario_idx += 1
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                content=_sse_bytes(frames),
            )
        raise AssertionError(f"Unexpected path: {path}")

    adapter = LlamaServerAdapter(
        base_url="http://127.0.0.1:8080",
        configured_n_ctx=2048,
        transport=httpx.MockTransport(handler),
    )
    app = create_app(config=_make_config(tmp_path), engine=adapter)

    with TestClient(app) as client:
        for expected_tokens in (17, 23, 19):
            r = client.post("/api/jobs", json={"text": "测试多Token合并推送。"})
            assert r.status_code == 201
            detail = _wait_for_job_terminal(client, r.json()["job_id"])
            assert detail["status"] == "completed"
            assert detail["generated_tokens"] == expected_tokens
            assert detail["segments"][0]["generated_tokens"] == expected_tokens
            assert detail["avg_tok_per_sec"] > 0

    # Verify fallback /tokenize was called specifically on the filtered output text (no <think>)
    assert "降级分词的第一帧与第二帧正文。" in tokenize_calls


# ---------------------------------------------------------------------------
# 6. /props n_ctx + warning fallback + /apply-template & /tokenize budget
# ---------------------------------------------------------------------------


def test_props_n_ctx_and_apply_template_tokenize_budget_e2e(tmp_path: Path) -> None:
    state: dict[str, Any] = {
        "props_mode": "dgs",  # "dgs" | "top_level" | "fail"
        "tokenize_fail": False,
        "apply_template_calls": [],
        "tokenize_calls": [],
        "chat_payloads": [],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/health":
            return httpx.Response(200, json={"status": "ok"})
        if path == "/props":
            if state["props_mode"] == "dgs":
                return httpx.Response(
                    200, json={"default_generation_settings": {"n_ctx": 480}}
                )
            if state["props_mode"] == "top_level":
                return httpx.Response(200, json={"n_ctx": 640})
            return httpx.Response(500, json={"error": "props unavailable"})
        if path == "/apply-template":
            body = json.loads(request.content)
            state["apply_template_calls"].append(body)
            if state["tokenize_fail"]:
                return httpx.Response(500, json={"error": "template error"})
            # Simulate Qwen3 chat template overhead (+20 template chars)
            rendered = (
                "<|im_start|>system\n"
                + body["messages"][0]["content"]
                + "<|im_end|>\n<|im_start|>user\n"
                + body["messages"][1]["content"]
                + "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"
            )
            return httpx.Response(200, json={"prompt": rendered})
        if path == "/tokenize":
            body = json.loads(request.content)
            state["tokenize_calls"].append(body)
            if state["tokenize_fail"]:
                return httpx.Response(500, json={"error": "tokenize error"})
            # Exact count: 1 token per character
            return httpx.Response(
                200, json={"tokens": list(range(len(body["content"])))}
            )
        if path == "/v1/chat/completions":
            body = json.loads(request.content)
            state["chat_payloads"].append(body)
            frames = [
                _chat_delta_frame(content="改写片段。"),
                _chat_delta_frame(finish_reason="stop", timings={"predicted_n": 5}),
                "[DONE]",
            ]
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                content=_sse_bytes(frames),
            )
        raise AssertionError(f"Unexpected path: {path}")

    adapter = LlamaServerAdapter(
        base_url="http://127.0.0.1:8080",
        configured_n_ctx=2048,
        transport=httpx.MockTransport(handler),
    )
    cfg = _make_config(
        tmp_path,
        n_ctx=2048,
        quality_window_tokens=1024,
        safety_margin_tokens=64,
        min_output_tokens=128,
        output_ratio=1.5,
    )
    app = create_app(config=cfg, engine=adapter)

    with TestClient(app) as client:
        # 1. /props default_generation_settings.n_ctx = 480
        h1 = client.get("/api/health").json()
        assert h1["n_ctx"] == 480
        assert h1["effective_context_tokens"] == 480
        assert h1["tokenizer_source"] == "engine"
        assert h1["warnings"] == []

        # Submit text that exceeds n_ctx=480 in 1 segment -> must use /apply-template + /tokenize to split
        long_text = "这是用于验证精确模板预算切分的测试句子。" * 12  # 240 chars
        r = client.post("/api/jobs", json={"text": long_text, "mode": "standard"})
        assert r.status_code == 201
        created = r.json()
        assert created["budget_source"] == "engine"
        assert created["seg_total"] >= 2
        detail = _wait_for_job_terminal(client, created["job_id"])
        assert detail["status"] == "completed"

        # Verify /apply-template was called with chat_template_kwargs.enable_thinking=False
        assert len(state["apply_template_calls"]) >= 2
        assert all(
            call.get("chat_template_kwargs") == {"enable_thinking": False}
            for call in state["apply_template_calls"]
        )
        assert len(state["tokenize_calls"]) >= 2

        # Verify every chat completion call fits within T_context=480
        assert len(state["chat_payloads"]) >= 2
        for payload in state["chat_payloads"]:
            assert payload["max_tokens"] >= 128

        # 2. /props top-level n_ctx = 640
        state["props_mode"] = "top_level"
        h2 = client.get("/api/health").json()
        assert h2["n_ctx"] == 640
        assert h2["effective_context_tokens"] == 640
        assert h2["warnings"] == []

        # 3. /props failure -> falls back to configured n_ctx=2048 & surfaces warning
        state["props_mode"] = "fail"
        h3 = client.get("/api/health").json()
        assert h3["n_ctx"] == 2048
        assert h3["effective_context_tokens"] == 1024
        assert len(h3["warnings"]) >= 1
        assert any("/props" in w for w in h3["warnings"])

        # 4. /apply-template & /tokenize failure -> graceful fallback to estimate
        state["tokenize_fail"] = True
        r_est = client.post("/api/jobs", json={"text": "降级估算测试文本。"})
        assert r_est.status_code == 201
        assert r_est.json()["budget_source"] == "estimate"
        detail_est = _wait_for_job_terminal(client, r_est.json()["job_id"])
        assert detail_est["status"] == "completed"


# ---------------------------------------------------------------------------
# 7. Periodic engine health polling -> device_status + /props refresh on recovery
# ---------------------------------------------------------------------------


def test_periodic_health_polling_transitions_device_status_and_refreshes_props_on_recovery(
    tmp_path: Path,
) -> None:
    mock_state: dict[str, Any] = {
        "health_mode": "loading",  # "loading" | "error" | "ready"
        "props_n_ctx": 768,
        "props_calls": 0,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/health":
            mode = mock_state["health_mode"]
            if mode == "loading":
                return httpx.Response(503, json={"status": "loading model"})
            if mode == "error":
                return httpx.Response(500, json={"error": {"message": "internal error"}})
            return httpx.Response(200, json={"status": "ok"})
        if path == "/props":
            mock_state["props_calls"] += 1
            if mock_state["health_mode"] != "ready":
                return httpx.Response(503, json={"status": "loading model"})
            return httpx.Response(
                200,
                json={"default_generation_settings": {"n_ctx": mock_state["props_n_ctx"]}},
            )
        raise AssertionError(f"Unexpected path: {path}")

    adapter = LlamaServerAdapter(
        base_url="http://127.0.0.1:8080",
        configured_n_ctx=2048,
        transport=httpx.MockTransport(handler),
    )
    cfg = _make_config(
        tmp_path,
        n_ctx=2048,
        quality_window_tokens=1024,
        engine_health_poll_interval_s=0.05,
    )
    app = create_app(config=cfg, engine=adapter)

    with TestClient(app) as client:
        # Initial state is loading, /props failed -> config fallback n_ctx=2048 with warning
        h_init = client.get("/api/health").json()
        assert h_init["engine_state"] == "loading"
        assert h_init["n_ctx"] == 2048
        assert h_init["tokenizer_source"] == "estimate"
        assert len(h_init["warnings"]) >= 1

        with client.websocket_connect("/ws") as ws:
            snap = ws.receive_json()
            assert snap["event"] == "snapshot"
            assert snap["data"]["engine_state"] == "loading"

            # Transition 1: loading -> error
            mock_state["health_mode"] = "error"
            ev1 = ws.receive_json()
            assert ev1["event"] == "device_status"
            assert ev1["engine_state"] == "error"
            assert ev1["display_connected"] is False
            assert ev1["display_transport"] == "usb_serial"
            assert ev1["node_ip"] == "192.168.1.50"

            props_before_recovery = mock_state["props_calls"]

            # Transition 2: error -> ready (must refresh /props automatically!)
            mock_state["health_mode"] = "ready"
            ev2 = ws.receive_json()
            assert ev2["event"] == "device_status"
            assert ev2["engine_state"] == "ready"
            assert mock_state["props_calls"] > props_before_recovery

            # Cached budget status now holds real n_ctx=768 without even calling /api/health
            cached = app.state.orchestrator.budget_manager.get_cached_status()
            assert cached.engine_state == EngineState.READY
            assert cached.n_ctx == 768
            assert cached.effective_context_tokens == 768
            assert cached.warnings == []

        # GET /api/health confirms real n_ctx=768 & clean warnings
        h_ready = client.get("/api/health").json()
        assert h_ready["engine_state"] == "ready"
        assert h_ready["n_ctx"] == 768
        assert h_ready["effective_context_tokens"] == 768
        assert h_ready["tokenizer_source"] == "engine"
        assert h_ready["warnings"] == []


# ---------------------------------------------------------------------------
# 8. Cancel running job immediately closes underlying httpx streaming response
# ---------------------------------------------------------------------------


class _CancellableSSEStream(httpx.AsyncByteStream):
    """Streaming response body that blocks after frame 1 and records aclose()."""

    def __init__(
        self,
        *,
        on_first_chunk: Callable[[], None],
        on_closed: Callable[[], None],
    ) -> None:
        self._on_first_chunk = on_first_chunk
        self._on_closed = on_closed
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield _sse_bytes([_chat_delta_frame(content="半截流式输出")])
        self._on_first_chunk()
        # Simulate slow llama-server generation waiting for next token
        await asyncio.sleep(30.0)
        yield _sse_bytes(
            [
                _chat_delta_frame(content="不应被发送"),
                _chat_delta_frame(finish_reason="stop", timings={"predicted_n": 10}),
                "[DONE]",
            ]
        )

    async def aclose(self) -> None:
        self.closed = True
        self._on_closed()


def test_cancel_running_job_immediately_closes_httpx_stream(tmp_path: Path) -> None:
    import threading

    first_chunk_evt = threading.Event()
    stream_closed_evt = threading.Event()
    streams: list[_CancellableSSEStream] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/health":
            return httpx.Response(200, json={"status": "ok"})
        if path == "/props":
            return httpx.Response(
                200, json={"default_generation_settings": {"n_ctx": 2048}}
            )
        if path == "/apply-template":
            body = json.loads(request.content)
            return httpx.Response(
                200,
                json={"prompt": "\n".join(m["content"] for m in body["messages"])},
            )
        if path == "/tokenize":
            body = json.loads(request.content)
            return httpx.Response(
                200, json={"tokens": list(range(len(body["content"])))}
            )
        if path == "/v1/chat/completions":
            stream = _CancellableSSEStream(
                on_first_chunk=first_chunk_evt.set,
                on_closed=stream_closed_evt.set,
            )
            streams.append(stream)
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                stream=stream,
            )
        raise AssertionError(f"Unexpected path: {path}")

    adapter = LlamaServerAdapter(
        base_url="http://127.0.0.1:8080",
        configured_n_ctx=2048,
        transport=httpx.MockTransport(handler),
    )
    app = create_app(config=_make_config(tmp_path), engine=adapter)

    with TestClient(app) as client:
        r = client.post("/api/jobs", json={"text": "测试取消时立即关闭底层连接。"})
        assert r.status_code == 201
        job_id = r.json()["job_id"]

        assert first_chunk_evt.wait(timeout=3.0), "Stream never sent first chunk"

        cancel_resp = client.post(f"/api/jobs/{job_id}/cancel")
        assert cancel_resp.status_code == 200
        c_body = cancel_resp.json()
        assert c_body["ok"] is True
        assert c_body["status"] == "cancelled"

        # Underlying httpx AsyncByteStream MUST be closed promptly
        assert stream_closed_evt.wait(timeout=2.0), (
            "Underlying httpx stream was NOT closed on cancel!"
        )
        assert len(streams) == 1
        assert streams[0].closed is True

        detail = client.get(f"/api/jobs/{job_id}").json()
        assert detail["status"] == "cancelled"


# ---------------------------------------------------------------------------
# 9. Default engine wiring in create_app()
# ---------------------------------------------------------------------------


def test_create_app_defaults_to_llama_server_adapter(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path, llama_base_url="http://127.0.0.1:8181", n_ctx=2048)
    app = create_app(config=cfg)
    engine = app.state.orchestrator.engine
    assert isinstance(engine, LlamaServerAdapter)
    assert engine.base_url == "http://127.0.0.1:8181"
    assert engine.configured_n_ctx == 2048


# ---------------------------------------------------------------------------
# 10. Additional edge cases: empty-choices usage frame, finish_reason=length,
#     health ConnectError / 503 error.message, steady-state no-spam, direct aclose
# ---------------------------------------------------------------------------


def test_openai_empty_choices_usage_frame_and_finish_reason_length_e2e(
    tmp_path: Path,
) -> None:
    chat_calls: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/health":
            return httpx.Response(200, json={"status": "ok"})
        if path == "/props":
            return httpx.Response(
                200, json={"default_generation_settings": {"n_ctx": 2048}}
            )
        if path == "/apply-template":
            body = json.loads(request.content)
            return httpx.Response(
                200,
                json={"prompt": "\n".join(m["content"] for m in body["messages"])},
            )
        if path == "/tokenize":
            body = json.loads(request.content)
            return httpx.Response(
                200, json={"tokens": list(range(len(body["content"])))}
            )
        if path == "/v1/chat/completions":
            chat_calls.append(json.loads(request.content))
            is_first = len(chat_calls) == 1
            frames: list[dict[str, Any] | str] = [
                _chat_delta_frame(
                    content="被长度上限截断的片段" if is_first else "扩充输出上限后完整改写的正文"
                ),
                _chat_delta_frame(finish_reason="length" if is_first else "stop"),
                # OpenAI stream_options.include_usage trailing chunk with empty choices
                {
                    "id": "chatcmpl-test",
                    "object": "chat.completion.chunk",
                    "choices": [],
                    "usage": {
                        "prompt_tokens": 40,
                        "completion_tokens": 29,
                        "total_tokens": 69,
                    },
                },
                "[DONE]",
            ]
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                content=_sse_bytes(frames),
            )
        raise AssertionError(f"Unexpected path: {path}")

    adapter = LlamaServerAdapter(
        base_url="http://127.0.0.1:8080",
        configured_n_ctx=2048,
        transport=httpx.MockTransport(handler),
    )
    app = create_app(config=_make_config(tmp_path), engine=adapter)
    with TestClient(app) as client:
        r = client.post("/api/jobs", json={"text": "测试末帧空choices的usage统计。"})
        assert r.status_code == 201
        detail = _wait_for_job_terminal(client, r.json()["job_id"])
        # First call returned finish_reason="length" -> orchestrator retried once with larger max_tokens
        assert len(chat_calls) == 2
        assert chat_calls[1]["max_tokens"] > chat_calls[0]["max_tokens"]
        assert detail["status"] == "completed"
        assert detail["generated_tokens"] == 29
        assert detail["segments"][0]["retry_count"] == 1
        assert detail["segments"][0]["finish_reason"] == "stop"


@pytest.mark.asyncio
async def test_health_error_variants_and_direct_stream_aclose() -> None:
    mode = "loading_err_obj"
    closed = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal closed
        if request.url.path == "/health":
            if mode == "loading_err_obj":
                return httpx.Response(
                    503,
                    json={
                        "error": {
                            "code": 503,
                            "message": "Loading model",
                            "type": "unavailable_error",
                        }
                    },
                )
            if mode == "connect_error":
                raise httpx.ConnectError("connection refused")
            return httpx.Response(200, json={"status": "ok"})
        if request.url.path == "/v1/chat/completions":
            def _mark_closed() -> None:
                nonlocal closed
                closed = True

            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                stream=_CancellableSSEStream(
                    on_first_chunk=lambda: None,
                    on_closed=_mark_closed,
                ),
            )
        raise AssertionError(f"Unexpected path: {request.url.path}")

    adapter = LlamaServerAdapter(
        base_url="http://127.0.0.1:8080",
        configured_n_ctx=2048,
        transport=httpx.MockTransport(handler),
    )
    try:
        assert await adapter.check_health() == EngineState.LOADING
        mode = "connect_error"
        assert await adapter.check_health() == EngineState.ERROR
        mode = "ok"
        assert await adapter.check_health() == EngineState.READY

        from app.inference.base import RewriteRequest

        stream = adapter.stream_rewrite(
            RewriteRequest(text="测试关闭", mode=RewriteMode.STANDARD, max_tokens=128)
        )
        first = await anext(stream)
        assert first.delta == "半截流式输出"  # type: ignore[union-attr]
        assert closed is False
        await stream.aclose()
        assert closed is True
    finally:
        await adapter.close()


@pytest.mark.asyncio
async def test_llama_adapter_lazy_client_and_default_port_8181(tmp_path: Path) -> None:
    cfg = AppConfig(db_path=str(tmp_path / "lazy.db"))
    assert cfg.llama_base_url == "http://127.0.0.1:8181"

    app = create_app(config=cfg)
    engine = app.state.orchestrator.engine
    assert isinstance(engine, LlamaServerAdapter)
    assert engine.base_url == "http://127.0.0.1:8181"
    # Module/factory creation must NOT allocate an httpx.AsyncClient eagerly
    assert engine._client is None
    # Closing before any network call is safe
    await engine.close()
    assert engine._client is None

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.port == 8181
        assert request.url.path == "/health"
        return httpx.Response(200, json={"status": "ok"})

    adapter = LlamaServerAdapter(transport=httpx.MockTransport(handler))
    assert adapter.base_url == "http://127.0.0.1:8181"
    assert adapter._client is None
    assert await adapter.check_health() == EngineState.READY
    assert adapter._client is not None
    await adapter.close()
    assert adapter._client is None
