from __future__ import annotations

import asyncio
import itertools
import sqlite3
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config import AppConfig
from app.db import SQLiteRepository
from app.inference.base import FakeInferenceEngine, RewriteRequest
from app.main import create_app
from app.models import BudgetSource, EngineState, JobStatus, RewriteMode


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


def test_health_snapshot_stats_and_404_baseline(tmp_path: Path) -> None:
    engine = FakeInferenceEngine(
        engine_state=EngineState.READY,
        n_ctx=2048,
        tokenizer_source=BudgetSource.ENGINE,
    )
    cfg = _make_config(tmp_path, quality_window_tokens=1024)
    app = create_app(config=cfg, engine=engine)

    with TestClient(app) as client:
        # GET /api/health
        health = client.get("/api/health")
        assert health.status_code == 200
        h = health.json()
        assert h["ok"] is True
        assert isinstance(h["boot_id"], str) and h["boot_id"].startswith("b_")
        assert h["engine_state"] == "ready"
        assert h["n_ctx"] == 2048
        assert h["effective_context_tokens"] == 1024
        assert h["tokenizer_source"] == "engine"
        assert h["display_connected"] is False
        assert h["display_transport"] == "usb_serial"
        assert h["node_ip"] == "192.168.1.50"
        assert h["default_mode"] == "standard"
        assert h["warnings"] == []

        # GET /api/snapshot
        snap_resp = client.get("/api/snapshot")
        assert snap_resp.status_code == 200
        snap = snap_resp.json()
        assert snap["boot_id"] == h["boot_id"]
        assert snap["seq"] >= 1
        assert snap["engine_state"] == "ready"
        assert snap["default_mode"] == "standard"
        assert snap["active_job"] is None
        assert snap["queue"] == []
        assert snap["recent_jobs"] == []
        assert snap["stats"] == {
            "total_jobs": 0,
            "total_chars": 0,
            "total_generated_tokens": 0,
            "avg_tok_per_sec": 0.0,
            "last_duration_s": 0.0,
        }

        # GET /api/stats
        stats_resp = client.get("/api/stats")
        assert stats_resp.status_code == 200
        assert stats_resp.json() == snap["stats"]

        # GET /api/jobs
        jobs_resp = client.get("/api/jobs?limit=20")
        assert jobs_resp.status_code == 200
        assert jobs_resp.json() == {
            "active_job": None,
            "queue": [],
            "recent_jobs": [],
        }

        # GET /api/jobs/{missing}
        missing = client.get("/api/jobs/job_does_not_exist")
        assert missing.status_code == 404

    # New boot produces a distinct boot_id
    app2 = create_app(config=cfg, engine=FakeInferenceEngine())
    with TestClient(app2) as client2:
        h2 = client2.get("/api/health").json()
        assert h2["boot_id"] != h["boot_id"]


def test_post_jobs_validation_and_default_mode_binding(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path, default_mode="standard")
    app = create_app(config=cfg, engine=FakeInferenceEngine())

    with TestClient(app) as client:
        # Empty text -> 400
        r_empty = client.post("/api/jobs", json={"text": ""})
        assert r_empty.status_code == 400
        assert r_empty.json() == {"detail": "文本不能为空"}

        # Whitespace-only text -> 400
        r_ws = client.post("/api/jobs", json={"text": "   \n\t  "})
        assert r_ws.status_code == 400
        assert r_ws.json() == {"detail": "文本不能为空"}

        # Invalid mode -> 422
        r_bad_mode = client.post(
            "/api/jobs", json={"text": "这是一段合法的中文测试文本。", "mode": "invalid_mode"}
        )
        assert r_bad_mode.status_code == 422

        # Omitted mode -> binds current default_mode ("standard"), returns 201 + JobSummary + budget_source
        r_ok = client.post("/api/jobs", json={"text": "这是一段合法的中文测试文本。"})
        assert r_ok.status_code == 201
        created = r_ok.json()
        assert created["mode"] == "standard"
        assert created["budget_source"] == "engine"
        assert created["seg_total"] == 1
        assert created["source_chars"] == len("这是一段合法的中文测试文本。")
        assert created["has_text"] is True
        assert created["control_version"] >= 1
        assert "job_id" in created
        assert "source_preview" in created
        assert "created_at" in created

        # Explicit mode -> locked to requested mode
        r_deep = client.post(
            "/api/jobs",
            json={"text": "另一段需要深度改写的中文文本。", "mode": "deep"},
        )
        assert r_deep.status_code == 201
        assert r_deep.json()["mode"] == "deep"

        _wait_for_job_terminal(client, created["job_id"])
        _wait_for_job_terminal(client, r_deep.json()["job_id"])


