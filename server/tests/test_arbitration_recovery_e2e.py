from __future__ import annotations

import asyncio
import itertools
import sqlite3
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.arbitrator import (
    TransitionTrigger,
    arbitrate_segment_completion,
    arbitrate_transition,
)
from app.config import AppConfig
from app.inference.base import FakeInferenceEngine, RewriteRequest
from app.main import create_app
from app.models import JobStatus, ModeChangeSource, RewriteMode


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


def test_arbitrator_complete_transition_table() -> None:
    # queued transitions
    d = arbitrate_transition(JobStatus.QUEUED, TransitionTrigger.SCHEDULE)
    assert (d.ok, d.next_status, d.changed) == (True, JobStatus.RUNNING, True)

    d = arbitrate_transition(JobStatus.QUEUED, TransitionTrigger.CANCEL)
    assert (d.ok, d.next_status, d.changed, d.abort_stream) == (
        True,
        JobStatus.CANCELLED,
        True,
        False,
    )

    for trig in (TransitionTrigger.PAUSE, TransitionTrigger.RESUME):
        d = arbitrate_transition(JobStatus.QUEUED, trig)
        assert (d.ok, d.next_status, d.changed) == (False, JobStatus.QUEUED, False)

    # running transitions
    d = arbitrate_transition(JobStatus.RUNNING, TransitionTrigger.PAUSE)
    assert (d.ok, d.next_status, d.changed) == (True, JobStatus.PAUSING, True)

    d = arbitrate_transition(JobStatus.RUNNING, TransitionTrigger.RESUME)
    assert (d.ok, d.next_status, d.changed) == (True, JobStatus.RUNNING, False)

    d = arbitrate_transition(JobStatus.RUNNING, TransitionTrigger.CANCEL)
    assert (d.ok, d.next_status, d.changed, d.abort_stream, d.should_wake_worker) == (
        True,
        JobStatus.CANCELLED,
        True,
        True,
        True,
    )

    d = arbitrate_segment_completion(JobStatus.RUNNING, seg_done=1, seg_total=3)
    assert (d.ok, d.next_status, d.changed) == (True, JobStatus.RUNNING, False)

    d = arbitrate_segment_completion(JobStatus.RUNNING, seg_done=3, seg_total=3)
    assert (d.ok, d.next_status, d.changed) == (True, JobStatus.COMPLETED, True)

    d = arbitrate_transition(JobStatus.RUNNING, TransitionTrigger.FAIL)
    assert (d.ok, d.next_status, d.changed) == (True, JobStatus.FAILED, True)

    d = arbitrate_transition(JobStatus.RUNNING, TransitionTrigger.STARTUP_RECOVER)
    assert (d.ok, d.next_status, d.changed) == (True, JobStatus.PAUSED, True)

    # pausing transitions
    d = arbitrate_transition(JobStatus.PAUSING, TransitionTrigger.PAUSE)
    assert (d.ok, d.next_status, d.changed) == (True, JobStatus.PAUSING, False)

    d = arbitrate_transition(JobStatus.PAUSING, TransitionTrigger.RESUME)
    assert (d.ok, d.next_status, d.changed) == (True, JobStatus.RUNNING, True)

    d = arbitrate_transition(JobStatus.PAUSING, TransitionTrigger.CANCEL)
    assert (d.ok, d.next_status, d.changed, d.abort_stream, d.should_wake_worker) == (
        True,
        JobStatus.CANCELLED,
        True,
        True,
        True,
    )

    # pausing + non-final segment -> paused; pausing + final segment -> completed (priority!)
    d = arbitrate_segment_completion(JobStatus.PAUSING, seg_done=1, seg_total=2)
    assert (d.ok, d.next_status, d.changed) == (True, JobStatus.PAUSED, True)

    d = arbitrate_segment_completion(JobStatus.PAUSING, seg_done=2, seg_total=2)
    assert (d.ok, d.next_status, d.changed) == (True, JobStatus.COMPLETED, True)

    d = arbitrate_transition(JobStatus.PAUSING, TransitionTrigger.FAIL)
    assert (d.ok, d.next_status, d.changed) == (True, JobStatus.FAILED, True)

    d = arbitrate_transition(JobStatus.PAUSING, TransitionTrigger.STARTUP_RECOVER)
    assert (d.ok, d.next_status, d.changed) == (True, JobStatus.PAUSED, True)

    # paused transitions
    d = arbitrate_transition(JobStatus.PAUSED, TransitionTrigger.PAUSE)
    assert (d.ok, d.next_status, d.changed) == (True, JobStatus.PAUSED, False)

    d = arbitrate_transition(JobStatus.PAUSED, TransitionTrigger.RESUME)
    assert (d.ok, d.next_status, d.changed, d.should_wake_worker) == (
        True,
        JobStatus.RUNNING,
        True,
        True,
    )

    d = arbitrate_transition(JobStatus.PAUSED, TransitionTrigger.CANCEL)
    assert (d.ok, d.next_status, d.changed, d.abort_stream, d.should_wake_worker) == (
        True,
        JobStatus.CANCELLED,
        True,
        False,
        True,
    )

    # terminal states are strictly immutable under EVERY trigger
    for terminal in (JobStatus.COMPLETED, JobStatus.CANCELLED, JobStatus.FAILED):
        for trig in TransitionTrigger:
            d = arbitrate_transition(terminal, trig)
            assert (d.ok, d.next_status, d.changed, d.abort_stream) == (
                False,
                terminal,
                False,
                False,
            )


