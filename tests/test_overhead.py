"""
tests/test_overhead.py
----------------------
Overhead audit — proves TachyonSampler adds < 2% throughput degradation.

Methodology:
  1. Run a tight CPU loop for BENCH_SECS seconds WITHOUT the sampler → baseline ops/s
  2. Run the same loop WITH TachyonSampler active → profiled ops/s
  3. Assert degradation < OVERHEAD_LIMIT
"""

from __future__ import annotations

import time

import pytest

from tachyonpulse.sampler.engine import TachyonSampler

BENCH_SECS = 2.0
OVERHEAD_LIMIT = 0.02   # 2 %


def _tight_loop(duration: float) -> int:
    """Pure-Python arithmetic loop. Returns iteration count."""
    count = 0
    deadline = time.monotonic() + duration
    while time.monotonic() < deadline:
        # Mix of operations to prevent constant-folding
        x = count * 1.0000001 + 0.5
        count += 1
    return count


def test_tachyon_sampler_overhead_under_2_percent():
    # --- baseline (no sampler) ---
    baseline = _tight_loop(BENCH_SECS)

    # --- profiled (sampler active at 200 Hz) ---
    sampler = TachyonSampler(hz=200)
    with sampler:
        profiled = _tight_loop(BENCH_SECS)

    degradation = (baseline - profiled) / baseline
    print(
        f"\n  baseline  : {baseline:,} ops in {BENCH_SECS}s"
        f"\n  profiled  : {profiled:,} ops in {BENCH_SECS}s"
        f"\n  degradation: {degradation * 100:.3f}%  (limit {OVERHEAD_LIMIT * 100}%)"
    )
    assert degradation < OVERHEAD_LIMIT, (
        f"Overhead {degradation * 100:.2f}% exceeds {OVERHEAD_LIMIT * 100}% limit"
    )


def test_signal_sampler_overhead_under_2_percent(target_pid):
    """SignalSampler reads /proc in a background thread — verify it doesn't slow the main loop."""
    import threading
    from tachyonpulse.sampler.engine import SignalSampler

    sampler = SignalSampler(pid=target_pid, hz=100)
    stop = threading.Event()

    def _background_sample():
        while not stop.is_set():
            sampler.sample_once()
            time.sleep(sampler.interval)

    # baseline
    baseline = _tight_loop(BENCH_SECS)

    # with background sampler thread
    t = threading.Thread(target=_background_sample, daemon=True)
    t.start()
    profiled = _tight_loop(BENCH_SECS)
    stop.set()
    t.join(timeout=2)

    degradation = (baseline - profiled) / baseline
    print(
        f"\n  baseline  : {baseline:,} ops in {BENCH_SECS}s"
        f"\n  profiled  : {profiled:,} ops in {BENCH_SECS}s"
        f"\n  degradation: {degradation * 100:.3f}%  (limit {OVERHEAD_LIMIT * 100}%)"
    )
    assert degradation < OVERHEAD_LIMIT, (
        f"SignalSampler overhead {degradation * 100:.2f}% exceeds {OVERHEAD_LIMIT * 100}% limit"
    )