def test_sqlite_pragmas_migration_and_checkpoint(tmp_path: Path) -> None:
    db_path = tmp_path / "pragmas.db"
    cfg = _make_config(tmp_path, db_path=str(db_path))
    app = create_app(config=cfg, engine=FakeInferenceEngine())

    with TestClient(app) as client:
        r = client.post("/api/jobs", json={"text": "校验数据库参数与迁移版本。"})
        assert r.status_code == 201
        job_id = r.json()["job_id"]
        detail = _wait_for_job_terminal(client, job_id)
        assert detail["status"] == "completed"

        # Inspect pragmas directly on repository connection
        repo: SQLiteRepository = app.state.orchestrator.repo
        assert repo.get_pragma("journal_mode").lower() == "wal"
        assert int(repo.get_pragma("busy_timeout")) == 5000
        assert int(repo.get_pragma("foreign_keys")) == 1
        assert int(repo.get_pragma("user_version")) == 1

        # Verify passive checkpoint runs cleanly and was triggered on job completion
        assert app.state.orchestrator.checkpoint_count >= 1
        cp_result = repo.checkpoint_passive()
        assert isinstance(cp_result, tuple) and len(cp_result) == 3


def test_multi_segment_paragraph_blank_line_and_internal_newline_preservation(
    tmp_path: Path,
) -> None:
    # Paragraph 1: short
    p1 = "第一自然段内容，用于验证双换行空行保留。"
    # Paragraph 2: > 300 chars with Chinese sentence boundaries so it splits intra-paragraph (sep="")
    sentence = "这是第二自然段中用于测试句末切分的完整中文句子。"  # 23 chars
    p2 = sentence * 16  # 368 chars -> splits into 2 segments with separator_after=""
    # Paragraph 3: separated by single newline from paragraph 2
    p3 = "第三自然段紧跟在单换行之后。"
    source_text = f"{p1}\n\n{p2}\n{p3}"

    seg_labels = ("甲", "乙", "丙", "丁")

    def custom_rewrite(req: RewriteRequest) -> list[str]:
        # Add outer whitespace/newlines (must be trimmed) and keep an internal newline for p1
        if req.seg_index == 0:
            return ["  \n改写第一段第一行", "\n改写第一段第二行  \n"]
        label = seg_labels[req.seg_index or 0]
        return [f"  改写{label}：", f"{req.text[:8]}。  "]

    # Deliberately make real token count != chunk count (2 chunks vs 25 real tokens)
    engine = FakeInferenceEngine(
        rewrite_fn=custom_rewrite,
        tokens_fn=lambda output, req: 25 + (req.seg_index or 0) * 5,
        chunk_delay_s=0.005,
    )
    cfg = _make_config(tmp_path)
    app = create_app(config=cfg, engine=engine)

    with TestClient(app) as client:
        r = client.post("/api/jobs", json={"text": source_text, "mode": "conservative"})
        assert r.status_code == 201
        created = r.json()
        job_id = created["job_id"]
        # 1 (p1) + 2 (p2) + 1 (p3) = 4 segments
        assert created["seg_total"] == 4

        detail = _wait_for_job_terminal(client, job_id)
        assert detail["status"] == "completed"
        assert detail["mode"] == "conservative"
        assert detail["seg_done"] == 4
        assert detail["seg_total"] == 4

        # Expected reassembly:
        # seg0 (internal newline preserved, outer trimmed) + "\n\n"
        # + seg1 + "" + seg2 + "\n"
        # + seg3
        seg1_expected = f"改写乙：{engine.calls[1].text[:8]}。"
        seg2_expected = f"改写丙：{engine.calls[2].text[:8]}。"
        seg3_expected = f"改写丁：{engine.calls[3].text[:8]}。"
        expected_output = (
            "改写第一段第一行\n改写第一段第二行"
            "\n\n"
            f"{seg1_expected}{seg2_expected}"
            "\n"
            f"{seg3_expected}"
        )
        assert detail["output_text"] == expected_output
        assert detail["output_chars"] == len(expected_output)
        assert detail["source_text"] == source_text

        # Real token totals: 25 + 30 + 35 + 40 = 130 (NOT chunk count 8!)
        assert detail["generated_tokens"] == 130
        assert detail["duration_s"] > 0
        expected_avg = round(130 / detail["duration_s"], 2)
        assert abs(detail["avg_tok_per_sec"] - expected_avg) <= 0.5

        assert len(detail["segments"]) == 4
        for idx, seg in enumerate(detail["segments"]):
            assert seg["seg_index"] == idx
            assert seg["seg_status"] == "done"
            assert seg["generated_tokens"] == 25 + idx * 5
            assert seg["finish_reason"] == "stop"
            assert seg["retry_count"] == 0
            assert seg["warnings"] == []

        # Verify stats_totals reflects this completed job accurately
        stats = client.get("/api/stats").json()
        assert stats["total_jobs"] == 1
        assert stats["total_chars"] == len(expected_output)
        assert stats["total_generated_tokens"] == 130
        assert stats["avg_tok_per_sec"] > 0
        assert stats["last_duration_s"] == detail["duration_s"]

        # Verify GET /api/jobs lists it in recent_jobs
        jobs_list = client.get("/api/jobs?limit=20").json()
        assert jobs_list["active_job"] is None
        assert jobs_list["queue"] == []
        assert len(jobs_list["recent_jobs"]) == 1
        assert jobs_list["recent_jobs"][0]["job_id"] == job_id
        assert jobs_list["recent_jobs"][0]["progress_pct"] == 100


