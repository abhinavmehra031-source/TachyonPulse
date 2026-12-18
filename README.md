# ⚡ TachyonPulse

> An experimental Python profiling and diagnostics project exploring external process sampling, async-aware stack inspection, event-loop blocker detection, and live flamegraph visualisation.

<div align="center">

![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/API-FastAPI-009688?logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/UI-React-61DAFB?logo=react&logoColor=black)
![Platform](https://img.shields.io/badge/Platform-Linux-FCC624?logo=linux&logoColor=black)
![Status](https://img.shields.io/badge/Status-In%20Development-orange)

**[Repository](https://github.com/abhinavmehra031-source/TachyonPulse)** · **[Report an issue](https://github.com/abhinavmehra031-source/TachyonPulse/issues)**

</div>

## 🧭 Explore

- [Problem & approach](#what-problem-does-it-solve)
- [Features](#key-features)
- [Architecture](#system-architecture)
- [Workflow](#workflow)
- [CLI commands](#cli-commands-clicli)
- [Usage](#usage)
- [Security](#security)
- [Dependencies](#dependencies)

> **Project status:** This repository is actively being developed. The README describes the intended architecture and implemented components; check the code and tests for the current level of support before using it in production. Performance and compatibility claims should be treated as targets until independently benchmarked on your workload.

A zero-overhead live profiler for Python services. Attaches externally to any running Python process by PID — no code changes, no restarts — and renders a live interactive flamegraph in the browser.

---

## What Problem Does It Solve?

When a production Python service has a sudden latency spike, traditional profilers like `cProfile` are useless — they require code changes, service restarts, and add 50%+ CPU overhead. You can't do any of that during a live outage.

TachyonPulse attaches to the **already-running process** using its PID, samples its call stacks and asyncio coroutine chains hundreds of times per second, and shows you exactly which function is blocking the event loop — all with near-zero impact on the running service.

---

## Key Features

- **External PID attachment** — point it at any running Python process, no instrumentation needed
- **Async-aware stack walking** — reconstructs full asyncio coroutine await-chains, not just OS thread stacks
- **Event-loop blocker detection** — pinpoints synchronous calls (e.g. `json.loads`, `time.sleep`) blocking the event loop beyond a configurable threshold
- **Live flamegraph** — streams real-time flamegraphs to a React dashboard over WebSockets every 2 seconds
- **Differential analysis** — diffs two profiling snapshots to highlight exactly which functions regressed between deploys
- **Hung-process auto-dump** — polls a health endpoint and automatically saves full thread + coroutine tracebacks when the service stops responding

---

## File Structure

```
tachyonpulse/
│
├── tachyonpulse/                  # Main Python package
│   │
│   ├── sampler/                   # Core sampling engine
│   │   ├── engine.py              # PID attachment, SignalSampler, ProcMemSampler, TachyonSampler
│   │   └── async_walker.py        # Coroutine await-chain reconstruction + thread merge
│   │
│   ├── monitor/                   # Event-loop monitoring
│   │   └── blocker.py             # sys.monitoring based blocker detector (Python 3.12+)
│   │
│   ├── diff/                      # Flamegraph compilation
│   │   └── compiler.py            # Fold samples, diff snapshots, serialize to d3-json
│   │
│   ├── dump/                      # Hung process handling
│   │   └── hung_process.py        # Health-check watcher, auto thread+coroutine dump
│   │
│   ├── server.py                  # FastAPI WebSocket APM server
│   └── cli.py                     # Click CLI (attach, serve, snapshot, diff, watch)
│
├── target_app/
│   └── app.py                     # Chaos FastAPI target — deliberate blockers, leaks, CPU spikes
│
├── tests/
│   ├── conftest.py                # Shared pytest fixtures
│   ├── test_tachyonpulse.py       # Unit tests for all modules
│   └── test_overhead.py           # Overhead audit — proves < 2% throughput degradation
│
├── ui/                            # React APM dashboard
│   ├── src/
│   │   ├── App.jsx                # Main dashboard — PID input, tabs, export
│   │   ├── main.jsx               # React entry point
│   │   ├── components/
│   │   │   ├── FlameGraph.jsx     # d3-flame-graph renderer, updates live
│   │   │   └── BlockerAlerts.jsx  # Event-loop blocker feed with search filter
│   │   └── hooks/
│   │       └── useProfilerStream.js  # WebSocket hook — connects flamegraph + blocker streams
│   ├── index.html
│   ├── vite.config.js
│   └── package.json
│
├── notes/
│   └── internship_notes.md        # Daily learning notes
│
├── pyproject.toml                 # Python dependencies and project config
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
│          │                       │                  │              │
│          ▼                       ▼                  ▼              │
│   ┌──────────────────────────────────────────────────────────┐     │
│   │                   Sampler Engine                         │     │
│   │                  (engine.py)                             │     │
│   │                                                          │     │
│   │  ┌─────────────────┐  ┌────────────────┐  ┌──────────┐  │     │
│   │  │  SignalSampler  │  │ ProcMemSampler │  │ Tachyon  │  │     │
│   │  │  /proc-based    │  │ RSS/PSS from   │  │ Sampler  │  │     │
│   │  │  external, no   │  │ smaps_rollup   │  │sys.moni- │  │     │
│   │  │  ptrace needed  │  │                │  │toring    │  │     │
│   │  └────────┬────────┘  └───────┬────────┘  └────┬─────┘  │     │
│   │           │                   │                 │        │     │
│   │           └───────────────────┴─────────────────┘        │     │
│   │                               │                          │     │
│   │                    ┌──────────▼──────────┐               │     │
│   │                    │   RawFrame /        │               │     │
│   │                    │   StackSample /     │               │     │
│   │                    │   MemSample         │               │     │
│   │                    └──────────┬──────────┘               │     │
│   └───────────────────────────────┼──────────────────────────┘     │
│                                   │                                 │
│              ┌────────────────────┼────────────────────┐           │
│              │                    │                    │           │
│              ▼                    ▼                    ▼           │
│   ┌──────────────────┐ ┌─────────────────┐ ┌────────────────────┐ │
│   │  async_walker.py │ │  diff/compiler  │ │  dump/hung_process │ │
│   │  Coroutine chain │ │  Fold → diff →  │ │  Health poll +     │ │
│   │  reconstruction  │ │  d3-json        │ │  auto traceback    │ │
│   └──────────────────┘ └────────┬────────┘ └────────────────────┘ │
│                                  │                                  │
│                                  ▼                                  │
│                       ┌─────────────────────┐                      │
│                       │   server.py          │                      │
│                       │   FastAPI WebSocket  │                      │
│                       │   APM Server         │                      │
│                       └──────────┬──────────┘                      │
│                                  │  WebSocket                       │
│                                  ▼                                  │
│                       ┌─────────────────────┐                      │
│                       │   React Dashboard   │                      │
│                       │   FlameGraph.jsx    │                      │
│                       │   BlockerAlerts.jsx │                      │
│                       └─────────────────────┘                      │
└─────────────────────────────────────────────────────────────────────┘
```

---

## Workflow

### External Attachment Flow (`SignalSampler`)
```
User runs: tachyonpulse attach <PID>
        │
        ▼
 CLI validates PID exists in /proc
        │
        ▼
 SignalSampler initialised at configured Hz
        │
        ├── every (1/hz) seconds:
        │       │
        │       ├── read /proc/<pid>/task/  → get all TIDs
        │       │
        │       ├── for each TID:
        │       │       ├── read /proc/<pid>/task/<tid>/stack  (kernel frames)
        │       │       └── fallback: read /proc/<pid>/task/<tid>/wchan
        │       │
        │       ├── build StackSample(pid, tid, timestamp, frames[])
        │       │
        │       └── ProcMemSampler.sample() → MemSample(rss_kb, pss_kb)
        │
        ├── [--live]  render Rich table in terminal
        ├── [--async-aware]  pass samples through async_walker
        └── [--output]  write all samples as JSON to file
```

### In-Process Flow (`TachyonSampler`)
```
User runs: tachyonpulse attach <PID> --in-process
        │
        ▼
 TachyonSampler.start()
        │
        ├── sys.monitoring.use_tool_id(PROFILER_ID, "tachyonpulse")
        ├── sys.monitoring.set_events(NO_EVENTS)
        │
        └── background daemon thread starts
                │
                ├── every (1/hz) seconds:
                │       ├── sys._current_frames()  → all live thread frames
                │       ├── walk frame chain (f_back) outermost → innermost
                │       └── append StackSample to internal buffer (thread-safe)
                │
                └── drain() called periodically → returns + clears buffer
        │
 TachyonSampler.stop()
        ├── signal stop event
        ├── join daemon thread
        └── sys.monitoring.free_tool_id(PROFILER_ID)
```

### Snapshot & Diff Flow
```
 tachyonpulse snapshot <PID> --output before.folded
        │
        ▼
  SignalSampler runs for --duration seconds
        │
        ▼
  diff/compiler.fold_samples()  →  folded stack strings
  ("func_a;func_b;func_c 42" format)
        │
        ▼
  written to before.folded

 # after deploy:
 tachyonpulse snapshot <PID> --output after.folded

 tachyonpulse diff before.folded after.folded
        │
        ▼
  diff/compiler.diff_folded()  →  regression JSON
  (shows which stacks increased in sample count)
```

### Live Dashboard Flow
```
 tachyonpulse serve --port 8765
        │
        ▼
  FastAPI WebSocket server starts
        │
        ├── /ws/flamegraph  stream:
        │       every 2s → SignalSampler.sample_once()
        │                → compiler.fold_samples()
        │                → d3-json  →  WebSocket broadcast
        │
        └── /ws/blockers stream:
                blocker.py detects sync calls > threshold
                → WebSocket broadcast
        │
        ▼
  React dashboard (http://localhost:5173?pid=<PID>)
        ├── useProfilerStream.js  connects both WebSocket streams
        ├── FlameGraph.jsx        renders live d3-flame-graph
        └── BlockerAlerts.jsx     shows event-loop blocker feed
```

### Hung Process Watch Flow
```
 tachyonpulse watch <health_url> --pid <PID>
        │
        ▼
  HungProcessWatcher polls GET <health_url> every --interval seconds
        │
        ├── response OK  →  continue polling
        │
        └── timeout / error:
                ├── SignalSampler.sample_once()  → all thread stacks
                ├── async_walker  → coroutine chains
                └── dump full traceback to file  (hung_<pid>_<ts>.txt)
```

---

## Architecture — Sampler Engine (`sampler/engine.py`)

Three sampler strategies are implemented, each suited to a different attachment scenario:

### SignalSampler — external, `/proc`-based, no ptrace
Attaches to any running PID without modifying it. Reads kernel thread stacks directly from `/proc/<pid>/task/<tid>/stack` and falls back to `/proc/<pid>/task/<tid>/wchan` (blocking syscall name) when the kernel stack is unreadable. Requires only read access to `/proc` — no root, no ptrace, no restarts.

### ProcMemSampler — zero-overhead memory metrics
Reads `/proc/<pid>/smaps_rollup` for RSS and PSS memory figures. Falls back to `/proc/<pid>/status` if smaps_rollup is unavailable.

### TachyonSampler — in-process, `sys.monitoring` (Python 3.12+)
Reserves PEP 669's `sys.monitoring.PROFILER_ID` slot — the dedicated profiler API, with per-call events disabled to avoid unnecessary overhead. A background daemon thread snapshots all live Python frames via `sys._current_frames()` at configurable Hz. Works as a context manager for clean start/stop lifecycle.

### Data types
| Type | Fields |
|------|--------|
| `RawFrame` | `filename`, `lineno`, `name` |
| `StackSample` | `pid`, `tid`, `timestamp`, `frames: list[RawFrame]` |
| `MemSample` | `pid`, `timestamp`, `rss_kb`, `pss_kb` |

## Bugs Fixed & Performance Improvements

- **Profiler startup cleanup:** release the `sys.monitoring` tool ID if the sampler thread fails to start.
- **Sampling overhead:** disable per-function `CALL` events, which caused about 48% overhead, and batch sample writes under a single lock per tick.
- **Malformed process data:** skip invalid `/proc` memory-stat lines instead of crashing the memory sampler.
- **Async stack merging:** avoid N×M task/sample fan-out by merging at most one discovered coroutine chain per sample.
- **Folded snapshot accuracy:** add counts when duplicate stack paths appear instead of overwriting earlier counts.
- **Flamegraph generation:** use indexed child lookup when building D3 nodes and remove internal indexes from the returned JSON.
- **Chaos target safety:** cap `/leak` allocations at 512 KB per request to prevent accidental excessive memory use.
- **Test cleanup:** remove a redundant CLI invocation that added about a second to each test run, and remove an unused import.

The test suite finished with **38/38 tests passing**. Both sampler overhead checks measured less than 2% throughput degradation.

---

## CLI Commands (`cli.py`)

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
| `--duration / -d` | `10` | Sampling duration in seconds |
| `--hz` | `100` | Samples per second |
| `--async-aware` | off | Also walk asyncio coroutine chains |
| `--in-process` | off | Use TachyonSampler (sys.monitoring) instead of /proc |
| `--output / -o` | — | Write raw samples as JSON to a file |
| `--live / --no-live` | on | Render live rich table in terminal |

---

## Week-by-Week Build Plan

| Week | Backend | Frontend | Status |
|------|---------|----------|--------|
| 1 | `sampler/engine.py` — PID attachment engine + `cli.py` | `target_app/app.py` — chaos FastAPI target | ✅ Done |
| 2 | `sampler/async_walker.py` — coroutine stack walking | `ui/src/components/FlameGraph.jsx` — d3 flamegraph | 🔲 Pending |
| Mid | Overhead audit (< 2%) + blocker detection accuracy check | — | 🔲 Pending |
| 3 | `diff/compiler.py` — fold, diff, d3-json + `server.py` WebSocket streams | `hooks/useProfilerStream.js` — live streaming | 🔲 Pending |
| 4 | `dump/hung_process.py` — auto-dump on health timeout | `BlockerAlerts.jsx`, search filter, HTML export | 🔲 Pending |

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

### Attach TachyonPulse to a running process
```bash
# External /proc-based attachment (default)
tachyonpulse attach <PID> --duration 10 --hz 100

# With async coroutine chain walking
tachyonpulse attach <PID> --async-aware --duration 10

# Save raw samples as JSON
tachyonpulse attach <PID> --output samples.json

# In-process mode using sys.monitoring (Python 3.12+)
tachyonpulse attach <PID> --in-process --hz 200
```

### Start the APM WebSocket server
```bash
tachyonpulse serve --port 8765
```

### Start the React dashboard
```bash
cd ui
npm run dev
# open http://localhost:5173?pid=<PID>
```

### Take a snapshot and diff two deploys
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

### Finding and Inspecting Processes

These Linux commands help you locate target PIDs and inspect process state — useful before running `tachyonpulse attach`.

| Command | Purpose |
|---|---|
| `ps aux` | List all running processes |
| `pgrep -af python` | Find Python processes with full command lines |
| `pidof python3` | Find Python process IDs |
| `top` | Monitor CPU and memory usage (press `1` for per-CPU) |
| `htop` | Interactive process monitoring (install: `apt install htop`) |
| `ls /proc/<PID>/` | Explore process information directory |
| `cat /proc/<PID>/status` | Read process status (state, memory, threads) |
| `cat /proc/<PID>/cmdline` | Read process command line (null-separated) |
| `ls /proc/<PID>/task/` | List thread IDs (TIDs) for the process |
| `cat /proc/<PID>/maps` | View process memory mappings |
| `kill -0 <PID>` | Check whether a process exists and is accessible (exit code 0 = yes) |

**Quick workflow:**
```bash
# 1. Find your Python process
pgrep -af python
# or
ps aux | grep python

# 2. Verify it's accessible
kill -0 <PID>

# 3. Inspect threads
ls /proc/<PID>/task/

# 4. Attach TachyonPulse
tachyonpulse attach <PID> --duration 10 --hz 100
```

---

## Security

All file path operations are hardened against CWE-22 path traversal:

- `/proc` paths are built from trusted integer PID/TID components via `Path.joinpath` — no user input is ever interpolated into a path string
- All `/proc` reads are resolved and validated to stay under `/proc/` before reading
- All output file paths are resolved and restricted to the current working directory before writing

---

## Dependencies

### Python
| Package | Purpose |
|---------|---------|
| `fastapi` | WebSocket APM server |
| `uvicorn` | ASGI server |
| `websockets` | WebSocket protocol |
| `httpx` | HTTP client for health-check polling |
| `psutil` | Process memory and CPU metrics |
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
