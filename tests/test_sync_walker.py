"""
tests/test_sync_walker.py
------------------------
Tests for the synchronous OS-thread stack walker and the common stack model.
"""

from __future__ import annotations

import os
import threading
import time

import pytest

from tachyonpulse.sampler.engine import RawFrame, StackSample
from tachyonpulse.sampler.sync_walker import (
    capture_thread_stack,
    combine_stacks,
    walk_all_stacks,
    walk_current_thread,
    walk_sync_stacks,
    walk_thread,
)


def _make_sample(frames: list[str], tid: int = 1, pid: int = 1) -> StackSample:
    return StackSample(
        pid=pid,
        tid=tid,
        timestamp=0.0,
        frames=[RawFrame("test.py", i, name) for i, name in enumerate(frames)],
    )


class TestCurrentThread:
    def test_walk_current_thread_returns_self(self):
        sample = walk_current_thread()
        assert sample is not None
        assert sample.tid == threading.get_ident()
        assert sample.pid == os.getpid()
        names = [f.name for f in sample.frames]
        assert any(n.endswith("test_walk_current_thread_returns_self") for n in names)

    def test_frames_are_outermost_first(self):
        sample = walk_current_thread()
        assert sample is not None
        # The test function should be closer to the innermost frame than the
        # pytest driver frames, i.e. its index is greater than the first frame.
        test_frame = next(f for f in sample.frames if f.name.endswith("test_frames_are_outermost_first"))
        assert sample.frames.index(test_frame) > 0


class TestWorkerThreads:
    def test_capture_thread_stack_includes_worker(self):
        started = threading.Event()

        def worker():
            started.set()
            time.sleep(1.0)

        thread = threading.Thread(target=worker, name="sync-walker-test-worker")
        thread.start()
        try:
            assert started.wait(2)
            sample = capture_thread_stack(thread)
            assert sample is not None
            assert sample.tid == thread.ident
            assert any(n.endswith(".worker") or n == "worker" for n in [f.name for f in sample.frames])
        finally:
            thread.join(timeout=3)

    def test_walk_thread_alias(self):
        started = threading.Event()

        def worker():
            started.set()
            time.sleep(1.0)

        thread = threading.Thread(target=worker)
        thread.start()
        try:
            assert started.wait(2)
            sample = walk_thread(thread)
            assert sample is not None
            assert sample.tid == thread.ident
        finally:
            thread.join(timeout=3)

    def test_capture_thread_stack_before_start_returns_none(self):
        thread = threading.Thread(target=lambda: None)
        assert capture_thread_stack(thread) is None

    def test_walk_sync_stacks_includes_all_live_threads(self):
        samples = walk_sync_stacks()
        tids = {s.tid for s in samples}
        assert threading.get_ident() in tids
        for sample in samples:
            assert sample.pid == os.getpid()
            assert isinstance(sample.frames, list)

    def test_walk_sync_stacks_rejects_external_pid(self):
        with pytest.raises(ValueError, match="current process"):
            walk_sync_stacks(pid=999_999_999)


class TestCommonModel:
    def test_combine_stacks_deduplicates(self):
        a = _make_sample(["outer", "inner"], tid=1)
        b = _make_sample(["outer", "inner"], tid=1)
        c = _make_sample(["other"], tid=2)
        merged = combine_stacks([a], [b, c])
        assert len(merged) == 2
        assert merged[0] is a
        assert merged[1] is c

    def test_combine_stacks_preserves_order(self):
        a = _make_sample(["a"], tid=1)
        b = _make_sample(["b"], tid=2)
        c = _make_sample(["c"], tid=3)
        assert combine_stacks([a, b], [c]) == [a, b, c]

    @pytest.mark.asyncio
    async def test_walk_all_stacks_includes_async_chain(self):
        import asyncio

        async def leaf():
            await asyncio.sleep(0.2)

        async def outer():
            return await leaf()

        task = asyncio.create_task(outer())
        await asyncio.sleep(0)
        try:
            samples = walk_all_stacks()
            assert any(s.tid == 0 and any(f.name.endswith("outer") for f in s.frames)
                       for s in samples)
            # Synthetic async samples share the StackSample model.
            assert all(isinstance(s, StackSample) for s in samples)
        finally:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass