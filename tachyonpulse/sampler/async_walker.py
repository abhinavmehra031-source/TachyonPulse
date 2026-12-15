"""
async_walker.py
---------------
Reconstructs asyncio coroutine await-chains from a running event loop and
merges them with OS-thread StackSamples so the flamegraph shows the full
async call path, not just the bottom-most synchronous frame.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tachyonpulse.sampler.engine import RawFrame, StackSample


def _coroutine_chain(coro) -> list[RawFrame]:
    """Walk a coroutine's cr_await chain and return frames outermost→innermost."""
    from tachyonpulse.sampler.engine import RawFrame

    frames: list[RawFrame] = []
    obj = coro
    while obj is not None:
        if hasattr(obj, "cr_frame") and obj.cr_frame:
            f = obj.cr_frame
            frames.append(RawFrame(
                filename=f.f_code.co_filename,
                lineno=f.f_lineno,
                name=f.f_code.co_qualname,
            ))
            obj = getattr(obj, "cr_await", None)
        elif hasattr(obj, "gi_frame") and obj.gi_frame:
            f = obj.gi_frame
            frames.append(RawFrame(
                filename=f.f_code.co_filename,
                lineno=f.f_lineno,
                name=f.f_code.co_qualname,
            ))
            obj = getattr(obj, "gi_yieldfrom", None)
        else:
            break
    return frames


def _running_loop_tasks() -> list:
    """Return all Task objects from the running event loop, if any."""
    try:
        loop = asyncio.get_running_loop()
        return list(asyncio.all_tasks(loop))
    except RuntimeError:
        return []


def walk_coroutine_chains() -> list[list[RawFrame]]:
    """
    Return one frame-list per live asyncio Task, representing its full
    coroutine await-chain from outermost to innermost frame.
    """
    chains: list[list[RawFrame]] = []
    for task in _running_loop_tasks():
        coro = task.get_coro()
        chain = _coroutine_chain(coro)
        if chain:
            chains.append(chain)
    return chains


def merge_async_stacks(pid: int, samples: list[StackSample]) -> list[StackSample]:
    """
    Augment existing StackSamples with coroutine await-chain frames.

    For each sample whose top frame is inside asyncio internals (e.g.
    _run_once, select), append the coroutine chain so the flamegraph
    shows the actual user coroutine that is awaiting, not just the
    event-loop machinery.
    """
    from tachyonpulse.sampler.engine import RawFrame, StackSample
    import time

    chains = walk_coroutine_chains()
    if not chains:
        return samples

    augmented: list[StackSample] = []
    for sample in samples:
        top = sample.frames[-1].name if sample.frames else ""
        if any(kw in top for kw in ("_run_once", "select", "epoll", "poll")):
            # Take only the first chain to avoid O(N*M) sample explosion
            if chains:
                augmented.append(StackSample(
                    pid=sample.pid,
                    tid=sample.tid,
                    timestamp=sample.timestamp,
                    frames=sample.frames + chains[0],
                ))
            else:
                augmented.append(sample)
        else:
            augmented.append(sample)
    return augmented