def test_fifo_single_worker_execution_order(tmp_path: Path) -> None:
    execution_order: list[str] = []

    def tracking_rewrite(req: RewriteRequest) -> list[str]:
        if req.job_id is not None:
            execution_order.append(req.job_id)
        return ["改写完成：", req.text[:6]]

    engine = FakeInferenceEngine(rewrite_fn=tracking_rewrite, chunk_delay_s=0.02)
    cfg = _make_config(tmp_path)
    app = create_app(config=cfg, engine=engine)

    with TestClient(app) as client:
        r1 = client.post("/api/jobs", json={"text": "第一篇待改写文章。\n\n第一篇第二段。"})
        r2 = client.post("/api/jobs", json={"text": "第二篇待改写文章。"})
        assert r1.status_code == 201
        assert r2.status_code == 201
        j1 = r1.json()["job_id"]
        j2 = r2.json()["job_id"]

        d1 = _wait_for_job_terminal(client, j1)
        d2 = _wait_for_job_terminal(client, j2)
        assert d1["status"] == "completed"
        assert d2["status"] == "completed"

        # Job 1's 2 segments both ran strictly before Job 2's segment
        assert execution_order == [j1, j1, j2]

        stats = client.get("/api/stats").json()
        assert stats["total_jobs"] == 2
        assert stats["total_chars"] == d1["output_chars"] + d2["output_chars"]
        assert stats["total_generated_tokens"] == (
            d1["generated_tokens"] + d2["generated_tokens"]
        )


