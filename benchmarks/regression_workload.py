"""
benchmarks/regression_workload.py
---------------------------------
Controlled workload containing a known CPU-intensive regression.

A single hot function ``hot_target`` is sampled in two phases with
TachyonSampler (sys.monitoring).  Its work is controlled by the
``REGRESSION_MODE`` environment variable:

  * baseline phase  — REGRESSION_MODE=baseline (light work)
  * regressed phase — REGRESSION_MODE=regressed (~8x more work)

Both snapshots therefore contain ``hot_target`` as the leaf frame, but with
different self CPU time, simulating a CPU regression introduced between two
releases of the same function.

Running this script writes two snapshots (snap_a.json, snap_b.json) into
``benchmarks/`` and validates that ``hot_target`` is detected as REGRESSED.
Exit code is non-zero if validation fails.
"""

from __future__ import annotations

import json
import os
import sys
import time

# Allow running both as a script and as a module.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tachyonpulse.sampler.engine import TachyonSampler
from tachyonpulse.diff.regression_detector import (
    REGRESSED,
    RegressionDetector,
    detect_from_files,
)
from tachyonpulse.diff.diff_report import render_terminal_report

OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)))
SNAP_A = os.path.join(OUT_DIR, "snap_a.json")  # baseline
SNAP_B = os.path.join(OUT_DIR, "snap_b.json")  # regressed


# --------------------------------------------------------------------------- #
# Controlled workload functions
# --------------------------------------------------------------------------- #

def hot_target() -> int:
    """Same function name across releases; work amount regresses between them."""
    mode = os.environ.get("REGRESSION_MODE", "baseline")
    iterations = 200_000 if mode == "baseline" else 1_600_000
    total = 0
    for i in range(iterations):
        total += i * i
    return total


def driver(mode: str, seconds: float):
    """Run hot_target for ``seconds``; baseline duties it (~33% CPU),
    regressed runs it continuously (~100% CPU) to simulate a CPU regression."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        t0 = time.perf_counter()
        hot_target()
        elapsed = time.perf_counter() - t0
        if mode == "baseline":
            time.sleep(elapsed * 2.0)  # ~33 % duty cycle for baseline


def sample_phase(mode: str, seconds: float, output_path: str):
    """Sample the current process while running one phase, write samples JSON."""
    os.environ["REGRESSION_MODE"] = mode
    sampler = TachyonSampler(hz=200)
    with sampler:
        driver(mode, seconds)
        samples = sampler.drain()
    payload = [
        {
            "pid": s.pid,
            "tid": s.tid,
            "ts": s.timestamp,
            "frames": [
                {"file": f.filename, "line": f.lineno, "name": f.name}
                for f in s.frames
            ],
        }
        for s in samples
    ]
    with open(output_path, "w") as fh:
        json.dump(payload, fh)
    return len(samples)


def main() -> int:
    print("Sampling baseline phase (snap_a)…")
    n_a = sample_phase("baseline", 2.5, SNAP_A)
    print(f"  captured {n_a} samples -> {SNAP_A}")

    print("Sampling regressed phase (snap_b)…")
    n_b = sample_phase("regressed", 2.5, SNAP_B)
    print(f"  captured {n_b} samples -> {SNAP_B}")

    results = detect_from_files(SNAP_A, SNAP_B, threshold_percent=10.0)
    render_terminal_report(results, threshold_percent=10.0)

    regressed_names = {
        r.name for r in results if r.classification == REGRESSED
    }
    ok = "hot_target" in regressed_names
    print(
        f"\n{'PASS' if ok else 'FAIL'}: "
        f"hot_target detected as REGRESSED = {ok}"
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
