from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.config import AppConfig
from app.inference.base import FakeInferenceEngine
from app.main import create_app


def test_power_profile_get_put_and_persistence(tmp_path: Path) -> None:
    db_file = tmp_path / "power.db"
    cfg = AppConfig(db_path=str(db_file), discovery_enabled=False)

    app1 = create_app(config=cfg, engine=FakeInferenceEngine(n_ctx=2048))
    with TestClient(app1) as client:
        r0 = client.get("/api/system/power")
        assert r0.status_code == 200
        assert r0.json()["profile"] == "balanced"
        assert r0.json()["cooldown_s"] == 0.4

        r1 = client.put("/api/system/power", json={"profile": "eco"})
        assert r1.status_code == 200
        b1 = r1.json()
        assert b1["ok"] is True
        assert b1["profile"] == "eco"
        assert b1["cooldown_s"] == 1.5

        m = client.get("/api/system/metrics")
        assert m.status_code == 200
        assert m.json()["power_profile"] == "eco"

    # Restart with same SQLite DB -> power_profile persists
    app2 = create_app(config=cfg, engine=FakeInferenceEngine(n_ctx=2048))
    with TestClient(app2) as client2:
        r2 = client2.get("/api/system/power")
        assert r2.status_code == 200
        assert r2.json()["profile"] == "eco"


def test_stm32_bidirectional_k0_commands() -> None:
    from scripts.telemetry_daemon import handle_stm32_command

    calls: list[tuple[str, str, dict | None]] = []

    def fake_http(method: str, path: str, body: dict | None):
        calls.append((method, path, body))
        if path == "/api/system/power":
            return {"ok": True, "profile": body["profile"] if body else "balanced"}
        if path == "/api/history/texts":
            return {"ok": True, "cleared_jobs": 7}
        return None

    ack_pwr = handle_stm32_command(
        '{"cmd":"set_power","profile":"performance"}',
        http_fn=fake_http,
    )
    assert ack_pwr == {"ack": "set_power", "ok": 1, "profile": "performance"}

    ack_wipe = handle_stm32_command('{"cmd":"wipe_history"}', http_fn=fake_http)
    assert ack_wipe == {"ack": "wipe_history", "ok": 1, "cleared": 7}

    ack_bad = handle_stm32_command(
        '{"cmd":"set_power","profile":"turbo"}',
        http_fn=fake_http,
    )
    assert ack_bad == {"ack": "set_power", "ok": 0, "profile": "turbo"}
    assert len(calls) == 2
