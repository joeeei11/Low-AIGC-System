from __future__ import annotations

import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import AppConfig
from app.inference.base import FakeInferenceEngine, RewriteRequest
from app.main import create_app


def _wait_completed(client: TestClient, job_id: str, timeout_s: float = 5.0) -> dict:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        resp = client.get(f"/api/jobs/{job_id}")
        assert resp.status_code == 200
        data = resp.json()
        if data["status"] == "completed":
            return data
        time.sleep(0.05)
    raise AssertionError(f"Job {job_id} did not complete in {timeout_s}s")


def test_segment_retry_and_revert_e2e(tmp_path: Path) -> None:
    call_counter = {"n": 0}

    def rewrite_fn(req: RewriteRequest) -> list[str]:
        call_counter["n"] += 1
        return [f"[{req.mode.value}#{call_counter['n']}]{req.text}"]

    cfg = AppConfig(
        db_path=str(tmp_path / "seg_retry.db"),
        discovery_enabled=False,
    )
    engine = FakeInferenceEngine(n_ctx=2048, rewrite_fn=rewrite_fn)
    app = create_app(config=cfg, engine=engine)

    with TestClient(app) as client:
        r = client.post("/api/jobs", json={"text": "第一段测试原文。", "mode": "standard"})
        assert r.status_code == 201
        job_id = r.json()["job_id"]

        detail = _wait_completed(client, job_id)
        assert len(detail["segments"]) == 1
        seg0 = detail["segments"][0]
        assert seg0["input_text"] == "第一段测试原文。"
        assert seg0["output_text"].startswith("[standard#1]")

        # Local retry with mode override -> deep
        retry_resp = client.post(
            f"/api/jobs/{job_id}/segments/0/retry",
            json={"mode": "deep"},
        )
        assert retry_resp.status_code == 200
        retry_body = retry_resp.json()
        assert retry_body["ok"] is True
        assert retry_body["segment"]["retry_count"] == 1
        assert retry_body["segment"]["output_text"].startswith("[deep#2]")
        assert retry_body["output_text"] == retry_body["segment"]["output_text"]

        # Revert segment back to original source text
        revert_resp = client.post(f"/api/jobs/{job_id}/segments/0/revert")
        assert revert_resp.status_code == 200
        revert_body = revert_resp.json()
        assert revert_body["ok"] is True
        assert revert_body["segment"]["output_text"] == "第一段测试原文。"
        assert revert_body["segment"]["finish_reason"] == "reverted"
        assert revert_body["output_text"] == "第一段测试原文。"

        # 404 on invalid segment index
        miss = client.post(f"/api/jobs/{job_id}/segments/99/revert")
        assert miss.status_code == 404

        # Clear history texts -> retry/revert should return 409 Conflict
        cleared = client.delete("/api/history/texts")
        assert cleared.status_code == 200
        conflict = client.post(f"/api/jobs/{job_id}/segments/0/retry", json={})
        assert conflict.status_code == 409