def test_pause_at_segment_boundary_blocks_queue_then_resume_continues_pending(
    tmp_path: Path,
) -> None:
    seg0_started = asyncio.Event()
    release_seg0 = asyncio.Event()

    async def hook(req: RewriteRequest, chunk_idx: int, chunk: str) -> None:
        if req.seg_index == 0 and chunk_idx == 0 and req.text.startswith("甲"):
            seg0_started.set()
            await release_seg0.wait()

    engine = FakeInferenceEngine(
        rewrite_fn=lambda req: [f"改[{req.seg_index}]:{req.text}"],
        tokens_fn=lambda out, req: 15,
        before_chunk_hook=hook,
    )
    cfg = _make_config(tmp_path)
    app = create_app(config=cfg, engine=engine)

    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        snap0 = ws.receive_json()
        assert snap0["event"] == "snapshot"

        r1 = client.post("/api/jobs", json={"text": "甲第一段。\n\n乙第二段。\n\n丙第三段。"})
        assert r1.status_code == 201
        j1 = r1.json()["job_id"]

        client.portal.call(seg0_started.wait)  # type: ignore[attr-defined]

        # Submit a 2nd queued job while j1 is running
        r2 = client.post("/api/jobs", json={"text": "排队任务原文。"})
        assert r2.status_code == 201
        j2 = r2.json()["job_id"]

        # Pause j1 -> pausing (v: 2 -> 3)
        p1 = client.post(f"/api/jobs/{j1}/pause")
        assert p1.status_code == 200
        assert p1.json() == {
            "ok": True,
            "job_id": j1,
            "status": "pausing",
            "control_version": 3,
        }

        # Repeated pause while pausing -> idempotent ok=True, unchanged status & version
        p2 = client.post(f"/api/jobs/{j1}/pause")
        assert p2.status_code == 200
        assert p2.json() == {
            "ok": True,
            "job_id": j1,
            "status": "pausing",
            "control_version": 3,
        }

        # Release seg 0 -> settles into paused (v: 3 -> 4)
        client.portal.call(release_seg0.set)  # type: ignore[attr-defined]
        d1_paused = _wait_for_status(client, j1, {"paused"})
        assert d1_paused["control_version"] == 4
        assert d1_paused["seg_done"] == 1
        assert d1_paused["seg_total"] == 3
        assert d1_paused["output_text"] == "改[0]:甲第一段。"

        # Repeated pause while paused -> idempotent ok=True, unchanged status & version
        p3 = client.post(f"/api/jobs/{j1}/pause")
        assert p3.status_code == 200
        assert p3.json() == {
            "ok": True,
            "job_id": j1,
            "status": "paused",
            "control_version": 4,
        }

        # Give worker a moment and verify paused j1 blocks queued j2 at queue head
        time.sleep(0.05)
        snap_paused = client.get("/api/snapshot").json()
        assert snap_paused["active_job"]["job_id"] == j1
        assert snap_paused["active_job"]["status"] == "paused"
        assert snap_paused["active_job"]["current_segment_text"] == ""
        assert snap_paused["active_job"]["tok_per_sec_est"] == 0.0
        assert len(snap_paused["queue"]) == 1
        assert snap_paused["queue"][0]["job_id"] == j2
        assert snap_paused["queue"][0]["queue_position"] == 1
        assert client.get(f"/api/jobs/{j2}").json()["status"] == "queued"

        # Resume j1 -> running (v: 4 -> 5), continues strictly from seg 1 & seg 2
        res1 = client.post(f"/api/jobs/{j1}/resume")
        assert res1.status_code == 200
        assert res1.json() == {
            "ok": True,
            "job_id": j1,
            "status": "running",
            "control_version": 5,
        }

        d1_done = _wait_for_status(client, j1, {"completed"})
        d2_done = _wait_for_status(client, j2, {"completed"})
        assert d1_done["control_version"] == 6
        assert d1_done["seg_done"] == 3
        assert d1_done["output_text"] == "改[0]:甲第一段。\n\n改[1]:乙第二段。\n\n改[2]:丙第三段。"
        assert d2_done["status"] == "completed"

        # Verify seg 0 of j1 was called ONLY ONCE (never re-inferred)
        j1_seg_indices = [c.seg_index for c in engine.calls if c.job_id == j1]
        assert j1_seg_indices == [0, 1, 2]

        # Drain WS events up to second stats_updated and check strict seq continuity
        events = [snap0]
        stats_seen = 0
        while stats_seen < 2:
            ev = ws.receive_json()
            events.append(ev)
            if ev["event"] == "stats_updated":
                stats_seen += 1
        for a, b in itertools.pairwise(e["seq"] for e in events):
            assert b == a + 1


