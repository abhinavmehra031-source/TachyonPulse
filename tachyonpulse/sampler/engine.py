"""
PID Attachment Engine
---------------------
Three sampler strategies:
  1. SignalSampler   — sends SIGPROF to target PID; reads /proc/<pid>/task/*/wchan
                       and /proc/<pid>/task/*/stack for raw kernel frames (Linux).
  2. ProcMemSampler  — reads /proc/<pid>/smaps_rollup for RSS/PSS without ptrace.
  3. TachyonSampler  — in-process shim using sys.monitoring (Python 3.12+) to
                       capture Python-level frame stacks at configurable Hz.

External attachment (SignalSampler / ProcMemSampler) requires only read access to
/proc — no ptrace, no code changes, no restarts.
"""

from __future__ import annotations

import logging
import os
import random
import sys
import threading

logger = logging.getLogger(__name__)
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator


# ---------------------------------------------------------------------------
# Data types
# ---------------------------------------------------------------------------

@dataclass
class RawFrame:
    filename: str
    lineno: int
    name: str


@dataclass
class StackSample:
    pid: int
    tid: int
    timestamp: float
    frames: list[RawFrame]          # outermost → innermost


@dataclass
class MemSample:
    pid: int
    timestamp: float
    rss_kb: int
    pss_kb: int


# ---------------------------------------------------------------------------
# 1. SignalSampler — external, /proc-based, Linux only
# ---------------------------------------------------------------------------

class SignalSampler:
    """
    Attaches to an arbitrary running PID via /proc without ptrace.

    Stack walking strategy:
      - Reads /proc/<pid>/task/<tid>/wchan  (blocking syscall name)
      - Reads /proc/<pid>/task/<tid>/stack  (kernel stack, requires root or
        same-uid + kernel.perf_event_paranoid <= 1)
      - Falls back to wchan-only frame when /stack is unreadable.
    """

    def __init__(self, pid: int, hz: int = 100):
        self.pid = pid
        self.interval = 1.0 / hz
        self._validate_pid()

    def _validate_pid(self) -> None:
        try:
            live_pids = {int(e) for e in os.listdir("/proc") if e.isdigit()}
        except PermissionError as exc:
            raise ProcessLookupError(f"Cannot read /proc: {exc}") from exc
        if int(self.pid) not in live_pids:
            raise ProcessLookupError(f"PID {self.pid} not found in /proc")

    def _task_ids(self) -> list[int]:
        try:
            task_dir = (Path("/proc") / str(int(self.pid)) / "task").resolve()
            if not str(task_dir).startswith("/proc/"):
                return []
            return [int(t) for t in os.listdir(task_dir) if t.isdigit()]
        except (FileNotFoundError, ValueError, PermissionError):
            return []

    def _read_proc(self, pid: int, *parts: str) -> str:
        base = Path("/proc")
        proc_path = base.joinpath(str(pid), *parts).resolve()
        if not str(proc_path).startswith(str(base.resolve()) + os.sep):
            raise ValueError(f"Refusing to read non-proc path: {proc_path}")
        try:
            return proc_path.read_text()
        except (PermissionError, FileNotFoundError):
            return ""

    def _parse_kernel_stack(self, tid: int) -> list[RawFrame]:
        raw = self._read_proc(int(self.pid), "task", str(int(tid)), "stack")
        frames: list[RawFrame] = []
        for line in raw.splitlines():
            # format: [<addr>] symbol+offset/size
            line = line.strip()
            if not line or line.startswith("0x"):
                continue
            # strip leading "[<hex>] "
            if "] " in line:
                line = line.split("] ", 1)[1]
            name = line.split("+")[0].strip()
            if name and name != "0":
                frames.append(RawFrame(filename="[kernel]", lineno=0, name=name))
        if not frames:
            wchan = self._read_proc(int(self.pid), "task", str(int(tid)), "wchan").strip()
            if wchan and wchan != "0":
                frames.append(RawFrame(filename="[kernel]", lineno=0, name=wchan))
        return frames

    def sample_once(self) -> list[StackSample]:
        now = time.monotonic()
        samples: list[StackSample] = []
        for tid in self._task_ids():
            frames = self._parse_kernel_stack(tid)
            samples.append(StackSample(
                pid=self.pid, tid=tid, timestamp=now, frames=frames
            ))
        return samples

    def sample(self, duration: float) -> Iterator[list[StackSample]]:
        deadline = time.monotonic() + duration
        while time.monotonic() < deadline:
            yield self.sample_once()
            time.sleep(self.interval)


# ---------------------------------------------------------------------------
# 2. ProcMemSampler — RSS/PSS from /proc without ptrace
# ---------------------------------------------------------------------------

