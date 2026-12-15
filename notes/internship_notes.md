# TachyonPulse — Internship Notes

---

## Tuesday, 15 December 2026

### Week 1 — PID Attachment Engine & Target Workload Simulator

---

### Tasks Completed

#### 1. Target Workload Simulator (`target_app/app.py`)
- Built a chaos FastAPI app with 6 deliberate stress endpoints:
  - `/leak` — allocates bytes into a module-level list that is never freed (unbounded RSS growth)
  - `/cpu` — pure-Python prime sieve that blocks the event loop with no `await`
  - `/block` — calls `time.sleep()` synchronously inside an `async` handler (canonical event-loop blocker)
  - `/async-chain` — 3-level `_level1 → _level2 → _level3` coroutine await chain for `async_walker` testing
  - `/json-load` — `json.loads()` on a large blob inside an async handler (sync call, detectable by blocker)
  - `/chaos` — randomly triggers one of the above on each hit
  - `/health` — used by `HungProcessWatcher` in Week 4

#### 2. `diff/compiler.py` — Fold + Diff + D3 JSON (was empty)
- Implemented `fold_samples()` — collapses `StackSample` lists into `"func_a;func_b N"` folded-stack format
- Implemented `diff_folded()` — diffs two folded snapshots, returns `{regressions, improvements}` sorted by delta
- Implemented `to_d3_json()` — converts folded text to d3-flame-graph hierarchical JSON

#### 3. Test Suite — `tests/conftest.py`
- Session-scoped `target_process` fixture that spins up the chaos app on port 18000, waits for `/health`, and tears it down cleanly after the session
- `signal_sampler`, `mem_sampler`, `tachyon_sampler` function-scoped fixtures

#### 4. Unit Tests — `tests/test_tachyonpulse.py` (36 tests)
- `TestSignalSampler` — invalid PID, sample shape, PID match, frame types, duration iteration, path-traversal rejection
- `TestProcMemSampler` — MemSample shape, RSS/PSS positive, PID match, timestamp bounds, dead-PID graceful fallback
- `TestTachyonSampler` — context manager lifecycle, drain correctness, buffer clear, filename presence, outermost-first ordering, Python version guard
- `TestAsyncWalker` — outside-loop empty return, passthrough with no loop, chain discovery inside a running loop
- `TestCLIAttach` — invalid PID exit, JSON output written, JSON schema validation, path-traversal rejection
- `TestCLISnapshotDiff` — folded file created, diff of identical snapshots returns empty regressions
- `TestTargetApp` — all 7 chaos endpoints return correct status and response shape

#### 5. Overhead Audit — `tests/test_overhead.py`
- `test_tachyon_sampler_overhead_under_2_percent` — proves `TachyonSampler` at 200 Hz adds < 2% throughput degradation
- `test_signal_sampler_overhead_under_2_percent` — proves `SignalSampler` background thread at 100 Hz adds < 2% degradation
- Key finding: `sys.monitoring.events.CALL` fires on every function call and caused ~48% overhead; removed it entirely — the snapshot thread alone is sufficient

#### 6. Bug Fixes (9 issues found and resolved)

| # | File | Bug | Fix |
|---|------|-----|-----|
| 1 | `engine.py` | `TachyonSampler.start()` leaked `PROFILER_ID` slot if `Thread.start()` raised | Wrapped body in `try/except`, call `free_tool_id()` on failure |
| 2 | `engine.py` | `_snapshot_loop` acquired lock once per frame per thread (N lock ops per tick) | Build batch locally, single `extend` under lock per tick |
| 3 | `engine.py` | `ProcMemSampler` crashed on malformed `/proc` lines (`int()` unguarded) | Wrapped in `try/except (ValueError, IndexError)` with `continue` |
| 4 | `async_walker.py` | Unused `import inspect` | Removed |
| 5 | `async_walker.py` | `merge_async_stacks` O(N×M) fan-out — one copy per task per sample | Take only `chains[0]` per sample, 1:1 ratio |
| 6 | `compiler.py` | `_parse_folded` overwrote duplicate stack keys instead of summing | Changed to `result.get(key, 0) + int(count)` |
| 7 | `compiler.py` | `to_d3_json` O(N·D·W) linear child scan | Added `_idx` dict per node for O(1) lookup, stripped before return |
| 8 | `target_app/app.py` | `/leak` had no upper bound on `size_kb` — could OOM test machine | Added `Query(le=512)` FastAPI constraint |
| 9 | `tests/test_tachyonpulse.py` | Dead first `runner.invoke()` before `os.chdir` wasted ~1s per run | Removed the dead call |

#### 7. Final Test Run
- **38/38 tests passed** in 16.71 s
- Both overhead tests confirmed < 2% degradation (TachyonSampler: −5.7%, SignalSampler: 0.87%)

---

### Key Learnings

- `sys.monitoring.events.CALL` (PEP 669) fires a Python callback on *every function call* — using it as a hook rather than just registering the tool ID caused ~48% overhead. The periodic snapshot thread via `sys._current_frames()` is the right approach for low-overhead sampling.
- `/proc/<pid>/task/<tid>/stack` gives kernel-level frames without ptrace, but requires same-UID or root for non-trivial processes. `wchan` is the reliable fallback.
- `threading.Lock` contention matters at high Hz — batching appends outside the lock and doing a single `extend` inside it is a meaningful improvement at 200 Hz with many threads.
- Folded-stack format (`func_a;func_b N`) is the lingua franca between samplers, flamegraph renderers, and diff tools — getting `_parse_folded` to accumulate rather than overwrite is critical for correctness when merging snapshots from multiple sources.