def test_pausing_resume_cancels_pending_pause_and_continues(tmp_path: Path) -> None:
    seg0_started = asyncio.Event()
    release_seg0 = asyncio.Event()

    async def hook(req: RewriteRequest, chunk_idx: int, chunk: str) -> None:
        if req.seg_index == 0 and chunk_idx == 0:
            seg0_started.set()
            await release_seg0.wait()

    engine = FakeInferenceEngine(
        rewrite_fn=lambda req: [f"片{req.seg_index}完成"],
        tokens_fn=lambda out, req: 12,
        before_chunk_hook=hook,
    )
    cfg = _make_config(tmp_path)
    app = create_app(config=cfg, engine=engine)

    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        ws.receive_json()  # snapshot
        r = client.post("/api/jobs", json={"text": "第一段。\n\n第二段。"})
        assert r.status_code == 201
        job_id = r.json()["job_id"]

        client.portal.call(seg0_started.wait)  # type: ignore[attr-defined]

        # running (v2) -> pausing (v3) -> resume cancels pause -> running (v4)
        p = client.post(f"/api/jobs/{job_id}/pause")
        assert p.json() == {
            "ok": True,
            "job_id": job_id,
            "status": "pausing",
            "control_version": 3,
        }
        res = client.post(f"/api/jobs/{job_id}/resume")
        assert res.json() == {
            "ok": True,
            "job_id": job_id,
            "status": "running",
            "control_version": 4,
        }
        # Repeated resume while already running -> idempotent ok=True, unchanged v4
        res_dup = client.post(f"/api/jobs/{job_id}/resume")
        assert res_dup.json() == {
            "ok": True,
            "job_id": job_id,
            "status": "running",
            "control_version": 4,
        }

        client.portal.call(release_seg0.set)  # type: ignore[attr-defined]
        done = _wait_for_status(client, job_id, {"completed"})
        assert done["control_version"] == 5
        assert done["seg_done"] == 2

        # Ensure it NEVER transitioned to `paused`
        statuses_seen: list[str] = []
        while True:
            ev = ws.receive_json()
            if ev["event"] == "job_updated" and ev["job"]["job_id"] == job_id:
                statuses_seen.append(ev["job"]["status"])
            if ev["event"] == "stats_updated":
                break
        assert "paused" not in statuses_seen
        assert statuses_seen == ["queued", "running", "pausing", "running", "completed"]


def test_pausing_on_final_segment_completes_instead_of_pausing(tmp_path: Path) -> None:
    seg1_started = asyncio.Event()
    release_seg1 = asyncio.Event()

    async def hook(req: RewriteRequest, chunk_idx: int, chunk: str) -> None:
        if req.seg_index == 1 and chunk_idx == 0:
            seg1_started.set()
            await release_seg1.wait()

    engine = FakeInferenceEngine(
        rewrite_fn=lambda req: [f"最终片{req.seg_index}"],
        tokens_fn=lambda out, req: 20,
        before_chunk_hook=hook,
    )
    cfg = _make_config(tmp_path)
    app = create_app(config=cfg, engine=engine)

    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        ws.receive_json()  # snapshot
        r = client.post("/api/jobs", json={"text": "段一。\n\n段二。"})
        assert r.status_code == 201
        job_id = r.json()["job_id"]

        client.portal.call(seg1_started.wait)  # type: ignore[attr-defined]

        # Pause during the final segment
        p = client.post(f"/api/jobs/{job_id}/pause")
        assert p.json() == {
            "ok": True,
            "job_id": job_id,
            "status": "pausing",
            "control_version": 3,
        }

        client.portal.call(release_seg1.set)  # type: ignore[attr-defined]
        done = _wait_for_status(client, job_id, {"completed"})
        assert done["status"] == "completed"
        assert done["control_version"] == 4
        assert done["seg_done"] == 2

        stats = client.get("/api/stats").json()
        assert stats["total_jobs"] == 1
        assert stats["total_generated_tokens"] == 40

        statuses_seen: list[str] = []
        while True:
            ev = ws.receive_json()
            if ev["event"] == "job_updated" and ev["job"]["job_id"] == job_id:
                statuses_seen.append(ev["job"]["status"])
            if ev["event"] == "stats_updated":
                break
        assert statuses_seen == ["queued", "running", "pausing", "completed"]


def test_cancel_running_aborts_stream_immediately_and_advances_queue(
    tmp_path: Path,
) -> None:
    j1_streaming = asyncio.Event()
    never_release = asyncio.Event()

    async def hook(req: RewriteRequest, chunk_idx: int, chunk: str) -> None:
        if req.text.startswith("被取消"):
            j1_streaming.set()
            await never_release.wait()

    engine = FakeInferenceEngine(
        rewrite_fn=lambda req: [f"输出:{req.text}"],
        tokens_fn=lambda out, req: 14,
        before_chunk_hook=hook,
    )
    cfg = _make_config(tmp_path)
    app = create_app(config=cfg, engine=engine)

    with TestClient(app) as client:
        r1 = client.post("/api/jobs", json={"text": "被取消的一段。\n\n被取消的二段。"})
        assert r1.status_code == 201
        j1 = r1.json()["job_id"]

        client.portal.call(j1_streaming.wait)  # type: ignore[attr-defined]

        r2 = client.post("/api/jobs", json={"text": "紧随其后的正常任务。"})
        assert r2.status_code == 201
        j2 = r2.json()["job_id"]

        t0 = time.monotonic()
        c = client.post(f"/api/jobs/{j1}/cancel")
        elapsed = time.monotonic() - t0
        assert elapsed < 1.0
        assert c.status_code == 200
        assert c.json() == {
            "ok": True,
            "job_id": j1,
            "status": "cancelled",
            "control_version": 3,
        }

        # Queued job j2 must advance and complete promptly
        d2 = _wait_for_status(client, j2, {"completed"})
        assert d2["output_text"] == "输出:紧随其后的正常任务。"

        # Aborted stream recorded on engine and j1 has 0 done segments
        assert any(call.job_id == j1 for call in engine.aborted_calls)
        d1 = client.get(f"/api/jobs/{j1}").json()
        assert d1["status"] == "cancelled"
        assert d1["seg_done"] == 0
        assert d1["output_text"] == ""
        assert all(s["seg_status"] == "pending" for s in d1["segments"])

        # Only j2 counted in stats_totals
        stats = client.get("/api/stats").json()
        assert stats["total_jobs"] == 1
        assert stats["total_generated_tokens"] == 14


