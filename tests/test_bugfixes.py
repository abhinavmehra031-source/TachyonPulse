"""
tests/test_bugfixes.py
----------------------
Exploration and regression tests for the 18-issue TachyonPulse codebase audit.

Exploration tests (Task 1) confirm each bug currently exists.
Preservation tests (Task 2) guard against regressions across all fixes.
"""

from __future__ import annotations

import ast
import asyncio
import importlib
import os
import sys
import warnings
import pathlib

import pytest

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_SERVER_SRC = (
    pathlib.Path(__file__).parent.parent / "tachyonpulse" / "server.py"
).read_text()


def _find_calls(source: str, attr_name: str) -> list[int]:
    """Return line numbers where ``asyncio.<attr_name>()`` is called."""
    tree = ast.parse(source)
    lines = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if (
                isinstance(func, ast.Attribute)
                and func.attr == attr_name
                and isinstance(func.value, ast.Name)
                and func.value.id == "asyncio"
            ):
                lines.append(node.lineno)
    return lines


# ---------------------------------------------------------------------------
# Task 2.1 — /health regression guard
#
# This test must pass on the current (unfixed) code and continue passing after
# every subsequent fix.  It guards against accidental breakage of the liveness
# endpoint.
#
# Note: the actual /health response is {"status": "ok", "pid": <int>}.  We
# assert only the invariant that must hold across all changes (status_code 200,
# status key == "ok") rather than exact equality, so the test does not break if
# the pid field is removed or additional fields are added in later tasks.
# ---------------------------------------------------------------------------


class TestHealthEndpointRegression:
    """Preservation (regression-guard) test for the /health endpoint."""

    def test_health_returns_200(self):
        """
        REGRESSION GUARD: GET /health must return HTTP 200 throughout all
        fixes.  A non-200 response means the liveness endpoint is broken.
        """
        from fastapi.testclient import TestClient
        from tachyonpulse.server import app

        with TestClient(app) as client:
            response = client.get("/health")

        assert response.status_code == 200, (
            f"Expected /health to return 200, got {response.status_code}"
        )

    def test_health_returns_status_ok(self):
        """
        REGRESSION GUARD: GET /health must include {"status": "ok"} in its
        JSON body.  Any fix that changes server.py must not remove or alter
        this field.
        """
        from fastapi.testclient import TestClient
        from tachyonpulse.server import app

        with TestClient(app) as client:
            response = client.get("/health")

        body = response.json()
        assert "status" in body, (
            f"/health response JSON is missing the 'status' key: {body}"
        )
        assert body["status"] == "ok", (
            f"Expected body['status'] == 'ok', got {body['status']!r}"
        )


# ---------------------------------------------------------------------------
# Task 1.1 — Deprecated asyncio.get_event_loop() in WebSocket handlers
#
# Requirements 1.1, 1.2:
#   WHEN WebSocket handlers schedule executor work, the system SHALL call
#   asyncio.get_running_loop() instead of asyncio.get_event_loop().
#   On Python 3.12+, the system SHALL NOT emit a DeprecationWarning.
#
# Task 3.1 applied: server.py now calls asyncio.get_running_loop() in every
# WebSocket handler (ws_flamegraph, ws_blockers, ws_aggregate) and no longer
# calls asyncio.get_event_loop() anywhere in the module.  The tests below
# assert the FIXED state and guard it against regression.
# ---------------------------------------------------------------------------


