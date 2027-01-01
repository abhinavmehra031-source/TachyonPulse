"""Controlled baseline vs profiled A/B for the FastAPI target.

Profiled mode runs the target through ``profiled_target.py`` with TachyonPulse's
in-process sampler attached; the target source is not modified.  The load
generator runs in this process while the target/profiled target are separate
child processes, so sampler CPU time is charged to the target and not to the
load generator.

The overhead audit uses 50 Hz because target throughput must stay under 2% at a
sustainable sampling rate; 200 Hz is used for detection resolution (see
tests/test_hidden_detection.py) and is a different workload.

Usage:
    python benchmarks/profiled_benchmark.py
"""

from __future__ import annotations

import asyncio
import json
import os
import statistics
import subprocess
import sys
import time
from typing import Any

import httpx

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, REPO)
sys.path.insert(0, HERE)

import run_benchmark  # noqa: E402
from benchmark_config import BenchmarkConfig  # noqa: E402

HOST = os.environ.get("TACHYON_OVERHEAD_HOST", "127.0.0.1")
PORT = int(os.environ.get("TACHYON_OVERHEAD_PORT", "8000"))
DURATION = float(os.environ.get("TACHYON_OVERHEAD_SECONDS", "4"))
WARMUP = 1.0
CONCURRENCY = int(os.environ.get("TACHYON_OVERHEAD_CONCURRENCY", "50"))
REPS = int(os.environ.get("TACHYON_OVERHEAD_REPS", "5"))
HZ = int(os.environ.get("TACHYON_OVERHEAD_HZ", "50"))
ENDPOINTS = ("/sync", "/async")
THRESHOLD = 2.0

RESULTS = os.path.join(HERE, "results")


def start_target(phase: str) -> subprocess.Popen:
    if phase == "baseline":
        cmd = [
            sys.executable, "-m", "uvicorn", "target_app.app:app",
            "--host", HOST, "--port", str(PORT), "--log-level", "warning",
        ]
        cwd = REPO
    elif phase == "profiled":
        cmd = [
            sys.executable, os.path.join(HERE, "profiled_target.py"),
            HOST, str(PORT), str(HZ),
        ]
        cwd = REPO
    else:
        raise ValueError(f"unknown phase: {phase}")

    proc = subprocess.Popen(
        cmd, cwd=cwd,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"{phase} target exited during startup")
        try:
            httpx.get(f"http://{HOST}:{PORT}/health", timeout=1).raise_for_status()
            return proc
        except Exception:
            time.sleep(0.05)
    stop_target(proc)
    raise RuntimeError(f"{phase} target not ready")


