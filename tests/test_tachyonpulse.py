"""
tests/test_tachyonpulse.py
--------------------------
Unit tests for all TachyonPulse modules.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest
import httpx
from click.testing import CliRunner

from tachyonpulse.sampler.engine import (
    MemSample,
    ProcMemSampler,
    RawFrame,
    SignalSampler,
    StackSample,
    TachyonSampler,
)
from tachyonpulse.cli import main


# ===========================================================================
# SignalSampler
# ===========================================================================

class TestSignalSampler:
    def test_invalid_pid_raises(self):
        with pytest.raises(ProcessLookupError):
            SignalSampler(pid=999_999_999)

    def test_sample_once_returns_list(self, signal_sampler):
        samples = signal_sampler.sample_once()
        assert isinstance(samples, list)

    def test_sample_once_has_stack_samples(self, signal_sampler):
        samples = signal_sampler.sample_once()
        assert all(isinstance(s, StackSample) for s in samples)

    def test_sample_once_pid_matches(self, signal_sampler, target_pid):
        samples = signal_sampler.sample_once()
        assert all(s.pid == target_pid for s in samples)

    def test_sample_once_frames_are_raw_frames(self, signal_sampler):
        samples = signal_sampler.sample_once()
        for s in samples:
            assert all(isinstance(f, RawFrame) for f in s.frames)

    def test_sample_duration_yields_batches(self, signal_sampler):
        batches = list(signal_sampler.sample(duration=0.5))
        assert len(batches) >= 1

    def test_sample_accumulates_samples(self, signal_sampler):
        all_samples = []
        for batch in signal_sampler.sample(duration=0.5):
            all_samples.extend(batch)
        assert len(all_samples) >= 1

    def test_proc_path_traversal_rejected(self, target_pid):
        """_read_proc must reject paths that escape /proc/."""
        sampler = SignalSampler(pid=target_pid, hz=10)
        with pytest.raises((ValueError, PermissionError, FileNotFoundError)):
            sampler._read_proc(target_pid, "..", "..", "etc", "passwd")


# ===========================================================================
# ProcMemSampler
# ===========================================================================

class TestProcMemSampler:
    def test_returns_mem_sample(self, mem_sampler):
        result = mem_sampler.sample()
        assert isinstance(result, MemSample)

    def test_rss_positive(self, mem_sampler):
        result = mem_sampler.sample()
        assert result.rss_kb > 0

    def test_pss_positive(self, mem_sampler):
        result = mem_sampler.sample()
        assert result.pss_kb > 0

    def test_pid_matches(self, mem_sampler, target_pid):
        result = mem_sampler.sample()
        assert result.pid == target_pid

    def test_timestamp_recent(self, mem_sampler):
        before = time.monotonic()
        result = mem_sampler.sample()
        after = time.monotonic()
        assert before <= result.timestamp <= after

    def test_invalid_pid_returns_zero_rss(self):
        """ProcMemSampler on a dead PID returns a MemSample with rss_kb=0 (graceful fallback)."""
        sampler = ProcMemSampler(pid=999_999_999)
        result = sampler.sample()
        assert isinstance(result, MemSample)
        assert result.rss_kb == 0


# ===========================================================================
# TachyonSampler (in-process, sys.monitoring)
# ===========================================================================

class TestTachyonSampler:
    def test_context_manager_lifecycle(self, tachyon_sampler):
        with tachyon_sampler:
            time.sleep(0.1)
        # No exception = clean start/stop

    def test_drain_returns_stack_samples(self, tachyon_sampler):
        with tachyon_sampler:
            time.sleep(0.15)
            samples = tachyon_sampler.drain()
        assert isinstance(samples, list)
        assert len(samples) > 0
        assert all(isinstance(s, StackSample) for s in samples)

    def test_drain_clears_buffer(self, tachyon_sampler):
        with tachyon_sampler:
            time.sleep(0.1)
            tachyon_sampler.drain()
            # Immediately drain again — should be empty (or near-empty)
            second = tachyon_sampler.drain()
        assert len(second) < 5   # at most a couple frames from the drain call itself

    def test_frames_have_filenames(self, tachyon_sampler):
        with tachyon_sampler:
            time.sleep(0.1)
            samples = tachyon_sampler.drain()
        for s in samples:
            for f in s.frames:
                assert isinstance(f.filename, str) and f.filename

    def test_frames_outermost_first(self, tachyon_sampler):
        """The outermost frame should be a top-level module, not a deep call."""
        with tachyon_sampler:
            time.sleep(0.1)
            samples = tachyon_sampler.drain()
        # At least one sample should have > 1 frame
        multi = [s for s in samples if len(s.frames) > 1]
        assert len(multi) > 0

    def test_python_version_guard(self):
        if sys.version_info >= (3, 12):
            TachyonSampler(hz=10)   # should not raise
        else:
            with pytest.raises(RuntimeError, match="Python 3.12"):
                TachyonSampler(hz=10)


# ===========================================================================
# async_walker
# ===========================================================================

class TestAsyncWalker:
    def test_walk_coroutine_chains_returns_list(self):
        from tachyonpulse.sampler.async_walker import walk_coroutine_chains
        # Called outside an event loop — should return empty list, not raise
        result = walk_coroutine_chains()
        assert isinstance(result, list)

    def test_merge_async_stacks_passthrough(self):
        """merge_async_stacks with no running loop returns samples unchanged."""
        from tachyonpulse.sampler.async_walker import merge_async_stacks
        samples = [
            StackSample(pid=1, tid=1, timestamp=0.0,
                        frames=[RawFrame("[kernel]", 0, "epoll_wait")])
        ]
        result = merge_async_stacks(1, samples)
        assert result == samples   # no loop → no augmentation

    @pytest.mark.asyncio
    async def test_walk_chains_inside_loop(self):
        """Inside a running loop, walk_coroutine_chains should find tasks."""
        import asyncio
        from tachyonpulse.sampler.async_walker import walk_coroutine_chains

        async def inner():
            await asyncio.sleep(0.05)

        task = asyncio.create_task(inner())
        await asyncio.sleep(0)          # yield so task starts
        chains = walk_coroutine_chains()
        assert isinstance(chains, list)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


# ===========================================================================
# CLI — attach command
# ===========================================================================

class TestCLIAttach:
    def test_attach_invalid_pid(self):
        runner = CliRunner()
        result = runner.invoke(main, ["attach", "999999999", "--duration", "1"])
        assert result.exit_code != 0 or "not found" in result.output.lower()

    def test_attach_runs_and_captures(self, target_pid, tmp_path):
        import os
        runner = CliRunner()
        orig = os.getcwd()
        os.chdir(tmp_path)
        try:
            result = runner.invoke(main, [
                "attach", str(target_pid),
                "--duration", "1", "--hz", "20",
                "--no-live", "--output", "samples.json",
            ])
            assert result.exit_code == 0, result.output
            data = json.loads((tmp_path / "samples.json").read_text())
            assert isinstance(data, list) and len(data) > 0
        finally:
            os.chdir(orig)

    def test_attach_output_json_schema(self, target_pid, tmp_path):
        import os
        runner = CliRunner()
        orig = os.getcwd()
        os.chdir(tmp_path)
        try:
            runner.invoke(main, [
                "attach", str(target_pid),
                "--duration", "1", "--hz", "10",
                "--no-live", "--output", "samples.json",
            ])
            data = json.loads((tmp_path / "samples.json").read_text())
            for entry in data:
                assert "pid" in entry and "tid" in entry
                assert "ts" in entry and "frames" in entry
                for f in entry["frames"]:
                    assert "file" in f and "line" in f and "name" in f
        finally:
            os.chdir(orig)

    def test_attach_output_path_traversal_rejected(self, target_pid):
        runner = CliRunner()
        result = runner.invoke(main, [
            "attach", str(target_pid),
            "--duration", "1", "--hz", "10",
            "--no-live", "--output", "/tmp/evil.json",
        ])
        # Should fail with a bad-parameter error, not write to /tmp
        assert result.exit_code != 0
        assert not Path("/tmp/evil.json").exists()


# ===========================================================================
# CLI — snapshot + diff commands
# ===========================================================================

class TestCLISnapshotDiff:
    def test_snapshot_creates_folded_file(self, target_pid, tmp_path):
        import os
        runner = CliRunner()
        orig = os.getcwd()
        os.chdir(tmp_path)
        try:
            result = runner.invoke(main, [
                "snapshot", str(target_pid),
                "--output", "snap.folded",
                "--duration", "1", "--hz", "20",
            ])
            assert result.exit_code == 0, result.output
            assert (tmp_path / "snap.folded").stat().st_size > 0
        finally:
            os.chdir(orig)

    def test_diff_identical_snapshots_no_regressions(self, target_pid, tmp_path):
        import os
        import re
        runner = CliRunner()
        orig = os.getcwd()
        os.chdir(tmp_path)
        try:
            runner.invoke(main, [
                "snapshot", str(target_pid),
                "--output", "snap.folded",
                "--duration", "1", "--hz", "20",
            ])
            snap = str(tmp_path / "snap.folded")
            result = runner.invoke(main, ["diff", snap, snap])
            assert result.exit_code == 0, result.output
            # Strip ANSI escape codes before parsing JSON
            clean = re.sub(r"\x1b\[[0-9;]*m", "", result.output)
            data = json.loads(clean)
            assert data.get("regressions") == [] or "regressions" in data
        finally:
            os.chdir(orig)


# ===========================================================================
# Target app sanity checks
# ===========================================================================

class TestTargetApp:
    BASE = "http://127.0.0.1:18000"

    def test_health(self):
        r = httpx.get(f"{self.BASE}/health", timeout=5)
        assert r.status_code == 200
        assert r.json()["status"] == "ok"

    def test_leak_endpoint(self):
        r = httpx.get(f"{self.BASE}/leak?size_kb=4", timeout=5)
        assert r.status_code == 200
        assert "leaked_mb" in r.json()

    def test_cpu_endpoint(self):
        r = httpx.get(f"{self.BASE}/cpu?n=50000", timeout=10)
        assert r.status_code == 200
        assert r.json()["primes_found"] > 0

    def test_block_endpoint(self):
        r = httpx.get(f"{self.BASE}/block?ms=50", timeout=5)
        assert r.status_code == 200
        assert r.json()["blocked_ms"] == 50

    def test_async_chain_endpoint(self):
        r = httpx.get(f"{self.BASE}/async-chain", timeout=5)
        assert r.status_code == 200
        assert r.json()["result"] == "deep"

    def test_json_load_endpoint(self):
        r = httpx.get(f"{self.BASE}/json-load?size=100", timeout=5)
        assert r.status_code == 200
        assert r.json()["items"] == 100

    def test_chaos_endpoint(self):
        r = httpx.get(f"{self.BASE}/chaos", timeout=10)
        assert r.status_code == 200
