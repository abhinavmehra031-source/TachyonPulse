"""
tests/test_blocker.py
---------------------
Unit tests for the blocker detection module.
"""

from __future__ import annotations

import time

import pytest

from tachyonpulse.sampler.engine import RawFrame, StackSample
from tachyonpulse.monitor.blocker import (
    BlockerAlert,
    BlockerDetector,
    BlockerPattern,
    BLOCKER_PATTERNS,
    detect_blockers,
    list_patterns,
    register_pattern,
    unregister_pattern,
)


# ---------------------------------------------------------------------------
# Test Helpers
# ---------------------------------------------------------------------------

def make_sample(frames: list[str], pid: int = 12345, timestamp: float | None = None) -> StackSample:
    """Create a StackSample from a list of frame names."""
    if timestamp is None:
        timestamp = time.monotonic()
    return StackSample(
        pid=pid,
        tid=pid,
        timestamp=timestamp,
        frames=[RawFrame("test.py", i, name) for i, name in enumerate(frames)],
    )


# ---------------------------------------------------------------------------
# BlockerPattern Tests
# ---------------------------------------------------------------------------

class TestBlockerPatterns:
    def test_default_patterns_exist(self):
        patterns = list_patterns()
        assert len(patterns) >= 8  # sync_sleep, sync_socket, sync_file_io, json_loads, json_dumps, cpu_spin, prime_sieve, crypto_hash, gc_collect, event_loop_idle

        # Check key patterns exist by name
        names = {p.name for p in patterns}
        assert "sync_sleep" in names
        assert "json_loads" in names
        assert "cpu_spin" in names
        assert "prime_sieve" in names
        assert "gc_collect" in names

    def test_pattern_fields(self):
        pattern = BLOCKER_PATTERNS[0]
        assert isinstance(pattern.name, str)
        assert isinstance(pattern.display_name, str)
        assert isinstance(pattern.frame_regex, str)
        assert isinstance(pattern.category, str)
        assert isinstance(pattern.severity, str)
        assert isinstance(pattern.description, str)

    def test_pattern_categories(self):
        categories = {p.category for p in BLOCKER_PATTERNS}
        assert "sync_io" in categories
        assert "cpu" in categories
        assert "json" in categories
        assert "gc" in categories
        assert "event_loop" in categories

    def test_register_unregister_pattern(self):
        custom = BlockerPattern(
            name="custom_test",
            display_name="Custom Test",
            frame_regex=r"custom_func",
            category="test",
            severity="low",
            description="Test pattern",
        )
        register_pattern(custom)
        try:
            assert "custom_test" in {p.name for p in list_patterns()}
            assert unregister_pattern("custom_test") is True
            assert "custom_test" not in {p.name for p in list_patterns()}
        finally:
            # Cleanup in case test fails
            unregister_pattern("custom_test")


# ---------------------------------------------------------------------------
# BlockerDetector Tests
# ---------------------------------------------------------------------------

class TestBlockerDetector:
    def test_detect_sync_sleep(self):
        detector = BlockerDetector(min_samples_for_alert=1)
        sample = make_sample(["handler", "time.sleep", "epoll_wait"])
        alerts = detector.detect_in_sample(sample)

        assert len(alerts) == 1
        assert alerts[0].blocker_type == "sync_sleep"
        assert alerts[0].category == "sync_io"
        assert alerts[0].severity == "high"
        assert alerts[0].top_frame == "time.sleep"

    def test_detect_json_loads(self):
        detector = BlockerDetector(min_samples_for_alert=1)
        sample = make_sample(["handler", "json.loads", "_run_once"])
        alerts = detector.detect_in_sample(sample)

        assert len(alerts) == 1
        assert alerts[0].blocker_type == "json_loads"
        assert alerts[0].category == "json"

    def test_detect_prime_sieve(self):
        detector = BlockerDetector(min_samples_for_alert=1)
        sample = make_sample(["handler", "sieve", "isqrt", "_run_once"])
        alerts = detector.detect_in_sample(sample)

        assert len(alerts) == 1
        assert alerts[0].blocker_type == "prime_sieve"
        assert alerts[0].category == "cpu"

    def test_no_match_returns_empty(self):
        detector = BlockerDetector(min_samples_for_alert=1)
        sample = make_sample(["handler", "await", "asyncio.sleep", "_run_once"])
        alerts = detector.detect_in_sample(sample)

        assert len(alerts) == 0  # asyncio.sleep is NOT a blocker

    def test_innermost_match_priority(self):
        """Most specific (innermost) frame should match first."""
        detector = BlockerDetector(min_samples_for_alert=1)
        # Both json.loads and cpu_spin could match, but json.loads is more specific
        sample = make_sample(["handler", "json.loads", "while True:", "_run_once"])
        alerts = detector.detect_in_sample(sample)

        assert len(alerts) == 1
        # json_loads pattern comes before cpu_spin in BLOCKER_PATTERNS
        assert alerts[0].blocker_type == "json_loads"

    def test_empty_frames_returns_empty(self):
        detector = BlockerDetector(min_samples_for_alert=1)
        sample = StackSample(pid=1, tid=1, timestamp=0.0, frames=[])
        alerts = detector.detect_in_sample(sample)
        assert len(alerts) == 0