def test_race_pause_then_cancel_then_late_segment_completes_discarded(
    tmp_path: Path,
) -> None:
    """True concurrency race: pause -> cancel wins the lock right after segment finishes
    generating; late segment result MUST be discarded (no DB write, no status overwrite,
    no stats update, no segment_done WS event).
    """
    stream_finished = asyncio.Event()
    release_after_cancel = asyncio.Event()

    async def after_stream_hook(job_id: str, seg_index: int) -> None:
        stream_finished.set()
        await release_after_cancel.wait()

    engine = FakeInferenceEngine(
        rewrite_fn=lambda req: ["晚到的完整分片输出"],
        tokens_fn=lambda out, req: 33,
    )
    cfg = _make_config(tmp_path)
    app = create_app(config=cfg, engine=engine)
    app.state.orchestrator.after_stream_hook = after_stream_hook

    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        ws.receive_json()  # snapshot

        # Single-segment job so if late result weren't discarded, it would overwrite to `completed`!
        r = client.post("/api/jobs", json={"text": "单片竞态测试原文。"})
        assert r.status_code == 201
        job_id = r.json()["job_id"]

        # Wait until inference engine has ALREADY produced full output & StreamEndEvent
        client.portal.call(stream_finished.wait)  # type: ignore[attr-defined]

        # Now fire pause -> cancel BEFORE worker acquires lock for Checkpoint 1/2/3
        p = client.post(f"/api/jobs/{job_id}/pause")
        assert p.status_code == 200
        assert p.json() == {
            "ok": True,
            "job_id": job_id,
            "status": "pausing",
            "control_version": 3,
        }

        c = client.post(f"/api/jobs/{job_id}/cancel")
        assert c.status_code == 200
        assert c.json() == {
            "ok": True,
            "job_id": job_id,
            "status": "cancelled",
            "control_version": 4,
        }

        # Release worker with its completed segment result
        client.portal.call(release_after_cancel.set)  # type: ignore[attr-defined]
        time.sleep(0.08)

        # Authoritative DB & API state MUST remain cancelled with 0 done segments
        detail = client.get(f"/api/jobs/{job_id}").json()
        assert detail["status"] == "cancelled"
        assert detail["control_version"] == 4
        assert detail["seg_done"] == 0
        assert detail["output_chars"] == 0
        assert detail["generated_tokens"] == 0
        assert detail["output_text"] == ""
        assert detail["segments"][0]["seg_status"] == "pending"

        # stats_totals MUST remain untouched
        stats = client.get("/api/stats").json()
        assert stats["total_jobs"] == 0
        assert stats["total_chars"] == 0
        assert stats["total_generated_tokens"] == 0

        # Verify SQLite row directly has output_text IS NULL
        row = app.state.orchestrator.repo.conn.execute(
            "SELECT seg_status, output_text FROM job_segments WHERE job_id = ?;",
            (job_id,),
        ).fetchone()
        assert row["seg_status"] == "pending"
        assert row["output_text"] is None

        # Drain WS events via a marker event (mode_changed) to ensure NO segment_done arrived
        client.put("/api/mode", json={"mode": "deep"})
        ws_events: list[dict[str, Any]] = []
        while True:
            ev = ws.receive_json()
            ws_events.append(ev)
            if ev["event"] == "mode_changed":
                break
        assert not any(ev["event"] == "segment_done" for ev in ws_events)
        assert not any(ev["event"] == "stats_updated" for ev in ws_events)
        job_statuses = [
            ev["job"]["status"]
            for ev in ws_events
            if ev["event"] == "job_updated" and ev["job"]["job_id"] == job_id
        ]
        assert job_statuses == ["queued", "running", "pausing", "cancelled"]


def test_queued_paused_terminal_and_404_control_semantics(tmp_path: Path) -> None:
    j1_started = asyncio.Event()
    release_j1 = asyncio.Event()

    async def hook(req: RewriteRequest, chunk_idx: int, chunk: str) -> None:
        if req.text.startswith("首任务") and req.seg_index == 0 and chunk_idx == 0:
            j1_started.set()
            await release_j1.wait()

    engine = FakeInferenceEngine(
        rewrite_fn=lambda req: [f"改:{req.text}"],
        tokens_fn=lambda out, req: 10,
        before_chunk_hook=hook,
    )
    cfg = _make_config(tmp_path)
    app = create_app(config=cfg, engine=engine)

    with TestClient(app) as client:
        # 404 on missing job_id for all three control endpoints
        for action in ("pause", "resume", "cancel"):
            r404 = client.post(f"/api/jobs/job_missing_999/{action}")
            assert r404.status_code == 404

        r1 = client.post("/api/jobs", json={"text": "首任务第一段。\n\n首任务第二段。"})
        j1 = r1.json()["job_id"]
        client.portal.call(j1_started.wait)  # type: ignore[attr-defined]

        r2 = client.post("/api/jobs", json={"text": "排队被取消的任务。"})
        j2 = r2.json()["job_id"]

        r3 = client.post("/api/jobs", json={"text": "排队最终完成的任务。"})
        j3 = r3.json()["job_id"]

        # queued + pause / resume -> 200 with ok=False and unchanged status/version
        for action in ("pause", "resume"):
            rq = client.post(f"/api/jobs/{j2}/{action}")
            assert rq.status_code == 200
            assert rq.json() == {
                "ok": False,
                "job_id": j2,
                "status": "queued",
                "control_version": 1,
            }

        # queued + cancel -> 200 with ok=True, status=cancelled, v=2
        rc = client.post(f"/api/jobs/{j2}/cancel")
        assert rc.status_code == 200
        assert rc.json() == {
            "ok": True,
            "job_id": j2,
            "status": "cancelled",
            "control_version": 2,
        }

        # cancelled (terminal) + ANY command -> 200 with ok=False, unchanged status/version
        for action in ("pause", "resume", "cancel"):
            rt = client.post(f"/api/jobs/{j2}/{action}")
            assert rt.status_code == 200
            assert rt.json() == {
                "ok": False,
                "job_id": j2,
                "status": "cancelled",
                "control_version": 2,
            }

        # Pause j1 -> seg 0 completes -> paused -> cancel while paused -> wakes j3!
        assert client.post(f"/api/jobs/{j1}/pause").json()["status"] == "pausing"
        client.portal.call(release_j1.set)  # type: ignore[attr-defined]
        d1_paused = _wait_for_status(client, j1, {"paused"})
        paused_v = d1_paused["control_version"]

        c_paused = client.post(f"/api/jobs/{j1}/cancel")
        assert c_paused.status_code == 200
        assert c_paused.json() == {
            "ok": True,
            "job_id": j1,
            "status": "cancelled",
            "control_version": paused_v + 1,
        }

        # j3 advances and completes
        d3_done = _wait_for_status(client, j3, {"completed"})
        completed_v = d3_done["control_version"]

        # completed (terminal) + ANY command -> 200 with ok=False, unchanged status/version
        for action in ("pause", "resume", "cancel"):
            rt = client.post(f"/api/jobs/{j3}/{action}")
            assert rt.status_code == 200
            assert rt.json() == {
                "ok": False,
                "job_id": j3,
                "status": "completed",
                "control_version": completed_v,
            }


