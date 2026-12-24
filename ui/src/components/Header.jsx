export default function Header({ meta, theme, onToggleTheme, isLive = false, pid = 0 }) {
  return (
    <header className="app-header">
      <div className="brand">
        <div className="brand-mark" aria-hidden="true">
          <svg viewBox="0 0 40 40" role="presentation">
            <path
              d="M6 28c4-14 8-14 12 0s8 14 12 0"
              fill="none"
              stroke="currentColor"
              strokeWidth="3"
              strokeLinecap="round"
            />
            <circle cx="6" cy="28" r="3" fill="currentColor" />
            <circle cx="30" cy="28" r="3" fill="currentColor" />
          </svg>
        </div>
        <div className="brand-text">
          <h1>TachyonPulse</h1>
          <p>Production async &amp; thread profiler</p>
        </div>
      </div>

      <div className="header-meta">
        <button
          type="button"
          className="process-chip"
          onClick={onToggleTheme}
          aria-label={`Switch to ${theme === "light" ? "dark" : "light"} mode`}
          style={{ cursor: "pointer" }}
        >
          {theme === "light" ? "🌙 Dark" : "☀️ Light"}
        </button>

        {isLive ? (
          <span className="status-pill is-live">
            <span className="status-dot" aria-hidden="true" />
            Live
          </span>
        ) : (
          <span className="status-pill is-demo">
            <span className="status-dot" aria-hidden="true" />
            Demo data
          </span>
        )}

        <span className="process-chip" title={meta?.process}>
          {pid > 0 ? `PID ${pid}` : (meta?.process ?? "demo-process:18000")}
        </span>
      </div>
    </header>
  );
}
