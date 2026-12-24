"""
server.py
---------
TachyonPulse APM WebSocket server.

Exposes two WebSocket endpoints:
  /ws/flamegraph  — streams folded-stack + d3-flame-graph JSON every ``interval``
                    seconds for a target PID.
  /ws/blockers    — streams BlockerAlert JSON objects whenever the detector
                    crosses the minimum-samples threshold.

Also exposes REST helpers:
  GET /health           — liveness check
  GET /snapshot         — one-shot folded-stack snapshot for a PID
  GET /d3json           — one-shot d3-flame-graph JSON for a PID
  POST /diff            — diff two folded-stack bodies

Security:
  - PID values are range-checked (1 ≤ pid ≤ 4_194_304).
  - ``interval`` is clamped to [0.5, 60] seconds.
  - CORS is restricted to localhost origins by default; set
    ``TACHYON_CORS_ORIGINS`` env-var to override (comma-separated).
  - No path parameters are passed to the shell or file system.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from typing import AsyncGenerator

from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from tachyonpulse.diff.compiler import fold_samples, to_d3_json
from tachyonpulse.monitor.blocker import BlockerDetector
from tachyonpulse.sampler.engine import ProcMemSampler, SignalSampler, StackSample

logger = logging.getLogger("tachyonpulse.server")

# ---------------------------------------------------------------------------
# CORS — localhost-only by default, overridable via environment
# ---------------------------------------------------------------------------

_raw_origins = os.environ.get(
    "TACHYON_CORS_ORIGINS",
    "http://localhost:5173,http://localhost:3000,http://127.0.0.1:5173,http://127.0.0.1:3000",
)
_CORS_ORIGINS: list[str] = [o.strip() for o in _raw_origins.split(",") if o.strip()]

app = FastAPI(title="TachyonPulse APM Server", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=_CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)


# ---------------------------------------------------------------------------
# Input validation helpers
# ---------------------------------------------------------------------------

_MAX_PID = 4_194_304  # Linux kernel maximum (2^22)


def _validated_pid(pid: int) -> int:
    if not (1 <= pid <= _MAX_PID):
        raise HTTPException(status_code=422, detail=f"PID must be between 1 and {_MAX_PID}.")
    return pid


def _validated_interval(interval: float) -> float:
    return max(0.5, min(60.0, interval))


def _validated_hz(hz: int) -> int:
    return max(1, min(1000, hz))


def _build_sampler(pid: int, hz: int) -> SignalSampler:
    try:
        return SignalSampler(pid=pid, hz=hz)
    except ProcessLookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# REST endpoints
# ---------------------------------------------------------------------------

@app.get("/health")
async def health() -> dict:
    return {"status": "ok", "pid": os.getpid()}


class DiffRequest(BaseModel):
    before: str
    after: str


@app.post("/diff")
async def diff_endpoint(body: DiffRequest) -> dict:
    """Diff two folded-stack strings and return regressions / improvements."""
    from tachyonpulse.diff.compiler import diff_folded

    # Size guard: reject payloads > 4 MB
    if len(body.before) + len(body.after) > 4 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Folded-stack payload too large (max 4 MB).")
    return diff_folded(body.before, body.after)


@app.get("/snapshot")
async def snapshot(
    pid: int = Query(..., description="Target PID"),
    duration: float = Query(5.0, description="Sampling window in seconds"),
    hz: int = Query(100, description="Samples per second"),
) -> dict:
    """Capture a folded-stack + d3-flame-graph JSON snapshot synchronously."""
    pid = _validated_pid(pid)
    duration = max(0.5, min(30.0, duration))
    hz = _validated_hz(hz)

    sampler = _build_sampler(pid, hz)
    mem_sampler = ProcMemSampler(pid)

    all_samples: list[StackSample] = []
    for batch in sampler.sample(duration):
        all_samples.extend(batch)

    folded = fold_samples(all_samples)
    d3 = to_d3_json(folded)
    mem = mem_sampler.sample()

    return {
        "pid": pid,
        "duration": duration,
        "total_samples": len(all_samples),
        "rss_kb": mem.rss_kb,
        "pss_kb": mem.pss_kb,
        "folded": folded,
        "d3": d3,
    }


@app.get("/d3json")
async def d3json(
    pid: int = Query(..., description="Target PID"),
    duration: float = Query(5.0),
    hz: int = Query(100),
) -> dict:
    """Convenience wrapper — returns only the d3-flame-graph JSON tree."""
    result = await snapshot(pid=pid, duration=duration, hz=hz)
    return result["d3"]


# ---------------------------------------------------------------------------
# WebSocket: /ws/flamegraph
# ---------------------------------------------------------------------------

async def _flamegraph_stream(
    pid: int,
    hz: int,
    interval: float,
) -> AsyncGenerator[str, None]:
    """Yield JSON-serialised flamegraph payloads every ``interval`` seconds."""
    sampler = _build_sampler(pid, hz)
    mem_sampler = ProcMemSampler(pid)

    while True:
        all_samples: list[StackSample] = []
        deadline = time.monotonic() + interval

        # Collect samples for the window non-blockingly
        for batch in sampler.sample(interval):
            all_samples.extend(batch)
            if time.monotonic() >= deadline:
                break
            # Yield control so the event loop can service other connections
            await asyncio.sleep(0)

        folded = fold_samples(all_samples)
        d3 = to_d3_json(folded)
        mem = mem_sampler.sample()

        payload = {
            "ts": time.time(),
            "pid": pid,
            "total_samples": len(all_samples),
            "rss_kb": mem.rss_kb,
            "pss_kb": mem.pss_kb,
            "d3": d3,
        }
        yield json.dumps(payload)


@app.websocket("/ws/flamegraph")
async def ws_flamegraph(
    websocket: WebSocket,
    pid: int = Query(...),
    interval: float = Query(5.0),
    hz: int = Query(100),
) -> None:
    """
    Stream flamegraph snapshots every ``interval`` seconds for ``pid``.

    Sends JSON: { ts, pid, total_samples, rss_kb, pss_kb, d3: {...} }
    """
    try:
        pid = _validated_pid(pid)
    except HTTPException as exc:
        await websocket.close(code=1008, reason=exc.detail)
        return

    interval = _validated_interval(interval)
    hz = _validated_hz(hz)

    await websocket.accept()
    logger.info("ws/flamegraph connected: pid=%d interval=%.1fs", pid, interval)

    try:
        # Run the blocking sampler in a thread pool to avoid stalling the loop
        loop = asyncio.get_event_loop()
        while True:
            payload = await loop.run_in_executor(
                None,
                _sync_flamegraph_snapshot,
                pid,
                hz,
                interval,
            )
            await websocket.send_text(payload)
    except WebSocketDisconnect:
        logger.info("ws/flamegraph disconnected: pid=%d", pid)
    except ProcessLookupError as exc:
        await websocket.send_text(json.dumps({"error": str(exc)}))
        await websocket.close(code=1011)
    except Exception as exc:
        logger.exception("ws/flamegraph error: %s", exc)
        try:
            await websocket.send_text(json.dumps({"error": "internal error"}))
        except Exception:
            pass
        await websocket.close(code=1011)


def _sync_flamegraph_snapshot(pid: int, hz: int, interval: float) -> str:
    """Blocking helper executed in a thread pool for the WebSocket handler."""
    sampler = SignalSampler(pid=pid, hz=hz)
    mem_sampler = ProcMemSampler(pid)
    all_samples: list[StackSample] = []
    for batch in sampler.sample(interval):
        all_samples.extend(batch)
    folded = fold_samples(all_samples)
    d3 = to_d3_json(folded)
    mem = mem_sampler.sample()
    return json.dumps({
        "ts": time.time(),
        "pid": pid,
        "total_samples": len(all_samples),
        "rss_kb": mem.rss_kb,
        "pss_kb": mem.pss_kb,
        "d3": d3,
    })


# ---------------------------------------------------------------------------
# WebSocket: /ws/blockers
# ---------------------------------------------------------------------------

def _sync_blocker_window(pid: int, hz: int, interval: float) -> list[dict]:
    """Collect samples for ``interval`` seconds and run blocker detection."""
    sampler = SignalSampler(pid=pid, hz=hz)
    detector = BlockerDetector(min_samples_for_alert=2)
    all_samples: list[StackSample] = []
    for batch in sampler.sample(interval):
        all_samples.extend(batch)
    alerts = detector.process_samples(all_samples)
    # Flush tail window
    alerts += detector.flush()
    return [a.to_dict() for a in alerts]


@app.websocket("/ws/blockers")
async def ws_blockers(
    websocket: WebSocket,
    pid: int = Query(...),
    interval: float = Query(2.0),
    hz: int = Query(100),
) -> None:
    """
    Stream BlockerAlert objects whenever blockers are detected in ``pid``.

    Sends JSON: { ts, alerts: [BlockerAlert, ...] }
    When no blockers are found in a window, sends { ts, alerts: [] }.
    """
    try:
        pid = _validated_pid(pid)
    except HTTPException as exc:
        await websocket.close(code=1008, reason=exc.detail)
        return

    interval = _validated_interval(interval)
    hz = _validated_hz(hz)

    await websocket.accept()
    logger.info("ws/blockers connected: pid=%d interval=%.1fs", pid, interval)

    loop = asyncio.get_event_loop()
    try:
        while True:
            alerts = await loop.run_in_executor(
                None,
                _sync_blocker_window,
                pid,
                hz,
                interval,
            )
            payload = json.dumps({"ts": time.time(), "alerts": alerts})
            await websocket.send_text(payload)
    except WebSocketDisconnect:
        logger.info("ws/blockers disconnected: pid=%d", pid)
    except ProcessLookupError as exc:
        await websocket.send_text(json.dumps({"error": str(exc), "alerts": []}))
        await websocket.close(code=1011)
    except Exception as exc:
        logger.exception("ws/blockers error: %s", exc)
        try:
            await websocket.send_text(json.dumps({"error": "internal error", "alerts": []}))
        except Exception:
            pass
        await websocket.close(code=1011)