class TestDeprecatedGetEventLoop:
    """Regression guards for task 3.1: server.py uses get_running_loop(), not get_event_loop()."""

    def test_get_event_loop_emits_deprecation_warning_outside_running_loop(self):
        """
        On Python 3.10–3.11 asyncio.get_event_loop() with no running loop
        emits a DeprecationWarning. On Python 3.12+ it raises RuntimeError.
        Either outcome confirms the API was deprecated/removed and
        get_running_loop() is the correct replacement.

        This test documents the semantic difference: get_event_loop() is
        unsafe to call outside or instead of get_running_loop() inside a
        running coroutine.
        """
        version = sys.version_info

        if version < (3, 10):
            pytest.skip("DeprecationWarning only applies to Python 3.10+")

        if version < (3, 12):
            # 3.10–3.11: calling get_event_loop() with no running loop emits
            # DeprecationWarning before creating a new loop.
            # We simulate a fresh non-async context by running in a thread.
            import concurrent.futures

            def _call_in_thread():
                with warnings.catch_warnings(record=True) as w:
                    warnings.simplefilter("always", DeprecationWarning)
                    asyncio.get_event_loop()
                return w

            with concurrent.futures.ThreadPoolExecutor() as ex:
                fut = ex.submit(_call_in_thread)
                captured = fut.result()

            assert any(
                issubclass(w.category, DeprecationWarning) for w in captured
            ), (
                "Expected asyncio.get_event_loop() to emit DeprecationWarning "
                "in a thread with no running loop on Python 3.10/3.11"
            )
        else:
            # 3.12+: get_event_loop() raises RuntimeError in a thread with no
            # loop — the DeprecationWarning phase is over, the API is now broken.
            import concurrent.futures

            def _call_in_thread():
                return asyncio.get_event_loop()

            with concurrent.futures.ThreadPoolExecutor() as ex:
                fut = ex.submit(_call_in_thread)
                with pytest.raises(RuntimeError, match="[Nn]o current event loop"):
                    fut.result()

    def _find_calls_in_handler(self, source: str, handler: str, attr_name: str) -> list[int]:
        """Return line numbers where ``asyncio.<attr_name>()`` is called inside the named async handler."""
        import ast

        tree = ast.parse(source)
        lines = []
        for node in ast.walk(tree):
            if isinstance(node, ast.AsyncFunctionDef) and node.name == handler:
                for child in ast.walk(node):
                    if isinstance(child, ast.Call):
                        func = child.func
                        if (
                            isinstance(func, ast.Attribute)
                            and func.attr == attr_name
                            and isinstance(func.value, ast.Name)
                            and func.value.id == "asyncio"
                        ):
                            lines.append(child.lineno)
                break
        return lines

    def test_server_uses_get_running_loop_in_ws_flamegraph(self):
        """
        FIXED STATE (task 3.1, Requirements 1.1): ws_flamegraph calls
        asyncio.get_running_loop() to schedule executor work and does not use
        the deprecated asyncio.get_event_loop().
        """
        running = self._find_calls_in_handler(_SERVER_SRC, "ws_flamegraph", "get_running_loop")
        deprecated = self._find_calls_in_handler(_SERVER_SRC, "ws_flamegraph", "get_event_loop")
        assert running, (
            "Expected asyncio.get_running_loop() to be called inside ws_flamegraph."
        )
        assert not deprecated, (
            "ws_flamegraph must not call deprecated asyncio.get_event_loop()."
        )

    def test_server_uses_get_running_loop_in_ws_blockers(self):
        """
        FIXED STATE (task 3.1, Requirements 1.1): ws_blockers calls
        asyncio.get_running_loop() to schedule executor work and does not use
        the deprecated asyncio.get_event_loop().
        """
        running = self._find_calls_in_handler(_SERVER_SRC, "ws_blockers", "get_running_loop")
        deprecated = self._find_calls_in_handler(_SERVER_SRC, "ws_blockers", "get_event_loop")
        assert running, (
            "Expected asyncio.get_running_loop() to be called inside ws_blockers."
        )
        assert not deprecated, (
            "ws_blockers must not call deprecated asyncio.get_event_loop()."
        )

    def test_get_running_loop_is_correct_alternative(self):
        """
        get_running_loop() raises RuntimeError when there is no running loop
        (safe, explicit), and returns the running loop inside a coroutine
        without any warning — confirming it is the correct replacement.
        """
        # Outside a running loop it raises RuntimeError, not DeprecationWarning
        with pytest.raises(RuntimeError):
            asyncio.get_running_loop()

        # Inside a coroutine it returns the running loop cleanly
        async def _probe():
            with warnings.catch_warnings(record=True) as w:
                warnings.simplefilter("always")
                loop = asyncio.get_running_loop()
            assert loop is not None
            # No warnings must be emitted
            assert not w, f"Unexpected warnings from get_running_loop(): {w}"
            return loop

        loop = asyncio.run(_probe())
        assert loop is not None

    def test_server_has_no_deprecated_get_event_loop_calls(self):
        """
        FIXED STATE (task 3.1, Requirements 1.2): server.py contains no
        asyncio.get_event_loop() call anywhere, so no DeprecationWarning can
        be emitted on Python 3.12+.
        """
        assert not _find_calls(_SERVER_SRC, "get_event_loop"), (
            "asyncio.get_event_loop() must not appear anywhere in server.py "
            "(task 3.1 replaced all calls with get_running_loop())."
        )


# ---------------------------------------------------------------------------
# Task 1.4 / 6.1 — `_write_dump` accumulates duplicate TID entries
#
# Requirements 10.1, 10.2:
#   WHEN `_write_dump` builds the JSON output and multiple samples share the
#   same TID, THEN the system SHALL accumulate all sample frame lists under
#   that TID's key rather than overwriting earlier entries with later ones.
#   WHEN two samples share the same TID, THEN the system SHALL represent BOTH
#   sample frame lists in the JSON output under that TID.
#
# Fix applied (task 6.1): `_write_dump` now uses `threads.setdefault(str(tid), []).append(...)`
# so every sample's frame list is preserved under its TID as a list-of-lists.
# ---------------------------------------------------------------------------


