# ⚡ TachyonPulse

> An experimental Python profiling and diagnostics project exploring external process sampling, async-aware stack inspection, event-loop blocker detection, and live flamegraph visualisation.

<div align="center">

![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/API-FastAPI-009688?logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/UI-React-61DAFB?logo=react&logoColor=black)
![Platform](https://img.shields.io/badge/Platform-Linux-FCC624?logo=linux&logoColor=black)
![Tests](https://img.shields.io/badge/Tests-154%20passing-brightgreen)
![Status](https://img.shields.io/badge/Status-Weeks%201%E2%80%933%20Complete-blue)

**[Repository](https://github.com/abhinavmehra031-source/TachyonPulse)** · **[Report an issue](https://github.com/abhinavmehra031-source/TachyonPulse/issues)**

</div>

## 🧭 Explore

- [Problem & approach](#what-problem-does-it-solve)
- [Features](#key-features)
- [Architecture](#system-architecture)
- [File structure](#file-structure)
- [Workflow](#workflow)
- [CLI commands](#cli-commands)
- [Usage](#usage)
- [Security](#security)
- [Bugs fixed](#bugs-fixed--security-patches)
- [Dependencies](#dependencies)
- [Week-by-week status](#week-by-week-build-plan)

> **Project status:** Weeks 1–3 complete. The sampler engine, async/sync stack walkers, blocker detector, diff compiler, APM WebSocket server, hung-process watcher, CLI, React flamegraph dashboard, real-time stack aggregator, CPU regression detection, WebSocket streaming backend, and benchmarking suite are implemented and passing (154+ tests). Performance claims should be treated as targets until independently benchmarked.

A zero-overhead live profiler for Python services. Attaches externally to any running Python process by PID — no code changes, no restarts — and renders a live interactive flamegraph in the browser.

---

## What Problem Does It Solve?

When a production Python service has a sudden latency spike, traditional profilers like `cProfile` are useless — they require code changes, service restarts, and add 50 %+ CPU overhead. You can't do any of that during a live outage.

TachyonPulse attaches to the **already-running process** using its PID, samples its call stacks and asyncio coroutine chains hundreds of times per second, and shows you exactly which function is blocking the event loop — all with near-zero impact on the running service.

---

## Key Features

- **External PID attachment** — point it at any running Python process, no instrumentation needed
- **Async-aware stack walking** — reconstructs full asyncio coroutine await-chains, not just OS thread stacks
- **Sync thread walking** — captures every OS-thread Python stack alongside async chains in one unified model
- **Event-loop blocker detection** — pinpoints synchronous calls (`json.loads`, `time.sleep`, blocking sockets, GC) blocking the event loop, with 10 built-in patterns and a 2-second aggregation window
- **Live flamegraph** — streams real-time flamegraphs to a React + d3-flame-graph dashboard over WebSockets
- **Differential analysis** — diffs two profiling snapshots to highlight exactly which functions regressed between deploys
- **Hung-process auto-dump** — polls a health endpoint and automatically saves full thread + coroutine tracebacks when the service stops responding
- **APM WebSocket server** — `/ws/flamegraph` and `/ws/blockers` streams plus REST endpoints for snapshots and diffs

---

## File Structure

```
tachyonpulse/
│
├── tachyonpulse/                  # Main Python package
│   │
│   ├── sampler/                   # Core sampling engine
│   │   ├── engine.py              # SignalSampler, ProcMemSampler, TachyonSampler
│   │   ├── async_walker.py        # Coroutine await-chain reconstruction + merge
│   │   └── sync_walker.py         # OS-thread stack capture + async/sync merge
│   │
│   ├── monitor/                   # Event-loop monitoring
│   │   └── blocker.py             # BlockerDetector — 10 patterns, 2 s windows
│   │
│   ├── diff/                      # Flamegraph compilation
│   │   └── compiler.py            # fold_samples, diff_folded, to_d3_json
│   │
│   ├── dump/                      # Hung-process handling
│   │   └── hung_process.py        # HungProcessWatcher — health poll + auto-dump
│   │
│   ├── server.py                  # FastAPI WebSocket APM server
│   └── cli.py                     # Click CLI — attach, serve, snapshot, diff, watch
│
├── target_app/
│   └── app.py                     # Chaos FastAPI target — leaks, CPU spikes, blockers
│
├── tests/
│   ├── conftest.py                # Shared fixtures (target process, samplers)
│   ├── test_tachyonpulse.py       # Core unit tests (75 tests)
│   ├── test_async_walker_extended.py  # Nested chain ordering, merge integration (5 tests)
│   ├── test_async_walker_merge_fix.py # Regression tests for merge logic fix (6 tests)
│   ├── test_sync_walker.py        # OS-thread walker tests (10 tests)
│   ├── test_blocker.py            # Blocker detection tests (22 tests)
│   ├── test_server.py             # APM server REST + WebSocket tests (11 tests)
│   ├── test_hung_process.py       # HungProcessWatcher tests (12 tests)
│   └── test_overhead.py           # Overhead audit — proves < 2% degradation (2 tests)
│
├── ui/                            # React APM dashboard
│   ├── src/
│   │   ├── App.jsx                # Main dashboard — tabs, diff table, latency canvas
│   │   ├── main.jsx               # React entry point
│   │   ├── styles.css             # CSS custom properties, dark/light theme
│   │   ├── components/
│   │   │   ├── Flamegraph.jsx     # d3-flame-graph renderer, zoom breadcrumbs, tooltip
│   │   │   ├── FlameGraph.jsx     # Re-export alias
│   │   │   ├── BlockerAlerts.jsx  # Event-loop blocker feed panel
│   │   │   ├── Header.jsx         # Brand, process chip, theme toggle
│   │   │   └── ProfileSummary.jsx # CPU %, thread count, sample count metric cards
│   │   ├── data/
│   │   │   ├── flamegraphData.js  # normalizeFlamegraphData, foldedStackToFlamegraph,
│   │   │   │                      #   PROFILES, getProfileById, getProfileInput
│   │   │   ├── flamegraphData.test.js  # Data-layer unit tests
│   │   │   └── sampleProfile.js   # Static demo hierarchical profile
│   │   └── hooks/
│   │       └── useProfilerStream.js  # WebSocket hook — exponential back-off reconnect
│   ├── index.html
│   ├── vite.config.js
│   └── package.json
│
├── notes/
│   └── internship_notes.md        # Study guide and daily learning notes
│
├── pyproject.toml                 # Python project config and dependencies
└── README.md
```

---

## System Architecture

```
┌─────────────────────────────────────────────────────────────────────┐
│                        TachyonPulse System                          │
│                                                                     │
│   ┌─────────────┐        ┌──────────────────────────────────────┐  │
│   │   CLI User  │        │         Target Python Process        │  │
│   │             │        │         (any PID, unmodified)        │  │
│   │ tachyonpulse│        │                                      │  │
│   │   attach    │        │  ┌─────────┐   ┌──────────────────┐ │  │
│   │   snapshot  │        │  │ Threads │   │ asyncio Coroutines│ │  │
│   │   diff      │        │  └────┬────┘   └────────┬─────────┘ │  │
│   │   serve     │        │       │                  │           │  │
│   │   watch     │        └───────┼──────────────────┼───────────┘  │
│   └──────┬──────┘                │                  │              │
│          │                       ▼                  ▼              │
│          │          ┌──────────────────────────────────────────┐   │
│          │          │           Sampler Engine                  │   │
│          │          │                                           │   │
│          │          │  SignalSampler   ProcMemSampler  Tachyon  │   │
│          │          │  /proc-based     smaps_rollup    Sampler  │   │
│          │          │  external        external        in-proc  │   │
│          │          │  no ptrace       RSS / PSS       sys.mon  │   │
│          │          └──────────────────┬────────────────────────┘  │
│          │                             │                            │
│          │               ┌─────────────▼──────────────┐            │
│          │               │  RawFrame / StackSample /  │            │
│          │               │  MemSample (common model)  │            │
│          │               └──────┬────────────┬────────┘            │
│          │                      │            │                      │
│          │            ┌─────────▼──┐  ┌──────▼──────────────────┐  │
│          │            │async_walker│  │      sync_walker         │  │
│          │            │coroutine   │  │  OS-thread stacks        │  │
│          │            │chains      │  │  combine_stacks()        │  │
│          │            └─────────┬──┘  └──────┬────────────────── ┘  │
│          │                      └─────┬───────┘                     │
│          │                            │                             │
│          │          ┌─────────────────▼──────────────────────────┐  │
│          │          │   diff/compiler   monitor/blocker           │  │
│          │          │   fold → diff     10 patterns, 2 s windows  │  │
│          │          │   → d3-json       BlockerAlert stream       │  │
│          │          └────────────────────┬──────────────────────┘  │
│          │                               │                          │
│          └──────────────────────┐        │                          │
│                                 ▼        ▼                          │
│                       ┌──────────────────────────┐                  │
│                       │   server.py  (FastAPI)    │                  │
│                       │   GET  /health            │                  │
│                       │   GET  /snapshot          │                  │
│                       │   GET  /d3json            │                  │
│                       │   POST /diff              │                  │
│                       │   WS   /ws/flamegraph     │                  │
│                       │   WS   /ws/blockers       │                  │
│                       └──────────────┬────────────┘                  │
│                                      │  WebSocket / HTTP             │
│                                      ▼                               │
│                       ┌──────────────────────────┐                  │
│                       │   React Dashboard (Vite)  │                  │
│                       │   Flamegraph.jsx          │                  │
│                       │   BlockerAlerts.jsx       │                  │
│                       │   useProfilerStream.js    │                  │
│                       └──────────────────────────┘                  │
│                                                                      │
│   ┌───────────────────────────────────┐                             │
│   │  dump/hung_process.py             │                             │
│   │  HungProcessWatcher               │                             │
│   │  polls health URL → auto-dump     │                             │
│   │  .txt + .json on failure          │                             │
│   └───────────────────────────────────┘                             │
└──────────────────────────────────────────────────────────────────────┘
```

---

## Workflow

### External Attachment (`SignalSampler`)
```
tachyonpulse attach <PID>
  │
  ├── validate PID in /proc
  ├── SignalSampler at configured Hz
  │     every tick:
  │       read /proc/<pid>/task/ → TIDs
  │       for each TID: read task/<tid>/stack, fallback wchan
  │       build StackSample(pid, tid, timestamp, frames[])
  │       ProcMemSampler → MemSample(rss_kb, pss_kb)
  │
  ├── [--live]        Rich live table in terminal
  ├── [--async-aware] async_walker.merge_async_stacks()
  ├── [--sync-aware]  sync_walker.combine_stacks()
  └── [--output]      write samples as JSON
```

### In-Process (`TachyonSampler`)
```
tachyonpulse attach <PID> --in-process
  │
  ├── sys.monitoring.use_tool_id(PROFILER_ID, "tachyonpulse")
  ├── sys.monitoring.set_events(NO_EVENTS)   ← <2% overhead
  └── daemon thread every (1/hz)s:
        sys._current_frames() → walk f_back chain
        → StackSample per thread → buffer (single lock/tick)
  drain() → returns + clears buffer
  stop()  → joins thread, frees tool ID
```

### Snapshot & Diff
```
tachyonpulse snapshot <PID> --output before.folded
# deploy
tachyonpulse snapshot <PID> --output after.folded
tachyonpulse diff before.folded after.folded
  → {regressions: [...], improvements: [...]}
```

### Live Dashboard
```
tachyonpulse serve --port 8765
  │
  ├── WS /ws/flamegraph  — every interval:
  │     SignalSampler → fold_samples → to_d3_json → send
  └── WS /ws/blockers   — every interval:
        BlockerDetector.process_samples() → BlockerAlert.to_dict() → send

React dashboard (http://localhost:5173)
  useProfilerStream.js  — WebSocket with exponential back-off
  Flamegraph.jsx        — d3-flame-graph, zoom breadcrumbs, tooltip
  BlockerAlerts.jsx     — live blocker feed panel
```

### Hung-Process Watch
```
tachyonpulse watch <health_url> --pid <PID>
  │
  ├── poll GET <health_url> every --interval seconds
  ├── on 3 consecutive failures:
  │     SignalSampler.sample() → collect stacks
  │     write dump_<pid>_<ts>_hung.txt  (human-readable)
  │     write dump_<pid>_<ts>_hung.json (machine-readable)
  │     symlink dump_<pid>_latest.json
  └── stop after max_dumps (default 5)
```

---

## Architecture — Sampler Engine

Three strategies, each for a different attachment scenario.

### SignalSampler — external, `/proc`, no ptrace
Reads kernel thread stacks from `/proc/<pid>/task/<tid>/stack` and falls back to `/proc/<pid>/task/<tid>/wchan`. Requires only read access to `/proc`.

### ProcMemSampler — zero-overhead memory metrics
Reads `/proc/<pid>/smaps_rollup` for RSS and PSS. Falls back to `/proc/<pid>/status`.

### TachyonSampler — in-process, `sys.monitoring` (Python 3.12+)
Reserves `sys.monitoring.PROFILER_ID`, disables `CALL` events (the source of ~48 % overhead), and snapshots all live Python frames via `sys._current_frames()` on a daemon thread. Works as a context manager.

### Common data types

| Type | Fields |
|------|--------|
| `RawFrame` | `filename`, `lineno`, `name` |
| `StackSample` | `pid`, `tid`, `timestamp`, `frames: list[RawFrame]` |
| `MemSample` | `pid`, `timestamp`, `rss_kb`, `pss_kb` |

---

## APM Server (`server.py`)

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/health` | GET | Liveness probe — `{"status": "ok", "pid": ...}` |
| `/snapshot` | GET | One-shot folded-stack + d3-json + memory for a PID |
| `/d3json` | GET | Convenience — returns only the d3 tree |
| `/diff` | POST | Diffs two folded-stack strings, returns `{regressions, improvements}` |
| `/ws/flamegraph` | WebSocket | Streams `{ts, pid, total_samples, rss_kb, pss_kb, d3}` every N seconds |
| `/ws/blockers` | WebSocket | Streams `{ts, alerts: [BlockerAlert, ...]}` every N seconds |

Security: PID range-checked (1–4,194,304), interval clamped (0.5–60 s), hz clamped (1–1000), diff payload limited to 4 MB, CORS restricted to localhost by default (override via `TACHYON_CORS_ORIGINS`).

---

## Hung-Process Watcher (`dump/hung_process.py`)

`HungProcessWatcher` polls any HTTP/HTTPS health URL and writes a stack-trace dump when the target becomes unresponsive.

```python
watcher = HungProcessWatcher(
    health_url="http://localhost:8000/health",
    pid=12345,
    interval=5.0,       # poll every 5 s
    max_failures=3,     # dump after 3 consecutive failures
    max_dumps=5,        # stop watching after 5 dumps
    dump_dir="/var/log/dumps",
)
watcher.run()   # blocks; call watcher.stop() from another thread to exit
```

Each dump produces:
- `dump_<pid>_<timestamp>_hung.txt` — human-readable thread listing
- `dump_<pid>_<timestamp>_hung.json` — machine-readable JSON with frames per TID
- `dump_<pid>_latest.json` — symlink to the most recent JSON dump

---

## Event-Loop Blocker Detection (`monitor/blocker.py`)

`BlockerDetector` reads `StackSample` batches and emits `BlockerAlert` objects when a known blocking pattern appears at least `min_samples_for_alert` times in a 2-second window.

### Built-in patterns

| Pattern | Detects | Category | Severity |
|---------|---------|----------|----------|
| `sync_sleep` | `time.sleep()` in async handler | sync_io | high |
| `sync_socket` | Blocking socket / `requests` / SSL reads | sync_io | high |
| `sync_file_io` | Blocking `open()`, `read()`, `os.fsync()` | sync_io | medium |
| `json_loads` | `json.loads`, `ujson.loads`, `orjson.loads` | json | medium |
| `json_dumps` | `json.dumps`, `ujson.dumps`, `orjson.dumps` | json | medium |
| `cpu_spin` | Tight loops, `numpy`, `pandas`, `math.*` | cpu | high |
| `prime_sieve` | `sieve`, `isqrt`, `factor`, `eratosthenes` | cpu | high |
| `crypto_hash` | `hashlib.sha256`, `bcrypt`, `scrypt`, `argon2` | cpu | medium |
| `gc_collect` | `gc.collect`, `_PyGC_Collect` | gc | medium |
| `event_loop_idle` | `_run_once`, `select` — **not alerted, diagnostic only** | event_loop | low |

Custom patterns can be registered at runtime via `register_pattern()`.

---

## CLI Commands

| Command | Description |
|---------|-------------|
| `tachyonpulse attach <PID>` | Attach to a running process and capture live stack traces |
| `tachyonpulse snapshot <PID>` | Capture a folded-stack snapshot for flamegraph diffing |
| `tachyonpulse diff <before> <after>` | Diff two snapshots and print regressions |
| `tachyonpulse serve` | Start the APM WebSocket server |
| `tachyonpulse watch <url>` | Poll a health endpoint and auto-dump on timeout |

### `attach` options

| Flag | Default | Description |
|------|---------|-------------|
| `--duration / -d` | `10.0` | Sampling duration in seconds (float) |
| `--hz` | `100` | Samples per second |
| `--async-aware` | off | Walk asyncio coroutine chains |
| `--in-process` | off | Use TachyonSampler (sys.monitoring) |
| `--sync-aware` | off | Include OS thread stacks (requires `--in-process`) |
| `--output / -o` | — | Write raw samples as JSON |
| `--live / --no-live` | on | Render Rich live table in terminal |

---

## Usage

### Activate the virtual environment
```bash
cd tachyonpulse
source .venv/bin/activate
```

### Start the chaos target app
```bash
uvicorn target_app.app:app --port 8000
```

### Attach to a running process
```bash
# External /proc-based attachment
tachyonpulse attach <PID> --duration 10 --hz 100

# With async coroutine chain walking
tachyonpulse attach <PID> --async-aware --duration 10

# Save raw samples as JSON
tachyonpulse attach <PID> --output samples.json

# In-process mode (Python 3.12+)
tachyonpulse attach <PID> --in-process --hz 200
```

### Start the APM server and dashboard
```bash
tachyonpulse serve --port 8765
# in another terminal:
cd ui && npm run dev
# open http://localhost:5173
```

### Snapshot and diff two deploys
```bash
tachyonpulse snapshot <PID> --output before.folded
# deploy your change
tachyonpulse snapshot <PID> --output after.folded
tachyonpulse diff before.folded after.folded
```

### Watch for hung processes
```bash
tachyonpulse watch http://localhost:8000/health --pid <PID>
```

### Run the test suite
```bash
pytest tests/ -v
# 106 tests, all passing
```

---

## Security

| Area | Hardening |
|------|-----------|
| `/proc` path reads | Built from trusted integer PID/TID components via `Path.joinpath`, then resolved and checked to stay under `/proc/` (CWE-22) |
| CLI output paths | Resolved and restricted to CWD before writing |
| Server PID input | Range-checked 1–4,194,304; non-integer PIDs → 422 |
| Server diff payload | Rejected with 413 when `before + after > 4 MB` |
| Server CORS | Localhost-only by default; override via `TACHYON_CORS_ORIGINS` env var |
| Dump file paths | Resolved and checked against `dump_dir` prefix to prevent traversal |
| Health URL | Must start with `http://` or `https://`; `file://`, `ftp://`, etc. rejected |
| `target_app` query params | `/cpu` capped at `n ≤ 5,000,000`; `/json-load` capped at `size ≤ 50,000`; `/block` capped at `ms ≤ 5,000` |

---

## Bugs Fixed & Security Patches

| # | Location | Issue | Fix |
|---|----------|-------|-----|
| 1 | `async_walker.merge_async_stacks` | Inverted condition — `if best_chain is None or best_overlap > 0` skipped augmenting suspended-loop samples (overlap == 0 is exactly the case that needs augmentation) | Split into two separate guards: skip when `best_chain is None`, skip when `best_overlap > 0` |
| 2 | `engine.TachyonSampler.TOOL_ID` | `sys.monitoring.PROFILER_ID` evaluated at class-body parse time, `AttributeError` on Python < 3.12 | Wrapped in `sys.version_info >= (3, 12)` check with a safe placeholder |
| 3 | `diff/compiler._parse_folded` | A line with no stack frames produced an empty string key, silently corrupting the diff result | Added explicit empty-string guard before inserting into the result dict |
| 4 | `cli.py --duration` | Declared with `default=10` (int), Click inferred type `int` and rejected float values like `0.5` | Changed to `type=float, default=10.0` on both `attach` and `snapshot` |
| 5 | `test_tachyonpulse.py` diff test | `json.loads(result.output)` failed on Rich ANSI escape codes in CLI output | Strip ANSI codes with `re.sub` before parsing |
| 6 | `target_app /cpu` | No upper bound on `n`; large values block the event loop indefinitely | `Query(ge=1, le=5_000_000)` |
| 7 | `target_app /json-load` | No upper bound on `size`; can allocate unbounded memory | `Query(ge=1, le=50_000)` |
| 8 | `target_app /block` | No upper bound on `ms`; can block indefinitely | `Query(ge=0, le=5000)` |
| 9 | `server.py /diff` | No payload size check; two large strings could exhaust memory | 413 when `len(before) + len(after) > 4 MB` |
| 10 | `dump/hung_process.py` | URL scheme not validated; dump path could escape `dump_dir` | URL must be `http://` or `https://`; paths resolved and checked against `dump_dir` |
| 11 | `blocker.py detect_in_sample` | Misleading comment said "innermost match priority" but walk is outermost-first | Corrected comment to accurately describe the frame walk order |

---

## Week-by-Week Build Plan

| Week | Backend | Frontend | Status |
|------|---------|----------|--------|
| 1 | `sampler/engine.py` — PID attachment engine · `cli.py` — 5 commands · `target_app/app.py` — chaos target | — | ✅ Done |
| 2 | `sampler/async_walker.py` — coroutine chain reconstruction · `sampler/sync_walker.py` — OS-thread walking · `monitor/blocker.py` — 10-pattern detection · `diff/compiler.py` — fold / diff / d3-json · `server.py` — WebSocket APM server · `dump/hung_process.py` — health watch + auto-dump | `Flamegraph.jsx` — d3-flame-graph with zoom breadcrumbs · `BlockerAlerts.jsx` · `useProfilerStream.js` — WebSocket hook · `ProfileSummary.jsx` · `Header.jsx` | ✅ Done |
| 3 | `benchmarks/` — overhead audit · `diff/regression_detector.py` + `diff_report.py` — CPU regression detection & ranking · `sampler/aggregator.py` — real-time stack aggregation · `server.py` — `/ws/aggregate` WebSocket streaming · React live flamegraph dashboard | React live flamegraph, blocker feed, differential table, hung-process watch, dark/light theme | ✅ Done |

---

## Dependencies

### Python

| Package | Purpose |
|---------|---------|
| `fastapi` | WebSocket APM server |
| `uvicorn` | ASGI server |
| `websockets` | WebSocket protocol |
| `httpx` | HTTP client for health-check polling and tests |
| `psutil` | Process metrics (optional supplement to `/proc`) |
| `click` | CLI framework |
| `rich` | Terminal output formatting |
| `pytest` + `pytest-asyncio` | Test suite |

### JavaScript

| Package | Purpose |
|---------|---------|
| `react` + `react-dom` | UI framework |
| `d3-flame-graph` | Flamegraph rendering |
| `d3` | Data visualisation primitives |
| `vite` | Dev server and bundler |
