# Implementation Plan

## Overview

Fix all 18 issues identified in the TachyonPulse codebase audit. Changes span
six source files and one new test file. Tasks are ordered: exploration/regression
tests first, then the fixes, then property and integration tests.

## Tasks

- [x] 1. Write failing exploration tests for each bug
  - [x] 1.1 Add `tests/test_bugfixes.py` with a test that calls `asyncio.get_event_loop()` inside a running loop and asserts the DeprecationWarning; confirm the current code triggers it
    _Requirements: 1.1, 1.2_
  - [x] 1.2 Add a test that checks `_flamegraph_stream` exists in `server` module; this test must pass before the fix and fail after
    _Requirements: 2.1_
  - [x] 1.3 Add a test that calls `_safe_path(".")` (cwd itself) and expects it to raise `click.BadParameter`; confirm it currently passes without raising
    _Requirements: 7.1_
  - [x] 1.4 Add a test that constructs a `HungProcessWatcher._write_dump` scenario with two samples sharing the same TID and asserts both frame lists appear in the JSON; confirm current code fails
    _Requirements: 10.1, 10.2_
  - [x] 1.5 Add a test that patches `SignalSampler` to raise `ProcessLookupError` after PID validation and GETs `/snapshot`; assert the response is currently 500 (not 404)
    _Requirements: 16.1_

- [x] 2. Write preservation (regression-guard) tests that must pass on unfixed code
  - [x] 2.1 Assert `/health` returns 200 and `{"status": "ok"}` — must remain true throughout all changes
    _Requirements: (none — regression guard)_
  - [x] 2.2 Assert `detect_in_sample` with a `time.sleep` frame still returns a `sync_sleep` alert after the `cpu_spin` regex change
    _Requirements: 13.3_
  - [x] 2.3 Assert `_parse_folded` with a fully well-formed folded string returns the same dict as the current implementation
    _Requirements: 14.2_
  - [x] 2.4 Assert `ProcMemSampler.sample()` still returns a `MemSample` after the `_read_proc` refactor
    _Requirements: 8.1, 8.2_

- [x] 3. Fix `server.py` — event loop, dead code, blocking endpoint, WS accept-before-close, auth, 404 handling
  - [x] 3.1 Replace `asyncio.get_event_loop()` with `asyncio.get_running_loop()` in `ws_flamegraph` and `ws_blockers`
    _Requirements: 1.1, 1.2_
  - [x] 3.2 Remove the `_flamegraph_stream` async generator function
    _Requirements: 2.1_
  - [x] 3.3 Refactor `snapshot()` to call a synchronous helper via `loop.run_in_executor(None, _sync_snapshot, ...)` mirroring `_sync_flamegraph_snapshot`
    _Requirements: 3.1, 3.2_
  - [x] 3.4 In `ws_flamegraph` and `ws_blockers`, call `await websocket.accept()` before `await websocket.close(...)` when PID validation fails
    _Requirements: 4.1, 4.2_
  - [x] 3.5 Add `_API_TOKEN` module-level variable reading `TACHYON_API_TOKEN` env var; add `_check_token_ws` helper that closes the WebSocket with 1008 on mismatch; apply to both WebSocket handlers; add `_require_token_rest` dependency and apply to `/snapshot`, `/d3json`, `/diff` via `Depends()`
    _Requirements: 5.1, 5.2, 5.3, 5.4_
  - [x] 3.6 Wrap the sampler call inside `snapshot()` with `try/except ProcessLookupError → HTTPException(404)` and `except Exception → HTTPException(500)`
    _Requirements: 16.1, 16.2_

- [x] 4. Fix `cli.py` — serve host default and `_safe_path` traversal guard
  - [x] 4.1 Add `--host` option to `serve` command defaulting to `"127.0.0.1"`; pass it to `uvicorn.run`; log a `console.print` warning when host is not a loopback address; print resolved host and port on start
    _Requirements: 6.1, 6.2, 6.3_
  - [x] 4.2 Tighten `_safe_path`: change the guard to `if not str(resolved).startswith(str(cwd) + os.sep):` removing the separate `and resolved != cwd` branch
    _Requirements: 7.1, 7.2, 7.3_

- [x] 5. Fix `sampler/engine.py` — `ProcMemSampler._read_proc`, `TachyonSampler.stop()`, `TOOL_ID` constant
  - [x] 5.1 Refactor `ProcMemSampler._read_proc` to signature `_read_proc(self, *parts: str) -> str`; assemble path with `Path("/proc").joinpath(*parts).resolve()`; verify it starts with `/proc/`; update all three call sites inside `ProcMemSampler.sample()`
    _Requirements: 8.1, 8.2_
  - [x] 5.2 In `TachyonSampler.stop()`, wrap `sys.monitoring.free_tool_id(self.TOOL_ID)` in `try/except Exception as exc: logger.warning("free_tool_id raised: %s", exc)`
    _Requirements: 9.1, 9.2_
  - [x] 5.3 Define `_TOOL_ID_PLACEHOLDER: int = 1  # runtime guard prevents use on <3.12` at module level; replace the bare `1` in the `TOOL_ID` ternary with this constant
    _Requirements: 15.1, 15.2_

