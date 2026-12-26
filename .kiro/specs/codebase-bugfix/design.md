# Design Document — TachyonPulse Codebase Bug & Security Fixes

## Overview

This document describes the design for fixing all 18 issues identified in the
TachyonPulse codebase audit. The fixes span six source files:

| File | Issues |
|---|---|
| `tachyonpulse/server.py` | 1, 2, 3, 4, 5, 16 |
| `tachyonpulse/cli.py` | 6, 7 |
| `tachyonpulse/sampler/engine.py` | 8, 9, 15 |
| `tachyonpulse/dump/hung_process.py` | 10, 11, 12 |
| `tachyonpulse/monitor/blocker.py` | 13 |
| `tachyonpulse/diff/compiler.py` | 14 |

No new public API surfaces are introduced. All changes are backward-compatible
except the `serve` default host (127.0.0.1) and optional token auth (opt-in via
env var).

---

## Glossary

- **executor**: A `concurrent.futures.ThreadPoolExecutor` used with
  `loop.run_in_executor()` to offload blocking work from the async event loop.
- **WebSocket close code 1008**: Policy Violation — the standard WebSocket status
  code for rejecting a connection due to a failed policy check.
- **TACHYON_API_TOKEN**: Environment variable that, when set, activates bearer
  token authentication on all endpoints.
- **co_qualname**: The qualified name attribute on a Python code object; this is
  what appears as a frame name in stack samples (e.g., `MyClass.method`).

---

## Bug Details

### Issue 1 — Deprecated `asyncio.get_event_loop()` in WebSocket handlers

Both `ws_flamegraph` and `ws_blockers` call `asyncio.get_event_loop()` inside
`async def` functions. In Python 3.10+, calling `get_event_loop()` when a loop
is already running emits a `DeprecationWarning`; in Python 3.12 it may create a
new loop instead of returning the running one, leading to incorrect executor
scheduling.

**Fix**: Replace with `asyncio.get_running_loop()`, which is the correct call
inside an already-running coroutine.

### Issue 2 — Dead `_flamegraph_stream` generator

`_flamegraph_stream` is an `async def` generator that assembles flamegraph
payloads. The WebSocket handler was later rewritten to use
`_sync_flamegraph_snapshot` via `run_in_executor`, making `_flamegraph_stream`
unreachable. It is never `yield`-from'd or awaited anywhere.

**Fix**: Remove the function entirely.

### Issue 3 — Blocking `sampler.sample()` in async `/snapshot` endpoint

`snapshot()` calls `SignalSampler.sample()`, which is a blocking `time.sleep`
loop inside the event loop thread. Under load this stalls all concurrent
requests for the full sampling duration.

**Fix**: Wrap the synchronous sampling work in a helper and dispatch it via
`loop.run_in_executor(None, ...)`, identical to the WebSocket handlers.

### Issue 4 — `websocket.close()` before `websocket.accept()`

Starlette/FastAPI WebSocket objects must be accepted before they can be closed.
Calling `close()` on an unaccepted socket raises `RuntimeError: Unexpected ASGI
message 'websocket.close'`. Both WebSocket handlers call `websocket.close()`
directly after a failed PID validation, before `accept()`.

**Fix**: Call `await websocket.accept()` first, then `await websocket.close(...)`.

### Issue 5 — No authentication on WebSocket endpoints

Any client that can reach the server can subscribe to `/ws/flamegraph?pid=N` and
profile arbitrary processes. CORS only protects browser clients.

**Fix**: Read `TACHYON_API_TOKEN` at startup. If set, inject a FastAPI
dependency `_require_token` that checks the `token` query param (WebSocket) or
`Authorization: Bearer` header (REST). The dependency is a no-op when the env
var is unset.

```python
_API_TOKEN: str | None = os.environ.get("TACHYON_API_TOKEN") or None

async def _require_token(token: str = Query("")) -> None:
    if _API_TOKEN and token != _API_TOKEN:
        raise HTTPException(status_code=401)
```

For WebSocket handlers, perform the check manually before `accept()` (FastAPI
does not propagate dependency exceptions to WebSocket handshakes automatically).

### Issue 6 — `serve` command binds to `0.0.0.0`

Hardcoded `host="0.0.0.0"` exposes the APM server externally without warning.

**Fix**: Add `--host` option defaulting to `127.0.0.1`. Warn when `0.0.0.0` or
any non-loopback address is used.

### Issue 7 — `_safe_path` accepts the cwd directory itself

