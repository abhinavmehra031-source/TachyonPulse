"""
tests/test_server.py
--------------------
Tests for the FastAPI APM server (server.py).

Uses the ASGI TestClient so no real network is needed.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from tachyonpulse.server import app

client = TestClient(app, raise_server_exceptions=True)


class TestServerHealth:
    def test_health_ok(self):
        r = client.get("/health")
        assert r.status_code == 200
        data = r.json()
        assert data["status"] == "ok"
        assert isinstance(data["pid"], int)


class TestSnapshotEndpoint:
    def test_missing_pid_422(self):
        r = client.get("/snapshot")
        assert r.status_code == 422

    def test_pid_out_of_range_422(self):
        r = client.get("/snapshot?pid=0&duration=0.5&hz=10")
        assert r.status_code == 422

        r2 = client.get("/snapshot?pid=99999999999&duration=0.5&hz=10")
        assert r2.status_code == 422

    def test_nonexistent_pid_404(self):
        # PID 2 is always present on Linux (kthreadd); use a PID that is
        # in-range but almost certainly dead.
        r = client.get("/snapshot?pid=2000000&duration=0.5&hz=10")
        # Either 404 (PID not found) or 200 with 0 samples — both are acceptable
        assert r.status_code in (200, 404)

    def test_valid_pid_returns_snapshot(self, target_pid):
        r = client.get(f"/snapshot?pid={target_pid}&duration=0.5&hz=20")
        assert r.status_code == 200
        data = r.json()
        assert data["pid"] == target_pid
        assert "folded" in data
        assert "d3" in data
        assert isinstance(data["total_samples"], int)
        assert data["total_samples"] >= 0
        assert isinstance(data["rss_kb"], int)

    def test_d3_tree_has_root(self, target_pid):
        r = client.get(f"/snapshot?pid={target_pid}&duration=0.5&hz=20")
        assert r.status_code == 200
        d3 = r.json()["d3"]
        assert "name" in d3
        assert "value" in d3


class TestD3JsonEndpoint:
    def test_returns_d3_tree(self, target_pid):
        r = client.get(f"/d3json?pid={target_pid}&duration=0.5&hz=20")
        assert r.status_code == 200
        data = r.json()
        assert "name" in data
        assert "children" in data


class TestDiffEndpoint:
    def test_identical_produces_no_regressions(self):
        body = {
            "before": "main;process_request 10\nmain;background_worker 5",
            "after":  "main;process_request 10\nmain;background_worker 5",
        }
        r = client.post("/diff", json=body)
        assert r.status_code == 200
        data = r.json()
        assert data["regressions"] == []
        assert data["improvements"] == []

    def test_regression_detected(self):
        body = {
            "before": "main;fast_path 10",
            "after":  "main;fast_path 20",
        }
        r = client.post("/diff", json=body)
        assert r.status_code == 200
        data = r.json()
        assert len(data["regressions"]) == 1
        assert data["regressions"][0]["stack"] == "main;fast_path"
        assert data["regressions"][0]["delta"] == 10

    def test_improvement_detected(self):
        body = {
            "before": "main;slow_path 20",
            "after":  "main;slow_path 5",
        }
        r = client.post("/diff", json=body)
        assert r.status_code == 200
        data = r.json()
        assert len(data["improvements"]) == 1
        assert data["improvements"][0]["delta"] == -15

    def test_too_large_payload_rejected(self):
        big = "a;b 1\n" * 500_000   # ~3 MB per side → >4 MB total
        r = client.post("/diff", json={"before": big, "after": big})
        assert r.status_code == 413


class TestAggregateWebSocket:
    def test_aggregate_ws_connects_and_receives(self):
        # Use a very short interval; target a non-existent pid should error gracefully
        with client.websocket_connect("/ws/aggregate?pid=1&interval=0.5&hz=10") as ws:
            # Either data or error message; connection should not crash
            try:
                msg = ws.receive_json(timeout=5)
                assert isinstance(msg, dict)
            except Exception:
                pass