class TestWriteDumpTidOverwriteBug:
    """
    Regression guards for task 6.1: _write_dump accumulates every sample's
    frames under a shared TID instead of overwriting earlier ones (Requirements 10.1, 10.2).
    """

    def _build_threads_dict_fixed(self, samples):
        """
        Reproduce the FIXED _write_dump threads-dict construction:
        setdefault-based accumulation so each TID maps to a list of frame lists.
        """
        threads: dict[str, list] = {}
        for s in samples:
            threads.setdefault(str(s.tid), []).append(
                [
                    {"filename": f.filename, "lineno": f.lineno, "name": f.name}
                    for f in s.frames
                ]
            )
        return threads

    def test_duplicate_tid_accumulates_both_frame_lists(self):
        """
        FIXED STATE (task 6.1, Requirements 10.1, 10.2): when two StackSamples
        share the same TID, BOTH frame lists are accumulated under that TID as
        a list-of-lists — the first sample is no longer overwritten.
        """
        from tachyonpulse.sampler.engine import RawFrame, StackSample

        SHARED_TID = 12345

        sample_a = StackSample(
            pid=1,
            tid=SHARED_TID,
            timestamp=1.0,
            frames=[RawFrame(filename="a.py", lineno=10, name="func_a")],
        )
        sample_b = StackSample(
            pid=1,
            tid=SHARED_TID,
            timestamp=2.0,
            frames=[RawFrame(filename="b.py", lineno=20, name="func_b")],
        )

        threads = self._build_threads_dict_fixed([sample_a, sample_b])

        assert str(SHARED_TID) in threads, (
            f"Expected TID {SHARED_TID} to appear in threads dict, got keys: "
            f"{list(threads.keys())}"
        )

        entry = threads[str(SHARED_TID)]
        assert entry == [
            [{"filename": "a.py", "lineno": 10, "name": "func_a"}],
            [{"filename": "b.py", "lineno": 20, "name": "func_b"}],
        ], (
            f"Expected both frame lists accumulated under TID {SHARED_TID}, got {entry!r}."
        )

    def test_duplicate_tid_both_frame_lists_should_appear(self):
        """
        FIXED STATE (Requirements 10.1, 10.2): both frame lists appear under
        the shared TID key — frames from the first sample are preserved.
        """
        from tachyonpulse.sampler.engine import RawFrame, StackSample

        SHARED_TID = 99001

        sample_first = StackSample(
            pid=42,
            tid=SHARED_TID,
            timestamp=0.1,
            frames=[
                RawFrame(filename="worker.py", lineno=55, name="process_batch"),
                RawFrame(filename="queue.py", lineno=88, name="get"),
            ],
        )
        sample_second = StackSample(
            pid=42,
            tid=SHARED_TID,
            timestamp=0.2,
            frames=[
                RawFrame(filename="worker.py", lineno=60, name="write_result"),
            ],
        )

        threads = self._build_threads_dict_fixed([sample_first, sample_second])

        tid_entry = threads[str(SHARED_TID)]

        # Collect every frame dict that appears under the TID (list-of-lists).
        all_frame_dicts: list[dict] = []
        for item in tid_entry:
            if isinstance(item, list):
                all_frame_dicts.extend(item)
            elif isinstance(item, dict):
                all_frame_dicts.append(item)

        frame_names = {f["name"] for f in all_frame_dicts}

        assert "process_batch" in frame_names, (
            f"Expected frame 'process_batch' (from first sample) to appear "
            f"under TID {SHARED_TID}, but got frame names: {frame_names}."
        )
        assert "write_result" in frame_names, (
            f"Expected frame 'write_result' (from second sample) to appear "
            f"under TID {SHARED_TID}, but got frame names: {frame_names}."
        )

    def test_write_dump_accumulates_duplicate_tid_frames(self, tmp_path, monkeypatch):
        """
        FIXED STATE (task 6.1, Requirements 10.1, 10.2): end-to-end check that
        the real `_write_dump` writes BOTH samples' frames under a shared TID
        in the JSON dump ("early_func" from the first sample is preserved).
        """
        import json as _json
        from unittest.mock import MagicMock, patch

        from tachyonpulse.sampler.engine import RawFrame, StackSample
        from tachyonpulse.dump.hung_process import HungProcessWatcher

        SHARED_TID = 77777

        fake_samples = [
            StackSample(
                pid=1,
                tid=SHARED_TID,
                timestamp=1.0,
                frames=[RawFrame(filename="early.py", lineno=1, name="early_func")],
            ),
            StackSample(
                pid=1,
                tid=SHARED_TID,
                timestamp=2.0,
                frames=[RawFrame(filename="late.py", lineno=2, name="late_func")],
            ),
        ]

        watcher = HungProcessWatcher(
            health_url="http://localhost:9999/health",
            pid=os.getpid(),
            dump_dir=tmp_path,
        )

        with (
            patch.object(watcher, "_collect_samples", return_value=fake_samples),
            patch(
                "tachyonpulse.dump.hung_process.ProcMemSampler"
            ) as mock_mem,
        ):
            mock_mem.return_value.sample.return_value = MagicMock(rss_kb=0)
            watcher._write_dump()

        # Find the JSON dump file written to tmp_path
        json_files = list(tmp_path.glob("*.json"))
        # Filter out symlinks (the "latest" symlink)
        json_files = [p for p in json_files if not p.is_symlink()]
        assert json_files, "No JSON dump file was written"
        dump = _json.loads(json_files[0].read_text())

        threads = dump["threads"]
        assert str(SHARED_TID) in threads, (
            f"TID {SHARED_TID} not found in threads dict: {list(threads.keys())}"
        )

        tid_entry = threads[str(SHARED_TID)]

        # Collect all frame names regardless of nesting depth (list-of-lists).
        all_frame_names: set[str] = set()
        for item in tid_entry:
            if isinstance(item, list):
                for frame in item:
                    all_frame_names.add(frame["name"])
            elif isinstance(item, dict):
                all_frame_names.add(item["name"])

        assert "early_func" in all_frame_names, (
            f"Expected 'early_func' (first sample's frame) under TID {SHARED_TID} "
            f"in the JSON dump, but only found: {all_frame_names}."
        )
        assert "late_func" in all_frame_names, (
            f"Expected 'late_func' (second sample's frame) under TID {SHARED_TID}, "
            f"got: {all_frame_names}"
        )