def test_state_lock_never_blocks_during_slow_streaming(tmp_path: Path) -> None:
    in_stream = asyncio.Event()
    release_stream = asyncio.Event()
    lock_was_held_during_io: list[bool] = []

    cfg = _make_config(tmp_path)
    app_ref: dict[str, Any] = {}

    async def hook(req: RewriteRequest, chunk_idx: int, chunk: str) -> None:
        if chunk_idx == 0 and req.text.startswith("慢速"):
            orch = app_ref["app"].state.orchestrator
            lock_was_held_during_io.append(orch.state_lock.locked())
            in_stream.set()
            await release_stream.wait()

    engine = FakeInferenceEngine(
        rewrite_fn=lambda req: ["慢块1", "慢块2"],
        before_chunk_hook=hook,
    )
    app = create_app(config=cfg, engine=engine)
    app_ref["app"] = app

    with TestClient(app) as client:
        r1 = client.post("/api/jobs", json={"text": "慢速流式测试。"})
        assert r1.status_code == 201
        j1 = r1.json()["job_id"]

        client.portal.call(in_stream.wait)  # type: ignore[attr-defined]
        assert lock_was_held_during_io == [False]

        # All control, query, mode & submission APIs MUST respond immediately while stream is blocked
        t0 = time.monotonic()
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/snapshot").status_code == 200
        assert client.put("/api/mode", json={"mode": "deep"}).status_code == 200
        r2 = client.post("/api/jobs", json={"text": "并发提交的第二个任务。"})
        assert r2.status_code == 201
        p = client.post(f"/api/jobs/{j1}/pause")
        assert p.status_code == 200
        assert p.json()["status"] == "pausing"
        assert time.monotonic() - t0 < 1.0

        client.portal.call(release_stream.set)  # type: ignore[attr-defined]
        _wait_for_status(client, j1, {"completed"})
        _wait_for_status(client, r2.json()["job_id"], {"completed"})


@pytest.mark.parametrize("crash_state", ["running", "pausing"])
def test_startup_crash_recovery_running_and_pausing_resume_losslessly(
    tmp_path: Path, crash_state: str
) -> None:
    db_path = tmp_path / f"recovery_{crash_state}.db"
    seg1_started = asyncio.Event()
    never_release = asyncio.Event()

    async def crash_hook(req: RewriteRequest, chunk_idx: int, chunk: str) -> None:
        if req.seg_index == 1 and chunk_idx == 0:
            seg1_started.set()
            await never_release.wait()

    engine1 = FakeInferenceEngine(
        rewrite_fn=lambda req: [f"启动前[{req.seg_index}]:{req.text}"],
        tokens_fn=lambda out, req: 20,
        before_chunk_hook=crash_hook,
    )
    cfg = _make_config(tmp_path, db_path=str(db_path))
    app1 = create_app(config=cfg, engine=engine1)

    with TestClient(app1) as client1:
        r1 = client1.post(
            "/api/jobs",
            json={"text": "段零原文。\n\n段一原文。\n\n段二原文。", "mode": "conservative"},
        )
        assert r1.status_code == 201
        j1 = r1.json()["job_id"]

        # Wait until seg 0 is committed and seg 1 is mid-stream
        client1.portal.call(seg1_started.wait)  # type: ignore[attr-defined]

        # Enqueue a 2nd job that should stay queued behind recovered paused j1
        r2 = client1.post("/api/jobs", json={"text": "重启后排队的第二篇。"})
        assert r2.status_code == 201
        j2 = r2.json()["job_id"]

        if crash_state == "pausing":
            p = client1.post(f"/api/jobs/{j1}/pause")
            assert p.json()["status"] == "pausing"

        pre_crash_detail = client1.get(f"/api/jobs/{j1}").json()
        assert pre_crash_detail["status"] == crash_state
        assert pre_crash_detail["seg_done"] == 1
        pre_crash_version = pre_crash_detail["control_version"]
    # Exiting TestClient stops app1 while seg 1 is mid-flight, leaving DB in `running`/`pausing`!

    # Start fresh app2 on the SAME SQLite database
    engine2 = FakeInferenceEngine(
        rewrite_fn=lambda req: [f"重启后[{req.seg_index}]:{req.text}"],
        tokens_fn=lambda out, req: 25,
    )
    app2 = create_app(config=cfg, engine=engine2)

    with TestClient(app2) as client2:
        # Immediately after startup: j1 is recovered to `paused` with control_version + 1
        recovered = client2.get(f"/api/jobs/{j1}").json()
        assert recovered["status"] == "paused"
        assert recovered["control_version"] == pre_crash_version + 1
        assert recovered["seg_done"] == 1
        assert recovered["seg_total"] == 3
        assert recovered["mode"] == "conservative"
        assert recovered["output_text"] == "启动前[0]:段零原文。"
        assert [s["seg_status"] for s in recovered["segments"]] == [
            "done",
            "pending",
            "pending",
        ]

        # j1 blocks j2 and fresh engine has NOT inferred anything yet
        time.sleep(0.05)
        assert engine2.calls == []
        assert client2.get(f"/api/jobs/{j2}").json()["status"] == "queued"

        # Resume j1 -> runs strictly seg 1 and seg 2 (NEVER re-runs seg 0)
        res = client2.post(f"/api/jobs/{j1}/resume")
        assert res.status_code == 200
        assert res.json() == {
            "ok": True,
            "job_id": j1,
            "status": "running",
            "control_version": pre_crash_version + 2,
        }

        d1_done = _wait_for_status(client2, j1, {"completed"})
        d2_done = _wait_for_status(client2, j2, {"completed"})

        assert d1_done["seg_done"] == 3
        assert d1_done["output_text"] == (
            "启动前[0]:段零原文。\n\n"
            "重启后[1]:段一原文。\n\n"
            "重启后[2]:段二原文。"
        )
        # 20 (seg0 before crash) + 25 (seg1) + 25 (seg2) = 70
        assert d1_done["generated_tokens"] == 70
        assert d2_done["status"] == "completed"

        # Crucial: seg 0 was NEVER re-executed by engine2
        j1_calls_after_restart = [c.seg_index for c in engine2.calls if c.job_id == j1]
        assert j1_calls_after_restart == [1, 2]

        stats = client2.get("/api/stats").json()
        assert stats["total_jobs"] == 2
        assert stats["total_generated_tokens"] == 70 + 25


def test_resume_detects_corrupted_segment_input_hash(tmp_path: Path) -> None:
    db_path = tmp_path / "corrupt_hash.db"
    seg1_started = asyncio.Event()
    never_release = asyncio.Event()

    async def hook(req: RewriteRequest, chunk_idx: int, chunk: str) -> None:
        if req.seg_index == 1 and chunk_idx == 0:
            seg1_started.set()
            await never_release.wait()

    cfg = _make_config(tmp_path, db_path=str(db_path))
    app1 = create_app(
        config=cfg,
        engine=FakeInferenceEngine(
            rewrite_fn=lambda req: [f"改:{req.text}"],
            before_chunk_hook=hook,
        ),
    )

    with TestClient(app1) as client1:
        r = client1.post("/api/jobs", json={"text": "正常第一段。\n\n将被篡改的第二段。"})
        j1 = r.json()["job_id"]
        client1.portal.call(seg1_started.wait)  # type: ignore[attr-defined]

    # Tamper with pending segment 1's input_text directly in SQLite (input_hash now mismatches)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "UPDATE job_segments SET input_text = '已被恶意篡改的内容' WHERE job_id = ? AND seg_index = 1;",
            (j1,),
        )
        conn.commit()
    finally:
        conn.close()

    engine2 = FakeInferenceEngine(rewrite_fn=lambda req: ["不应被调用"])
    app2 = create_app(config=cfg, engine=engine2)

    with TestClient(app2) as client2:
        assert client2.get(f"/api/jobs/{j1}").json()["status"] == "paused"
        res = client2.post(f"/api/jobs/{j1}/resume")
        assert res.status_code == 200
        assert res.json()["ok"] is True

        failed = _wait_for_status(client2, j1, {"failed"})
        assert failed["status"] == "failed"
        assert failed["error"] is not None and "input_hash" in failed["error"]
        assert failed["seg_done"] == 1
        assert failed["segments"][0]["seg_status"] == "done"
        assert failed["segments"][1]["seg_status"] == "pending"
        # Corrupted segment was NEVER sent to inference engine
        assert engine2.calls == []

        # Terminal failed job rejects further control commands
        for action in ("pause", "resume", "cancel"):
            rt = client2.post(f"/api/jobs/{j1}/{action}")
            assert rt.status_code == 200
            assert rt.json()["ok"] is False
            assert rt.json()["status"] == "failed"