def test_ws_snapshot_first_continuous_seq_and_all_events(tmp_path: Path) -> None:
    engine = FakeInferenceEngine(
        rewrite_fn=lambda req: ["片段甲", "片段乙", "片段丙"],
        tokens_fn=lambda output, req: 18,
        chunk_delay_s=0.01,
    )
    cfg = _make_config(tmp_path)
    app = create_app(config=cfg, engine=engine)

    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        first_msg = ws.receive_json()
        assert first_msg["event"] == "snapshot"
        assert isinstance(first_msg["boot_id"], str)
        assert first_msg["seq"] >= 1
        assert "data" in first_msg
        assert first_msg["data"]["active_job"] is None

        # Submit a 2-paragraph job while connected
        r = client.post(
            "/api/jobs",
            json={"text": "第一段内容测试。\n\n第二段内容测试。"},
        )
        assert r.status_code == 201
        job_id = r.json()["job_id"]

        events: list[dict[str, Any]] = [first_msg]
        while True:
            msg = ws.receive_json()
            events.append(msg)
            if msg["event"] == "stats_updated":
                break

        # Trigger a device_status update via orchestrator to confirm event format & seq continuity
        async def _push_device_status() -> None:
            await app.state.orchestrator.update_device_status(
                engine_state=EngineState.LOADING
            )

        client.portal.call(_push_device_status)  # type: ignore[attr-defined]
        dev_msg = ws.receive_json()
        events.append(dev_msg)

        # Verify strictly monotonic continuous seq (every event is prev + 1)
        seqs = [e["seq"] for e in events]
        for prev, curr in itertools.pairwise(seqs):
            assert curr == prev + 1, f"Non-continuous seq sequence: {seqs}"

        event_types = [e["event"] for e in events]
        assert event_types[0] == "snapshot"
        assert "job_updated" in event_types
        assert "token_delta" in event_types
        assert "segment_done" in event_types
        assert "stats_updated" in event_types
        assert event_types[-1] == "device_status"

        # Verify token_delta payload fields & speed estimate
        token_deltas = [e for e in events if e["event"] == "token_delta"]
        assert len(token_deltas) == 6  # 2 segments * 3 chunks
        for td in token_deltas:
            assert td["job_id"] == job_id
            assert td["seg_index"] in (0, 1)
            assert isinstance(td["delta"], str) and len(td["delta"]) > 0
            assert isinstance(td["tok_per_sec_est"], (int, float))
            assert td["tok_per_sec_est"] > 0

        # Verify segment_done payload fields
        seg_dones = [e for e in events if e["event"] == "segment_done"]
        assert len(seg_dones) == 2
        assert seg_dones[0]["seg_index"] == 0
        assert seg_dones[0]["seg_done"] == 1
        assert seg_dones[0]["seg_total"] == 2
        assert seg_dones[0]["progress_pct"] == 50
        assert seg_dones[0]["generated_tokens"] == 18
        assert seg_dones[0]["output_text"] == "片段甲片段乙片段丙"

        assert seg_dones[1]["seg_index"] == 1
        assert seg_dones[1]["seg_done"] == 2
        assert seg_dones[1]["seg_total"] == 2
        assert seg_dones[1]["progress_pct"] == 100
        assert seg_dones[1]["output_text"] == "片段甲片段乙片段丙\n\n片段甲片段乙片段丙"

        # Verify job_updated carries full JobSummary and queue_len
        job_updates = [e for e in events if e["event"] == "job_updated"]
        assert job_updates[-1]["job"]["status"] == "completed"
        assert job_updates[-1]["job"]["job_id"] == job_id
        assert job_updates[-1]["queue_len"] == 0

        # Verify stats_updated
        stats_evt = [e for e in events if e["event"] == "stats_updated"][-1]
        assert stats_evt["stats"]["total_jobs"] == 1
        assert stats_evt["stats"]["total_generated_tokens"] == 36

        # Verify device_status
        assert dev_msg["engine_state"] == "loading"
        assert dev_msg["display_connected"] is False
        assert dev_msg["display_transport"] == "usb_serial"
        assert dev_msg["node_ip"] == "192.168.1.50"


