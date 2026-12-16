from __future__ import annotations

import json
import socket
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import AppConfig
from app.inference.base import FakeInferenceEngine
from app.main import create_app


def _make_engine() -> FakeInferenceEngine:
    return FakeInferenceEngine(n_ctx=2048)


def test_persistent_node_id_and_health(tmp_path: Path) -> None:
    db_file = tmp_path / "node_id.db"
    cfg = AppConfig(
        db_path=str(db_file),
        node_name="泰山派 3M-测试节点",
        discovery_enabled=False,
    )

    app1 = create_app(config=cfg, engine=_make_engine())
    with TestClient(app1) as client1:
        r1 = client1.get("/api/health")
        assert r1.status_code == 200
        body1 = r1.json()
        assert body1["ok"] is True
        assert body1["node_name"] == "泰山派 3M-测试节点"
        assert body1["node_id"].startswith("nd_rk3576_")
        first_id = body1["node_id"]

    # Restart with same SQLite DB -> node_id must persist identically
    app2 = create_app(config=cfg, engine=_make_engine())
    with TestClient(app2) as client2:
        r2 = client2.get("/api/health")
        assert r2.status_code == 200
        assert r2.json()["node_id"] == first_id


def test_system_metrics_endpoint_graceful(tmp_path: Path) -> None:
    cfg = AppConfig(
        db_path=str(tmp_path / "metrics.db"),
        discovery_enabled=False,
        stm32_serial_port="/dev/ttySTM32",
    )
    app = create_app(config=cfg, engine=_make_engine())
    with TestClient(app) as client:
        resp = client.get("/api/system/metrics")
        assert resp.status_code == 200
        data = resp.json()
        assert data["stm32_port"] == "/dev/ttySTM32"
        if not sys.platform.startswith("linux"):
            assert data["available"] is False
            assert data["stm32_detected"] is False
        else:
            assert data["available"] is True
            assert data["mem_total_mb"] > 0


def test_udp_discovery_responder(tmp_path: Path) -> None:
    cfg = AppConfig(
        db_path=str(tmp_path / "udp.db"),
        node_ip="192.168.50.88",
        node_name="泰山派 3M-RK3576",
        http_port=8000,
        discovery_enabled=True,
        discovery_port=0,  # ephemeral port for hermetic test
    )
    app = create_app(config=cfg, engine=_make_engine())
    with TestClient(app) as client:
        health = client.get("/api/health").json()
        responder = app.state.discovery_responder
        assert responder is not None
        assert responder.bound_port is not None and responder.bound_port > 0

        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(2.0)
        try:
            # Malformed packet should be ignored cleanly
            sock.sendto(b"not-json", ("127.0.0.1", responder.bound_port))
            # Valid discovery probe
            probe = json.dumps({"type": "aigc_discover", "version": 1}).encode("utf-8")
            sock.sendto(probe, ("127.0.0.1", responder.bound_port))
            raw, _addr = sock.recvfrom(4096)
            reply = json.loads(raw.decode("utf-8"))
        finally:
            sock.close()

        assert reply["type"] == "aigc_node"
        assert reply["version"] == 1
        assert reply["node_id"] == health["node_id"]
        assert reply["node_name"] == "泰山派 3M-RK3576"
        assert reply["http_port"] == 8000
        assert reply["node_ip"] == "192.168.50.88"
        assert reply["engine_state"] == "ready"
        assert reply["display_connected"] is False