def test_put_mode_persistence_ws_broadcast_and_job_mode_isolation(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "mode_test.db"
    j1_started = asyncio.Event()
    release_j1 = asyncio.Event()

    async def hook(req: RewriteRequest, chunk_idx: int, chunk: str) -> None:
        if req.text.startswith("任务一") and chunk_idx == 0:
            j1_started.set()
            await release_j1.wait()

    engine = FakeInferenceEngine(
        rewrite_fn=lambda req: [f"[{req.mode.value}]{req.text}"],
        before_chunk_hook=hook,
    )
    cfg = _make_config(tmp_path, db_path=str(db_path), default_mode="standard")
    app = create_app(config=cfg, engine=engine)

    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        snap0 = ws.receive_json()
        assert snap0["event"] == "snapshot"
        assert snap0["data"]["default_mode"] == "standard"

        # j1 (default -> standard), j2 (default -> standard, queued), j3 (explicit conservative, queued)
        r1 = client.post("/api/jobs", json={"text": "任务一原文。"})
        j1 = r1.json()["job_id"]
        assert r1.json()["mode"] == "standard"

        client.portal.call(j1_started.wait)  # type: ignore[attr-defined]

        r2 = client.post("/api/jobs", json={"text": "任务二原文。"})
        j2 = r2.json()["job_id"]
        assert r2.json()["mode"] == "standard"

        r3 = client.post(
            "/api/jobs", json={"text": "任务三原文。", "mode": "conservative"}
        )
        j3 = r3.json()["job_id"]
        assert r3.json()["mode"] == "conservative"

        # Invalid mode -> 422
        bad = client.put("/api/mode", json={"mode": "ultra_fast"})
        assert bad.status_code == 422

        # Switch default_mode -> deep via workbench HTTP endpoint
        m_resp = client.put("/api/mode", json={"mode": "deep"})
        assert m_resp.status_code == 200
        assert m_resp.json() == {"ok": True, "default_mode": "deep"}

        assert client.get("/api/health").json()["default_mode"] == "deep"
        assert client.get("/api/snapshot").json()["default_mode"] == "deep"

        # Submit j4 without explicit mode -> binds new default_mode ("deep")
        r4 = client.post("/api/jobs", json={"text": "任务四原文。"})
        j4 = r4.json()["job_id"]
        assert r4.json()["mode"] == "deep"

        # Also test display_terminal source via Orchestrator API (for Ticket 06)
        async def _switch_from_display() -> None:
            resp = await app.state.orchestrator.set_default_mode(
                RewriteMode.CONSERVATIVE, source=ModeChangeSource.DISPLAY_TERMINAL
            )
            assert resp.ok is True
            assert resp.default_mode == RewriteMode.CONSERVATIVE

        client.portal.call(_switch_from_display)  # type: ignore[attr-defined]

        # Existing j1/j2/j3/j4 MUST keep their locked modes!
        client.portal.call(release_j1.set)  # type: ignore[attr-defined]
        d1 = _wait_for_status(client, j1, {"completed"})
        d2 = _wait_for_status(client, j2, {"completed"})
        d3 = _wait_for_status(client, j3, {"completed"})
        d4 = _wait_for_status(client, j4, {"completed"})

        assert d1["mode"] == "standard"
        assert d1["output_text"] == "[standard]任务一原文。"
        assert d2["mode"] == "standard"
        assert d2["output_text"] == "[standard]任务二原文。"
        assert d3["mode"] == "conservative"
        assert d3["output_text"] == "[conservative]任务三原文。"
        assert d4["mode"] == "deep"
        assert d4["output_text"] == "[deep]任务四原文。"

        # Check WS mode_changed events & seq continuity
        events = [snap0]
        stats_seen = 0
        while stats_seen < 4:
            ev = ws.receive_json()
            events.append(ev)
            if ev["event"] == "stats_updated":
                stats_seen += 1

        for a, b in itertools.pairwise(e["seq"] for e in events):
            assert b == a + 1

        mode_events = [e for e in events if e["event"] == "mode_changed"]
        assert len(mode_events) == 2
        assert mode_events[0]["default_mode"] == "deep"
        assert mode_events[0]["source"] == "workbench"
        assert mode_events[1]["default_mode"] == "conservative"
        assert mode_events[1]["source"] == "display_terminal"

    # Restart app on same SQLite file -> default_mode persists as "conservative"
    app_restarted = create_app(
        config=_make_config(tmp_path, db_path=str(db_path), default_mode="standard"),
        engine=FakeInferenceEngine(),
    )
    with TestClient(app_restarted) as client_restarted:
        assert client_restarted.get("/api/health").json()["default_mode"] == "conservative"
        assert (
            client_restarted.get("/api/snapshot").json()["default_mode"]
            == "conservative"
        )


def test_concurrent_control_commands_monotonic_control_version(tmp_path: Path) -> None:
    started = asyncio.Event()
    never_release = asyncio.Event()

    async def hook(req: RewriteRequest, chunk_idx: int, chunk: str) -> None:
        if chunk_idx == 0:
            started.set()
            await never_release.wait()

    engine = FakeInferenceEngine(
        rewrite_fn=lambda req: ["片段"],
        before_chunk_hook=hook,
    )
    cfg = _make_config(tmp_path)
    app = create_app(config=cfg, engine=engine)

    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        ws.receive_json()  # snapshot
        r = client.post("/api/jobs", json={"text": "并发指令测试一段。\n\n并发指令测试二段。"})
        job_id = r.json()["job_id"]
        client.portal.call(started.wait)  # type: ignore[attr-defined]

        # Fire concurrent pause/resume/cancel commands directly against orchestrator loop
        async def _fire_concurrent() -> list[dict[str, Any]]:
            orch = app.state.orchestrator
            results = await asyncio.gather(
                orch.pause_job(job_id),
                orch.resume_job(job_id),
                orch.pause_job(job_id),
                orch.cancel_job(job_id),
                orch.pause_job(job_id),
                orch.resume_job(job_id),
            )
            return [res.model_dump(mode="json") for res in results]

        results = client.portal.call(_fire_concurrent)  # type: ignore[attr-defined]

        detail = client.get(f"/api/jobs/{job_id}").json()
        assert detail["status"] == "cancelled"
        assert detail["control_version"] == max(r["control_version"] for r in results)

        # Drain WS events with mode_changed sentinel
        client.put("/api/mode", json={"mode": "deep"})
        versions: list[int] = []
        while True:
            ev = ws.receive_json()
            if ev["event"] == "job_updated" and ev["job"]["job_id"] == job_id:
                versions.append(ev["job"]["control_version"])
            if ev["event"] == "mode_changed":
                break

        # Every emitted job_updated event for this job has strictly increasing control_version
        assert len(versions) >= 3
        for prev, curr in itertools.pairwise(versions):
            assert curr == prev + 1


def test_pausing_cancel_aborts_stream_and_late_exception_never_overwrites_cancelled(
    tmp_path: Path,
) -> None:
    started = asyncio.Event()
    never_release = asyncio.Event()

    async def hook(req: RewriteRequest, chunk_idx: int, chunk: str) -> None:
        if chunk_idx == 0:
            started.set()
            try:
                await never_release.wait()
            except asyncio.CancelledError as exc:
                # Simulate an engine raising a transport error while unwinding cancel
                raise RuntimeError("simulated stream transport error on cancel") from exc

    engine = FakeInferenceEngine(
        rewrite_fn=lambda req: ["分片内容"],
        before_chunk_hook=hook,
    )
    cfg = _make_config(tmp_path)
    app = create_app(config=cfg, engine=engine)

    with TestClient(app) as client:
        r = client.post("/api/jobs", json={"text": "暂停后取消再抛异常测试。"})
        j1 = r.json()["job_id"]
        client.portal.call(started.wait)  # type: ignore[attr-defined]

        # running -> pausing -> cancel mid-stream
        p = client.post(f"/api/jobs/{j1}/pause")
        assert p.json()["status"] == "pausing"
        c = client.post(f"/api/jobs/{j1}/cancel")
        assert c.json() == {
            "ok": True,
            "job_id": j1,
            "status": "cancelled",
            "control_version": 4,
        }

        time.sleep(0.06)
        # Terminal `cancelled` MUST NOT be overwritten by `failed`!
        detail = client.get(f"/api/jobs/{j1}").json()
        assert detail["status"] == "cancelled"
        assert detail["control_version"] == 4
        assert detail["error"] is None
        assert detail["seg_done"] == 0


def test_control_active_job_helper_for_display_terminal(tmp_path: Path) -> None:
    started = asyncio.Event()
    release = asyncio.Event()

    async def hook(req: RewriteRequest, chunk_idx: int, chunk: str) -> None:
        if req.seg_index == 0 and chunk_idx == 0:
            started.set()
            await release.wait()

    engine = FakeInferenceEngine(
        rewrite_fn=lambda req: [f"改:{req.text}"],
        before_chunk_hook=hook,
    )
    cfg = _make_config(tmp_path)
    app = create_app(config=cfg, engine=engine)

    with TestClient(app) as client:
        # Idle -> control_active_job returns None
        async def _ctrl_none() -> Any:
            return await app.state.orchestrator.control_active_job(
                TransitionTrigger.PAUSE
            )

        assert client.portal.call(_ctrl_none) is None  # type: ignore[attr-defined]

        r = client.post("/api/jobs", json={"text": "第一段。\n\n第二段。"})
        j1 = r.json()["job_id"]
        client.portal.call(started.wait)  # type: ignore[attr-defined]

        async def _ctrl_pause() -> Any:
            return await app.state.orchestrator.control_active_job(
                TransitionTrigger.PAUSE
            )

        res = client.portal.call(_ctrl_pause)  # type: ignore[attr-defined]
        assert res is not None
        assert res.ok is True
        assert res.job_id == j1
        assert res.status == JobStatus.PAUSING

        client.portal.call(release.set)  # type: ignore[attr-defined]
        _wait_for_status(client, j1, {"paused"})

        async def _ctrl_cancel() -> Any:
            return await app.state.orchestrator.control_active_job(
                TransitionTrigger.CANCEL
            )

        res_c = client.portal.call(_ctrl_cancel)  # type: ignore[attr-defined]
        assert res_c is not None
        assert res_c.ok is True
        assert res_c.status == JobStatus.CANCELLED


def test_db_commit_segment_discards_write_on_cancelled_job(tmp_path: Path) -> None:
    from app.db import SQLiteRepository
    from app.models import BudgetSource

    db_path = tmp_path / "db_discard.db"
    repo = SQLiteRepository(db_path, default_mode=RewriteMode.STANDARD)
    repo.initialize()
    try:
        job = repo.create_job_with_segments(
            job_id="job_discard_001",
            mode=RewriteMode.STANDARD,
            budget_source=BudgetSource.ENGINE,
            source_text="单段测试。",
            segments=[("单段测试。", "hash0", "")],
            created_at=1795710000,
        )
        repo.transition_job_status(
            job_id=job.job_id, new_status=JobStatus.RUNNING, started_at=1795710001
        )
        repo.transition_job_status(
            job_id=job.job_id, new_status=JobStatus.CANCELLED, finished_at=1795710002
        )

        res = repo.commit_segment(
            job_id=job.job_id,
            seg_index=0,
            output_text="不应写入的晚到输出",
            generated_tokens=50,
            inference_ms=1000,
            finish_reason="stop",
            retry_count=0,
            warnings=[],
            completed_at=1795710003,
        )
        assert res.discarded is True
        assert res.status_changed is False
        assert res.job.status == JobStatus.CANCELLED
        assert res.job.control_version == 3
        assert res.job.seg_done == 0
        assert res.stats is None
        assert repo.get_stats().total_jobs == 0
        detail = repo.get_job_detail(job.job_id)
        assert detail is not None
        assert detail.segments[0].seg_status.value == "pending"
    finally:
        repo.close()