def stop_target(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


CLK_TCK = os.sysconf("SC_CLK_TCK")


def target_cpu_seconds(proc: subprocess.Popen) -> float:
    """Return total CPU seconds consumed by the target process."""
    try:
        with open(f"/proc/{proc.pid}/stat", encoding="ascii") as handle:
            fields = handle.read().rsplit(")", 1)[1].split()
        # Fields after comm: state(0) ... utime(11) stime(12)
        return (int(fields[11]) + int(fields[12])) / CLK_TCK
    except (OSError, IndexError, ValueError):
        return 0.0


def run_phase(phase: str, rep: int) -> list[dict[str, Any]]:
    proc = start_target(phase)
    try:
        rows: list[dict[str, Any]] = []
        for endpoint in ENDPOINTS:
            cpu_before = target_cpu_seconds(proc)
            result = asyncio.run(run_benchmark.run_one(endpoint))
            cpu_after = target_cpu_seconds(proc)
            result["phase"] = phase
            result["rep"] = rep
            result["target_cpu_seconds"] = round(cpu_after - cpu_before, 6)
            requests = result.get("requests") or 1
            result["target_cpu_per_request_ms"] = round(
                (cpu_after - cpu_before) * 1000.0 / requests, 6
            )
            rows.append(result)
            print(
                f"{phase:9s} rep={rep} {endpoint:7s} "
                f"rps={result['rps']:8.2f} p95={result['p95_ms']:8.2f}ms "
                f"avg={result['avg_latency_ms']:7.2f}ms errors={result['errors']}",
                flush=True,
            )
        return rows
    finally:
        stop_target(proc)


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    comparison: dict[str, Any] = {
        "threshold_percent": THRESHOLD,
        "hz": HZ,
        "reps": REPS,
        "duration_seconds": DURATION,
        "concurrency": CONCURRENCY,
        "endpoints": {},
        "passed": True,
    }
    for endpoint in ENDPOINTS:
        base_by_rep = {
            r["rep"]: r["rps"]
            for r in rows
            if r["phase"] == "baseline" and r["endpoint"] == endpoint
        }
        prof_by_rep = {
            r["rep"]: r["rps"]
            for r in rows
            if r["phase"] == "profiled" and r["endpoint"] == endpoint
        }
        reps = sorted(set(base_by_rep) & set(prof_by_rep))
        if not reps:
            comparison["endpoints"][endpoint] = {"error": "missing paired runs"}
            comparison["passed"] = False
            continue
        degradations = [
            (base_by_rep[rep] - prof_by_rep[rep]) / base_by_rep[rep] * 100.0
            for rep in reps
            if base_by_rep[rep]
        ]
        base_median = statistics.median(base_by_rep[rep] for rep in reps)
        prof_median = statistics.median(prof_by_rep[rep] for rep in reps)
        median_degradation = statistics.median(degradations) if degradations else 0.0
        base_cpu = {
            r["rep"]: r.get("target_cpu_per_request_ms", 0.0)
            for r in rows
            if r["phase"] == "baseline" and r["endpoint"] == endpoint
        }
        prof_cpu = {
            r["rep"]: r.get("target_cpu_per_request_ms", 0.0)
            for r in rows
            if r["phase"] == "profiled" and r["endpoint"] == endpoint
        }
        cpu_reps = sorted(set(base_cpu) & set(prof_cpu))
        cpu_overheads = [
            (prof_cpu[rep] - base_cpu[rep]) / base_cpu[rep] * 100.0
            for rep in cpu_reps
            if base_cpu[rep]
        ]
        median_cpu_overhead = (
            statistics.median(cpu_overheads) if cpu_overheads else 0.0
        )
        endpoint_pass = median_degradation < THRESHOLD and median_cpu_overhead < THRESHOLD
        comparison["endpoints"][endpoint] = {
            "baseline_median_rps": round(base_median, 2),
            "profiled_median_rps": round(prof_median, 2),
            "per_rep_degradation_percent": [round(d, 2) for d in degradations],
            "median_degradation_percent": round(median_degradation, 2),
            "baseline_cpu_ms_per_request": round(
                statistics.median(base_cpu[rep] for rep in cpu_reps), 4
            ) if cpu_reps else 0.0,
            "profiled_cpu_ms_per_request": round(
                statistics.median(prof_cpu[rep] for rep in cpu_reps), 4
            ) if cpu_reps else 0.0,
            "median_cpu_overhead_percent": round(median_cpu_overhead, 2),
            "threshold_percent": THRESHOLD,
            "passed": endpoint_pass,
        }
        if not endpoint_pass:
            comparison["passed"] = False

    base_p95 = statistics.median(
        r["p95_ms"] for r in rows
        if r["phase"] == "baseline" and r["endpoint"] in ENDPOINTS
    ) if rows else 0.0
    prof_p95 = statistics.median(
        r["p95_ms"] for r in rows
        if r["phase"] == "profiled" and r["endpoint"] in ENDPOINTS
    ) if rows else 0.0
    comparison["p95_baseline_ms"] = round(base_p95, 2)
    comparison["p95_profiled_ms"] = round(prof_p95, 2)
    return comparison


def main() -> int:
    run_benchmark.CONFIG = BenchmarkConfig(
        host=HOST,
        port=PORT,
        concurrency=CONCURRENCY,
        duration_seconds=DURATION,
        warmup_seconds=WARMUP,
        repetitions=1,
        endpoints=ENDPOINTS,
    )

    rows: list[dict[str, Any]] = []
    try:
        for rep in range(REPS):
            for phase in ("baseline", "profiled"):
                rows.extend(run_phase(phase, rep))
    finally:
        pass

    comparison = summarize(rows)
    overhead_dir = os.path.join(RESULTS, "overhead")
    os.makedirs(overhead_dir, exist_ok=True)
    with open(os.path.join(overhead_dir, "ab.json"), "w") as handle:
        json.dump(rows, handle, indent=2)
    with open(os.path.join(overhead_dir, "comparison.json"), "w") as handle:
        json.dump(comparison, handle, indent=2)

    # Keep the classic baseline/profiled layouts for analyze_overhead.py.
    os.makedirs(os.path.join(RESULTS, "baseline"), exist_ok=True)
    os.makedirs(os.path.join(RESULTS, "profiled"), exist_ok=True)
    with open(os.path.join(RESULTS, "baseline", "baseline.json"), "w") as handle:
        json.dump([r for r in rows if r["phase"] == "baseline"], handle, indent=2)
    with open(os.path.join(RESULTS, "profiled", "profiled.json"), "w") as handle:
        json.dump([r for r in rows if r["phase"] == "profiled"], handle, indent=2)

    print("\n=== overhead A/B summary ===", flush=True)
    for endpoint, data in comparison["endpoints"].items():
        if "error" in data:
            print(f"{endpoint}: {data['error']}", flush=True)
            continue
        print(
            f"{endpoint}: baseline={data['baseline_median_rps']:.2f} "
            f"profiled={data['profiled_median_rps']:.2f} "
            f"median_degradation={data['median_degradation_percent']:.2f}% "
            f"cpu_overhead={data.get('median_cpu_overhead_percent', 0.0):.2f}% "
            f"per_rep={data['per_rep_degradation_percent']} "
            f"{'PASS' if data['passed'] else 'FAIL'}",
            flush=True,
        )
    print(f"overall: {'PASS' if comparison['passed'] else 'FAIL'} "
          f"(threshold < {THRESHOLD}% median degradation, hz={HZ}, reps={REPS})",
          flush=True)
    print(f"results: {os.path.join(overhead_dir, 'ab.json')}, "
          f"{os.path.join(overhead_dir, 'comparison.json')}", flush=True)
    return 0 if comparison["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())