# TachyonPulse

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
│   │   ├── engine.py              # PID attachment, SignalSampler, ProcMemSampler, Tachyon shim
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

## Week-by-Week Build Plan

| Week | Backend | Frontend |
|------|---------|----------|
| 1 | `sampler/engine.py` — PID attachment engine | `target_app/app.py` — chaos FastAPI target |
| 2 | `sampler/async_walker.py` — coroutine stack walking | `ui/src/components/FlameGraph.jsx` — d3 flamegraph |
| Mid | Overhead audit (< 2%) + blocker detection accuracy check | — |
| 3 | `diff/compiler.py` — fold, diff, d3-json + `server.py` WebSocket streams | `hooks/useProfilerStream.js` — live streaming |
| 4 | `dump/hung_process.py` — auto-dump on health timeout | `BlockerAlerts.jsx`, search filter, HTML export |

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
tachyonpulse attach <PID> --async-aware --duration 10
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
