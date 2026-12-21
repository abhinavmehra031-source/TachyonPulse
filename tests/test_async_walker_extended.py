"""
tests/test_async_walker_extended.py
----------------------------------
Extended coverage for nested coroutine await chains, chain matching during
merge, and synthetic async samples for the common stack model.
"""

from __future__ import annotations

import asyncio

import pytest

from tachyonpulse.sampler.async_walker import (
    async_task_samples,
    merge_async_stacks,
    walk_coroutine_chains,
)
from tachyonpulse.sampler.engine import RawFrame, StackSample


async def _leaf() -> str:
    await asyncio.sleep(0.2)
    return "leaf"


async def _middle() -> str:
    return await _leaf()


async def _outer() -> str:
    return await _middle()


def _names(sample: StackSample) -> list[str]:
    return [f.name for f in sample.frames]


def _has(sample: StackSample, name: str) -> bool:
    return any(f.name == name or f.name.endswith("." + name) for f in sample.frames)


def _has_frame(frames, name: str) -> bool:
    return any(f.name == name or f.name.endswith("." + name) for f in frames)


def _index(names: list[str], name: str) -> int:
    return next(i for i, n in enumerate(names) if n == name or n.endswith("." + name))


async def _wait_for_task() -> asyncio.Task:
    task = asyncio.create_task(_outer())
    await asyncio.sleep(0)
    return task


class TestNestedChains:
    @pytest.mark.asyncio
    async def test_chain_includes_nested_functions_in_order(self):
        task = await _wait_for_task()
        try:
            chains = walk_coroutine_chains()
            chain = next(
                (c for c in chains if _has_frame(c, "_outer")),
                None,
            )
            assert chain is not None
            names = [f.name for f in chain]
            assert _index(names, "_outer") < _index(names, "_middle")
            assert _index(names, "_middle") < _index(names, "_leaf")
        finally:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    @pytest.mark.asyncio
    async def test_async_task_samples_use_common_model(self):
        task = await _wait_for_task()
        try:
            samples = async_task_samples()
            matching = [s for s in samples if _has(s, "_outer")]
            assert matching
            assert all(s.tid == 0 for s in matching)
            assert all(isinstance(s.frames[0], RawFrame) for s in matching)
        finally:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass


class TestMergeIntegration:
    @pytest.mark.asyncio
    async def test_merge_appends_nested_chain_to_idle_loop_sample(self):
        task = await _wait_for_task()
        try:
            chains = walk_coroutine_chains()
            nested = next(c for c in chains if _has_frame(c, "_outer"))
            sample = StackSample(
                pid=1,
                tid=1,
                timestamp=0.0,
                frames=[RawFrame("[loop]", 0, "_run_once")],
            )

            merged = merge_async_stacks(1, [sample], chains=[nested])

            assert len(merged) == 1
            names = _names(merged[0])
            assert "_run_once" in names
            assert _index(names, "_outer") < _index(names, "_middle")
            assert _index(names, "_middle") < _index(names, "_leaf")
            assert merged[0] is not sample
        finally:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    @pytest.mark.asyncio
    async def test_merge_does_not_duplicate_active_chain(self):
        task = await _wait_for_task()
        try:
            chains = walk_coroutine_chains()
            nested = next(c for c in chains if _has_frame(c, "_outer"))
            sample = StackSample(
                pid=1,
                tid=1,
                timestamp=0.0,
                frames=list(nested) + [RawFrame("[caller]", 0, "caller")],
            )

            merged = merge_async_stacks(1, [sample], chains=[nested])

            assert len(merged) == 1
            assert merged[0] is sample
        finally:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    @pytest.mark.asyncio
    async def test_merge_skips_non_async_samples_without_chains(self):
        sample = StackSample(
            pid=1,
            tid=1,
            timestamp=0.0,
            frames=[RawFrame("[kernel]", 0, "epoll_wait")],
        )
        merged = merge_async_stacks(1, [sample], chains=[])
        assert merged == [sample]
        assert merged[0] is sample