The guard condition `resolved != cwd` accepts the cwd directory root as a valid
write target, which is unintended for a path that should point to a file.

**Fix**: Tighten the condition to require `resolved` to be strictly inside `cwd`
and to not equal `cwd`:

```python
if not str(resolved).startswith(str(cwd) + os.sep):
    raise click.BadParameter(...)
```

Removing the `and resolved != cwd` branch; the `startswith` check with the
separator suffix already excludes `cwd` itself.

### Issue 8 — `ProcMemSampler._read_proc` accepts a plain string

`SignalSampler._read_proc(pid, *parts)` builds the path from segments and
verifies the prefix. `ProcMemSampler._read_proc(path: str)` accepts a raw
string, bypassing consistent verification.

**Fix**: Refactor `ProcMemSampler._read_proc` to accept `(self, *parts: str)`
and build the path with `Path("/proc").joinpath(*parts).resolve()`, mirroring
`SignalSampler`.

### Issue 9 — `TachyonSampler.stop()` swallows exceptions silently

If `sys.monitoring.free_tool_id` raises (double-free, wrong tool ID), the
exception disappears.

**Fix**: Wrap the call in `try/except Exception` and log at `WARNING` level.
In `__exit__`, re-raise the original exception if the body raised while still
logging the `free_tool_id` failure.

### Issue 10 — JSON dump collapses multiple threads

The dict comprehension in `_write_dump`:
```python
{str(tid): [...] for s in samples for tid in [s.tid]}
```
overwrites each TID key with the last sample, discarding earlier ones.

**Fix**: Build the dict by grouping samples with `setdefault`:
```python
threads: dict[str, list] = {}
for s in samples:
    threads.setdefault(str(s.tid), []).append(
        [{"filename": f.filename, "lineno": f.lineno, "name": f.name}
         for f in s.frames]
    )
```

### Issue 11 — Dead `httpx.HTTPStatusError` in `_check_health`

`httpx.get()` only raises `httpx.RequestError` subclasses on network failure.
`HTTPStatusError` is only raised by `response.raise_for_status()`, which is
never called here.

**Fix**: Remove `httpx.HTTPStatusError` from the except tuple. Keep only
`httpx.RequestError`.

### Issue 12 — Silent `verify_ssl=False`

No warning is emitted when SSL verification is disabled, which silently allows
MITM on health-check responses in production.

**Fix**: Add a `logger.warning(...)` call in `__init__` when
`self.verify_ssl is False`.

### Issue 13 — `cpu_spin` regex matches Python syntax, not frame names

The existing pattern includes `while\s+True:`, `for\s+.*in\s+range\(`,
`sum\(`, `max\(`, etc. These are Python source-code tokens that will never
appear in a `co_qualname` frame name. The pattern never fires.

**Fix**: Replace with identifiers that actually appear as function names in
CPU-heavy code:

```python
frame_regex=r"(compute|crunch|spin|batch|process_batch|aggregate|transform|worker|run_task|execute|calculate|encode|decode)",
```

Retain the more specific `prime_sieve`, `crypto_hash`, and `gc_collect`
patterns; they appear earlier in `BLOCKER_PATTERNS` and take precedence.

### Issue 14 — `_parse_folded` silently drops malformed lines

A line with no space produces `parts = []` after `rsplit(" ", 1)`, causing the
`parts[0]` access to `IndexError`, which is silently swallowed.

**Fix**: Count skipped lines explicitly and emit a `DEBUG` log after the loop.
The existing `try/except (ValueError, IndexError)` already handles the
exception; add a counter inside the except block.

### Issue 15 — Magic number `1` in `TachyonSampler.TOOL_ID`

The class-level conditional assigns `else 1` with no explanation, making the
intent opaque.

**Fix**: Replace with `_TOOL_ID_PLACEHOLDER: int = 1  # never used; __init__ guards Python <3.12` and reference that constant.

### Issue 16 — `snapshot` endpoint unhandled `ProcessLookupError`

If the PID disappears after validation but before sampling completes,
`SignalSampler` raises `ProcessLookupError`, which propagates as an unhandled
500 instead of a clean 404.

**Fix**: Wrap the sampling section in a `try/except ProcessLookupError` and
raise `HTTPException(status_code=404)`. Catch all other exceptions and raise
`HTTPException(status_code=500)`.

---

## Expected Behavior

After all fixes are applied:

- WebSocket handlers schedule executor work on the running loop, no deprecation warnings.
- `/snapshot` offloads blocking work, keeping the event loop free.
- Invalid PIDs on WebSocket connections close cleanly without `RuntimeError`.
- Setting `TACHYON_API_TOKEN` enforces authentication on all endpoints.
- `serve` defaults to `127.0.0.1` and warns on external binds.
- `_safe_path` rejects the cwd root and all traversal paths.
- `ProcMemSampler` and `SignalSampler` have consistent proc-path guards.
- `TachyonSampler.stop()` logs but does not silently swallow errors.
- Hung-process JSON dumps contain all samples for every TID.
- `_check_health` only catches reachable `httpx.RequestError` exceptions.
- `verify_ssl=False` logs a visible warning.
- `cpu_spin` pattern matches actual CPU-bound frame names.
- `_parse_folded` logs a debug message for skipped malformed lines.
- `TOOL_ID` fallback is documented with a named constant.
- `/snapshot` returns 404 on race-condition PID disappearance.

---

## Hypothesized Root Cause

The issues fall into three root-cause categories:

1. **API migration lag** — the codebase was written targeting Python 3.10/3.11
   patterns (`get_event_loop`, `0.0.0.0` defaults) and not updated when
   Python 3.12 changed semantics or when security hardening was needed.

2. **Incomplete refactors** — `_flamegraph_stream` and the `httpx.HTTPStatusError`
   catch are residue from earlier iterations that were partially superseded but
   not fully cleaned up. The JSON dump dict comprehension replaced a correct loop
   but introduced a key-collision bug in the process.

3. **Mismatch between pattern design intent and runtime data** — the `cpu_spin`
   regex was written as if it would be matched against source code text, not
   against the `co_qualname` values that actually appear in stack frames at
   runtime. Similarly, `ProcMemSampler._read_proc` was written with a string
   argument when every other proc-reading function in the same file uses path
   segments, suggesting the inconsistency was an oversight.

---

## Fix Implementation

### `server.py` changes

```
1. Replace asyncio.get_event_loop() → asyncio.get_running_loop() (×2)
2. Remove _flamegraph_stream function
3. Wrap snapshot() body in run_in_executor
4. In ws_flamegraph and ws_blockers: accept() before close() on bad PID
5. Add _API_TOKEN module var; add _require_token dependency;
   apply to REST endpoints via Depends(); check manually in WS handlers
16. Wrap sampler calls in snapshot() with try/except ProcessLookupError → 404,
    Exception → 500
```

### `cli.py` changes

```
6. Add --host option defaulting to 127.0.0.1; warn on non-loopback
7. Tighten _safe_path: remove "and resolved != cwd" branch
```

### `sampler/engine.py` changes

```
8. Refactor ProcMemSampler._read_proc to *parts signature
9. Wrap sys.monitoring.free_tool_id in try/except with logger.warning
15. Replace bare `1` with named constant _TOOL_ID_PLACEHOLDER
```

### `dump/hung_process.py` changes

```
10. Rewrite _write_dump JSON thread aggregation with setdefault
11. Remove httpx.HTTPStatusError from except clause in _check_health
12. Add logger.warning in __init__ when verify_ssl=False
```

### `monitor/blocker.py` changes

```
13. Replace cpu_spin frame_regex with identifier-based pattern
```

### `diff/compiler.py` changes

```
14. Add skip counter in _parse_folded; log DEBUG after loop
```

---

## Testing Strategy

Each fix is covered by a targeted example test in a new file
`tests/test_bugfixes.py`. The two property tests (requirements 5.1 and 10.1)
use `hypothesis` with at least 100 examples.

- **Unit tests**: mock external calls (httpx, sys.monitoring, run_in_executor)
  where real execution is impractical.
- **Integration tests**: reuse the `target_pid` fixture from `conftest.py` for
  tests that require a live process.
- **WebSocket tests**: use `fastapi.testclient.TestClient` with its WebSocket
  support.

---

## Correctness Properties

### Property 1: Token authentication admits only the correct token

For any non-empty string `correct_token` and any string `presented_token`, the
server SHALL grant access if and only if `presented_token == correct_token` when
`TACHYON_API_TOKEN` is set.

**Validates: Requirements 5.1, 5.2, 5.3**

### Property 2: JSON dump contains all samples for every TID

For any list of `StackSample` objects, the JSON dump produced by `_write_dump`
SHALL contain, for each TID that appears in the samples, a list entry for every
sample with that TID. No sample SHALL be lost due to key collision.

**Validates: Requirements 10.1, 10.2**