class ProcMemSampler:
    """Reads /proc/<pid>/smaps_rollup for memory metrics."""

    def __init__(self, pid: int):
        self.pid = pid

    def _read_proc(self, *parts: str) -> str:
        resolved = Path("/proc").joinpath(*parts).resolve()
        if not str(resolved).startswith("/proc/"):
            raise ValueError(f"Refusing to read non-proc path: {resolved}")
        try:
            return resolved.read_text()
        except (PermissionError, FileNotFoundError):
            raise

    def sample(self) -> MemSample:
        rss = pss = 0
        raw = ""
        try:
            raw = self._read_proc(str(int(self.pid)), "smaps_rollup")
        except (FileNotFoundError, PermissionError):
            try:
                raw = self._read_proc(str(int(self.pid)), "status")
                for line in raw.splitlines():
                    if line.startswith("VmRSS:"):
                        rss = int(line.split()[1])
                return MemSample(pid=self.pid, timestamp=time.monotonic(),
                                 rss_kb=rss, pss_kb=rss)
            except (FileNotFoundError, PermissionError):
                pass

        for line in raw.splitlines():
            try:
                if line.startswith("Rss:"):
                    rss = int(line.split()[1])
                elif line.startswith("Pss:"):
                    pss = int(line.split()[1])
            except (ValueError, IndexError):
                continue

        return MemSample(pid=self.pid, timestamp=time.monotonic(),
                         rss_kb=rss, pss_kb=pss)


# ---------------------------------------------------------------------------
# 3. TachyonSampler — in-process, sys.monitoring (Python 3.12+)
# ---------------------------------------------------------------------------

_TOOL_ID_PLACEHOLDER: int = 1  # runtime guard prevents use on <3.12


class TachyonSampler:
    """
    In-process sampler using sys.monitoring (PEP 669, Python 3.12+).

    Registers a CALL event hook to capture every Python frame entry, then
    a background thread periodically snapshots all live thread stacks via
    sys._current_frames().

    Use this when TachyonPulse is embedded in the target process (e.g. via
    the `tachyonpulse attach --in-process` flag or imported directly).
    """

    TOOL_ID: int = (
        sys.monitoring.PROFILER_ID  # type: ignore[attr-defined]
        if sys.version_info >= (3, 12)
        else _TOOL_ID_PLACEHOLDER
    )

    def __init__(self, hz: int = 200):
        if sys.version_info < (3, 12):
            raise RuntimeError("TachyonSampler requires Python 3.12+")
        self.interval = 1.0 / hz
        self._samples: list[StackSample] = []
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _snapshot_loop(self) -> None:
        pid = os.getpid()
        # Jitter the tick so samples don't land on the same phase as the
        # interpreter's GIL switch interval (5 ms) or any periodic workload
        # in the target process — a statistical sampler must not resonate.
        while not self._stop.wait(self.interval * (0.85 + 0.3 * random.random())):
            now = time.monotonic()
            batch: list[StackSample] = []
            ident_to_native = {
                thread.ident: thread.native_id
                for thread in threading.enumerate()
                if thread.native_id is not None
            }
            for ident, frame in sys._current_frames().items():
                # sys._current_frames() keys are threading idents, while
                # /proc/<pid>/task uses OS tids; map them so Python and kernel
                # samples can be correlated by the same tid.
                tid = ident_to_native.get(ident, ident)
                frames: list[RawFrame] = []
                f = frame
                while f is not None:
                    frames.append(RawFrame(
                        filename=f.f_code.co_filename,
                        lineno=f.f_lineno,
                        name=f.f_code.co_qualname,
                    ))
                    f = f.f_back
                frames.reverse()          # outermost first
                batch.append(StackSample(pid=pid, tid=tid, timestamp=now, frames=frames))
            with self._lock:              # single lock acquisition per tick
                self._samples.extend(batch)

    # -- lifecycle -----------------------------------------------------------

    def start(self) -> None:
        sys.monitoring.use_tool_id(self.TOOL_ID, "tachyonpulse")
        try:
            # No CALL events — snapshot thread is sufficient and has near-zero overhead
            sys.monitoring.set_events(self.TOOL_ID, sys.monitoring.events.NO_EVENTS)
            self._thread = threading.Thread(
                target=self._snapshot_loop, daemon=True, name="tachyon-sampler"
            )
            self._thread.start()
        except Exception:
            sys.monitoring.free_tool_id(self.TOOL_ID)
            raise

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        try:
            sys.monitoring.free_tool_id(self.TOOL_ID)
        except Exception as exc:
            logger.warning("free_tool_id raised: %s", exc)

    def drain(self) -> list[StackSample]:
        with self._lock:
            out, self._samples = self._samples, []
        return out

    def __enter__(self) -> "TachyonSampler":
        self.start()
        return self

    def __exit__(self, *_) -> None:
        self.stop()