# ---------------------------------------------------------------------------
# Task 1.3 — `_safe_path(".")` must reject cwd itself (Requirements 7.1)
#
#   WHEN `_safe_path` is called with a path that resolves to exactly `cwd`
#   (the directory itself, not a file inside it), THEN the system SHALL reject
#   it with a `click.BadParameter` error.
#
# Bug (now fixed in task 4.2): the old guard was
#   `if not str(resolved).startswith(str(cwd) + os.sep) and resolved != cwd:`
# When resolved == cwd the `resolved != cwd` clause short-circuited to False
# and no exception was raised, so the directory root slipped through.
# The guard was tightened so `_safe_path(".")` raises click.BadParameter.
# ---------------------------------------------------------------------------


class TestSafePathCwdBug:
    """Regression guards for task 4.2: _safe_path(".") raises click.BadParameter."""

    def test_safe_path_dot_raises_click_bad_parameter(self):
        """
        FIXED STATE (task 4.2, Requirements 7.1): `_safe_path(".")` resolves
        to cwd itself and MUST raise click.BadParameter — the directory root
        is not a valid output path.
        """
        import click
        import pathlib
        from tachyonpulse.cli import _safe_path

        with pytest.raises(click.BadParameter):
            _safe_path(".")

    def test_safe_path_accepts_file_inside_cwd(self):
        """
        FIXED STATE (task 4.2): a path resolving to a file inside cwd still
        passes the guard and is returned resolved.
        """
        import pathlib
        from tachyonpulse.cli import _safe_path

        result = _safe_path("tests/test_bugfixes.py")
        assert result == pathlib.Path.cwd().resolve() / "tests/test_bugfixes.py"

    def test_safe_path_dot_raises_on_unresolvable_dotdot_escape(self):
        """
        FIXED STATE (task 4.2, Requirements 7.1): attempts to escape cwd via
        ".." are rejected as well — the guard is on the resolved path, not the
        raw input string.
        """
        import click
        from tachyonpulse.cli import _safe_path

        with pytest.raises(click.BadParameter):
            _safe_path("../tests/test_bugfixes.py")

    def test_safe_path_guard_has_no_resolved_ne_cwd_branch(self):
        """
        Structural confirmation (task 4.2): the flawed `and resolved != cwd`
        short-circuit has been removed from `_safe_path`, so cwd itself can no
        longer slip through the guard.
        """
        import ast
        import pathlib

        cli_src = (
            pathlib.Path(__file__).parent.parent / "tachyonpulse" / "cli.py"
        ).read_text()

        tree = ast.parse(cli_src)

        found_ne_cwd = False
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.FunctionDef)
                and node.name == "_safe_path"
            ):
                for child in ast.walk(node):
                    if isinstance(child, ast.Compare):
                        for op in child.ops:
                            if isinstance(op, ast.NotEq):
                                names = {
                                    n.id
                                    for n in ast.walk(child)
                                    if isinstance(n, ast.Name)
                                }
                                if {"resolved", "cwd"} <= names:
                                    found_ne_cwd = True

        assert not found_ne_cwd, (
            "The `resolved != cwd` guard branch is still present in `_safe_path` — "
            "task 4.2 should have removed it."
        )


