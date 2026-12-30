"""
aggregator.py
-------------
Real-time stack aggregator for TachyonPulse.

Receives sampled ``StackSample`` objects (sync thread stacks and/or async
coroutine await chains), aggregates identical call stacks and maintains
sample counts.  Thread-safe and designed to add minimal overhead to the
sampling hot path.

The folded-stack output is compatible with the existing flamegraph
architecture (``tachyonpulse.diff.compiler``).
"""

from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tachyonpulse.sampler.engine import StackSample

_DEFAULT_INTERVAL = 2.0


def _stack_key(frames) -> str:
    if not frames:
        return "[empty]"
    return ";".join(f.name for f in frames)


class StackAggregator:
    """Thread-safe real-time aggregator of sampled stacks."""

    def __init__(self, interval: float = _DEFAULT_INTERVAL):
        if interval <= 0:
            raise ValueError("interval must be > 0")
        self.interval = float(interval)
        self._lock = threading.Lock()
        self._counts: dict[str, int] = {}
        self._total = 0
        self._status = "running"
        self._created_at = time.time()

    # -- ingestion ---------------------------------------------------------
    def add_samples(self, samples) -> None:
        """Aggregate a batch of StackSamples (thread-safe)."""
        if not samples:
            return
        with self._lock:
            for s in samples:
                key = _stack_key(getattr(s, "frames", None))
                self._counts[key] = self._counts.get(key, 0) + 1
                self._total += 1

    def add_sample(self, sample) -> None:
        self.add_samples([sample])

    # -- async-aware convenience -------------------------------------------
    def add_async_samples(self, pid: int, samples, chains=None) -> None:
        """Merge coroutine await-chains (via async_walker) then aggregate."""
        try:
            from tachyonpulse.sampler.async_walker import merge_async_stacks
            merged = merge_async_stacks(pid, list(samples), chains=chains)
        except Exception:
            merged = list(samples)
        self.add_samples(merged)

    # -- lifecycle / status -----------------------------------------------
    def reset(self) -> None:
        with self._lock:
            self._counts.clear()
            self._total = 0

    def mark_terminated(self) -> None:
        with self._lock:
            self._status = "terminated"

    def mark_shutdown(self) -> None:
        with self._lock:
            self._status = "shutdown"

    # -- output ------------------------------------------------------------
    def snapshot(self) -> dict:
        """Return a thread-safe snapshot of aggregated data."""
        with self._lock:
            counts = dict(self._counts)
            total = self._total
            status = self._status
        folded = "\n".join(f"{k} {v}" for k, v in counts.items())
        return {
            "counts": counts,
            "folded": folded,
            "total_samples": total,
            "status": status,
            "timestamp": time.time(),
        }

    def to_folded(self) -> str:
        return self.snapshot()["folded"]

    @property
    def total_samples(self) -> int:
        with self._lock:
            return self._total

    @property
    def status(self) -> str:
        with self._lock:
            return self._status
