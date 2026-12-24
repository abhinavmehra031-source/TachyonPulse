import { useState } from "react";

const SEVERITY_ORDER = { critical: 0, high: 1, medium: 2, low: 3 };

const DEMO_ALERTS = [
  {
    id: "b1",
    blocker_type: "sync_sleep",
    display_name: "Blocking Sleep",
    category: "sync_io",
    severity: "critical",
    top_frame: "time.sleep",
    stack_sample: "handler;time.sleep;_run_once",
    count: 34,
    description:
      "Synchronous time.sleep() inside async handler blocks entire event loop. Use await asyncio.sleep() instead.",
  },
  {
    id: "b2",
    blocker_type: "json_loads",
    display_name: "Large JSON Deserialization",
    category: "json",
    severity: "high",
    top_frame: "json.loads",
    stack_sample: "json_load_handler;json.loads;_run_once",
    count: 12,
    description: "Large json.loads() blocks event loop. Consider streaming parsers or run_in_executor.",
  },
  {
    id: "b3",
    blocker_type: "gc_collect",
    display_name: "Garbage Collection Pause",
    category: "gc",
    severity: "medium",
    top_frame: "gc.collect",
    stack_sample: "gc.collect;_run_once",
    count: 5,
    description: "Garbage collection pause detected. Consider tuning gc thresholds.",
  },
];

export default function BlockerAlerts({ alerts } = {}) {
  const displayAlerts = alerts ?? DEMO_ALERTS;
  const sorted = [...displayAlerts].sort(
    (a, b) =>
      (SEVERITY_ORDER[a.severity] ?? 99) - (SEVERITY_ORDER[b.severity] ?? 99)
  );

  const [expanded, setExpanded] = useState(true);

  return (
    <section className="panel">
      <div className="panel-head">
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <span
            style={{
              width: 8,
              height: 8,
              borderRadius: "50%",
              background: "var(--warning)",
              boxShadow: "0 0 10px var(--warning)",
              flexShrink: 0,
            }}
          />
          Event-loop blockers
        </div>
        <button
          type="button"
          className="flamegraph-reset"
          onClick={() => setExpanded((v) => !v)}
          aria-expanded={expanded}
        >
          {expanded ? "Collapse" : "Expand"}
        </button>
      </div>

      <div
        className="panel-body"
        style={{ maxHeight: expanded ? 360 : 0 }}
        aria-hidden={!expanded}
      >
        {sorted.length === 0 ? (
          <div className="empty-state">
            <span aria-hidden="true">✓</span> No blockers detected in this window
          </div>
        ) : (
          sorted.map((a) => (
            <div
              key={a.id ?? a.blocker_type}
              className={`alert-row alert-row-${a.severity}`}
              title={a.description}
            >
              <div className="alert-dot" aria-hidden="true" />
              <div className="alert-label">{a.display_name}</div>
              <div className="alert-meta">{a.count} samples</div>
            </div>
          ))
        )}
      </div>

      <p className="hint">
        {alerts
          ? "Live data from the backend."
          : <>Demo data — live blockers stream from <code>/ws/blockers</code> once the backend is running.</>}
      </p>
    </section>
  );
}