# ---------------------------------------------------------------------------
# Windowed Aggregation Tests
# ---------------------------------------------------------------------------

class TestBlockerWindowAggregation:
    def test_aggregates_multiple_samples(self):
        detector = BlockerDetector(min_samples_for_alert=2)

        # First sample - window starts
        t1 = time.monotonic()
        sample1 = make_sample(["handler", "time.sleep", "_run_once"], timestamp=t1)
        alerts1 = detector.process_samples([sample1])
        assert len(alerts1) == 0  # Below min_samples threshold

        # Second sample - same window, same blocker
        sample2 = make_sample(["handler", "time.sleep", "_run_once"], timestamp=t1 + 0.1)
        alerts2 = detector.process_samples([sample2])

        # Should now have 1 alert with count=2
        assert len(alerts2) == 1
        assert alerts2[0].count == 2
        assert alerts2[0].blocker_type == "sync_sleep"

    def test_different_blockers_not_merged(self):
        detector = BlockerDetector(min_samples_for_alert=1)

        t1 = time.monotonic()
        sample1 = make_sample(["handler", "time.sleep", "_run_once"], timestamp=t1)
        sample2 = make_sample(["handler", "json.loads", "_run_once"], timestamp=t1 + 0.1)

        alerts = detector.process_samples([sample1, sample2])

        assert len(alerts) == 2
        types = {a.blocker_type for a in alerts}
        assert "sync_sleep" in types
        assert "json_loads" in types

    def test_window_rotation(self):
        detector = BlockerDetector(min_samples_for_alert=1)

        t1 = time.monotonic()
        sample1 = make_sample(["handler", "time.sleep", "_run_once"], timestamp=t1)
        detector.process_samples([sample1])

        # Advance time beyond window duration (default 2s)
        t2 = t1 + 2.5
        sample2 = make_sample(["handler", "time.sleep", "_run_once"], timestamp=t2)
        alerts = detector.process_samples([sample2])

        # Old window flushed, new window started
        assert len(alerts) == 1
        assert alerts[0].count == 1  # Fresh count in new window

    def test_flush_returns_pending(self):
        detector = BlockerDetector(min_samples_for_alert=1)
        t1 = time.monotonic()
        sample = make_sample(["handler", "time.sleep", "_run_once"], timestamp=t1)
        detector.process_samples([sample])

        flushed = detector.flush()
        assert len(flushed) == 1
        assert flushed[0].blocker_type == "sync_sleep"

        # Second flush returns empty
        assert detector.flush() == []


# ---------------------------------------------------------------------------
# detect_blockers() One-Shot Function Tests
# ---------------------------------------------------------------------------

