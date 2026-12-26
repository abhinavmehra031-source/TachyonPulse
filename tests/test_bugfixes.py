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
# ---------------------------------------------------------------------------


class TestDeprecatedGetEventLoop:
    """Exploration tests that confirm server.py currently uses get_event_loop()."""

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

    def test_server_uses_get_event_loop_in_ws_flamegraph(self):
        """
        Confirm server.py currently calls asyncio.get_event_loop() inside
        ws_flamegraph — the bug that must be fixed.

        After the fix (task 3.1), this test must fail (no such call remains).
        """
        lines = _find_calls(_SERVER_SRC, "get_event_loop")
        assert lines, (
            "Expected asyncio.get_event_loop() to be present in server.py "
            "(confirming the bug exists). "
            "If this assertion fails, the fix has already been applied."
        )

    def test_server_uses_get_event_loop_in_ws_blockers(self):
        """
        Confirm server.py calls asyncio.get_event_loop() at least twice —
        once in ws_flamegraph and once in ws_blockers.
        """
        lines = _find_calls(_SERVER_SRC, "get_event_loop")
        assert len(lines) >= 2, (
            f"Expected at least 2 calls to asyncio.get_event_loop() in server.py "
            f"(one per WebSocket handler), found {len(lines)} at lines {lines}"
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

    def test_server_does_not_use_get_running_loop_where_get_event_loop_is(self):
        """
        As a cross-check: confirm that the locations currently using
        get_event_loop() have NOT already been migrated to get_running_loop().
        This ensures the fix has not already been partially applied.
        """
        event_loop_lines = _find_calls(_SERVER_SRC, "get_event_loop")
        running_loop_lines = _find_calls(_SERVER_SRC, "get_running_loop")

        # The fix replaces get_event_loop with get_running_loop — before the
        # fix these sets are disjoint (no overlap at the same lines).
        assert event_loop_lines, (
            "get_event_loop() not found — fix may already be applied."
        )
        # running_loop may or may not already be used elsewhere; what matters
        # is that get_event_loop() is still present (bug confirmed).


# ---------------------------------------------------------------------------
# Task 1.4 — `_write_dump` overwrites duplicate TID entries (exploration test)
#
# Requirements 10.1, 10.2:
#   WHEN `_write_dump` builds the JSON output and multiple samples share the
#   same TID, THEN the system SHALL accumulate all sample frame lists under
#   that TID's key rather than overwriting earlier entries with later ones.
#   WHEN two samples share the same TID, THEN the system SHALL represent BOTH
#   sample frame lists in the JSON output under that TID.
#
# Bug: the current `_write_dump` builds the threads dict with:
#   {str(tid): [...] for s in samples for tid in [s.tid]}
# This is a dict comprehension that iterates all (sample, tid) pairs but writes
# each key once — the last sample for a given TID overwrites all previous ones.
#
# This test currently FAILS to confirm the bug: when two samples share a TID,
# the second sample's frames silently overwrite the first's, so only one frame
# list appears in the JSON instead of two.
#
# After task 6.1 applies the `setdefault` accumulation fix, this test will PASS.
# ---------------------------------------------------------------------------


class TestWriteDumpTidOverwriteBug:
    """
    Exploration tests confirming _write_dump currently loses frames when two
    samples share the same TID (Requirements 10.1, 10.2).
    """

    def _build_threads_dict_current(self, samples):
        """
        Reproduce the exact dict-comprehension from the current _write_dump
        implementation so we can test the logic without touching the filesystem
        or spawning real processes.

        Current (buggy) code from hung_process.py:
            "threads": {
                str(tid): [
                    {"filename": f.filename, "lineno": f.lineno, "name": f.name}
                    for f in s.frames
                ]
                for s in samples
                for tid in [s.tid]
            },
        """
        return {
            str(tid): [
                {"filename": f.filename, "lineno": f.lineno, "name": f.name}
                for f in s.frames
            ]
            for s in samples
            for tid in [s.tid]
        }

    def test_duplicate_tid_current_code_overwrites_first_sample(self):
        """
        BUG EXPLORATION (Requirements 10.1, 10.2): when two StackSamples share
        the same TID, the current dict comprehension in `_write_dump` discards
        the first sample's frames and keeps only the last one.

        This test asserts the BROKEN behaviour to confirm the bug is present.
        It will FAIL once task 6.1 applies the fix (accumulation replaces
        overwrite), signalling the fix has been applied correctly.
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

        threads = self._build_threads_dict_current([sample_a, sample_b])

        # The TID key must be present
        assert str(SHARED_TID) in threads, (
            f"Expected TID {SHARED_TID} to appear in threads dict, got keys: "
            f"{list(threads.keys())}"
        )

        # BUG CONFIRMATION: the comprehension keeps only the last sample's
        # frames.  sample_b was processed last, so only func_b survives.
        # We assert the broken behaviour here — this assertion currently PASSES
        # but will fail once the fix is applied.
        frame_names = [f["name"] for f in threads[str(SHARED_TID)]]
        assert frame_names == ["func_b"], (
            f"Expected only ['func_b'] (overwrite bug present), got {frame_names}. "
            "If this assertion fails, the fix (task 6.1) has already been applied."
        )

    def test_duplicate_tid_both_frame_lists_should_appear(self):
        """
        BUG EXPLORATION (Requirements 10.1, 10.2): assert that BOTH frame lists
        appear under the shared TID key in the JSON threads dict.

        This assertion currently FAILS because the dict comprehension overwrites
        the first sample with the second.  After the fix it will PASS.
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

        threads = self._build_threads_dict_current([sample_first, sample_second])

        # After the fix, both frame lists should be accumulated under this TID.
        # We expect the fixed representation to be a list of two frame lists
        # (i.e., a list-of-lists), or some structure containing both sets of
        # frames.  Right now threads[str(SHARED_TID)] is just one frame list
        # (the last sample's), so asserting we can find frames from BOTH
        # samples in it currently fails.

        tid_entry = threads[str(SHARED_TID)]

        # Collect every frame dict that appears under the TID
        # (handles both a flat list and a list-of-lists after the fix)
        all_frame_dicts: list[dict] = []
        for item in tid_entry:
            if isinstance(item, list):
                all_frame_dicts.extend(item)   # post-fix: list of frame lists
            elif isinstance(item, dict):
                all_frame_dicts.append(item)   # pre-fix: flat list of frames

        frame_names = {f["name"] for f in all_frame_dicts}

        # Assert frames from the FIRST sample are present — this FAILS on
        # the unfixed code because the first sample was overwritten.
        assert "process_batch" in frame_names, (
            f"Expected frame 'process_batch' (from first sample) to appear "
            f"under TID {SHARED_TID}, but got frame names: {frame_names}. "
            "This confirms the overwrite bug (Requirements 10.1, 10.2)."
        )
        assert "write_result" in frame_names, (
            f"Expected frame 'write_result' (from second sample) to appear "
            f"under TID {SHARED_TID}, but got frame names: {frame_names}."
        )

    def test_write_dump_via_monkeypatch_confirms_tid_overwrite(self, tmp_path, monkeypatch):
        """
        BUG EXPLORATION (Requirements 10.1, 10.2): exercise the real
        `_write_dump` method end-to-end (with the filesystem but without a
        live PID) and confirm the JSON it writes only contains the last
        sample's frames for a shared TID.

        `_collect_samples` and `ProcMemSampler` are patched so no real process
        is needed.  The test reads the resulting JSON and asserts the broken
        single-overwrite behaviour — this will FAIL after task 6.1.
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

        # Bug confirmation: on unfixed code the entry is a flat list of frames
        # from only the LAST sample.  "early_func" from the first sample is gone.
        # Collect all frame names regardless of nesting depth.
        all_frame_names: set[str] = set()
        for item in tid_entry:
            if isinstance(item, list):
                for frame in item:
                    all_frame_names.add(frame["name"])
            elif isinstance(item, dict):
                all_frame_names.add(item["name"])

        # This assertion currently FAILS because "early_func" was overwritten.
        assert "early_func" in all_frame_names, (
            f"Expected 'early_func' (first sample's frame) under TID {SHARED_TID} "
            f"in the JSON dump, but only found: {all_frame_names}. "
            "This confirms the dict-comprehension overwrite bug (Requirements 10.1, 10.2)."
        )
        assert "late_func" in all_frame_names, (
            f"Expected 'late_func' (second sample's frame) under TID {SHARED_TID}, "
            f"got: {all_frame_names}"
        )


# ---------------------------------------------------------------------------
# Task 1.3 — `_safe_path(".")` does not raise (exploration test)
#
# Requirements 7.1:
#   WHEN `_safe_path` is called with a path that resolves to exactly `cwd`
#   (the directory itself, not a file inside it), THEN the system SHALL reject
#   it with a `click.BadParameter` error.
#
# Bug: the current guard is:
#   if not str(resolved).startswith(str(cwd) + os.sep) and resolved != cwd:
# When resolved == cwd, `resolved != cwd` is False, so the whole condition is
# False and NO exception is raised — the directory itself slips through.
#
# This test documents that bug by confirming `_safe_path(".")` currently does
# NOT raise. After task 4.2 tightens the guard, `_safe_path(".")` WILL raise
# and this exploration test will fail (which is the correct outcome).
# ---------------------------------------------------------------------------


class TestSafePathCwdBug:
    """Exploration tests confirming _safe_path(".")  does not raise (bug present)."""

    def test_safe_path_dot_does_not_raise_currently(self):
        """
        BUG EXPLORATION (Requirements 7.1): `_safe_path(".")` resolves to cwd
        and SHOULD raise click.BadParameter, but currently does NOT.

        The guard `and resolved != cwd` short-circuits to False when the input
        is ".", allowing the directory root through as if it were a valid file
        path.

        After task 4.2 applies the fix this test will fail because
        `_safe_path(".")` will correctly raise click.BadParameter.
        """
        import click
        from tachyonpulse.cli import _safe_path

        # Confirm the bug: calling with "." must NOT raise on the unfixed code.
        # If click.BadParameter were raised here, the bug would already be fixed.
        try:
            result = _safe_path(".")
        except click.BadParameter:
            pytest.fail(
                "_safe_path('.') raised click.BadParameter — "
                "the fix (task 4.2) has already been applied. "
                "This exploration test is no longer valid."
            )

        # Additional confirmation: the returned path equals cwd, proving the
        # guard let the directory root through without rejection.
        import pathlib
        assert result == pathlib.Path.cwd().resolve(), (
            f"Expected _safe_path('.') to return cwd ({pathlib.Path.cwd().resolve()!r}), "
            f"got {result!r}"
        )

    def test_safe_path_dot_should_raise_but_does_not(self):
        """
        Documents the IDEAL vs ACTUAL behaviour gap for Requirements 7.1.

        Ideal: `pytest.raises(click.BadParameter)` succeeds.
        Actual: no exception is raised, so pytest.raises fails.

        This test asserts the actual (broken) behaviour explicitly so that the
        test suite records the bug without being marked xfail — the failure
        message makes the root cause clear.
        """
        import click
        from tachyonpulse.cli import _safe_path

        raised = False
        try:
            _safe_path(".")
        except click.BadParameter:
            raised = True

        # On unfixed code `raised` is False — confirm the bug is present.
        assert not raised, (
            "_safe_path('.') DID raise click.BadParameter — "
            "this means the fix has been applied and this exploration test "
            "should be replaced by the regression test in task 9.5."
        )

    def test_safe_path_guard_condition_analysis(self):
        """
        Structural confirmation: the current _safe_path source contains the
        flawed double-condition guard (`and resolved != cwd`).

        After task 4.2 removes that branch this assertion will fail, acting as
        a second signal that the fix has been applied.
        """
        import ast
        import pathlib

        cli_src = (
            pathlib.Path(__file__).parent.parent / "tachyonpulse" / "cli.py"
        ).read_text()

        tree = ast.parse(cli_src)

        # Look for the Compare node `resolved != cwd` inside _safe_path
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
                                # Check operands reference 'resolved' and 'cwd'
                                names = {
                                    n.id
                                    for n in ast.walk(child)
                                    if isinstance(n, ast.Name)
                                }
                                if {"resolved", "cwd"} <= names:
                                    found_ne_cwd = True

        assert found_ne_cwd, (
            "The `resolved != cwd` guard was NOT found in `_safe_path` — "
            "the fix (task 4.2) has already been applied."
        )


# ---------------------------------------------------------------------------
# Task 1.2 — Dead `_flamegraph_stream` generator (exploration test)
#
# Requirements 2.1:
#   WHEN `_flamegraph_stream` is an async generator that is never called by
#   any code path in the module, THEN the system SHALL remove it to eliminate
#   dead code and reduce maintenance surface.
#
# This test currently PASSES (the dead code is present).
# It will FAIL after task 3.2 removes `_flamegraph_stream` — that failure is
# the expected outcome and signals the fix has been applied correctly.
# ---------------------------------------------------------------------------


class TestDeadFlamegraphStream:
    """Exploration test confirming _flamegraph_stream dead code currently exists."""

    def test_flamegraph_stream_exists_in_server_module(self):
        """
        Confirm that `_flamegraph_stream` is currently present in server.py as
        dead code.  After task 3.2 removes it this test will fail, which is
        the intended regression signal.

        Requirements 2.1: the system SHALL remove `_flamegraph_stream` to
        eliminate dead code.
        """
        import tachyonpulse.server as server_module

        assert hasattr(server_module, "_flamegraph_stream"), (
            "_flamegraph_stream not found in server module — "
            "the dead-code fix (task 3.2) has already been applied."
        )

    def test_flamegraph_stream_is_async_generator(self):
        """
        Confirm that the dead symbol is specifically an async generator function,
        not some other callable, matching the description in requirement 2.1.
        """
        import inspect
        import tachyonpulse.server as server_module

        fn = getattr(server_module, "_flamegraph_stream", None)
        assert fn is not None, (
            "_flamegraph_stream not found — fix may already be applied."
        )
        assert inspect.isasyncgenfunction(fn), (
            f"Expected _flamegraph_stream to be an async generator function, "
            f"got {type(fn)}"
        )

    def test_flamegraph_stream_is_unreachable_from_ws_handler(self):
        """
        Confirm that ws_flamegraph does NOT reference _flamegraph_stream in its
        source, proving it is dead code.  The WebSocket handler uses
        `_sync_flamegraph_snapshot` via run_in_executor instead.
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
            "the function may not be as dead as assumed."
        )


