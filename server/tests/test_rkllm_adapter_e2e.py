from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import AppConfig
from app.inference.base import RewriteRequest, StreamDeltaEvent, StreamEndEvent
from app.inference.rkllm import (
    QWEN3_PROMPT_POSTFIX_NO_THINK,
    QWEN3_PROMPT_POSTFIX_THINK,
    QWEN3_PROMPT_PREFIX,
    RKLLMExtendParam,
    RKLLMInput,
    RKLLMParam,
    RKLLMServerAdapter,
    RKLLMStreamChunk,
)
from app.inference.rkllm_server import create_rkllm_server_app
from app.main import create_app
from app.models import BudgetSource, EngineState, RewriteMode


class FakeRKLLMRuntime:
    """In-memory RKLLMRuntime implementation for testing rkllm_server + adapter E2E."""

    def __init__(
        self,
        *,
        ready: bool = True,
        n_ctx: int = 2048,
        chunks: list[str] | None = None,
        delay_s: float = 0.0,
        generated_tokens: int = 42,
    ) -> None:
        self._ready = ready
        self._n_ctx = n_ctx
        self._chunks = chunks or [
            "<think>这是需要被过滤的思考内容</think>",
            "这是经过 ",
            "RK3576 NPU ",
            "改写后的自然中文正文。",
        ]
        self._delay_s = delay_s
        self._generated_tokens = generated_tokens
        self.calls: list[dict[str, Any]] = []
        self.abort_event = threading.Event()
        self.abort_count = 0

    @property
    def ready(self) -> bool:
        return self._ready

    @property
    def n_ctx(self) -> int:
        return self._n_ctx

    @property
    def model_name(self) -> str:
        return "qwen3-merged-aigc_zhv3-rk3576-w4a16.rkllm"

    def generate_stream(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.62,
        top_p: float = 0.9,
        frequency_penalty: float = 0.2,
        presence_penalty: float = 0.0,
        max_new_tokens: int = 1024,
        enable_thinking: bool = False,
    ) -> Iterator[RKLLMStreamChunk]:
        self.abort_event.clear()
        self.calls.append(
            {
                "system_prompt": system_prompt,
                "user_prompt": user_prompt,
                "temperature": temperature,
                "top_p": top_p,
                "frequency_penalty": frequency_penalty,
                "presence_penalty": presence_penalty,
                "max_new_tokens": max_new_tokens,
                "enable_thinking": enable_thinking,
            }
        )
        for part in self._chunks:
            if self._delay_s > 0 and self.abort_event.wait(timeout=self._delay_s):
                yield RKLLMStreamChunk(
                    done=True,
                    finish_reason="aborted",
                    generated_tokens=0,
                )
                return
            if self.abort_event.is_set():
                yield RKLLMStreamChunk(
                    done=True,
                    finish_reason="aborted",
                    generated_tokens=0,
                )
                return
            yield RKLLMStreamChunk(delta=part)
        yield RKLLMStreamChunk(
            done=True,
            finish_reason="stop",
            generated_tokens=self._generated_tokens,
            prefill_tokens=30,
        )

    def abort(self) -> None:
        self.abort_count += 1
        self.abort_event.set()

    def close(self) -> None:
        self._ready = False


def test_rkllm_qwen3_no_think_chat_template_postfix() -> None:
    """Regression guard: rkllm_set_chat_template disables enable_thinking parsing,
    so non-thinking Qwen3 prompts MUST terminate with an empty <think> block."""
    assert QWEN3_PROMPT_PREFIX == "<|im_start|>user\n"
    assert QWEN3_PROMPT_POSTFIX_THINK == "<|im_end|>\n<|im_start|>assistant\n"
    assert (
        QWEN3_PROMPT_POSTFIX_NO_THINK
        == "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"
    )


def test_rkllm_ctypes_struct_abi_layout() -> None:
    """Verify key ctypes structure field names match official rkllm.h v1.3.1."""
    ext_fields = [name for name, _ in RKLLMExtendParam._fields_]
    assert ext_fields == [
        "base_domain_id",
        "embed_flash",
        "enabled_cpus_num",
        "enabled_cpus_mask",
        "n_batch",
        "use_cross_attn",
        "reserved",
    ]
    param_fields = [name for name, _ in RKLLMParam._fields_]
    assert "max_context_len" in param_fields
    assert "extend_param" in param_fields
    input_fields = [name for name, _ in RKLLMInput._fields_]
    assert input_fields[:3] == ["role", "enable_thinking", "input_type"]


