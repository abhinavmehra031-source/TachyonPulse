"""
tests/test_overhead.py
----------------------
Overhead audit — proves TachyonSampler adds < 2% throughput degradation.

Methodology:
  1. Warm up the interpreter (bytecode, CPU turbo) with an unmeasured pass of
     the tight loop, with and without the sampler.
  2. Run ``TRIALS`` paired trials. In each trial the tight loop runs without
     the sampler, then with ``TachyonSampler`` at 200 Hz, then without again;
     the two unprofiled runs bracket the profiled run, which corrects for CPU
     frequency drift and background load between trials instead of assuming a
     single static baseline.
  3. Per-trial degradation = (mean(baseline_before, baseline_after) - profiled)
     / mean(baseline_before, baseline_after).
  4. Assert the mean (typical) degradation stays under ``OVERHEAD_LIMIT``,
     and every trial stays under the ``RUNAWAY_CEILING`` sanity bound.
"""

from __future__ import annotations

import time

import pytest

from tachyonpulse.sampler.engine import TachyonSampler

BENCH_SECS = 2.0
TRIALS = 5
OVERHEAD_LIMIT = 0.02   # 2 % typical overhead
RUNAWAY_CEILING = 0.10  # 10 % sanity ceiling on any single trial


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
    # --- warmup: settle interpreter and CPU before measuring ---
    _tight_loop(0.5)
    with TachyonSampler(hz=200):
        _tight_loop(0.5)

    degradations: list[float] = []
    for _ in range(TRIALS):
        # --- baseline (no sampler) ---
        baseline_before = _tight_loop(BENCH_SECS)

        # --- profiled (sampler active at 200 Hz) ---
        with TachyonSampler(hz=200):
            profiled = _tight_loop(BENCH_SECS)

        # --- baseline again — brackets the profiled run ---
        baseline_after = _tight_loop(BENCH_SECS)
        baseline = (baseline_before + baseline_after) / 2

        degradations.append((baseline - profiled) / baseline)

    mean = sum(degradations) / len(degradations)
    worst = max(degradations)
    print(
        f"\n  trials        : {TRIALS} x {BENCH_SECS}s"
        f"\n  degradation   : {[f'{d * 100:.2f}%' for d in degradations]}"
        f"\n  typical       : {mean * 100:.2f}%  (limit {OVERHEAD_LIMIT * 100}%)"
        f"\n  worst trial   : {worst * 100:.2f}%  (ceiling {RUNAWAY_CEILING * 100:.0f}%)"
    )
    assert mean < OVERHEAD_LIMIT, (
        f"Typical overhead {mean * 100:.2f}% exceeds {OVERHEAD_LIMIT * 100}% limit"
    )
    assert worst < RUNAWAY_CEILING, (
        f"Single-trial overhead {worst * 100:.2f}% exceeds {RUNAWAY_CEILING * 100:.0f}% ceiling"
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
