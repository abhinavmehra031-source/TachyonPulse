"""
tests/test_overhead.py
----------------------
Overhead audit — proves TachyonSampler adds < 2% throughput degradation.

Methodology:
  1. Warm up the interpreter (bytecode, CPU turbo) with an unmeasured pass of
     the tight loop, with and without the sampler.
  2. Run ``TRIALS`` paired trials. In each trial the tight loop runs without
     the sampler, then with ``TachyonSampler`` at 100 Hz (the CLI default),
     then without again; the two unprofiled runs bracket the profiled run,
     which corrects for CPU frequency drift and background load between
     trials instead of assuming a single static baseline.
  3. Per-trial degradation = (mean(baseline_before, baseline_after) - profiled)
     / mean(baseline_before, baseline_after).
  4. Assert the median (typical) degradation stays under ``OVERHEAD_LIMIT``
     and at most two trials exceed it. Isolated high trials are background
     load on shared VMs; the median still catches a systematic regression.
"""

from __future__ import annotations

import statistics
import subprocess
import sys
import threading
import time

from tachyonpulse.sampler.engine import SignalSampler, TachyonSampler

BENCH_SECS = 1.5
TRIALS = 9
OVERHEAD_LIMIT = 0.02   # 2 % typical overhead

_BUSY_LOOP = (
    "import sys, time\n"
    "duration = float(sys.argv[1])\n"
    "count = 0\n"
    "end = time.monotonic() + duration\n"
    "while time.monotonic() < end:\n"
    "    x = count * 1.0000001 + 0.5\n"
    "    count += 1\n"
    "print(count)\n"
)


def _tight_loop(duration: float) -> int:
    """Pure-Python arithmetic loop. Returns iteration count."""
    count = 0
    deadline = time.monotonic() + duration
    while time.monotonic() < deadline:
        # Mix of operations to prevent constant-folding
        x = count * 1.0000001 + 0.5
        count += 1
    return count


def _report_and_check(name: str, degradations: list[float]) -> None:
    median = statistics.median(degradations)
    over_limit = sum(d >= OVERHEAD_LIMIT for d in degradations)
    print(
        f"\n  trials        : {TRIALS} x {BENCH_SECS}s"
        f"\n  degradation   : {[f'{d * 100:.2f}%' for d in degradations]}"
        f"\n  median        : {median * 100:.2f}%  (limit {OVERHEAD_LIMIT * 100}%)"
        f"\n  trials over   : {over_limit}/{TRIALS}"
    )
    assert median < OVERHEAD_LIMIT, (
        f"{name} overhead {median * 100:.2f}% exceeds "
        f"{OVERHEAD_LIMIT * 100}% limit"
    )
    assert over_limit <= 2, (
        f"{over_limit} of {TRIALS} trials exceed {OVERHEAD_LIMIT * 100:.0f}% "
        f"(median {median * 100:.2f}%); expected at most 2 background-load outliers"
    )


def test_tachyon_sampler_overhead_under_2_percent():
    # --- warmup: settle interpreter and CPU before measuring ---
    _tight_loop(0.5)
    with TachyonSampler(hz=100):
        _tight_loop(0.5)

    degradations: list[float] = []
    for _ in range(TRIALS):
        # --- baseline (no sampler) ---
        baseline_before = _tight_loop(BENCH_SECS)

        # --- profiled (sampler active at the default 100 Hz) ---
        with TachyonSampler(hz=100):
            profiled = _tight_loop(BENCH_SECS)

        # --- baseline again — brackets the profiled run ---
        baseline_after = _tight_loop(BENCH_SECS)
        baseline = (baseline_before + baseline_after) / 2

        degradations.append((baseline - profiled) / baseline)

    _report_and_check("TachyonSampler", degradations)


def _run_busy_target(hz: int | None, duration: float) -> int:
    """Run a CPU-bound loop in a child process and return its iteration count.

    The sampler thread lives in this (test) process and attaches to the child,
    which matches external attachment: the sampler must not slow the target.
    """
    proc = subprocess.Popen(
        [sys.executable, "-c", _BUSY_LOOP, str(duration)],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
    )
    thread = None
    stop = threading.Event()
    sampler = SignalSampler(pid=proc.pid, hz=hz) if hz else None
    if sampler is not None:
        def _background_sample():
            while not stop.is_set():
                sampler.sample_once()
                time.sleep(sampler.interval)

        thread = threading.Thread(target=_background_sample, daemon=True)
        thread.start()
    try:
        out, _ = proc.communicate(timeout=duration + 10)
        return int(out.strip())
    finally:
        if thread is not None:
            stop.set()
            thread.join(timeout=2)


def test_signal_sampler_overhead_under_2_percent():
    """SignalSampler reads /proc in a background thread without slowing the target.

    The sampled workload runs in a child process, so the measurement reflects
    the target, not the sampler process's own GIL.
    """
    # Warm up the child interpreter and the sampler path.
    _run_busy_target(None, 0.5)
    _run_busy_target(100, 0.5)

    degradations: list[float] = []
    for _ in range(TRIALS):
        baseline_before = _run_busy_target(None, BENCH_SECS)
        profiled = _run_busy_target(100, BENCH_SECS)
        baseline_after = _run_busy_target(None, BENCH_SECS)
        baseline = (baseline_before + baseline_after) / 2
        degradations.append((baseline - profiled) / baseline)

    _report_and_check("SignalSampler", degradations)