- [x] 6. Fix `dump/hung_process.py` — JSON dump, dead catch, SSL warning
  - [x] 6.1 Rewrite the `threads` dict in `_write_dump` to use `setdefault` accumulation so every sample's frames are appended rather than overwritten
    _Requirements: 10.1, 10.2_
  - [x] 6.2 Remove `httpx.HTTPStatusError` from the `except` tuple in `_check_health`; keep only `httpx.RequestError`
    _Requirements: 11.1, 11.2_
  - [x] 6.3 In `HungProcessWatcher.__init__`, add `if not self.verify_ssl: logger.warning("SSL verification is DISABLED for health URL %s — do not use in production", self.health_url)`
    _Requirements: 12.1, 12.2_

- [x] 7. Fix `monitor/blocker.py` — `cpu_spin` regex
  - [x] 7.1 Replace the `cpu_spin` `frame_regex` with an identifier-based pattern: `r"(compute|crunch|spin|batch|process_batch|aggregate|transform|worker|run_task|execute|calculate|encode|decode)"`; update the description to reflect the new matching behaviour
    _Requirements: 13.1, 13.2, 13.3_

- [x] 8. Fix `diff/compiler.py` — malformed line logging
  - [x] 8.1 Add a `skipped = 0` counter inside `_parse_folded`; increment it inside the `except (ValueError, IndexError)` branch; after the loop, `if skipped: logger.debug("_parse_folded skipped %d malformed line(s)", skipped)`
    _Requirements: 14.1, 14.2_

- [x] 9. Write example tests for all fixes
  - [x] 9.1 Test that `ws_flamegraph` with an invalid PID does not raise `RuntimeError` (uses TestClient WS)
    _Requirements: 4.1_
  - [x] 9.2 Test that `TACHYON_API_TOKEN` set → missing token returns WS close 1008; unset → no token accepted
    _Requirements: 5.1, 5.2, 5.3_
  - [x] 9.3 Test that REST endpoints return 401 when token is required but missing
    _Requirements: 5.4_
  - [x] 9.4 Test that `serve --host 0.0.0.0` logs a warning (mock uvicorn.run)
    _Requirements: 6.2_
  - [x] 9.5 Test that `_safe_path(".")` raises and `_safe_path("valid_output.json")` returns the expected path
    _Requirements: 7.1, 7.3_
  - [x] 9.6 Test that `HungProcessWatcher(verify_ssl=False, ...)` logs a warning
    _Requirements: 12.1_
  - [x] 9.7 Test that `cpu_spin` pattern matches `"compute_primes"` and `"batch_processor"` but not `"asyncio.sleep"` or `"json.loads"`
    _Requirements: 13.2, 13.3_
  - [x] 9.8 Test that `_parse_folded` with one malformed line (no space) logs a DEBUG message and still parses the remaining valid lines correctly
    _Requirements: 14.1, 14.2_
  - [x] 9.9 Test that `/snapshot` returns 404 when `SignalSampler.sample` is patched to raise `ProcessLookupError`
    _Requirements: 16.1_
  - [x] 9.10 Test that `TachyonSampler.stop()` logs a warning when `free_tool_id` raises
    _Requirements: 9.1_

- [x] 10. Write property tests
  - [x] 10.1 Property test (Hypothesis): for any non-empty `correct_token` string and any `presented_token` string, `_check_token_ws` / `_require_token_rest` grants access iff `presented_token == correct_token`; run ≥ 100 examples
    _Requirements: 5.1, 5.2, 5.3_
  - [x] 10.2 Property test (Hypothesis): for any list of `StackSample`-like dicts with arbitrary TID values, the JSON produced by the fixed `_write_dump` aggregation contains every sample's frames under the correct TID key; run ≥ 100 examples
    _Requirements: 10.1, 10.2_

- [x] 11. Run full test suite and confirm all tests pass
  - [x] 11.1 Run `pytest tests/ -v` and confirm zero failures
  - [x] 11.2 Confirm no `DeprecationWarning` for event-loop access appears in test output

## Notes

- `hypothesis` must be added to `[project.optional-dependencies] dev` in
  `pyproject.toml` for the property tests (tasks 10.1 and 10.2).
- The `serve` host change (task 4.1) is a minor breaking change for anyone who
  relies on the default `0.0.0.0` bind; it should be noted in the commit message.
- Task 3.5 (token auth) is entirely opt-in via env var — no change is needed for
  existing deployments that do not set `TACHYON_API_TOKEN`.
- The `ProcMemSampler._read_proc` refactor (task 5.1) changes internal call
  sites only; the public `sample()` method signature is unchanged.
