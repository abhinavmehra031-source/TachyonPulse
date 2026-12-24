import { useEffect, useMemo, useRef, useState } from "react";
import Header from "./components/Header.jsx";
import ProfileSummary from "./components/ProfileSummary.jsx";
import Flamegraph from "./components/Flamegraph.jsx";
import BlockerAlerts from "./components/BlockerAlerts.jsx";
import { useProfilerStream } from "./hooks/useProfilerStream.js";
import { PROFILES, getProfileById, getProfileInput } from "./data/flamegraphData.js";

// ---------------------------------------------------------------------------
// Static diff table data
// ---------------------------------------------------------------------------
const DIFF_ROWS = [
  { fn: "json.loads", base: "15.8%", curr: "34.2%", delta: "+18.4%", bad: true },
  { fn: "time.sleep (BLOCKER)", base: "9.1%", curr: "14.2%", delta: "+5.1%", bad: true },
  { fn: "pydantic.BaseModel.model_validate", base: "12.4%", curr: "9.0%", delta: "-3.4%", bad: false },
  { fn: "sqlite3.Cursor.execute", base: "10.5%", curr: "8.8%", delta: "-1.7%", bad: false },
];

const LATENCIES = [12, 14, 13, 18, 15, 42, 16, 14, 19, 13, 15, 14];

// ---------------------------------------------------------------------------
// PID from query string (?pid=12345), 0 means no PID supplied
// ---------------------------------------------------------------------------
function getPidFromUrl() {
  const raw = new URLSearchParams(window.location.search).get("pid");
  const n = parseInt(raw ?? "", 10);
  return Number.isFinite(n) && n > 0 ? n : 0;
}