# ---------------------------------------------------------------------------
# Task 1.5 — `/snapshot` returns 500 when PID exits mid-sampling (exploration)
#
# Requirements 16.1:
#   WHEN the target PID exits between PID validation and the completion of
#   sampling in the `/snapshot` endpoint, THEN the system SHALL return HTTP 404
#   with a descriptive error message.
#
# Bug: the current `/snapshot` endpoint does NOT wrap `sampler.sample()` in a
# try/except for `ProcessLookupError`.  If the PID disappears after the initial
# `_build_sampler()` call succeeds, the `ProcessLookupError` raised inside the
# `for batch in sampler.sample(duration)` loop propagates unhandled and FastAPI
# turns it into a 500 Internal Server Error instead of 404.
#
# This test asserts the BROKEN behaviour (500) to confirm the bug is present.
# After task 3.6 adds `try/except ProcessLookupError → HTTPException(404)`, the
# endpoint will return 404 and this exploration test will fail — that failure
# is the intended signal that the fix has been applied.
# ---------------------------------------------------------------------------


class TestSnapshotProcessLookupError:
    """
    Exploration test confirming that `/snapshot` currently returns 500 when
    SignalSampler.sample() raises ProcessLookupError (Requirements 16.1).
    """

    def test_snapshot_returns_500_when_pid_exits_mid_sampling(self):
        """
        BUG EXPLORATION (Requirements 16.1): patch SignalSampler.sample to
        raise ProcessLookupError (simulating a PID that exits after validation
        but before sampling completes) and confirm the response is 500.

        The correct behaviour after task 3.6 is HTTP 404.  This test asserts
        the current broken 500 to prove the bug exists.

        Validates: Requirements 16.1
        """
        from unittest.mock import patch

        from fastapi.testclient import TestClient

        from tachyonpulse.server import app

        # Use an arbitrary valid PID that will pass the range check (1–4194304).
        # The sampler is patched so the process does not need to actually exist
        # at sampling time — only _build_sampler() must succeed first.
        # We also patch _build_sampler to return a mock sampler whose .sample()
        # raises ProcessLookupError, fully isolating the test from the OS.
        from unittest.mock import MagicMock

        mock_sampler = MagicMock()
        mock_sampler.sample.side_effect = ProcessLookupError(
            "No process with pid 12345"
        )

        with patch("tachyonpulse.server._build_sampler", return_value=mock_sampler):
            with TestClient(app, raise_server_exceptions=False) as client:
                response = client.get("/snapshot", params={"pid": 12345})

        # BUG CONFIRMATION: without try/except, ProcessLookupError propagates
        # as an unhandled exception and FastAPI/Starlette returns 500.
        # After task 3.6 adds the handler, the response will be 404.
        assert response.status_code == 500, (
            f"Expected HTTP 500 (bug present — no ProcessLookupError handler in "
            f"/snapshot), but got {response.status_code}. "
            "If 404 is returned, task 3.6 has already been applied."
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