def test_segment_commit_idempotency_and_transaction_rollback(tmp_path: Path) -> None:
    db_path = tmp_path / "tx_test.db"
    repo = SQLiteRepository(db_path, default_mode=RewriteMode.STANDARD)
    repo.initialize()

    try:
        # 1. Create a 2-segment job atomically
        job = repo.create_job_with_segments(
            job_id="job_20261128_001",
            mode=RewriteMode.STANDARD,
            budget_source=BudgetSource.ENGINE,
            source_text="第一段。\n\n第二段。",
            segments=[
                ("第一段。", "hash0", "\n\n"),
                ("第二段。", "hash1", ""),
            ],
            created_at=1795710000,
        )
        assert job.status == JobStatus.QUEUED
        assert job.seg_total == 2
        assert job.control_version == 1

        # Move job to running
        running_job = repo.transition_job_status(
            job_id=job.job_id,
            new_status=JobStatus.RUNNING,
            started_at=1795710001,
        )
        assert running_job.status == JobStatus.RUNNING
        assert running_job.control_version == 2

        # 2. Commit segment 0 once
        res1 = repo.commit_segment(
            job_id=job.job_id,
            seg_index=0,
            output_text="改写第一段。",
            generated_tokens=20,
            inference_ms=1000,
            finish_reason="stop",
            retry_count=0,
            warnings=[],
            completed_at=1795710002,
        )
        assert res1.already_done is False
        assert res1.job.seg_done == 1
        assert res1.job.generated_tokens == 20
        assert res1.job.status == JobStatus.RUNNING
        assert res1.job.control_version == 2

        # 3. Idempotent replay of segment 0 MUST NOT double-count or mutate state
        res_dup = repo.commit_segment(
            job_id=job.job_id,
            seg_index=0,
            output_text="重复写入不应生效。",
            generated_tokens=999,
            inference_ms=9999,
            finish_reason="stop",
            retry_count=0,
            warnings=[],
            completed_at=1795710003,
        )
        assert res_dup.already_done is True
        assert res_dup.job.seg_done == 1
        assert res_dup.job.generated_tokens == 20
        assert res_dup.job.inference_ms == 1000
        assert res_dup.job.control_version == 2
        assert res_dup.output_text == "改写第一段。"

        # 4. Inject a real SQLite failure on step 4 (stats_totals update) during final segment commit
        repo._conn.execute(
            """
            CREATE TRIGGER fail_stats_update
            BEFORE UPDATE ON stats_totals
            BEGIN
                SELECT RAISE(ABORT, 'simulated stats failure');
            END;
            """
        )

        with pytest.raises(sqlite3.DatabaseError, match="simulated stats failure"):
            repo.commit_segment(
                job_id=job.job_id,
                seg_index=1,
                output_text="改写第二段。",
                generated_tokens=30,
                inference_ms=1500,
                finish_reason="stop",
                retry_count=0,
                warnings=[],
                completed_at=1795710004,
            )

        # Verify ENTIRE transaction rolled back cleanly:
        # - segment 1 is still pending (step 1 rolled back)
        # - job is still running with seg_done=1, generated_tokens=20, control_version=2 (steps 2 & 3 rolled back)
        # - stats_totals is still all zeros (step 4 rolled back)
        detail = repo.get_job_detail(job.job_id)
        assert detail is not None
        assert detail.status == JobStatus.RUNNING
        assert detail.seg_done == 1
        assert detail.generated_tokens == 20
        assert detail.control_version == 2
        assert detail.segments[1].seg_status.value == "pending"
        assert detail.segments[1].generated_tokens == 0

        stats = repo.get_stats()
        assert stats.total_jobs == 0
        assert stats.total_chars == 0
        assert stats.total_generated_tokens == 0

        # 5. Drop the fault trigger and retry committing segment 1 -> succeeds atomically!
        repo._conn.execute("DROP TRIGGER fail_stats_update;")
        res2 = repo.commit_segment(
            job_id=job.job_id,
            seg_index=1,
            output_text="改写第二段。",
            generated_tokens=30,
            inference_ms=1500,
            finish_reason="stop",
            retry_count=0,
            warnings=[],
            completed_at=1795710005,
        )
        assert res2.already_done is False
        assert res2.job.status == JobStatus.COMPLETED
        assert res2.job.control_version == 3
        assert res2.job.seg_done == 2
        assert res2.job.generated_tokens == 50
        assert res2.output_text == "改写第一段。\n\n改写第二段。"
        assert res2.stats is not None
        assert res2.stats.total_jobs == 1
        assert res2.stats.total_chars == len("改写第一段。\n\n改写第二段。")
        assert res2.stats.total_generated_tokens == 50
        assert res2.stats.last_duration_s == 2.5
        assert res2.stats.avg_tok_per_sec == 20.0
    finally:
        repo.close()