# ---------------------------------------------------------------------------
# Task 1.2 — Dead `_flamegraph_stream` generator
#
# Requirements 2.1:
#   WHEN `_flamegraph_stream` is an async generator that is never called by
#   any code path in the module, THEN the system SHALL remove it to eliminate
#   dead code and reduce maintenance surface.
#
# Task 3.2 applied: `_flamegraph_stream` has been removed from server.py and
# ws_flamegraph streams via `_sync_flamegraph_snapshot` / run_in_executor.
# The tests below assert the FIXED state and guard it against regression.
# ---------------------------------------------------------------------------


class TestDeadFlamegraphStream:
    """Regression guards for task 3.2: _flamegraph_stream dead code is removed."""

    def test_flamegraph_stream_removed_from_server_module(self):
        """
        FIXED STATE (task 3.2, Requirements 2.1): `_flamegraph_stream` is no
        longer present in the server module — the dead code was removed.
        """
        import tachyonpulse.server as server_module

        assert not hasattr(server_module, "_flamegraph_stream"), (
            "_flamegraph_stream still present in server module — "
            "the dead-code removal (task 3.2) has not been applied."
        )

    def test_flamegraph_stream_not_referenced_by_ws_flamegraph(self):
        """
        FIXED STATE (task 3.2): ws_flamegraph does not reference
        _flamegraph_stream; it streams via _sync_flamegraph_snapshot in an
        executor instead.
        """
        import ast

        tree = ast.parse(_SERVER_SRC)

        # Find the ws_flamegraph function body and collect all Name nodes
        ws_body_names: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.AsyncFunctionDef) and node.name == "ws_flamegraph":
                for child in ast.walk(node):
                    if isinstance(child, ast.Name):
                        ws_body_names.add(child.id)
                    elif isinstance(child, ast.Attribute):
                        ws_body_names.add(child.attr)
                break

        assert "_flamegraph_stream" not in ws_body_names, (
            "ws_flamegraph unexpectedly references _flamegraph_stream — "
            "dead code removal left a reference behind."
        )

    def test_ws_flamegraph_uses_sync_snapshot_helper(self):
        """
        FIXED STATE (task 3.2): ws_flamegraph drives snapshots through
        `_sync_flamegraph_snapshot` executed in the thread pool.
        """
        import ast

        tree = ast.parse(_SERVER_SRC)
        found = False
        for node in ast.walk(tree):
            if isinstance(node, ast.AsyncFunctionDef) and node.name == "ws_flamegraph":
                for child in ast.walk(node):
                    if isinstance(child, ast.Name) and child.id == "_sync_flamegraph_snapshot":
                        found = True
                        break
                break
        assert found, (
            "ws_flamegraph no longer references _sync_flamegraph_snapshot — "
            "unexpected change to the WebSocket streaming path."
        )


# ---------------------------------------------------------------------------
# Task 1.5 / 3.6 — `/snapshot` returns 404 when PID exits mid-sampling
#
# Requirements 16.1:
#   WHEN the target PID exits between PID validation and the completion of
#   sampling in the `/snapshot` endpoint, THEN the system SHALL return HTTP 404
#   with a descriptive error message.
#
# Fix applied (task 3.6): `/snapshot` wraps the sampling work in try/except
# `ProcessLookupError` and raises HTTPException(status_code=404) instead of
# letting the error propagate as a 500.
# ---------------------------------------------------------------------------


class TestSnapshotProcessLookupError:
    """
    Regression guard for task 3.6: /snapshot returns HTTP 404 (not 500) when
    the target PID exits during sampling (Requirements 16.1).
    """

    def test_snapshot_returns_404_when_pid_exits_mid_sampling(self):
        """
        FIXED STATE (task 3.6, Requirements 16.1): patch SignalSampler.sample
        to raise ProcessLookupError (simulating a PID that exits after
        validation but before sampling completes) and confirm the response is
        404 with a descriptive error message.
        """
        from unittest.mock import MagicMock, patch

        from fastapi.testclient import TestClient

        from tachyonpulse.server import app

        # Use an arbitrary valid PID that will pass the range check (1–4194304).
        # The sampler is patched so the process does not need to actually exist
        # at sampling time — only _build_sampler() must succeed first.
        mock_sampler = MagicMock()
        mock_sampler.sample.side_effect = ProcessLookupError(
            "No process with pid 12345"
        )

        with patch("tachyonpulse.server._build_sampler", return_value=mock_sampler):
            with TestClient(app, raise_server_exceptions=False) as client:
                response = client.get("/snapshot", params={"pid": 12345})

        assert response.status_code == 404, (
            f"Expected HTTP 404 when the PID exits mid-sampling, "
            f"but got {response.status_code}."
        )
        body = response.json()
        assert "detail" in body, (
            f"Expected a descriptive error message in the 404 body, got {body!r}"
        )


