"""Tests for the real-time stack aggregator."""
from __future__ import annotations

import threading

from tachyonpulse.sampler.engine import RawFrame, StackSample
from tachyonpulse.sampler.aggregator import StackAggregator


def _sample(frames):
    return StackSample(pid=1, tid=1, timestamp=0.0, frames=frames)


def test_repeated_stacks_aggregated():
    agg = StackAggregator(interval=2.0)
    f = [RawFrame(filename="a.py", lineno=1, name="foo")]
    for _ in range(5):
        agg.add_sample(_sample(f))
    snap = agg.snapshot()
    assert snap["total_samples"] == 5
    assert snap["counts"]["foo"] == 5
    assert snap["folded"] == "foo 5"


def test_multiple_threads_distinct_stacks():
    agg = StackAggregator()
    agg.add_sample(_sample([RawFrame(filename="a.py", lineno=1, name="t1")]))
    agg.add_sample(_sample([RawFrame(filename="a.py", lineno=2, name="t2")]))
    snap = agg.snapshot()
    assert snap["total_samples"] == 2
    assert snap["counts"] == {"t1": 1, "t2": 1}


def test_empty_samples_handled():
    agg = StackAggregator()
    agg.add_samples([])
    agg.add_samples(None)
    snap = agg.snapshot()
    assert snap["total_samples"] == 0
    assert snap["counts"] == {}
    assert snap["folded"] == ""


def test_aggregation_reset():
    agg = StackAggregator()
    agg.add_sample(_sample([RawFrame(filename="a.py", lineno=1, name="foo")]))
    agg.reset()
    snap = agg.snapshot()
    assert snap["total_samples"] == 0
    assert snap["counts"] == {}


def test_thread_safe_concurrent_adds():
    agg = StackAggregator()
    f = [RawFrame(filename="a.py", lineno=1, name="foo")]

    def worker():
        for _ in range(1000):
            agg.add_sample(_sample(f))

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    snap = agg.snapshot()
    assert snap["total_samples"] == 8000
    assert snap["counts"]["foo"] == 8000


def test_status_lifecycle():
    agg = StackAggregator()
    assert agg.status == "running"
    agg.mark_terminated()
    assert agg.status == "terminated"
    agg2 = StackAggregator()
    agg2.mark_shutdown()
    assert agg2.status == "shutdown"


def test_async_samples_via_add_async():
    # async_walker.merge_async_stacks requires chains; with none it passes through
    agg = StackAggregator()
    frames = [RawFrame(filename="a.py", lineno=1, name="coro")]
    agg.add_async_samples(1, [_sample(frames)], chains=None)
    snap = agg.snapshot()
    assert snap["total_samples"] == 1
    assert "coro" in snap["counts"]


def test_interval_validation():
    import pytest
    with pytest.raises(ValueError):
        StackAggregator(interval=0)
    with pytest.raises(ValueError):
        StackAggregator(interval=-1)


def test_to_folded_and_total_property():
    agg = StackAggregator()
    agg.add_sample(_sample([RawFrame(filename="a.py", lineno=1, name="x")]))
    assert agg.to_folded() == "x 1"
    assert agg.total_samples == 1
