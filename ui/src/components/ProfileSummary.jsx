function MetricCard({ label, value, unit, hint, children }) {
  return (
    <article className="metric-card">
      <div className="metric-top">
        <span className="metric-label">{label}</span>
        <span className="demo-tag">Demo</span>
      </div>
      <div className="metric-value">
        {value}
        {unit ? <span className="metric-unit">{unit}</span> : null}
      </div>
      {hint ? <p className="metric-hint">{hint}</p> : null}
      {children}
    </article>
  );
}

export default function ProfileSummary({ meta }) {
  const data = meta ?? {};
  const cpu = Number(data.cpuUsagePercent ?? 0);
  const cpuWidth = Math.max(0, Math.min(100, cpu));

  return (
    <section className="profile-summary" aria-label="Profile summary">
      <div className="section-heading">
        <div>
          <h2>Profile summary</h2>
          <p className="section-subtitle">
            Static placeholders from demo data — not live backend telemetry.
          </p>
        </div>
        <span className="section-badge">{data.label ?? "Demo profile"}</span>
      </div>

      <div className="metric-grid">
        <MetricCard
          label="CPU usage"
          value={cpu.toFixed(1)}
          unit="%"
          hint="Single-process CPU utilization"
        >
          <div
            className="metric-bar"
            role="progressbar"
            aria-valuenow={cpu}
            aria-valuemin="0"
            aria-valuemax="100"
            aria-label="Demo CPU usage"
          >
            <span style={{ width: `${cpuWidth}%` }} />
          </div>
        </MetricCard>

        <MetricCard
          label="Threads"
          value={data.threadCount ?? 0}
          hint="OS threads captured in the sample"
        />

        <MetricCard
          label="Active tasks"
          value={data.activeTasks ?? 0}
          hint="Live asyncio tasks in the demo profile"
        />

        <MetricCard
          label="Total samples"
          value={data.totalSamples ?? 0}
          hint="Stack samples across all threads"
        />

        <MetricCard
          label="Profile window"
          value={Number(data.windowSeconds ?? 0).toFixed(1)}
          unit="s"
          hint={data.sampledAt ? `Sampled at ${data.sampledAt}` : "Static demo window"}
        />
      </div>
    </section>
  );
}