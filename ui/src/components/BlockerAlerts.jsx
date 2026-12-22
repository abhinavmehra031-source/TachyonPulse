import { useEffect, useState } from "react";

export default function BlockerAlerts({ alerts } = {}) {
  const demoAlerts = alerts ?? [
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
        "Synchronous time.sleep() inside async handler blocks entire event loop.",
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
      description: "Large json.loads() blocks event loop.",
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
      description: "Garbage collection pause detected.",
    },
  ];

  const [expanded, setExpanded] = useState(true);

  return (
    <section className="panel">
      <div className="panel-head">
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <span style={{ width: 8, height: 8, borderRadius: "50%", background: "var(--warning)", boxShadow: "0 0 10px var(--warning)" }} />
          Event-loop blockers
        </div>
        <button
          onClick={() => setExpanded(!expanded)}
          style={{
            background: "transparent",
            border: "none",
            color: "var(--brand)",
            cursor: "pointer",
            fontSize: "0.75rem",
            fontWeight: 600,
            padding: 0,
          }}
        >
          {expanded ? "Collapse" : "Expand"}
        </button>
      </div>

      <div className="panel-body" style={{ maxHeight: expanded ? 320 : 0, overflow: "hidden", transition: "max-height 0.3s ease" }}>
        {demoAlerts.length === 0 ? (
          <div className="empty-state">
            <span>✓</span> No blockers detected in this window
          </div>
        ) : (
          demoAlerts.map((a) => (
            <div key={a.id} className={`alert-row alert-row-${a.severity}`}>
              <div className="alert-dot" />
              <div className="alert-label">{a.display_name}</div>
              <div className="alert-meta">{a.count} samples</div>
            </div>
          ))
        )}
      </div>

      <div className="hint">
        Sample data — live blockers will stream from
        <code>/ws/blockers</code> once the backend server is implemented.
      </div>
    </section>
  );
}