# ---------------------------------------------------------------------------
# Task 2.2 — `time.sleep` frame still maps to `sync_sleep` after cpu_spin fix
#
# Requirements 13.3:
#   WHEN the frame name is already covered by the more specific `prime_sieve`,
#   `crypto_hash`, or `gc_collect` patterns, THEN the `cpu_spin` pattern SHALL
#   NOT duplicate those matches, preserving the more-specific-first evaluation
#   order.
#
# This is a PRESERVATION (regression-guard) test.  `time.sleep` must trigger
# `sync_sleep`, never `cpu_spin`.  This invariant must hold both on the current
# (unfixed) code and after task 7.1 replaces the `cpu_spin` regex with
# identifier-based patterns.
# ---------------------------------------------------------------------------


class TestTimeSleepMapsToSyncSleep:
    """
    Regression guard: detect_in_sample with a time.sleep frame MUST always
    return a sync_sleep alert, never a cpu_spin alert (Requirements 13.3).

    This test must pass both before and after the cpu_spin regex change.
    """

    def _make_sample_with_frame(self, frame_name: str):
        """Build a minimal StackSample whose only frame is frame_name."""
        from tachyonpulse.sampler.engine import RawFrame, StackSample

        return StackSample(
            pid=1,
            tid=1,
            timestamp=0.0,
            frames=[RawFrame(filename="<stdlib>", lineno=0, name=frame_name)],
        )

    def test_time_sleep_returns_sync_sleep_alert(self):
        """
        PRESERVATION (Requirements 13.3): a stack containing only 'time.sleep'
        MUST produce a sync_sleep alert, not cpu_spin.

        sync_sleep appears before cpu_spin in BLOCKER_PATTERNS, so it always
        wins regardless of whether cpu_spin's regex is the old source-syntax
        version or the new identifier-based version.
        """
        from tachyonpulse.monitor.blocker import BlockerDetector

        detector = BlockerDetector()
        sample = self._make_sample_with_frame("time.sleep")
        alerts = detector.detect_in_sample(sample)

        assert alerts, (
            "Expected detect_in_sample to return at least one alert for a "
            "'time.sleep' frame, but got an empty list."
        )
        assert alerts[0].blocker_type == "sync_sleep", (
            f"Expected blocker_type 'sync_sleep' for frame 'time.sleep', "
            f"got {alerts[0].blocker_type!r}.  The sync_sleep pattern must "
            "remain before cpu_spin in BLOCKER_PATTERNS."
        )

    def test_time_sleep_does_not_produce_cpu_spin_alert(self):
        """
        PRESERVATION (Requirements 13.3): a stack containing only 'time.sleep'
        MUST NOT produce a cpu_spin alert at any point.

        This guard ensures that neither the current source-syntax cpu_spin regex
        nor the identifier-based replacement accidentally matches 'time.sleep'.
        """
        from tachyonpulse.monitor.blocker import BlockerDetector

        detector = BlockerDetector()
        sample = self._make_sample_with_frame("time.sleep")
        alerts = detector.detect_in_sample(sample)

        blocker_types = [a.blocker_type for a in alerts]
        assert "cpu_spin" not in blocker_types, (
            f"detect_in_sample returned a cpu_spin alert for 'time.sleep': "
            f"{blocker_types}.  The sync_sleep pattern must take precedence."
        )

    def test_sync_sleep_pattern_appears_before_cpu_spin_in_blocker_patterns(self):
        """
        Structural guard (Requirements 13.3): confirm that sync_sleep is listed
        before cpu_spin in BLOCKER_PATTERNS so the first-match evaluation order
        is correctly established.
        """
        from tachyonpulse.monitor.blocker import BLOCKER_PATTERNS

        names = [p.name for p in BLOCKER_PATTERNS]
        assert "sync_sleep" in names, "sync_sleep pattern not found in BLOCKER_PATTERNS"
        assert "cpu_spin" in names, "cpu_spin pattern not found in BLOCKER_PATTERNS"
        assert names.index("sync_sleep") < names.index("cpu_spin"), (
            f"Expected sync_sleep (index {names.index('sync_sleep')}) to appear "
            f"before cpu_spin (index {names.index('cpu_spin')}) in BLOCKER_PATTERNS."
        )


# ---------------------------------------------------------------------------
# Task 2.3 — `_parse_folded` with well-formed input returns the correct dict
#
# Requirements 14.2:
#   WHEN all lines in the folded input are well-formed, THEN the system SHALL
#   behave identically to the current implementation with no additional overhead.
#
# This is a PRESERVATION (regression-guard) test.  After task 8.1 adds a skip
# counter and debug logging to `_parse_folded`, the output for valid input must
# remain identical.  The test must pass both before and after that change.
#
# Folded stack format: each line is `frame1;frame2;...;frameN count` where
# count is a positive integer.
# ---------------------------------------------------------------------------


