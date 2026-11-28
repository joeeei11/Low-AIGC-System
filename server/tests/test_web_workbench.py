from __future__ import annotations

import asyncio
import re
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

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
from app.models import BudgetSource, EngineState, RewriteMode

WORKTREE_ROOT = Path(__file__).resolve().parents[2]
WEB_DIR = WORKTREE_ROOT / "web"


def _make_config(tmp_path: Path, **overrides: Any) -> AppConfig:
    defaults: dict[str, Any] = {
        "db_path": str(tmp_path / "rewriter.db"),
        "node_ip": "192.168.1.50",
        "display_transport": "usb_serial",
        "display_connected": True,
        "checkpoint_interval_s": 600.0,
        "heuristic_segment_chars": 80,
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


def _recv_until(
    ws: Any,
    predicate: Any,
    *,
    max_messages: int = 80,
) -> list[dict[str, Any]]:
    collected: list[dict[str, Any]] = []
    for _ in range(max_messages):
        msg = ws.receive_json()
        collected.append(msg)
        if predicate(msg):
            return collected
    raise AssertionError(
        f"Did not receive expected WS message within {max_messages} frames; "
        f"events={[m.get('event') for m in collected]}"
    )


class ControlledWorkbenchEngine(InferenceEngine):
    """Fake streaming engine with per-segment gates and quality-warning outputs."""

    def __init__(self) -> None:
        self.n_ctx = 2048
        self.calls: list[RewriteRequest] = []
        self.seg_gates: dict[int, asyncio.Event] = {}
        self.seg_started: dict[int, asyncio.Event] = {}
        self.closed = False

    def gate_segment(self, call_index: int) -> tuple[asyncio.Event, asyncio.Event]:
        started = asyncio.Event()
        gate = asyncio.Event()
        self.seg_started[call_index] = started
        self.seg_gates[call_index] = gate
        return started, gate

    async def stream_rewrite(self, request: RewriteRequest) -> AsyncIterator[StreamEvent]:
        call_idx = len(self.calls)
        self.calls.append(request)

        started = self.seg_started.get(call_idx)
        if started is not None:
            started.set()

        gate = self.seg_gates.get(call_idx)
        if gate is not None:
            await gate.wait()

        # Deliberately alter number/date/latin/quoted on segment 0 to trigger warnings
        if request.seg_index == 0 and "2025年3月" in request.text:
            chunks = [
                "在2024年3月的评估中，",
                "增长率达到35%，采用RK3588平台，",
                "并引用了《新规范》。",
            ]
        else:
            chunks = [
                f"润色版本（{request.mode.value}）：",
                request.text.replace("。", "，表达更加自然。"),
            ]

        total_out = ""
        for chunk in chunks:
            await asyncio.sleep(0.005)
            total_out += chunk
            yield StreamDeltaEvent(delta=chunk, timestamp=time.monotonic())

        yield StreamEndEvent(
            finish_reason="stop",
            generated_tokens=max(4, estimate_tokens(total_out)),
            timestamp=time.monotonic(),
        )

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
# 1. Static Hosting & Offline Guarantee Tests
# =============================================================================


def test_static_workbench_assets_served_with_correct_media_types(
    tmp_path: Path,
) -> None:
    app = create_app(config=_make_config(tmp_path), engine=FakeInferenceEngine())

    with TestClient(app) as client:
        index_resp = client.get("/")
        assert index_resp.status_code == 200
        assert "text/html" in index_resp.headers["content-type"]
        html = index_resp.text
        assert "styles.css" in html
        assert "app.js" in html
        assert "工作台" in html

        css_resp = client.get("/styles.css")
        assert css_resp.status_code == 200
        assert "text/css" in css_resp.headers["content-type"]

        state_resp = client.get("/state.js")
        assert state_resp.status_code == 200
        assert "javascript" in state_resp.headers["content-type"]

        app_resp = client.get("/app.js")
        assert app_resp.status_code == 200
        assert "javascript" in app_resp.headers["content-type"]

        static_index = client.get("/static/index.html")
        assert static_index.status_code == 200
        assert "text/html" in static_index.headers["content-type"]

        static_state = client.get("/static/state.js")
        assert static_state.status_code == 200
        assert "javascript" in static_state.headers["content-type"]


def test_custom_web_dir_override_in_config(tmp_path: Path) -> None:
    custom_web = tmp_path / "custom_web"
    custom_web.mkdir()
    (custom_web / "index.html").write_text("<html><body>CUSTOM-WORKBENCH</body></html>", encoding="utf-8")
    (custom_web / "styles.css").write_text("body { color: #111; }", encoding="utf-8")
    (custom_web / "state.js").write_text("export const VERSION = 1;", encoding="utf-8")
    (custom_web / "app.js").write_text("console.log('ok');", encoding="utf-8")

    app = create_app(
        config=_make_config(tmp_path, web_dir=str(custom_web)),
        engine=FakeInferenceEngine(),
    )

    with TestClient(app) as client:
        resp = client.get("/")
        assert resp.status_code == 200
        assert "CUSTOM-WORKBENCH" in resp.text
        assert client.get("/styles.css").status_code == 200
        assert client.get("/state.js").status_code == 200
        assert client.get("/app.js").status_code == 200
        assert client.get("/static/index.html").status_code == 200


def test_web_assets_contain_zero_external_cdn_links() -> None:
    required_files = [
        WEB_DIR / "index.html",
        WEB_DIR / "styles.css",
        WEB_DIR / "state.js",
        WEB_DIR / "app.js",
    ]
    external_url_pattern = re.compile(r"https?://", re.IGNORECASE)
    for file_path in required_files:
        assert file_path.exists(), f"Missing workbench asset: {file_path}"
        content = file_path.read_text(encoding="utf-8")
        matches = external_url_pattern.findall(content)
        assert not matches, f"Found external URL(s) in {file_path.name}: {matches}"


def test_network_allowlist_protects_workbench_static_routes(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path, allowed_networks=["10.0.0.0/8"])
    app = create_app(config=cfg, engine=FakeInferenceEngine())

    with TestClient(app, client=("203.0.113.42", 54321)) as blocked_client:
        for path in ("/", "/styles.css", "/state.js", "/app.js", "/static/index.html"):
            resp = blocked_client.get(path)
            assert resp.status_code == 403, f"Expected 403 for {path}, got {resp.status_code}"
            assert resp.json() == {"detail": "访问来源不被允许"}

    with TestClient(app, client=("10.1.2.3", 54321)) as allowed_client:
        assert allowed_client.get("/").status_code == 200
        assert allowed_client.get("/styles.css").status_code == 200


# =============================================================================
# 2. Full End-to-End Workbench API + WebSocket Flow Smoke Test
# =============================================================================


def test_workbench_e2e_smoke_submit_stream_queue_pause_resume_cancel_warnings_clear_and_restart(
    tmp_path: Path,
) -> None:
    engine = ControlledWorkbenchEngine()
    cfg = _make_config(tmp_path)
    app = create_app(config=cfg, engine=engine)

    with TestClient(app) as client:
        with client.websocket_connect("/ws") as ws:
            snap = ws.receive_json()
            assert snap["event"] == "snapshot"
            assert snap["seq"] >= 1
            boot_id_1 = snap["boot_id"]
            assert snap["data"]["default_mode"] == "standard"
            assert snap["data"]["engine_state"] == "ready"
            assert snap["data"]["display_connected"] is True
            assert snap["data"]["display_transport"] == "usb_serial"
            last_seq = snap["seq"]

            # Submit Job 1 (2 segments) with explicit conservative mode; hold seg 1 on a gate
            _, gate_seg0 = engine.gate_segment(0)
            _, gate_seg1 = engine.gate_segment(1)
            source_job1 = (
                "在2025年3月的评估中，增长率达到3.5%，采用RK3576平台，并引用了《旧规范》。\n\n"
                "第二段用于验证分片暂停、继续与流式同步闭环。"
            )
            r1 = client.post(
                "/api/jobs",
                json={"text": source_job1, "mode": "conservative"},
            )
            assert r1.status_code == 201
            job1_id = r1.json()["job_id"]
            assert r1.json()["mode"] == "conservative"

            # Switch global default_mode to deep while job1 is active
            mode_resp = client.put("/api/mode", json={"mode": "deep"})
            assert mode_resp.status_code == 200
            assert mode_resp.json() == {"ok": True, "default_mode": "deep"}

            # Submit Job 2 without mode -> locks to new default_mode ("deep") and queues at pos 1
            r2 = client.post(
                "/api/jobs",
                json={"text": "第二篇排队稿件，用于测试排队序号与取消功能。"},
            )
            assert r2.status_code == 201
            job2_id = r2.json()["job_id"]
            assert r2.json()["mode"] == "deep"
            assert r2.json()["queue_position"] == 1

            # Request pause on Job 1 while seg 0 is running, then release seg 0 -> pauses cleanly
            _wait_for_status(client, job1_id, {"running"})
            pause_resp = client.post(f"/api/jobs/{job1_id}/pause")
            assert pause_resp.status_code == 200
            assert pause_resp.json()["ok"] is True
            assert pause_resp.json()["status"] == "pausing"
            v_pausing = pause_resp.json()["control_version"]

            gate_seg0.set()
            paused_detail = _wait_for_status(client, job1_id, {"paused"})
            assert paused_detail["seg_done"] == 1
            assert paused_detail["seg_total"] == 2
            assert paused_detail["control_version"] > v_pausing
            assert paused_detail["mode"] == "conservative"

            # Cancel queued Job 2
            cancel_r2 = client.post(f"/api/jobs/{job2_id}/cancel")
            assert cancel_r2.status_code == 200
            assert cancel_r2.json()["ok"] is True
            assert cancel_r2.json()["status"] == "cancelled"

            # Submit Job 3 while Job 1 is paused -> remains queued & untouched by clear_history_texts
            r3 = client.post(
                "/api/jobs",
                json={"text": "第三篇稿件，在暂停期间排队，不应被清空历史正文影响。"},
            )
            assert r3.status_code == 201
            job3_id = r3.json()["job_id"]

            # Resume Job 1 and let seg 1 finish
            resume_resp = client.post(f"/api/jobs/{job1_id}/resume")
            assert resume_resp.status_code == 200
            assert resume_resp.json()["ok"] is True
            assert resume_resp.json()["status"] == "running"

            gate_seg1.set()
            done1 = _wait_for_status(client, job1_id, {"completed"})
            assert done1["status"] == "completed"
            assert done1["mode"] == "conservative"
            assert done1["has_text"] is True
            assert done1["source_text"] == source_job1
            assert done1["output_text"] is not None
            assert done1["warnings_count"] >= 4
            seg0_warnings = {w["type"]: w for w in done1["segments"][0]["warnings"]}
            assert {"number", "date", "latin", "quoted"}.issubset(seg0_warnings.keys())
            assert "3.5%" in seg0_warnings["number"]["missing"]
            assert "35%" in seg0_warnings["number"]["added"]

            # Wait for Job 3 to finish as well, then create a paused Job 4 to verify privacy clear scope
            _wait_for_status(client, job3_id, {"completed"})

            # Collect WS events up to job3 completion and confirm strictly monotonic seq
            events = _recv_until(
                ws,
                lambda m: (
                    m.get("event") == "job_updated"
                    and m.get("job", {}).get("job_id") == job3_id
                    and m.get("job", {}).get("status") == "completed"
                ),
                max_messages=200,
            )
            event_types = {m["event"] for m in events}
            assert "token_delta" in event_types
            assert "segment_done" in event_types
            assert "job_updated" in event_types
            assert "mode_changed" in event_types
            assert "stats_updated" in event_types
            for msg in events:
                assert msg["seq"] == last_seq + 1
                last_seq = msg["seq"]

            # Submit Job 4 and hold it running, then pause it so it stays non-terminal across clear & restart
            seg4_idx = len(engine.calls)
            started4, gate4 = engine.gate_segment(seg4_idx)
            r4 = client.post(
                "/api/jobs",
                json={"text": "第四篇暂停中的稿件正文。\n\n第四篇第二分片。"},
            )
            assert r4.status_code == 201
            job4_id = r4.json()["job_id"]
            _wait_for_status(client, job4_id, {"running"})
            client.post(f"/api/jobs/{job4_id}/pause")
            gate4.set()
            _wait_for_status(client, job4_id, {"paused"})

            # Clear finished history texts -> clears job1, job2, job3; leaves paused job4 intact
            clear_resp = client.delete("/api/history/texts")
            assert clear_resp.status_code == 200
            assert clear_resp.json()["ok"] is True
            assert clear_resp.json()["cleared_jobs"] == 3

            cleared_job1 = client.get(f"/api/jobs/{job1_id}").json()
            assert cleared_job1["has_text"] is False
            assert cleared_job1["source_text"] is None
            assert cleared_job1["output_text"] is None

            preserved_job4 = client.get(f"/api/jobs/{job4_id}").json()
            assert preserved_job4["has_text"] is True
            assert preserved_job4["source_text"] is not None

    # Simulate Inference Node restart on the same SQLite DB -> new boot_id, snapshot recovery
    app2 = create_app(config=cfg, engine=FakeInferenceEngine())
    with TestClient(app2) as client2:
        with client2.websocket_connect("/ws") as ws2:
            snap2 = ws2.receive_json()
            assert snap2["event"] == "snapshot"
            assert snap2["boot_id"] != boot_id_1
            assert snap2["seq"] == 1
            assert snap2["data"]["default_mode"] == "deep"
            assert snap2["data"]["active_job"] is not None
            assert snap2["data"]["active_job"]["job_id"] == job4_id
            assert snap2["data"]["active_job"]["status"] == "paused"
            assert snap2["data"]["stats"]["total_jobs"] == 2
