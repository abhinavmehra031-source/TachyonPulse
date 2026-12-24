"""
async_walker.py
---------------
Reconstructs asyncio coroutine await-chains from a running event loop and
merges them with OS-thread StackSamples so the flamegraph shows the full
async call path, not just the bottom-most synchronous frame.
"""

from __future__ import annotations

import asyncio
import os
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tachyonpulse.sampler.engine import RawFrame, StackSample


def _frame_key(frame) -> tuple[str, int, str]:
    return (frame.filename, frame.lineno, frame.name)


def _coroutine_chain(coro, limit: int = 100) -> list[RawFrame]:
    """Walk a coroutine's cr_await/gi_yieldfrom chain.

    Handles coroutine objects, generator-based coroutines, and asyncio Task
    wrappers. Frames are returned outermost -> innermost and de-duplicated so
    a shared ancestor cannot duplicate itself in the folded stack.
    """
    from tachyonpulse.sampler.engine import RawFrame

    frames: list[RawFrame] = []
    seen: set[tuple[str, int, str]] = set()
    depth = 0
    obj = coro

    while obj is not None and depth < limit:
        # asyncio.Task (or any object exposing get_coro)
        if hasattr(obj, "get_coro") and callable(obj.get_coro):
            try:
                obj = obj.get_coro()
            except Exception:
                break
            continue

        if hasattr(obj, "cr_frame") and obj.cr_frame is not None:
            code = obj.cr_frame.f_code
            key = (code.co_filename, code.co_firstlineno, code.co_qualname)
            if key not in seen:
                seen.add(key)
                frames.append(RawFrame(
                    filename=code.co_filename,
                    lineno=obj.cr_frame.f_lineno,
                    name=code.co_qualname,
                ))
            obj = getattr(obj, "cr_await", None)
        elif hasattr(obj, "gi_frame") and obj.gi_frame is not None:
            code = obj.gi_frame.f_code
            key = (code.co_filename, code.co_firstlineno, code.co_qualname)
            if key not in seen:
                seen.add(key)
                frames.append(RawFrame(
                    filename=code.co_filename,
                    lineno=obj.gi_frame.f_lineno,
                    name=code.co_qualname,
                ))
            obj = getattr(obj, "gi_yieldfrom", None)
        else:
            # Futures/Tasks sometimes expose the wrapped coroutine directly.
            nested = getattr(obj, "_coro", None) or getattr(obj, "coro", None)
            if nested is not None and nested is not obj:
                obj = nested
                continue
            break

        depth += 1

    return frames


def _running_loop_tasks() -> list:
    """Return all Task objects from the running event loop, if any."""
    try:
        loop = asyncio.get_running_loop()
        return list(asyncio.all_tasks(loop))
    except RuntimeError:
        return []


def walk_task_chains() -> list[tuple[str, list[RawFrame]]]:
    """Return ``(task_name, chain)`` for every live asyncio Task."""
    chains: list[tuple[str, list[RawFrame]]] = []
    for task in _running_loop_tasks():
        try:
            name = task.get_name() or str(id(task))
        except Exception:
            name = str(id(task))
        chain = _coroutine_chain(task.get_coro())
        if chain:
            chains.append((name, chain))
    return chains


def walk_coroutine_chains() -> list[list[RawFrame]]:
    """
    Return one frame-list per live asyncio Task, representing its full
    coroutine await-chain from outermost to innermost frame.
    """
    return [chain for _, chain in walk_task_chains()]


# Common alias.
walk_async_chains = walk_coroutine_chains


def async_task_samples() -> list[StackSample]:
    """One synthetic StackSample per live asyncio Task.

    Each sample carries the task's coroutine await-chain as its frames and uses
    ``tid=0`` as a documented synthetic TID so async chains fit the same
    StackSample model as OS-thread stacks. Use ``sync_walker.combine_stacks``
    to merge these with real thread samples.
    """
    from tachyonpulse.sampler.engine import StackSample

    chains = walk_coroutine_chains()
    now = time.monotonic()
    return [
        StackSample(pid=os.getpid(), tid=0, timestamp=now, frames=chain)
        for chain in chains
    ]


_LOOP_HINTS = ("_run_once", "_process_events", "_run_timers", "_selector_select",
               "select", "epoll", "poll")


def _is_loop_idle(sample: StackSample) -> bool:
    """True when the OS stack is inside event-loop machinery (task is suspended)."""
    top = sample.frames[-1].name if sample.frames else ""
    return any(kw in top for kw in _LOOP_HINTS)


def merge_async_stacks(
    pid: int,
    samples: list[StackSample],
    chains: list[list[RawFrame]] | None = None,
) -> list[StackSample]:
    """Augment suspended-async samples with coroutine await-chain frames.

    For each sample, match the discovered chains against the sample frames:

    * If the sample already contains coroutine frames (a task is actively
      running), leave it unchanged to avoid duplicate frames.
    * If the sample is inside event-loop machinery (``_run_once``, ``select``,
      ...), the task is suspended; append the most overlapping chain, falling
      back to the first chain. At most one chain is appended per sample to
      avoid N×M task/sample fan-out.

    Args:
        pid: Process ID (kept for API compatibility; frames are in-process).
        samples: Stack samples to augment.
        chains: Pre-walked coroutine chains; useful in tests or when walking
            the loop separately from sampling.

    Returns:
        A new list; input samples are not mutated.
    """
    from tachyonpulse.sampler.engine import StackSample

    if chains is None:
        chains = walk_coroutine_chains()
    if not chains:
        return samples

    augmented: list[StackSample] = []
    for sample in samples:
        if not sample.frames:
            augmented.append(sample)
            continue

        sample_keys = {_frame_key(f) for f in sample.frames}
        best_chain = None
        best_overlap = 0
        best_len = -1
        for chain in chains:
            chain_keys = {_frame_key(f) for f in chain}
            overlap = len(sample_keys & chain_keys)
            if overlap > best_overlap or (overlap == best_overlap and len(chain) > best_len):
                best_chain = chain
                best_overlap = overlap
                best_len = len(chain)

        if best_chain is None:
            # No chains available.
            augmented.append(sample)
            continue

        if best_overlap > 0:
            # Async frames already present in the sample — don't duplicate.
            augmented.append(sample)
            continue

        if not _is_loop_idle(sample):
            augmented.append(sample)
            continue

        addition = [f for f in best_chain if _frame_key(f) not in sample_keys]
        if not addition:
            augmented.append(sample)
            continue

        augmented.append(StackSample(
            pid=sample.pid,
            tid=sample.tid,
            timestamp=sample.timestamp,
            frames=sample.frames + addition,
        ))

    return augmented


# Common alias.
merge_async_samples = merge_async_stacks