class TestDetectBlockersFunction:
    def test_one_shot_detection(self):
        samples = [
            make_sample(["handler", "time.sleep", "_run_once"]),
            make_sample(["handler", "time.sleep", "_run_once"]),
            make_sample(["handler", "json.loads", "_run_once"]),
        ]
        alerts = detect_blockers(samples, min_samples=2)

        assert len(alerts) == 1
        assert alerts[0].blocker_type == "sync_sleep"
        assert alerts[0].count == 2

    def test_custom_patterns(self):
        custom = BlockerPattern(
            name="custom_block",
            display_name="Custom Block",
            frame_regex=r"my_blocking_func",
            category="custom",
            severity="high",
            description="Custom blocker",
        )
        samples = [make_sample(["handler", "my_blocking_func", "_run_once"])]
        alerts = detect_blockers(samples, patterns=[custom], min_samples=1)

        assert len(alerts) == 1
        assert alerts[0].blocker_type == "custom_block"
        assert alerts[0].category == "custom"


# ---------------------------------------------------------------------------
# BlockerAlert Serialization Tests
# ---------------------------------------------------------------------------

class TestBlockerAlertSerialization:
    def test_to_dict(self):
        alert = BlockerAlert(
            pid=12345,
            timestamp=1234567890.0,
            blocker_type="sync_sleep",
            display_name="Blocking Sleep",
            category="sync_io",
            severity="high",
            top_frame="time.sleep",
            stack_sample="handler;time.sleep;_run_once",
            count=5,
            description="Test description",
        )
        d = alert.to_dict()

        assert d["pid"] == 12345
        assert d["blocker_type"] == "sync_sleep"
        assert d["count"] == 5
        assert d["top_frame"] == "time.sleep"
        assert all(k in d for k in ["pid", "timestamp", "blocker_type", "display_name",
                                     "category", "severity", "top_frame", "stack_sample",
                                     "count", "description"])


# ---------------------------------------------------------------------------
# Integration: Real Chaos Target Patterns
# ---------------------------------------------------------------------------

class TestChaosTargetPatterns:
    """Test that our patterns catch the actual chaos target endpoints."""

    def test_leak_endpoint_pattern(self):
        """Memory leak endpoint allocates bytes - no specific blocker pattern needed."""
        detector = BlockerDetector(min_samples_for_alert=1)
        sample = make_sample(["handler", "os.urandom", "leak", "_run_once"])
        alerts = detector.detect_in_sample(sample)
        # os.urandom not in patterns - no alert expected
        assert len(alerts) == 0

    def test_cpu_endpoint_pattern(self):
        """Prime sieve endpoint should trigger prime_sieve pattern."""
        detector = BlockerDetector(min_samples_for_alert=1)
        sample = make_sample(["handler", "cpu_spike", "_sieve", "isqrt", "_run_once"])
        alerts = detector.detect_in_sample(sample)

        # Should match prime_sieve or cpu_spin
        assert len(alerts) >= 1
        assert alerts[0].category == "cpu"

    def test_block_endpoint_pattern(self):
        """time.sleep() in async handler should trigger sync_sleep."""
        detector = BlockerDetector(min_samples_for_alert=1)
        sample = make_sample(["handler", "blocker", "time.sleep", "_run_once"])
        alerts = detector.detect_in_sample(sample)

        assert len(alerts) == 1
        assert alerts[0].blocker_type == "sync_sleep"

    def test_json_load_endpoint_pattern(self):
        """json.loads in async handler should trigger json_loads."""
        detector = BlockerDetector(min_samples_for_alert=1)
        sample = make_sample(["handler", "json_load", "json.loads", "_run_once"])
        alerts = detector.detect_in_sample(sample)

        assert len(alerts) == 1
        assert alerts[0].blocker_type == "json_loads"

    def test_async_chain_endpoint_no_blocker(self):
        """async-chain endpoint uses await asyncio.sleep - NOT a blocker."""
        detector = BlockerDetector(min_samples_for_alert=1)
        sample = make_sample(["handler", "async_chain", "_level1", "_level2", "_level3", "asyncio.sleep", "_run_once"])
        alerts = detector.detect_in_sample(sample)

        # asyncio.sleep should NOT trigger sync_sleep
        assert len(alerts) == 0


# ---------------------------------------------------------------------------
# Run with: pytest tests/test_blocker.py -v
# ---------------------------------------------------------------------------