def test_multiple_ws_clients_no_seq_gaps(tmp_path: Path) -> None:
    engine = FakeInferenceEngine(
        rewrite_fn=lambda req: ["甲", "乙"],
        tokens_fn=lambda output, req: 10,
        chunk_delay_s=0.01,
    )
    cfg = _make_config(tmp_path)
    app = create_app(config=cfg, engine=engine)

    with (
        TestClient(app) as client,
        client.websocket_connect("/ws") as ws1,
        client.websocket_connect("/ws") as ws2,
    ):
        snap1 = ws1.receive_json()
        assert snap1["event"] == "snapshot"
        snap2 = ws2.receive_json()
        assert snap2["event"] == "snapshot"
        assert snap2["seq"] == snap1["seq"]

        r = client.post("/api/jobs", json={"text": "多客户端序号连续性测试。"})
        assert r.status_code == 201

        seqs1 = [snap1["seq"]]
        while True:
            m = ws1.receive_json()
            seqs1.append(m["seq"])
            if m["event"] == "stats_updated":
                break

        seqs2 = [snap2["seq"]]
        while True:
            m = ws2.receive_json()
            seqs2.append(m["seq"])
            if m["event"] == "stats_updated":
                break

        assert seqs1 == seqs2
        for a, b in itertools.pairwise(seqs1):
            assert b == a + 1


def test_mid_flight_snapshot_and_queue_position(tmp_path: Path) -> None:
    seg1_chunk1_emitted = asyncio.Event()
    release_seg1_chunk2 = asyncio.Event()

    async def hook(req: RewriteRequest, chunk_idx: int, chunk: str) -> None:
        if req.seg_index == 1 and chunk_idx == 1:
            seg1_chunk1_emitted.set()
            await release_seg1_chunk2.wait()

    engine = FakeInferenceEngine(
        rewrite_fn=lambda req: [f"片{req.seg_index}前半", f"片{req.seg_index}后半"],
        tokens_fn=lambda output, req: 16,
        before_chunk_hook=hook,
    )
    cfg = _make_config(tmp_path)
    app = create_app(config=cfg, engine=engine)

    with TestClient(app) as client:
        r1 = client.post("/api/jobs", json={"text": "第一段原文。\n\n第二段原文。"})
        assert r1.status_code == 201
        j1 = r1.json()["job_id"]

        # Wait deterministically until seg 0 is done and seg 1 chunk 0 is emitted
        client.portal.call(seg1_chunk1_emitted.wait)  # type: ignore[attr-defined]

        # Submit a second job while j1 is actively streaming
        r2 = client.post("/api/jobs", json={"text": "排队中的第二篇原文。", "mode": "deep"})
        assert r2.status_code == 201
        j2 = r2.json()["job_id"]
        assert r2.json()["queue_position"] == 1

        # Inspect HTTP snapshot mid-flight
        snap = client.get("/api/snapshot").json()
        assert snap["active_job"] is not None
        assert snap["active_job"]["job_id"] == j1
        assert snap["active_job"]["status"] == "running"
        assert snap["active_job"]["seg_done"] == 1
        assert snap["active_job"]["seg_total"] == 2
        assert snap["active_job"]["progress_pct"] == 50
        assert snap["active_job"]["output_text"] == "片0前半片0后半"
        assert snap["active_job"]["current_segment_text"] == "片1前半"
        assert snap["active_job"]["tok_per_sec_est"] > 0
        assert len(snap["queue"]) == 1
        assert snap["queue"][0]["job_id"] == j2
        assert snap["queue"][0]["queue_position"] == 1
        assert snap["queue"][0]["mode"] == "deep"

        # A WS client connecting mid-flight gets this exact live state in its first `snapshot` frame
        with client.websocket_connect("/ws") as ws:
            first = ws.receive_json()
            assert first["event"] == "snapshot"
            assert first["data"]["active_job"]["current_segment_text"] == "片1前半"
            assert first["data"]["queue"][0]["job_id"] == j2

        # Release gate and verify both jobs complete cleanly
        client.portal.call(release_seg1_chunk2.set)  # type: ignore[attr-defined]
        assert _wait_for_job_terminal(client, j1)["status"] == "completed"
        assert _wait_for_job_terminal(client, j2)["status"] == "completed"