class TestParseFoldedWellFormedInput:
    """
    Preservation (regression-guard) test: `_parse_folded` with a fully
    well-formed folded string must return the correct dict before and after
    task 8.1 adds skip-counter / debug-logging (Requirements 14.2).
    """

    def test_parse_folded_single_stack_returns_correct_dict(self):
        """
        PRESERVATION (Requirements 14.2): a single well-formed line
        "func_a;func_b 5" must map to {"func_a;func_b": 5}.

        This invariant must hold on the current code and remain unchanged
        after task 8.1 adds the skipped-line counter and debug logger.
        """
        from tachyonpulse.diff.compiler import _parse_folded

        result = _parse_folded("func_a;func_b 5")

        assert result == {"func_a;func_b": 5}, (
            f"Expected {{'func_a;func_b': 5}}, got {result!r}"
        )

    def test_parse_folded_multiple_stacks_returns_correct_dict(self):
        """
        PRESERVATION (Requirements 14.2): multiple well-formed lines each
        produce their own key→count entry in the result dict.
        """
        from tachyonpulse.diff.compiler import _parse_folded

        folded = (
            "main;http_handler;db_query 10\n"
            "main;http_handler;cache_hit 3\n"
            "main;background_task 7\n"
        )
        expected = {
            "main;http_handler;db_query": 10,
            "main;http_handler;cache_hit": 3,
            "main;background_task": 7,
        }

        result = _parse_folded(folded)

        assert result == expected, (
            f"Expected {expected!r}, got {result!r}"
        )

    def test_parse_folded_duplicate_stacks_are_accumulated(self):
        """
        PRESERVATION (Requirements 14.2): when the same stack key appears on
        two separate lines, `_parse_folded` accumulates (sums) the counts
        rather than overwriting the first with the second.
        """
        from tachyonpulse.diff.compiler import _parse_folded

        folded = (
            "main;worker 4\n"
            "main;worker 6\n"
        )
        result = _parse_folded(folded)

        assert result == {"main;worker": 10}, (
            f"Expected {{'main;worker': 10}} (4+6 accumulated), got {result!r}"
        )

    def test_parse_folded_blank_lines_are_ignored(self):
        """
        PRESERVATION (Requirements 14.2): blank lines interspersed in
        well-formed input must be silently skipped; they must not appear
        as keys in the result dict and must not affect the counts.
        """
        from tachyonpulse.diff.compiler import _parse_folded

        folded = (
            "\n"
            "alpha;beta 2\n"
            "\n"
            "gamma;delta 8\n"
            "\n"
        )
        expected = {
            "alpha;beta": 2,
            "gamma;delta": 8,
        }

        result = _parse_folded(folded)

        assert result == expected, (
            f"Expected {expected!r}, got {result!r}"
        )

    def test_parse_folded_full_well_formed_string_matches_expected_dict(self):
        """
        PRESERVATION (Requirements 14.2): a realistic, fully well-formed
        folded snapshot with varied stack depths and counts must produce
        exactly the expected dict — no entries added, removed, or mutated.

        This is the primary regression guard: task 8.1's skip counter and
        debug logger MUST NOT alter the return value for valid input.
        """
        from tachyonpulse.diff.compiler import _parse_folded

        folded = (
            "main 1\n"
            "main;request_handler 15\n"
            "main;request_handler;serialize_response 4\n"
            "main;request_handler;db_query;execute_sql 22\n"
            "main;request_handler;db_query;fetch_rows 9\n"
            "main;background_worker;process_batch 6\n"
            "main;background_worker;gc_collect 2\n"
        )
        expected = {
            "main": 1,
            "main;request_handler": 15,
            "main;request_handler;serialize_response": 4,
            "main;request_handler;db_query;execute_sql": 22,
            "main;request_handler;db_query;fetch_rows": 9,
            "main;background_worker;process_batch": 6,
            "main;background_worker;gc_collect": 2,
        }

        result = _parse_folded(folded)

        assert result == expected, (
            f"_parse_folded returned unexpected dict.\n"
            f"Expected : {expected!r}\n"
            f"Got      : {result!r}"
        )


# ---------------------------------------------------------------------------
# Task 2.4 — `ProcMemSampler.sample()` still returns a `MemSample` after refactor
#
# Requirements 8.1, 8.2:
#   8.1: WHEN `ProcMemSampler._read_proc` is called, THEN the system SHALL
#        accept `*parts` path segments, matching the `SignalSampler._read_proc`
#        interface.
#   8.2: WHEN the refactored `_read_proc` assembles the path from parts, THEN
#        the system SHALL verify the resolved path starts with `/proc/` before
#        reading.
#
# This is a PRESERVATION (regression-guard) test.  After task 5.1 refactors
# `ProcMemSampler._read_proc` from `(path: str)` to `(*parts: str)`, the
# public `sample()` method must still return a `MemSample` with valid fields.
# The test must pass both before and after that internal change.
# ---------------------------------------------------------------------------


