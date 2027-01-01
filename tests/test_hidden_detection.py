"""
End-to-end proof for hidden event-loop blocker detection.

The target app is never modified: a launcher imports the real app and serves it
while TachyonSampler captures Python frames and SignalSampler captures kernel
frames.  The two are correlated by thread id so the hidden synchronous
time.sleep() inside an async route is reported with its Python stack.
"""

from __future__ import annotations

import importlib.util
import os
import socket
import threading
import time
from pathlib import Path

import httpx
import pytest

from tachyonpulse.monitor.blocker import BlockerDetector, detect_blockers_correlated
from tachyonpulse.sampler.engine import RawFrame, SignalSampler, StackSample, TachyonSampler

REPO = Path(__file__).resolve().parents[1]
HIDDEN_APP = REPO / "benchmarks" / "detection" / "hidden_blocker_app.py"


def _load_hidden_app():
    spec = importlib.util.spec_from_file_location("hidden_blocker_app_under_test", HIDDEN_APP)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _sample(frames: list[str], tid: int, timestamp: float) -> StackSample:
    return StackSample(
        pid=1,
        tid=tid,
        timestamp=timestamp,
        frames=[RawFrame("test.py", index, name) for index, name in enumerate(frames)],
    )


class TestCorrelatedSleepDetection:
    def test_correlates_kernel_nanosleep_with_hidden_async_stack(self):
        python = _sample(
            [
                "run_forever",
                "_run_once",
                "_process_events",
                "hidden_blocker",
                "perform_operation",
            ],
            tid=42,
            timestamp=1000.0,
        )
        kernel = _sample(
            ["hrtimer_nanosleep", "do_nanosleep", "schedule"],
            tid=42,
            timestamp=1000.05,
        )

        alerts = detect_blockers_correlated([python], [kernel], min_samples=1)

        assert alerts
        alert = alerts[0]
        assert alert.blocker_type == "sync_sleep"
        assert "hidden_blocker" in alert.stack_sample
        assert "perform_operation" in alert.stack_sample
        assert "time.sleep" in alert.stack_sample

    def test_no_false_positive_without_kernel_sleep(self):
        python = _sample(
            ["run_forever", "_run_once", "hidden_blocker", "perform_operation"],
            tid=7,
            timestamp=2000.0,
        )
        kernel = _sample(["ep_poll", "ep_wait"], tid=7, timestamp=2000.05)

        assert detect_blockers_correlated([python], [kernel], min_samples=1) == []

    def test_event_loop_idle_does_not_hide_deeper_blocker(self):
        detector = BlockerDetector(min_samples_for_alert=1)
        sample = _sample(
            [
                "run_forever",
                "_run_once",
                "_process_events",
                "hidden_blocker",
                "perform_operation",
                "time.sleep",
            ],
            tid=9,
            timestamp=3000.0,
        )

        alerts = detector.detect_in_sample(sample)

        assert len(alerts) == 1
        assert alerts[0].blocker_type == "sync_sleep"
        assert alerts[0].top_frame == "time.sleep"


def test_hidden_async_sleep_detected_end_to_end():
    uvicorn = pytest.importorskip("uvicorn")
    app_module = _load_hidden_app()
    port = _free_port()

    sampler = TachyonSampler(hz=200)
    sampler.start()
    kernel_sampler = SignalSampler(os.getpid(), hz=200)
    stop_kernel = threading.Event()
    kernel_samples: list[StackSample] = []

    def poll_kernel():
        while not stop_kernel.is_set():
            kernel_samples.extend(kernel_sampler.sample_once())
            time.sleep(kernel_sampler.interval)

    kernel_thread = threading.Thread(target=poll_kernel, daemon=True)
    kernel_thread.start()

    server = uvicorn.Server(
        uvicorn.Config(
            app_module.app,
            host="127.0.0.1",
            port=port,
            log_level="warning",
        )
    )
    server_thread = threading.Thread(target=server.run, daemon=True)
    server_thread.start()

    try:
        for _ in range(100):
            try:
                httpx.get(f"http://127.0.0.1:{port}/normal", timeout=1).raise_for_status()
                break
            except Exception:
                time.sleep(0.05)
        else:
            pytest.fail("hidden app did not start")

        time.sleep(0.5)
        stop_hit = threading.Event()
        counts = {"hidden": 0, "normal": 0}
        lock = threading.Lock()

        def hit(path: str, key: str, limit: int) -> None:
            client = httpx.Client(timeout=5)
            index = 0
            while not stop_hit.is_set() and index < limit:
                try:
                    response = client.get(f"http://127.0.0.1:{port}{path}", timeout=5)
                    if response.status_code == 200:
                        with lock:
                            counts[key] += 1
                except Exception:
                    pass
                index += 1
            client.close()

        writers = [
            threading.Thread(target=hit, args=("/hidden-blocker", "hidden", 400))
            for _ in range(8)
        ]
        writers += [
            threading.Thread(target=hit, args=("/normal", "normal", 400))
            for _ in range(4)
        ]
        for thread in writers:
            thread.start()
        time.sleep(4.0)
        stop_hit.set()
        for thread in writers:
            thread.join(timeout=10)

        time.sleep(0.5)
        python_samples = sampler.drain()
        stop_kernel.set()
        kernel_thread.join(timeout=3)

        alerts = detect_blockers_correlated(python_samples, kernel_samples, min_samples=1)
        matching = [
            alert
            for alert in alerts
            if "hidden_blocker" in alert.stack_sample
            or "perform_operation" in alert.stack_sample
        ]
        assert matching, (
            "hidden blocker was not detected; "
            f"alerts={[a.blocker_type for a in alerts]}, "
            f"python_samples={len(python_samples)}, "
            f"kernel_samples={len(kernel_samples)}, counts={counts}"
        )
        alert = matching[0]
        assert alert.blocker_type == "sync_sleep"
        assert "time.sleep" in alert.stack_sample or "nanosleep" in alert.stack_sample
    finally:
        stop_kernel.set()
        kernel_thread.join(timeout=3)
        server.should_exit = True
        sampler.stop()