export default function App() {
  const [theme, setTheme] = useState(
    () => localStorage.getItem("tachyonpulse-theme") || "dark"
  );
  const [activeTab, setActiveTab] = useState("flamegraph");
  const [activeProfileId, setActiveProfileId] = useState("request-path");
  const [showDump, setShowDump] = useState(false);
  const canvasRef = useRef(null);

  const pid = useMemo(getPidFromUrl, []);
  const streamEnabled = pid > 0;

  // Live flamegraph stream from backend
  const flamegraphParams = useMemo(
    () => (streamEnabled ? { pid, interval: 5, hz: 100 } : {}),
    [pid, streamEnabled]
  );
  const { data: fgData, status: fgStatus } = useProfilerStream(
    "ws://localhost:8765/ws/flamegraph",
    flamegraphParams,
    { enabled: streamEnabled }
  );

  // Live blocker stream from backend
  const blockerParams = useMemo(
    () => (streamEnabled ? { pid, interval: 2, hz: 100 } : {}),
    [pid, streamEnabled]
  );
  const { data: blockerData } = useProfilerStream(
    "ws://localhost:8765/ws/blockers",
    blockerParams,
    { enabled: streamEnabled }
  );

  // Derive live alerts array from the stream payload (or fall back to demo)
  const liveAlerts = blockerData?.alerts ?? null;

  // Active profile — use live d3 data when streaming, otherwise static demo
  const activeProfile = getProfileById(activeProfileId);
  const flamegraphInput = streamEnabled && fgData?.d3
    ? fgData.d3
    : getProfileInput(activeProfile);

  const liveMeta = fgData
    ? {
        process: `pid:${fgData.pid}`,
        sampledAt: new Date(fgData.ts * 1000).toISOString(),
        windowSeconds: 5,
        totalSamples: fgData.total_samples,
        threadCount: null,
        activeTasks: null,
        cpuUsagePercent: null,
        rss_kb: fgData.rss_kb,
        note: "Live telemetry from the TachyonPulse APM server.",
      }
    : activeProfile.meta;

  // Theme
  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    localStorage.setItem("tachyonpulse-theme", theme);
  }, [theme]);

  // Latency canvas (hung-process tab)
  useEffect(() => {
    if (activeTab !== "hung" || !canvasRef.current) return;
    const canvas = canvasRef.current;
    const ctx = canvas.getContext("2d");
    const dpr = window.devicePixelRatio || 1;
    const rect = canvas.getBoundingClientRect();
    if (!rect.width) return;
    canvas.width = rect.width * dpr;
    canvas.height = rect.height * dpr;
    ctx.scale(dpr, dpr);

    const styles = getComputedStyle(document.documentElement);
    const brand = styles.getPropertyValue("--brand").trim() || "#38bdf8";
    const border = styles.getPropertyValue("--border").trim() || "#1e293b";

    ctx.clearRect(0, 0, rect.width, rect.height);
    ctx.strokeStyle = border;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(0, rect.height - 1);
    ctx.lineTo(rect.width, rect.height - 1);
    ctx.stroke();

    const maxVal = Math.max(...LATENCIES, 50);
    ctx.strokeStyle = brand;
    ctx.lineWidth = 2;
    ctx.beginPath();
    LATENCIES.forEach((v, i) => {
      const x = (i / (LATENCIES.length - 1)) * (rect.width - 16) + 8;
      const y = rect.height - 12 - (v / maxVal) * (rect.height - 24);
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.stroke();
  }, [activeTab, theme]);

  const toggleTheme = () => setTheme((prev) => (prev === "light" ? "dark" : "light"));
  const isLive = streamEnabled && fgStatus === "open";

  return (
    <div className="app">
      <Header
        meta={liveMeta}
        theme={theme}
        onToggleTheme={toggleTheme}
        isLive={isLive}
        pid={pid}
      />
      <main className="app-main">
        <section className="summary-row" aria-label="Key metrics">
          <ProfileSummary meta={liveMeta} />
        </section>

        <nav className="tp-tabs" aria-label="Profiler views">
          {[
            { id: "flamegraph", label: "Flamegraph" },
            { id: "blockers", label: "Event-Loop Blockers" },
            { id: "diff", label: "Differential Analysis" },
            { id: "hung", label: "Hung-Process Watch" },
          ].map((tab) => (
            <button
              key={tab.id}
              type="button"
              className={`tp-tab-btn ${activeTab === tab.id ? "is-active" : ""}`}
              onClick={() => setActiveTab(tab.id)}
            >
              {tab.label}
            </button>
          ))}
        </nav>

        <div
          className={`content-grid${activeTab === "blockers" ? " content-grid--blockers" : ""}`}
        >
          {activeTab === "flamegraph" && (
            <section className="flamegraph-section content-main">
              <Flamegraph
                data={flamegraphInput}
                height={null}
                title={
                  isLive
                    ? `Live — PID ${pid}`
                    : activeProfile.label
                }
                emptyMessage="No stack data captured yet. Waiting for the next sample window."
                invalidMessage="This sample could not be rendered."
                headerExtra={
                  !isLive && (
                    <label className="profile-picker">
                      <span className="profile-picker-label">Sample profile</span>
                      <select
                        value={activeProfile.id}
                        onChange={(e) => setActiveProfileId(e.target.value)}
                        aria-label="Select sample profile"
                      >
                        <optgroup label="Profiles">
                          {PROFILES.filter((p) => !p.validation).map((p) => (
                            <option key={p.id} value={p.id}>
                              {p.label} · {p.meta.totalSamples.toLocaleString()} samples
                            </option>
                          ))}
                        </optgroup>
                        <optgroup label="Validation fixtures">
                          {PROFILES.filter((p) => p.validation).map((p) => (
                            <option key={p.id} value={p.id}>
                              {p.label} · validation
                            </option>
                          ))}
                        </optgroup>
                      </select>
                    </label>
                  )
                }
              />
              <p className="profile-note">
                {isLive
                  ? `Streaming live from PID ${pid} via /ws/flamegraph.`
                  : activeProfile.description}
              </p>
            </section>
          )}

          {activeTab === "blockers" && (
            <section className="flamegraph-section content-main">
              <BlockerAlerts alerts={liveAlerts} />
            </section>
          )}

          {activeTab === "diff" && (
            <section className="flamegraph-section content-main tp-panel">
              <div className="tp-panel-head">
                <div>
                  <h2>Snapshot Diff: baseline_v1.json → current_v2.json</h2>
                  <p>Highlights CPU regressions and improvements between deploys</p>
                </div>
                <span className="tp-badge is-danger">Net +18.4% CPU</span>
              </div>
              <div className="tp-table-wrap">
                <table className="tp-table">
                  <thead>
                    <tr>
                      <th>Function / Frame</th>
                      <th className="num">Baseline</th>
                      <th className="num">Current</th>
                      <th className="num">Delta</th>
                    </tr>
                  </thead>
                  <tbody>
                    {DIFF_ROWS.map((row) => (
                      <tr key={row.fn}>
                        <td>{row.fn}</td>
                        <td className="num muted">{row.base}</td>
                        <td className="num">{row.curr}</td>
                        <td className={`num ${row.bad ? "is-danger" : "is-success"}`}>
                          {row.delta}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}

          {activeTab === "hung" && (
            <section className="flamegraph-section content-main tp-panel">
              <div className="tp-panel-head">
                <div>
                  <h2>Health-Check Watcher &amp; Auto-Dump</h2>
                  <p>Polls http://localhost:8000/health every 2s</p>
                </div>
                <button
                  type="button"
                  className="tp-action-btn"
                  onClick={() => setShowDump((prev) => !prev)}
                >
                  {showDump ? "Hide Auto-Dump" : "Simulate Hung-Process Dump"}
                </button>
              </div>

              <div className="tp-canvas-card">
                <div className="tp-canvas-meta">
                  <span>Health Endpoint Latency (ms)</span>
                  <span className={showDump ? "is-danger" : "is-success"}>
                    {showDump ? "504 TIMEOUT · >2000ms" : "200 OK · 14ms"}
                  </span>
                </div>
                <canvas ref={canvasRef} className="tp-latency-canvas" />
              </div>

              {showDump && (
                <div className="tp-dump-box">
                  <div className="tp-dump-title">
                    Auto-Dump Captured: dump_40614_hung.txt
                  </div>
                  <pre>{`Thread 40614 (MainThread - EventLoop):
  File "target_app/app.py", line 84, in handle_checkout
    data = json.loads(large_payload)  # <-- BLOCKING 312ms
  Coroutine: Task-19 (handle_checkout) -> awaitable_chain[3]

Thread 40615 (ThreadPoolExecutor-0_1):
  File "tachyonpulse/sampler/engine.py", line 112, in _read_proc_mem
    futex_do_wait (idle)`}</pre>
                </div>
              )}
            </section>
          )}

          {activeTab !== "blockers" && (
            <aside className="side-rail">
              <BlockerAlerts alerts={liveAlerts} />
            </aside>
          )}
        </div>
      </main>
    </div>
  );
}