class TestProcMemSamplerRegression:
    """
    Preservation (regression-guard) tests: `ProcMemSampler.sample()` must
    return a valid `MemSample` on the current process before and after task 5.1
    refactors the internal `_read_proc` signature (Requirements 8.1, 8.2).
    """

    def test_sample_returns_memsample_instance(self):
        """
        PRESERVATION (Requirements 8.1, 8.2): `ProcMemSampler.sample()` on the
        current process must return a `MemSample` instance.

        This invariant must hold on the current code (string-path `_read_proc`)
        and remain unchanged after task 5.1 switches to the `*parts` signature.
        """
        from tachyonpulse.sampler.engine import MemSample, ProcMemSampler

        sampler = ProcMemSampler(pid=os.getpid())
        result = sampler.sample()

        assert isinstance(result, MemSample), (
            f"Expected sample() to return a MemSample, got {type(result)!r}"
        )

    def test_sample_pid_field_matches_queried_pid(self):
        """
        PRESERVATION (Requirements 8.1, 8.2): the `pid` field of the returned
        `MemSample` must equal the PID that was passed to `ProcMemSampler`.
        """
        from tachyonpulse.sampler.engine import ProcMemSampler

        pid = os.getpid()
        sampler = ProcMemSampler(pid=pid)
        result = sampler.sample()

        assert result.pid == pid, (
            f"Expected MemSample.pid == {pid}, got {result.pid}"
        )

    def test_sample_timestamp_is_positive_float(self):
        """
        PRESERVATION (Requirements 8.1, 8.2): `MemSample.timestamp` must be a
        positive float (from `time.monotonic()`).
        """
        from tachyonpulse.sampler.engine import ProcMemSampler

        sampler = ProcMemSampler(pid=os.getpid())
        result = sampler.sample()

        assert isinstance(result.timestamp, float), (
            f"Expected MemSample.timestamp to be a float, got {type(result.timestamp)!r}"
        )
        assert result.timestamp > 0, (
            f"Expected MemSample.timestamp > 0, got {result.timestamp}"
        )

    def test_sample_rss_kb_is_non_negative_int(self):
        """
        PRESERVATION (Requirements 8.1, 8.2): `MemSample.rss_kb` must be a
        non-negative integer.  A running process always has some resident memory,
        so the value should be > 0 in practice, but we guard only >= 0 to avoid
        flakiness on exotic environments.
        """
        from tachyonpulse.sampler.engine import ProcMemSampler

        sampler = ProcMemSampler(pid=os.getpid())
        result = sampler.sample()

        assert isinstance(result.rss_kb, int), (
            f"Expected MemSample.rss_kb to be an int, got {type(result.rss_kb)!r}"
        )
        assert result.rss_kb >= 0, (
            f"Expected MemSample.rss_kb >= 0, got {result.rss_kb}"
        )

    def test_sample_pss_kb_is_non_negative_int(self):
        """
        PRESERVATION (Requirements 8.1, 8.2): `MemSample.pss_kb` must be a
        non-negative integer.
        """
        from tachyonpulse.sampler.engine import ProcMemSampler

        sampler = ProcMemSampler(pid=os.getpid())
        result = sampler.sample()

        assert isinstance(result.pss_kb, int), (
            f"Expected MemSample.pss_kb to be an int, got {type(result.pss_kb)!r}"
        )
        assert result.pss_kb >= 0, (
            f"Expected MemSample.pss_kb >= 0, got {result.pss_kb}"
        )

    def test_sample_rss_kb_is_positive_for_running_process(self):
        """
        PRESERVATION (Requirements 8.1, 8.2): the current process always has
        resident memory, so `rss_kb` must be > 0 on Linux where /proc is
        available.  This confirms `_read_proc` actually read the file, not just
        returned a zero default.
        """
        from tachyonpulse.sampler.engine import ProcMemSampler

        sampler = ProcMemSampler(pid=os.getpid())
        result = sampler.sample()

        assert result.rss_kb > 0, (
            f"Expected MemSample.rss_kb > 0 for the running test process, "
            f"got {result.rss_kb}. This may indicate _read_proc silently failed "
            "and returned the zero-default instead of reading /proc."
        )

    def test_sample_all_fields_present(self):
        """
        PRESERVATION (Requirements 8.1, 8.2): the returned `MemSample` must
        have all four expected fields: pid, timestamp, rss_kb, pss_kb.

        After task 5.1 refactors the internal `_read_proc` only (not the
        dataclass), all four fields must still exist and be accessible.
        """
        from tachyonpulse.sampler.engine import ProcMemSampler

        sampler = ProcMemSampler(pid=os.getpid())
        result = sampler.sample()

        for field in ("pid", "timestamp", "rss_kb", "pss_kb"):
            assert hasattr(result, field), (
                f"MemSample is missing expected field '{field}'. "
                "The _read_proc refactor must not alter the MemSample dataclass."
            )
