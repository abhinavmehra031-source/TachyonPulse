"""
blocker.py
----------
Event-loop blocker detection from stack samples.

This module analyzes StackSample data to identify common event-loop blocking
patterns in asyncio applications. It detects:

1. **Sync I/O blockers** — `time.sleep()`, `socket.recv()`, `requests.get()` inside async handlers
2. **CPU spin blockers** — tight loops, heavy computation without `await`
3. **JSON blockers** — large `json.loads()` / `json.dumps()` in async context
4. **GC blockers** — garbage collection pauses (detected via frame names)

The output is a list of BlockerAlert objects suitable for WebSocket streaming
to the React dashboard.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tachyonpulse.sampler.engine import RawFrame, StackSample


# ---------------------------------------------------------------------------
# Blocker Types & Patterns
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class BlockerPattern:
    """
    A pattern that identifies a specific blocker type.

    Attributes:
        name: Unique identifier (e.g., "sync_sleep", "json_loads")
        display_name: Human-readable name for UI
        frame_regex: Regex pattern to match frame names
        category: High-level category (sync_io, cpu, json, gc)
        severity: Estimated severity (low, medium, high)
        description: Explanation of what causes this blocker
    """
    name: str
    display_name: str
    frame_regex: str
    category: str
    severity: str
    description: str


# Pre-defined blocker patterns — ordered by specificity (most specific first)
BLOCKER_PATTERNS: list[BlockerPattern] = [
    # --- Sync I/O: time.sleep() ---
    BlockerPattern(
        name="sync_sleep",
        display_name="Blocking Sleep",
        frame_regex=r"time\.sleep|asyncio\.sleep\(0\)",  # sync sleep or misused asyncio.sleep(0)
        category="sync_io",
        severity="high",
        description="Synchronous time.sleep() inside async handler blocks entire event loop. "
                    "Use await asyncio.sleep() instead.",
    ),

    # --- Sync I/O: blocking socket / requests ---
    BlockerPattern(
        name="sync_socket",
        display_name="Blocking Socket I/O",
        frame_regex=r"(socket\.(recv|send|connect|accept)|select\.select|ssl\..*_read|urllib\.request|requests\.(get|post|put|delete))",
        category="sync_io",
        severity="high",
        description="Blocking network I/O in async context. Use aiohttp, asyncpg, or run in executor.",
    ),

    # --- Sync I/O: file operations ---
    BlockerPattern(
        name="sync_file_io",
        display_name="Blocking File I/O",
        frame_regex=r"(open\(|read\(|write\(|os\.(read|write|fsync|fdatasync)|pathlib\..*read.*|pathlib\..*write.*|with open)",
        category="sync_io",
        severity="medium",
        description="Blocking file I/O in async handler. Use aiofiles or run_in_executor.",
    ),

    # --- JSON: large json.loads/dumps ---
    BlockerPattern(
        name="json_loads",
        display_name="Large JSON Deserialization",
        frame_regex=r"json\.loads|ujson\.loads|orjson\.loads|simdjson\.loads",
        category="json",
        severity="medium",
        description="Large json.loads() blocks event loop. Consider streaming parsers (ijson) or run_in_executor.",
    ),

    BlockerPattern(
        name="json_dumps",
        display_name="Large JSON Serialization",
        frame_regex=r"json\.dumps|ujson\.dumps|orjson\.dumps",
        category="json",
        severity="medium",
        description="Large json.dumps() blocks event loop. Stream output or run in executor.",
    ),

    # --- CPU: tight loops / computation ---
    BlockerPattern(
        name="cpu_spin",
        display_name="CPU Spin / Tight Loop",
        frame_regex=r"(compute|crunch|spin|batch|process_batch|aggregate|transform|worker|run_task|execute|calculate|encode|decode)",
        category="cpu",
        severity="high",
        description="CPU-intensive computation without yielding. Offload to process pool executor.",
    ),

    # --- Specific known CPU patterns ---
    BlockerPattern(
        name="prime_sieve",
        display_name="Prime Sieve / Factorization",
        frame_regex=r"(sieve|factor|isqrt|prime|eratosthenes)",
        category="cpu",
        severity="high",
        description="Mathematical computation (prime sieve, factorization) blocks event loop.",
    ),

    BlockerPattern(
        name="crypto_hash",
        display_name="Cryptographic Hashing",
        frame_regex=r"(hashlib\.(md5|sha1|sha256|sha512)|bcrypt|scrypt|pbkdf2|argon2)",
        category="cpu",
        severity="medium",
        description="Crypto hashing is CPU-intensive. Use run_in_executor for large inputs.",
    ),

    # --- GC: garbage collection ---
    BlockerPattern(
        name="gc_collect",
        display_name="Garbage Collection Pause",
        frame_regex=r"(gc\.collect|_PyGC_Collect|collect\(|PyGC_Collect)",
        category="gc",
        severity="medium",
        description="Garbage collection pause. Consider tuning gc thresholds or using generational GC.",
    ),

    # --- Event loop internals (fallback - lowest priority) ---
    # Only match Python event-loop function names, NOT system calls like epoll_wait
    # NOTE: This pattern is for DIAGNOSTIC purposes only - it is excluded from blocker alerts
    # because "event loop waiting for I/O" is normal behavior, not a blocker.
    # It can be used for debugging but is filtered out of alert emission.
    BlockerPattern(
        name="event_loop_idle",
        display_name="Event Loop Idle/Waiting",
        frame_regex=r"^(_run_once|_process_events|_run_timers|_selector_select|select\.select|asyncio\.run|asyncio\.get_event_loop)$",
        category="event_loop",
        severity="low",
        description="Event loop waiting for I/O. Normal behavior - not a blocker.",
    ),
]


# ---------------------------------------------------------------------------
# Data Classes
# ---------------------------------------------------------------------------

@dataclass
class BlockerAlert:
    """
    A detected event-loop blocker event.

    This is serialized to JSON and sent over WebSocket to the React dashboard.
    """
    pid: int
    timestamp: float
    blocker_type: str          # e.g., "sync_sleep", "json_loads"
    display_name: str          # e.g., "Blocking Sleep"
    category: str              # sync_io, cpu, json, gc, event_loop
    severity: str              # low, medium, high
    top_frame: str             # The frame that matched the pattern
    stack_sample: str          # Full stack as folded string for context
    count: int = 1             # How many samples matched this blocker in current window
    description: str = ""      # Human-readable explanation

    def to_dict(self) -> dict:
        """Serialize for WebSocket/JSON."""
        return {
            "pid": self.pid,
            "timestamp": self.timestamp,
            "blocker_type": self.blocker_type,
            "display_name": self.display_name,
            "category": self.category,
            "severity": self.severity,
            "top_frame": self.top_frame,
            "stack_sample": self.stack_sample,
            "count": self.count,
            "description": self.description,
        }


@dataclass
class BlockerWindow:
    """
    Aggregated blocker data over a time window (e.g., 2 seconds).

    Used to avoid flooding the WebSocket with individual sample alerts.
    """
    window_start: float
    window_end: float
    alerts: dict[str, BlockerAlert] = field(default_factory=dict)  # keyed by blocker_type

    def add_sample_match(self, alert: BlockerAlert) -> None:
        """Add or merge a blocker alert from a single sample."""
        key = alert.blocker_type
        if key in self.alerts:
            # Increment count, keep most recent timestamp
            existing = self.alerts[key]
            self.alerts[key] = BlockerAlert(
                pid=existing.pid,
                timestamp=alert.timestamp,
                blocker_type=existing.blocker_type,
                display_name=existing.display_name,
                category=existing.category,
                severity=existing.severity,
                top_frame=existing.top_frame,
                stack_sample=existing.stack_sample,
                count=existing.count + 1,
                description=existing.description,
            )
        else:
            self.alerts[key] = alert

    def get_alerts(self) -> list[BlockerAlert]:
        """Return all aggregated alerts for this window."""
        return list(self.alerts.values())


# ---------------------------------------------------------------------------
# Detection Engine
# ---------------------------------------------------------------------------

class BlockerDetector:
    """
    Detects event-loop blockers from a stream of StackSamples.

    Usage:
        detector = BlockerDetector()

        # For each batch of samples from sampler:
        alerts = detector.process_samples(samples)

        # alerts is a list of BlockerAlert objects ready for WebSocket
    """

    def __init__(
        self,
        patterns: list[BlockerPattern] | None = None,
        min_samples_for_alert: int = 2,
    ):
        """
        Args:
            patterns: Custom blocker patterns (defaults to BLOCKER_PATTERNS)
            min_samples_for_alert: Minimum matching samples before emitting alert
                                   (reduces noise from single-sample matches)
        """
        self.patterns = patterns or BLOCKER_PATTERNS
        self.min_samples = min_samples_for_alert
        self._current_window: BlockerWindow | None = None
        self._window_duration = 2.0  # seconds

    def _match_frame(self, frame_name: str) -> BlockerPattern | None:
        """Check if a frame name matches any blocker pattern."""
        for pattern in self.patterns:
            if re.search(pattern.frame_regex, frame_name, re.IGNORECASE):
                return pattern
        return None

    def _sample_to_folded(self, sample: StackSample) -> str:
        """Convert a StackSample to folded string format."""
        if not sample.frames:
            return "[empty]"
        return ";".join(f.name for f in sample.frames)

    def _create_alert(self, sample: StackSample, pattern: BlockerPattern, top_frame: str) -> BlockerAlert:
        """Create a BlockerAlert from a matching sample."""
        return BlockerAlert(
            pid=sample.pid,
            timestamp=sample.timestamp,
            blocker_type=pattern.name,
            display_name=pattern.display_name,
            category=pattern.category,
            severity=pattern.severity,
            top_frame=top_frame,
            stack_sample=self._sample_to_folded(sample),
            count=1,
            description=pattern.description,
        )

    def detect_in_sample(self, sample: StackSample) -> list[BlockerAlert]:
        """
        Check a single sample for blocker patterns.

        Returns list of matching BlockerAlerts (usually 0 or 1).

        Checks frames from OUTERMOST to INNERMOST (actual call order) so we
        detect user-level blockers (sync_sleep, json_loads) before falling
        back to event-loop machinery patterns.

        NOTE: The 'event_loop_idle' pattern is excluded from alerts because
        event loop waiting for I/O is normal behavior, not a blocker.  Such
        frames are skipped and the walk continues so a real blocker below the
        event-loop machinery is still reported.
        """
        alerts = []

        if not sample.frames:
            return alerts

        # Walk outermost → innermost (user handler → library call → _run_once).
        # event_loop_idle frames are normal waiting, so skip them instead of
        # stopping the walk; otherwise a blocker below the event loop would be
        # hidden.
        for frame in sample.frames:
            pattern = self._match_frame(frame.name)
            if pattern is None:
                continue
            if pattern.name == "event_loop_idle":
                continue
            alert = self._create_alert(sample, pattern, frame.name)
            alerts.append(alert)
            break  # Only report the first (most user-relevant) match

        return alerts

    def process_samples(self, samples: list[StackSample]) -> list[BlockerAlert]:
        """
        Process a batch of samples, return aggregated alerts for the current window.

        This implements time-windowed aggregation to reduce WebSocket traffic.
        Only returns alerts from the CURRENT window that meet the minimum sample threshold.
        Use flush() on shutdown to get any remaining alerts from the final window.
        """
        now = samples[0].timestamp if samples else 0.0

        # Initialize or rotate window
        if self._current_window is None or now - self._current_window.window_start >= self._window_duration:
            # Start new window (previous window's alerts were already returned in prior calls)
            self._current_window = BlockerWindow(
                window_start=now,
                window_end=now + self._window_duration,
            )

        # Process samples into current window
        for sample in samples:
            matches = self.detect_in_sample(sample)
            for alert in matches:
                self._current_window.add_sample_match(alert)

        # Filter by minimum sample count - only return current window alerts
        filtered = [
            alert for alert in self._current_window.get_alerts()
            if alert.count >= self.min_samples
        ]

        return filtered

    def flush(self) -> list[BlockerAlert]:
        """Flush current window (call on shutdown)."""
        if self._current_window is None:
            return []
        alerts = self._current_window.get_alerts()
        self._current_window = None
        return [a for a in alerts if a.count >= self.min_samples]


# ---------------------------------------------------------------------------
# High-Level Convenience Function
# ---------------------------------------------------------------------------

def detect_blockers(
    samples: list[StackSample],
    patterns: list[BlockerPattern] | None = None,
    min_samples: int = 2,
) -> list[BlockerAlert]:
    """
    One-shot blocker detection for a batch of samples.

    Use this for snapshot analysis (not streaming). For streaming, use BlockerDetector.

    Args:
        samples: List of StackSample objects
        patterns: Custom patterns (defaults to BLOCKER_PATTERNS)
        min_samples: Minimum matching samples to report

    Returns:
        List of BlockerAlert objects
    """
    detector = BlockerDetector(patterns=patterns, min_samples_for_alert=min_samples)
    return detector.process_samples(samples)


# ---------------------------------------------------------------------------
# Correlated Python + Kernel Sleep Detection
# ---------------------------------------------------------------------------

_KERNEL_SLEEP_RE = re.compile(r"nanosleep", re.IGNORECASE)


def _kernel_sleep_frame(kernel_sample: StackSample) -> RawFrame | None:
    """Return the first kernel frame indicating a sleep, or None."""
    for frame in kernel_sample.frames:
        if _KERNEL_SLEEP_RE.search(frame.name):
            return frame
    return None


def detect_blockers_correlated(
    python_samples: list[StackSample],
    kernel_samples: list[StackSample],
    min_samples: int = 1,
    max_skew: float = 1.0,
) -> list[BlockerAlert]:
    """Correlate Python stack samples with kernel sleep samples by thread id.

    ``time.sleep`` is a C/builtin function and usually does not appear in
    ``sys._current_frames()`` output, while external /proc sampling exposes the
    kernel ``nanosleep`` frame.  Pairing the two by tid lets the detector report
    a ``sync_sleep`` blocker with the full Python stack (including the hidden
    async route/helper) instead of only a kernel symbol.

    Args:
        python_samples: StackSample objects with Python frames (e.g. TachyonSampler).
        kernel_samples: StackSample objects with kernel frames (e.g. SignalSampler).
        min_samples: Minimum correlated occurrences before reporting.
        max_skew: Maximum timestamp difference between paired samples.
    """
    from tachyonpulse.sampler.engine import RawFrame, StackSample

    kernel_by_tid: dict[int, list[tuple[StackSample, RawFrame]]] = {}
    for kernel_sample in kernel_samples:
        sleep_frame = _kernel_sleep_frame(kernel_sample)
        if sleep_frame is not None:
            kernel_by_tid.setdefault(kernel_sample.tid, []).append((kernel_sample, sleep_frame))

    detector = BlockerDetector(min_samples_for_alert=1)
    alerts_by_key: dict[tuple[str, str], BlockerAlert] = {}

    for python_sample in python_samples:
        candidates = kernel_by_tid.get(python_sample.tid, [])
        if not candidates or not python_sample.frames:
            continue
        kernel_sample, sleep_frame = min(
            candidates,
            key=lambda pair: abs(pair[0].timestamp - python_sample.timestamp),
        )
        if abs(python_sample.timestamp - kernel_sample.timestamp) > max_skew:
            continue

        combined = StackSample(
            pid=python_sample.pid,
            tid=python_sample.tid,
            timestamp=max(python_sample.timestamp, kernel_sample.timestamp),
            frames=list(python_sample.frames) + [
                RawFrame(filename="[kernel]", lineno=0, name=sleep_frame.name),
                RawFrame(filename="[kernel]", lineno=0, name="time.sleep"),
            ],
        )
        for alert in detector.detect_in_sample(combined):
            key = (alert.blocker_type, alert.stack_sample)
            if key in alerts_by_key:
                alerts_by_key[key].count += 1
                alerts_by_key[key].timestamp = alert.timestamp
            else:
                alerts_by_key[key] = alert

    return [alert for alert in alerts_by_key.values() if alert.count >= min_samples]


# ---------------------------------------------------------------------------
# Pattern Registration (for extensibility)
# ---------------------------------------------------------------------------

def register_pattern(pattern: BlockerPattern) -> None:
    """Register a custom blocker pattern (adds to global BLOCKER_PATTERNS)."""
    BLOCKER_PATTERNS.insert(0, pattern)  # Insert at front for higher priority


def unregister_pattern(name: str) -> bool:
    """Remove a pattern by name. Returns True if found and removed."""
    for i, p in enumerate(BLOCKER_PATTERNS):
        if p.name == name:
            BLOCKER_PATTERNS.pop(i)
            return True
    return False


def list_patterns() -> list[BlockerPattern]:
    """Return all registered patterns."""
    return BLOCKER_PATTERNS.copy()