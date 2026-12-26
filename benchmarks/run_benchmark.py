"""HTTP load generator for benchmarking TachyonPulse targets.

Runs concurrent async requests against a target endpoint and reports
throughput and latency percentiles. Intended to be run against a live
target app (e.g. ``benchmarks/target_app.py``) so the profiler can be
measured under load.
"""

from __future__ import annotations

import asyncio
import sys
import time
from typing import Any

import httpx

try:  # Prefer package-relative import when run as part of the benchmarks package.
    from .benchmark_config import CONFIG
except ImportError:  # Fallback when executed as a standalone script.
    from benchmark_config import CONFIG  # type: ignore[no-redef]


async def run_one(endpoint: str) -> dict[str, Any]:
    """Benchmark a single endpoint for ``CONFIG.duration_seconds``.

    Returns a dict with request count, rps, avg/p95/p99 latency (ms), and
    error count. All timing uses ``time.perf_counter`` for monotonic,
    high-resolution measurements.
    """
    url = f"http://{CONFIG.host}:{CONFIG.port}{endpoint}"
    timeout = httpx.Timeout(10.0, connect=5.0)

    async with httpx.AsyncClient(timeout=timeout) as client:
        # ---- warmup -------------------------------------------------------
        warm_end = time.monotonic() + CONFIG.warmup_seconds
        while time.monotonic() < warm_end:
            try:
                await client.get(url)
            except Exception:
                pass

        # ---- measured phase ----------------------------------------------
        latencies: list[float] = []
        errors = 0
        count = 0
        end = time.monotonic() + CONFIG.duration_seconds
        sem = asyncio.Semaphore(CONFIG.concurrency)

        async def worker() -> None:
            nonlocal errors, count
            while time.monotonic() < end:
                async with sem:
                    t0 = time.perf_counter()
                    try:
                        r = await client.get(url)
                        if r.status_code >= 400:
                            errors += 1
                    except Exception:
                        errors += 1
                    latencies.append((time.perf_counter() - t0) * 1000.0)
                    count += 1

        tasks = [asyncio.create_task(worker()) for _ in range(CONFIG.concurrency)]
        await asyncio.gather(*tasks)

    latencies.sort()
    n = len(latencies)

    def pct(p: float) -> float:
        if n == 0:
            return 0.0
        idx = min(max(int(n * p / 100.0), 0), n - 1)
        return latencies[idx]

    rps = count / CONFIG.duration_seconds if CONFIG.duration_seconds > 0 else 0.0

    return {
        "endpoint": endpoint,
        "requests": count,
        "rps": round(rps, 2),
        "avg_latency_ms": round(sum(latencies) / n, 3) if n else 0.0,
        "p95_ms": round(pct(95), 3),
        "p99_ms": round(pct(99), 3),
        "errors": errors,
    }


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    endpoint = argv[0] if argv else "/sync"
    result = asyncio.run(run_one(endpoint))
    print(__import__("json").dumps(result, indent=2))
    return 0 if result["errors"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())