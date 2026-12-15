"""
tests/conftest.py
-----------------
Shared pytest fixtures for TachyonPulse test suite.
"""

from __future__ import annotations

import subprocess
import sys
import time
import os
import signal

import pytest
import httpx


# ---------------------------------------------------------------------------
# Live target-app process
# ---------------------------------------------------------------------------

@pytest.fixture(scope="session")
def target_process():
    """
    Spin up the chaos FastAPI target on port 18000 for the test session.
    Yields the subprocess.Popen object (with .pid attribute).
    """
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "target_app.app:app",
         "--port", "18000", "--log-level", "error"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    # Wait until the server is accepting connections (max 10 s)
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            httpx.get("http://127.0.0.1:18000/health", timeout=1).raise_for_status()
            break
        except Exception:
            time.sleep(0.2)
    else:
        proc.kill()
        pytest.fail("target_app failed to start within 10 s")

    yield proc

    proc.send_signal(signal.SIGTERM)
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()


@pytest.fixture(scope="session")
def target_pid(target_process) -> int:
    return target_process.pid


# ---------------------------------------------------------------------------
# Sampler fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def signal_sampler(target_pid):
    from tachyonpulse.sampler.engine import SignalSampler
    return SignalSampler(pid=target_pid, hz=50)


@pytest.fixture()
def mem_sampler(target_pid):
    from tachyonpulse.sampler.engine import ProcMemSampler
    return ProcMemSampler(pid=target_pid)


@pytest.fixture()
def tachyon_sampler():
    from tachyonpulse.sampler.engine import TachyonSampler
    return TachyonSampler(hz=200)
