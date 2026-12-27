"""
target_app/app.py
-----------------
Chaos FastAPI target — deliberate blockers, leaks, and CPU spikes.
Run with:  uvicorn target_app.app:app --port 8000
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import time

from fastapi import FastAPI, Query
from fastapi.responses import JSONResponse

app = FastAPI(title="TachyonPulse Chaos Target")

# ---------------------------------------------------------------------------
# Intentional memory leak — grows unbounded on each /leak hit
# ---------------------------------------------------------------------------
_leak_store: list[bytes] = []


@app.get("/leak")
async def leak(size_kb: int = Query(default=64, le=512)) -> JSONResponse:
    """Allocate `size_kb` KB and never free it (capped at 512 KB per call)."""
    _leak_store.append(os.urandom(size_kb * 1024))
    return JSONResponse({"leaked_mb": round(sum(len(b) for b in _leak_store) / 1_048_576, 2)})


# ---------------------------------------------------------------------------
# CPU spike — pure-Python prime sieve, blocks the event loop
# ---------------------------------------------------------------------------

def _sieve(n: int) -> list[int]:
    sieve = bytearray([1]) * (n + 1)
    sieve[0] = sieve[1] = 0
    for i in range(2, int(math.isqrt(n)) + 1):
        if sieve[i]:
            sieve[i * i :: i] = bytearray(len(sieve[i * i :: i]))
    return [i for i, v in enumerate(sieve) if v]


@app.get("/cpu")
async def cpu_spike(n: int = Query(default=500_000, ge=1, le=5_000_000)) -> JSONResponse:
    """Block the event loop with a CPU-bound prime sieve up to `n`."""
    primes = _sieve(n)
    return JSONResponse({"primes_found": len(primes), "largest": primes[-1]})


# ---------------------------------------------------------------------------
# Event-loop blocker — synchronous sleep inside an async handler
# ---------------------------------------------------------------------------

@app.get("/block")
async def blocker(ms: int = Query(default=200, ge=0, le=5000)) -> JSONResponse:
    """Call time.sleep() (sync) inside an async handler — blocks the loop."""
    time.sleep(ms / 1000)
    return JSONResponse({"blocked_ms": ms})


# ---------------------------------------------------------------------------
# Async-aware endpoint — deep coroutine await chain
# ---------------------------------------------------------------------------

async def _level3() -> str:
    await asyncio.sleep(0.05)
    return "deep"


async def _level2() -> str:
    return await _level3()


async def _level1() -> str:
    return await _level2()


@app.get("/async-chain")
async def async_chain() -> JSONResponse:
    """Creates a 3-level coroutine await chain for async_walker testing."""
    result = await _level1()
    return JSONResponse({"result": result})


# ---------------------------------------------------------------------------
# JSON-heavy endpoint — exercises json.loads blocking detection
# ---------------------------------------------------------------------------

@app.get("/json-load")
async def json_load(size: int = Query(default=1000, ge=1, le=50_000)) -> JSONResponse:
    """Deserialise a large JSON blob synchronously inside an async handler."""
    payload = json.dumps([{"key": hashlib.md5(str(i).encode()).hexdigest()} for i in range(size)])
    data = json.loads(payload)          # sync call — potential blocker
    return JSONResponse({"items": len(data)})


# ---------------------------------------------------------------------------
# Health endpoint — used by HungProcessWatcher
# ---------------------------------------------------------------------------

@app.get("/health")
async def health() -> JSONResponse:
    return JSONResponse({"status": "ok", "pid": os.getpid()})


# ---------------------------------------------------------------------------
# Chaos endpoint — randomly triggers one of the above
# ---------------------------------------------------------------------------

@app.get("/chaos")
async def chaos() -> JSONResponse:
    """Randomly trigger a leak, CPU spike, or blocker."""
    import random
    choice = random.choice(["leak", "cpu", "block", "json-load"])
    if choice == "leak":
        return await leak(size_kb=32)
    elif choice == "cpu":
        return await cpu_spike(n=200_000)
    elif choice == "block":
        return await blocker(ms=100)
    else:
        return await json_load(size=500)


@app.get("/sync")
def sync_endpoint() -> JSONResponse:
    """Lightweight synchronous endpoint used for baseline benchmarking."""
    total = sum(i * i for i in range(1000))
    return JSONResponse({"result": total})


@app.get("/async")
async def async_endpoint() -> JSONResponse:
    """Lightweight asynchronous endpoint used for baseline benchmarking."""
    await asyncio.sleep(0.001)
    return JSONResponse({"result": "ok"})
