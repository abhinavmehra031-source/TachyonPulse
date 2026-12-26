# Requirements Document

## Introduction

TachyonPulse is a zero-overhead live profiler for Python 3.12+ services. A
full audit of the codebase identified 18 issues spanning correctness bugs,
security vulnerabilities, dead/unreachable code, and deprecated API usage. This
document formalises the required fixes as verifiable acceptance criteria.

## Glossary

- **WebSocket handler**: An `async def` function decorated with `@app.websocket(...)` in `server.py`.
- **Event loop**: The asyncio event loop that drives all async I/O in the FastAPI server.
- **Folded stack**: A text format where each line is `frame1;frame2;...;frameN count`.
- **TID**: Thread identifier (integer) returned by the OS or Python runtime.
- **TOOL_ID**: The integer identifier passed to `sys.monitoring` to register a profiler tool slot.
- **Path traversal**: An attack or bug where `..` components cause file access outside an intended directory.
- **Dead code**: Code that is syntactically present but can never be reached or invoked.

## Requirements

### 1. server.py — Deprecated Event Loop Access

#### Acceptance Criteria

1.1 WHEN the WebSocket handlers `ws_flamegraph` and `ws_blockers` need to
    schedule work on the event loop, THEN the system SHALL call
    `asyncio.get_running_loop()` instead of the deprecated `asyncio.get_event_loop()`.

1.2 WHEN the server runs under Python 3.12 or later, THEN the system SHALL NOT
    emit a `DeprecationWarning` for event-loop access in any WebSocket handler.

---

### 2. server.py — Dead `_flamegraph_stream` Generator

#### Acceptance Criteria

2.1 WHEN `_flamegraph_stream` is an async generator that is never called by any
    code path in the module, THEN the system SHALL remove it to eliminate dead
    code and reduce maintenance surface.

---

### 3. server.py — Blocking Sampler in Async `snapshot` Endpoint

#### Acceptance Criteria

3.1 WHEN the `/snapshot` REST endpoint receives a request, THEN the system SHALL
    offload the blocking `sampler.sample()` call to a thread-pool executor so the
    event loop is not stalled while samples are collected.

3.2 WHEN the `/d3json` endpoint delegates to `/snapshot`, THEN the system SHALL
    benefit from the same non-blocking behaviour without additional changes.

---

### 4. server.py — WebSocket `close()` Before `accept()`

#### Acceptance Criteria

4.1 WHEN PID validation fails in a WebSocket handler before `websocket.accept()`
    has been called, THEN the system SHALL accept the connection first and then
    close it with an appropriate error code and reason, avoiding a `RuntimeError`.

4.2 WHEN PID validation succeeds, THEN the system SHALL proceed with normal
    connection acceptance unchanged.

---

### 5. server.py — No Authentication on WebSocket Endpoints

#### Acceptance Criteria

5.1 WHEN the server is started with the `TACHYON_API_TOKEN` environment variable
    set, THEN the system SHALL require every WebSocket connection to supply a
    matching `token` query parameter.

5.2 WHEN `TACHYON_API_TOKEN` is set and a WebSocket connection arrives without a
    matching token, THEN the system SHALL reject the connection with WebSocket
    close code 1008 (policy violation).

5.3 WHEN `TACHYON_API_TOKEN` is not set, THEN the system SHALL allow connections
    without a token, preserving current default behaviour for local development.

5.4 WHEN `TACHYON_API_TOKEN` is set and a REST request arrives without a matching
    `Authorization: Bearer <token>` header, THEN the system SHALL return HTTP 401.

---

### 6. cli.py — `serve` Command Binds to All Interfaces

#### Acceptance Criteria

6.1 WHEN the `serve` command is invoked without an explicit `--host` option, THEN
    the system SHALL bind to `127.0.0.1` by default.

6.2 WHEN the `serve` command is invoked with `--host 0.0.0.0`, THEN the system
    SHALL log a warning that the server is accessible on all network interfaces.

6.3 WHEN the `serve` command starts successfully, THEN the system SHALL print the
    resolved host and port to the console.

---

### 7. cli.py — `_safe_path` Edge-Case in Path Traversal Guard

#### Acceptance Criteria

7.1 WHEN `_safe_path` is called with a path that resolves to exactly `cwd`
    (the directory itself, not a file inside it), THEN the system SHALL reject it
    with a `click.BadParameter` error.

7.2 WHEN `_safe_path` is called with a path containing `..` components that point
    outside `cwd`, THEN the system SHALL reject it with a `click.BadParameter` error.

7.3 WHEN `_safe_path` is called with a valid file path inside `cwd`, THEN the
    system SHALL return the resolved `Path` unchanged.

---

### 8. engine.py — Inconsistent `ProcMemSampler._read_proc` Signature

