"""
tests/test_hung_process.py
--------------------------
Unit tests for HungProcessWatcher.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tachyonpulse.dump.hung_process import HungProcessWatcher


# ---------------------------------------------------------------------------
# Constructor validation
# ---------------------------------------------------------------------------

class TestHungProcessWatcherValidation:
    def test_invalid_url_raises(self):
        with pytest.raises(ValueError, match="http://"):
            HungProcessWatcher(health_url="ftp://evil.com", pid=1)

    def test_file_url_raises(self):
        with pytest.raises(ValueError):
            HungProcessWatcher(health_url="file:///etc/passwd", pid=1)

    def test_pid_zero_raises(self):
        with pytest.raises(ValueError, match="PID"):
            HungProcessWatcher(health_url="http://localhost/health", pid=0)

    def test_pid_negative_raises(self):
        with pytest.raises(ValueError):
            HungProcessWatcher(health_url="http://localhost/health", pid=-1)

    def test_valid_construction(self, tmp_path):
        w = HungProcessWatcher(
            health_url="http://localhost:8000/health",
            pid=1,
            dump_dir=tmp_path,
        )
        assert w.pid == 1
        assert w.health_url == "http://localhost:8000/health"

    def test_interval_clamped(self):
        w = HungProcessWatcher("http://localhost/h", pid=1, interval=0.0)
        assert w.interval == 0.5

        w2 = HungProcessWatcher("http://localhost/h", pid=1, interval=99999)
        assert w2.interval == 300.0


# ---------------------------------------------------------------------------
# Health check logic
# ---------------------------------------------------------------------------

class TestHealthCheck:
    def test_200_returns_true(self, tmp_path):
        w = HungProcessWatcher("http://localhost/h", pid=1, dump_dir=tmp_path)

        mock_resp = MagicMock()
        mock_resp.is_success = True
        with patch("httpx.get", return_value=mock_resp):
            assert w._check_health() is True

    def test_500_returns_false(self, tmp_path):
        w = HungProcessWatcher("http://localhost/h", pid=1, dump_dir=tmp_path)

        mock_resp = MagicMock()
        mock_resp.is_success = False
        with patch("httpx.get", return_value=mock_resp):
            assert w._check_health() is False

    def test_connection_error_returns_false(self, tmp_path):
        import httpx as _httpx

        w = HungProcessWatcher("http://localhost/h", pid=1, dump_dir=tmp_path)
        with patch("httpx.get", side_effect=_httpx.ConnectError("refused")):
            assert w._check_health() is False


# ---------------------------------------------------------------------------
# Dump file writing
# ---------------------------------------------------------------------------

class TestDumpWriting:
    def test_dump_creates_txt_and_json(self, tmp_path, target_pid):
        w = HungProcessWatcher(
            health_url="http://localhost:18000/health",
            pid=target_pid,
            dump_dir=tmp_path,
            hz=20,
            sample_secs=0.3,
        )
        w._write_dump()

        txt_files = list(tmp_path.glob("dump_*_hung.txt"))
        json_files = list(tmp_path.glob("dump_*_hung.json"))
        assert len(txt_files) == 1
        assert len(json_files) == 1

    def test_json_dump_has_expected_keys(self, tmp_path, target_pid):
        w = HungProcessWatcher(
            health_url="http://localhost:18000/health",
            pid=target_pid,
            dump_dir=tmp_path,
            hz=20,
            sample_secs=0.3,
        )
        w._write_dump()

        json_file = list(tmp_path.glob("dump_*_hung.json"))[0]
        data = json.loads(json_file.read_text())
        assert data["pid"] == target_pid
        assert "timestamp" in data
        assert "total_samples" in data
        assert "rss_kb" in data

    def test_path_traversal_rejected(self, tmp_path):
        w = HungProcessWatcher("http://localhost/h", pid=1, dump_dir=tmp_path)
        with pytest.raises(ValueError, match="escape"):
            w._safe_dump_path("../../etc/passwd")


# ---------------------------------------------------------------------------
# Integration: watcher loop with live target
# ---------------------------------------------------------------------------

class TestWatcherLoop:
    def test_recovers_on_healthy_check(self, tmp_path, target_process):
        """Watcher should NOT dump when the target is healthy."""
        pid = target_process.pid
        w = HungProcessWatcher(
            health_url="http://127.0.0.1:18000/health",
            pid=pid,
            interval=0.5,
            timeout=1.0,
            max_failures=3,
            max_dumps=1,
            dump_dir=tmp_path,
        )

        # Run the watcher for 1.5 s — target is healthy, no dump expected
        t = threading.Thread(target=w.run, daemon=True)
        t.start()
        time.sleep(1.5)
        w.stop()
        t.join(timeout=3)

        assert w._dumps_written == 0, "No dump expected when target is healthy"

    def test_dump_triggered_on_fake_timeout(self, tmp_path, target_pid):
        """Simulate failures by patching _check_health to always return False."""
        w = HungProcessWatcher(
            health_url="http://127.0.0.1:18000/health",
            pid=target_pid,
            interval=0.2,
            max_failures=2,
            max_dumps=1,
            dump_dir=tmp_path,
            hz=20,
            sample_secs=0.3,
        )

        with patch.object(w, "_check_health", return_value=False):
            t = threading.Thread(target=w.run, daemon=True)
            t.start()
            t.join(timeout=5)

        assert w._dumps_written == 1
        assert len(list(tmp_path.glob("dump_*_hung.txt"))) == 1
