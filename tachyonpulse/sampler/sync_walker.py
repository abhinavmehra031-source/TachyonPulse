"""
sync_walker.py
--------------
Capture normal operating-system thread stacks for the current process.

This is the synchronous counterpart of ``async_walker.py``. It uses
``sys._current_frames()`` (authoritative map of tid -> current Python frame)
and ``threading.enumerate()`` (human-readable thread objects) to build
``StackSample`` objects that share the exact same data model as async chains:

    StackSample(pid, tid, timestamp, frames=[RawFrame(filename, lineno, name)])

Frames are ordered outermost -> innermost, so a sync stack can be folded,
diffed, or streamed to the dashboard alongside coroutine chains.

External processes are intentionally not supported here: Python frame objects
live in the target process's memory. Use ``SignalSampler`` (kernel stacks from
``/proc/<pid>/task/*/stack``) when you need another PID.
"""

from __future__ import annotations

import os
import sys
import threading
import time
from typing import Iterator

from tachyonpulse.sampler.engine import RawFrame, StackSample

__all__ = [
    "capture_thread_stack",
    "combine_stacks",
    "walk_all_stacks",
    "walk_current_thread",
    "walk_sync_stacks",
    "walk_thread",
    "walk_thread_stack",
]


def _frames_from_frame(frame: object) -> list[RawFrame]:
    """Convert a Python frame (or frame-like object) to outermost -> innermost."""
    frames: list[RawFrame] = []
    current = frame
    while current is not None:
        code = getattr(current, "f_code", None)
        if code is None:
            break
        frames.append(RawFrame(
            filename=code.co_filename,
            lineno=getattr(current, "f_lineno", 0),
            name=getattr(code, "co_qualname", code.co_name),
        ))
        current = getattr(current, "f_back", None)
    frames.reverse()
    return frames


def _threads_by_ident() -> dict[int, threading.Thread]:
    return {t.ident: t for t in threading.enumerate() if t.ident is not None}


def capture_thread_stack(thread: threading.Thread) -> StackSample | None:
    """Return the current stack of ``thread`` as a ``StackSample``, or None.

    Returns None if the thread has not started, has already finished, or has
    no Python frame registered with ``sys._current_frames()``.
    """
    if thread.ident is None:
        return None
    frames_by_tid = sys._current_frames()
    frame = frames_by_tid.get(thread.ident)
    if frame is None:
        return None
    return StackSample(
        pid=os.getpid(),
        tid=thread.ident,
        timestamp=time.monotonic(),
        frames=_frames_from_frame(frame),
    )


# Common alias used by callers that think in terms of a single thread.
walk_thread = capture_thread_stack
walk_thread_stack = capture_thread_stack


def walk_current_thread() -> StackSample | None:
    """Return the current thread's stack, or None if it is unavailable."""
    tid = threading.get_ident()
    frame = sys._current_frames().get(tid)
    if frame is None:
        return None
    return StackSample(
        pid=os.getpid(),
        tid=tid,
        timestamp=time.monotonic(),
        frames=_frames_from_frame(frame),
    )


def walk_sync_stacks(pid: int | None = None) -> list[StackSample]:
    """Capture a stack for every live Python thread in this process.

    Args:
        pid: Must equal the current PID (or be omitted). Other processes are
            not inspectable from inside Python; use ``SignalSampler`` instead.

    Returns:
        ``StackSample`` objects sorted by TID. Threads that have exited or are
        not represented in ``sys._current_frames()`` are skipped.
    """
    if pid is not None and int(pid) != os.getpid():
        raise ValueError(
            "sync_walker can only inspect the current process; "
            "use SignalSampler for an external PID"
        )

    frames_by_tid = sys._current_frames()
    now = time.monotonic()
    samples = [
        StackSample(
            pid=os.getpid(),
            tid=tid,
            timestamp=now,
            frames=_frames_from_frame(frame),
        )
        for tid, frame in frames_by_tid.items()
    ]
    samples.sort(key=lambda s: s.tid)
    return samples


# Common aliases.
walk_all_threads = walk_sync_stacks
walk_stacks = walk_sync_stacks


def _stack_key(sample: StackSample) -> tuple:
    return (
        sample.pid,
        sample.tid,
        tuple((f.filename, f.lineno, f.name) for f in sample.frames),
    )


def combine_stacks(*groups: list[StackSample]) -> list[StackSample]:
    """Merge stack lists from async and sync walkers into one common model.

    Duplicate stacks (same pid/tid/exact frames) are removed while preserving
    first-seen order. Pass the output of ``walk_sync_stacks()`` and async
    samples (e.g. from ``merge_async_stacks`` or ``async_task_samples``).
    """
    seen: set[tuple] = set()
    merged: list[StackSample] = []
    for group in groups:
        for sample in group:
            key = _stack_key(sample)
            if key in seen:
                continue
            seen.add(key)
            merged.append(sample)
    return merged


def walk_all_stacks(include_async: bool = True) -> list[StackSample]:
    """Capture OS thread stacks plus live asyncio coroutine chains.

    Async chains are emitted as synthetic ``StackSample`` objects with
    ``tid=0`` (documented synthetic TID) so they fit the same model. Use
    ``combine_stacks()`` if you want to control deduplication or ordering.
    """
    sync = walk_sync_stacks()
    if not include_async:
        return sync

    try:
        from tachyonpulse.sampler.async_walker import async_task_samples
    except ImportError:  # pragma: no cover - async_walker is part of the package
        return sync

    return combine_stacks(sync, async_task_samples())


def iter_stacks(samples: list[StackSample]) -> Iterator[StackSample]:
    """Small helper for callers that want to stream samples instead of list them."""
    yield from samples