@pytest.mark.asyncio
async def test_rkllm_adapter_and_server_e2e_stream_thinking_filter_and_props() -> None:
    runtime = FakeRKLLMRuntime(generated_tokens=37)
    rkllm_app = create_rkllm_server_app(runtime=runtime, n_ctx=2048)

    transport = httpx.ASGITransport(app=rkllm_app)
    adapter = RKLLMServerAdapter(
        base_url="http://rkllm.local",
        configured_n_ctx=2048,
        transport=transport,
    )
    try:
        assert await adapter.check_health() == EngineState.READY

        ctx_info = await adapter.get_context_info()
        assert ctx_info.n_ctx == 2048
        assert ctx_info.tokenizer_source == BudgetSource.ESTIMATE
        assert ctx_info.warnings == []

        req = RewriteRequest(
            text="这是一段待改写的测试文本。",
            mode=RewriteMode.STANDARD,
            max_tokens=512,
        )
        deltas: list[str] = []
        end_evt: StreamEndEvent | None = None
        async for evt in adapter.stream_rewrite(req):
            if isinstance(evt, StreamDeltaEvent):
                deltas.append(evt.delta)
            elif isinstance(evt, StreamEndEvent):
                end_evt = evt

        full_text = "".join(deltas)
        assert "<think>" not in full_text
        assert "思考内容" not in full_text
        assert full_text == "这是经过 RK3576 NPU 改写后的自然中文正文。"
        assert end_evt is not None
        assert end_evt.finish_reason == "stop"
        assert end_evt.generated_tokens == 37

        assert len(runtime.calls) == 1
        assert runtime.calls[0]["enable_thinking"] is False
        assert runtime.calls[0]["max_new_tokens"] == 512
    finally:
        await adapter.close()


@pytest.mark.asyncio
async def test_rkllm_adapter_cancel_triggers_server_abort() -> None:
    runtime = FakeRKLLMRuntime(
        chunks=["第一段", "第二段", "第三段", "第四段"],
        delay_s=0.15,
    )
    rkllm_app = create_rkllm_server_app(runtime=runtime, n_ctx=2048)

    transport = httpx.ASGITransport(app=rkllm_app)
    adapter = RKLLMServerAdapter(
        base_url="http://rkllm.local",
        configured_n_ctx=2048,
        transport=transport,
    )
    try:
        req = RewriteRequest(text="测试取消释放 NPU 槽位。", mode=RewriteMode.CONSERVATIVE)
        stream = adapter.stream_rewrite(req)
        first = await anext(stream)
        assert isinstance(first, StreamDeltaEvent)
        await stream.aclose()
        assert runtime.abort_count >= 1
    finally:
        await adapter.close()


def test_rkllm_health_loading_and_config_engine_selection(tmp_path: Path) -> None:
    loading_rt = FakeRKLLMRuntime(ready=False)
    rkllm_app = create_rkllm_server_app(runtime=loading_rt)
    with TestClient(rkllm_app) as client:
        resp = client.get("/health")
        assert resp.status_code == 503
        assert resp.json()["status"] == "loading"

    cfg = AppConfig(
        db_path=str(tmp_path / "rkllm_test.db"),
        engine_type="rkllm",
        rkllm_base_url="http://127.0.0.1:8182",
    )
    app = create_app(config=cfg)
    assert isinstance(app.state.orchestrator.engine, RKLLMServerAdapter)
    assert app.state.orchestrator.engine.base_url == "http://127.0.0.1:8182"


def test_rkllm_full_orchestrator_job_flow(tmp_path: Path) -> None:
    runtime = FakeRKLLMRuntime(generated_tokens=29)
    rkllm_app = create_rkllm_server_app(runtime=runtime, n_ctx=2048)
    adapter = RKLLMServerAdapter(
        base_url="http://rkllm.local",
        configured_n_ctx=2048,
        transport=httpx.ASGITransport(app=rkllm_app),
    )
    cfg = AppConfig(
        db_path=str(tmp_path / "rkllm_e2e.db"),
        engine_type="rkllm",
        display_serial_port=None,
    )
    app = create_app(config=cfg, engine=adapter)
    with TestClient(app) as client:
        h = client.get("/api/health").json()
        assert h["engine_state"] == "ready"
        assert h["n_ctx"] == 2048

        r = client.post(
            "/api/jobs",
            json={"text": "本地边缘推理节点通过 NPU 加速中文文本润色。", "mode": "deep"},
        )
        assert r.status_code == 201
        job_id = r.json()["job_id"]

        deadline = time.monotonic() + 5.0
        detail: dict[str, Any] = {}
        while time.monotonic() < deadline:
            detail = client.get(f"/api/jobs/{job_id}").json()
            if detail["status"] == "completed":
                break
            time.sleep(0.02)

        assert detail["status"] == "completed"
        assert detail["output_text"] == "这是经过 RK3576 NPU 改写后的自然中文正文。"
        assert detail["segments"][0]["generated_tokens"] == 29