#### Acceptance Criteria

8.1 WHEN `ProcMemSampler._read_proc` is called, THEN the system SHALL accept
    `*parts` path segments, matching the `SignalSampler._read_proc` interface,
    so the path-traversal guard is enforced uniformly across both samplers.

8.2 WHEN the refactored `_read_proc` assembles the path from parts, THEN the
    system SHALL verify the resolved path starts with `/proc/` before reading,
    consistent with `SignalSampler._read_proc`.

---

### 9. engine.py — `TachyonSampler.stop()` Swallows Exceptions

#### Acceptance Criteria

9.1 WHEN `TachyonSampler.stop()` calls `sys.monitoring.free_tool_id` and an
    exception is raised, THEN the system SHALL log the exception at `WARNING`
    level instead of silently discarding it.

9.2 WHEN `TachyonSampler` is used as a context manager and `stop()` raises during
    `__exit__`, THEN the system SHALL not suppress the original exception from the
    `with` block body.

---

### 10. hung_process.py — JSON Dump Collapses Multiple Threads

#### Acceptance Criteria

10.1 WHEN `_write_dump` builds the JSON output and multiple samples share the same
     TID, THEN the system SHALL accumulate all sample frame lists under that TID's
     key rather than overwriting earlier entries with later ones.

10.2 WHEN two samples share the same TID, THEN the system SHALL represent both
     sample frame lists in the JSON output under that TID.

---

### 11. hung_process.py — Dead `httpx.HTTPStatusError` Catch

#### Acceptance Criteria

11.1 WHEN `_check_health` performs an HTTP GET and the server returns a non-2xx
     status, THEN the system SHALL detect the failure via `resp.is_success` without
     catching `httpx.HTTPStatusError`, which is never raised by `httpx.get` alone.

11.2 WHEN updating `_check_health`, THEN the system SHALL remove the unreachable
     `httpx.HTTPStatusError` branch from the except clause.

---

### 12. hung_process.py — Silent `verify_ssl=False`

#### Acceptance Criteria

12.1 WHEN `HungProcessWatcher` is instantiated with `verify_ssl=False`, THEN the
     system SHALL log a `WARNING`-level message indicating that SSL certificate
     verification is disabled for the health endpoint.

12.2 WHEN `verify_ssl=True` (the default), THEN the system SHALL NOT emit any
     additional log messages related to SSL configuration.

---

### 13. blocker.py — `cpu_spin` Regex Matches Source Syntax, Not Frame Names

#### Acceptance Criteria

13.1 WHEN the `cpu_spin` blocker pattern is evaluated against a stack frame name
     (a `co_qualname` value), THEN the `frame_regex` SHALL contain only patterns
     that can appear as Python function or method identifiers, not Python syntax
     tokens such as `while\s+True:` or `for\s+.*in\s+range\(`.

13.2 WHEN a frame name contains common CPU-intensive identifiers such as `compute`,
     `crunch`, `spin`, `batch_process`, `transform`, or `aggregate`, THEN the
     updated `cpu_spin` pattern SHALL match those frames.

13.3 WHEN the frame name is already covered by the more specific `prime_sieve`,
     `crypto_hash`, or `gc_collect` patterns, THEN the `cpu_spin` pattern SHALL
     NOT duplicate those matches, preserving the more-specific-first evaluation order.

---

### 14. diff/compiler.py — Silent Drop of Malformed Folded-Stack Lines

#### Acceptance Criteria

14.1 WHEN `_parse_folded` encounters a line with no valid trailing integer count
     field, THEN the system SHALL skip that line and log a `DEBUG`-level message
     with the count of skipped lines after parsing completes.

14.2 WHEN all lines in the folded input are well-formed, THEN the system SHALL
     behave identically to the current implementation with no additional overhead.

---

### 15. engine.py — Magic Number in `TachyonSampler.TOOL_ID`

#### Acceptance Criteria

15.1 WHEN the module is imported on Python < 3.12, THEN the `TOOL_ID` class
     attribute SHALL be assigned via a named constant (e.g., `_TOOL_ID_PLACEHOLDER`)
     with an explanatory comment, rather than a bare integer literal `1`.

15.2 WHEN `TachyonSampler.__init__` is called on Python < 3.12, THEN the system
     SHALL raise `RuntimeError` immediately, preserving existing behaviour.

---

### 16. server.py — `snapshot` Does Not Handle `ProcessLookupError` After Validation

#### Acceptance Criteria

16.1 WHEN the target PID exits between PID validation and the completion of
     sampling in the `/snapshot` endpoint, THEN the system SHALL return HTTP 404
     with a descriptive error message.

16.2 WHEN any other unexpected exception occurs during sampling in `/snapshot`,
     THEN the system SHALL return HTTP 500 with a generic error message.