def test_atomic_job_creation_rollback_and_fk_cascade(tmp_path: Path) -> None:
    db_path = tmp_path / "atomic_create.db"
    repo = SQLiteRepository(db_path, default_mode=RewriteMode.STANDARD)
    repo.initialize()
    try:
        # Force failure during segment insert
        repo._conn.execute(
            """
            CREATE TRIGGER fail_seg_insert
            BEFORE INSERT ON job_segments
            WHEN NEW.seg_index = 1
            BEGIN
                SELECT RAISE(ABORT, 'simulated segment insert failure');
            END;
            """
        )
        with pytest.raises(sqlite3.DatabaseError, match="simulated segment insert failure"):
            repo.create_job_with_segments(
                job_id="job_rollback_001",
                mode=RewriteMode.STANDARD,
                budget_source=BudgetSource.ENGINE,
                source_text="甲\n\n乙",
                segments=[("甲", "h0", "\n\n"), ("乙", "h1", "")],
                created_at=1795710000,
            )
        # Job row must NOT exist after rollback
        assert repo.get_job("job_rollback_001") is None
        seg_count = repo._conn.execute("SELECT COUNT(*) FROM job_segments;").fetchone()[0]
        assert seg_count == 0

        # Drop trigger, create normally, and verify ON DELETE CASCADE with foreign_keys=ON
        repo._conn.execute("DROP TRIGGER fail_seg_insert;")
        repo.create_job_with_segments(
            job_id="job_cascade_001",
            mode=RewriteMode.STANDARD,
            budget_source=BudgetSource.ENGINE,
            source_text="甲\n\n乙",
            segments=[("甲", "h0", "\n\n"), ("乙", "h1", "")],
            created_at=1795710000,
        )
        assert repo._conn.execute("SELECT COUNT(*) FROM job_segments;").fetchone()[0] == 2
        repo._conn.execute("DELETE FROM jobs WHERE job_id = 'job_cascade_001';")
        assert repo._conn.execute("SELECT COUNT(*) FROM job_segments;").fetchone()[0] == 0
    finally:
        repo.close()


def test_periodic_wal_checkpoint_and_no_user_text_in_logs(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    secret_source = "机密原文绝不可写入日志_SECRET_SRC_98765"
    secret_output = "机密改写结果绝不可写入日志_SECRET_OUT_54321"
    engine = FakeInferenceEngine(rewrite_fn=lambda req: [secret_output])
    cfg = _make_config(tmp_path, checkpoint_interval_s=0.05)
    app = create_app(config=cfg, engine=engine)

    with caplog.at_level("DEBUG"), TestClient(app) as client:
        r = client.post("/api/jobs", json={"text": secret_source})
        assert r.status_code == 201
        detail = _wait_for_job_terminal(client, r.json()["job_id"])
        assert detail["status"] == "completed"
        time.sleep(0.12)
        # At least 1 end-of-job checkpoint + >=1 periodic checkpoint
        assert app.state.orchestrator.checkpoint_count >= 2

    all_logs = "\n".join(rec.getMessage() for rec in caplog.records)
    assert secret_source not in all_logs
    assert secret_output not in all_logs

