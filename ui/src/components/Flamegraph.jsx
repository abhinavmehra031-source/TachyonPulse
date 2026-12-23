import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import * as d3 from "d3";
import { flamegraph } from "d3-flame-graph";
import "d3-flame-graph/dist/d3-flamegraph.css";
import { normalizeFlamegraphData } from "../data/flamegraphData.js";

function createNoopTooltip() {
  const tooltip = () => {};
  tooltip.show = () => tooltip;
  tooltip.hide = () => tooltip;
  tooltip.destroy = () => {};
  return tooltip;
}

const noopTooltip = createNoopTooltip();

function toPathEntries(node) {
  return node
    .ancestors()
    .slice()
    .reverse()
    .map((ancestor) => ({
      name: ancestor.data?.name ?? ancestor.name ?? "root",
      node: ancestor
    }));
}

export default function Flamegraph({
  data,
  height = null,
  title = "Stack profile",
  emptyMessage = "No profile data to display.",
  invalidMessage = "This profile could not be displayed.",
  headerExtra = null,
  className = ""
}) {
  const containerRef = useRef(null);
  const tooltipRef = useRef(null);
  const chartRef = useRef(null);
  const rootValueRef = useRef(null);

  const normalized = useMemo(() => normalizeFlamegraphData(data), [data]);
  const chartHeight =
    height != null && Number.isFinite(height) && height > 0 ? height : null;

  const [width, setWidth] = useState(0);
  const [status, setStatus] = useState(() => {
    if (!normalized.ok) return "invalid";
    if (normalized.empty) return "empty";
    return "loading";
  });
  const [error, setError] = useState(() => (normalized.ok ? null : normalized.error));
  const [zoomPath, setZoomPath] = useState([]);
  const [tooltip, setTooltip] = useState(null);

  useEffect(() => {
    const element = containerRef.current;
    if (!element) return undefined;

    const updateWidth = () => {
      setWidth(Math.max(0, Math.floor(element.clientWidth)));
    };

    updateWidth();
    const observer = new ResizeObserver(updateWidth);
    observer.observe(element);

    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const element = containerRef.current;
    if (!element) return undefined;

    if (!normalized.ok) {
      setStatus("invalid");
      setError(normalized.error);
      setZoomPath([]);
      setTooltip(null);
      rootValueRef.current = null;
      if (chartRef.current) {
        chartRef.current.destroy();
        chartRef.current = null;
      }
      return undefined;
    }

    if (normalized.empty || !normalized.data) {
      setStatus("empty");
      setError(null);
      setZoomPath([]);
      setTooltip(null);
      rootValueRef.current = null;
      if (chartRef.current) {
        chartRef.current.destroy();
        chartRef.current = null;
      }
      return undefined;
    }

    if (width <= 0) return undefined;

    rootValueRef.current = normalized.data.value;
    setStatus("ready");
    setError(null);

    const chart = flamegraph()
      .width(width)
      .cellHeight(18)
      .minHeight(chartHeight == null ? 240 : 0)
      .title("")
      .tooltip(noopTooltip)
      .onClick((node) => {
        setTooltip(null);
        setZoomPath(toPathEntries(node));
      });

    if (chartHeight != null) chart.height(chartHeight);

    d3.select(element).datum(normalized.data).call(chart);
    chartRef.current = chart;

    const root = d3.select(element).datum();
    setZoomPath([
      root && root.data
        ? { name: root.data.name ?? normalized.data.name, node: root }
        : { name: normalized.data.name, node: null }
    ]);
    setTooltip(null);

    return () => {
      chart.destroy();
      chartRef.current = null;
    };
  }, [normalized, width, chartHeight]);

  useLayoutEffect(() => {
    const element = tooltipRef.current;
    if (!element || !tooltip) return;

    const gap = 14;
    const rect = element.getBoundingClientRect();
    const maxX = Math.max(8, window.innerWidth - rect.width - 8);
    const maxY = Math.max(8, window.innerHeight - rect.height - 8);

    element.style.left = `${Math.min(tooltip.x + gap, maxX)}px`;
    element.style.top = `${Math.min(tooltip.y + gap, maxY)}px`;
  }, [tooltip]);

  const updateTooltip = (event) => {
    const target = event.target;
    if (!(target instanceof Element)) {
      setTooltip(null);
      return;
    }

    const frame = target.closest("g.frame");
    if (!frame) {
      setTooltip(null);
      return;
    }

    const node = frame.__data__;
    if (!node) {
      setTooltip(null);
      return;
    }

    const rootValue = rootValueRef.current ?? node.value ?? 1;
    const hasSelf = typeof node.data?.self === "number";

    setTooltip({
      name: node.data?.name ?? node.name ?? "Unknown",
      self: hasSelf ? node.data.self : null,
      total: node.value,
      share: rootValue > 0 ? (node.value / rootValue) * 100 : 0,
      depth: node.depth ?? 0,
      x: event.clientX,
      y: event.clientY
    });
  };

  const resetZoom = () => {
    const chart = chartRef.current;
    if (chart) chart.resetZoom();
    setZoomPath((current) => (current[0] ? [current[0]] : current));
    setTooltip(null);
  };

  const zoomToEntry = (entry) => {
    const chart = chartRef.current;
    if (entry.node && chart) {
      chart.zoomTo(entry.node);
      setZoomPath(toPathEntries(entry.node));
    } else {
      resetZoom();
    }
  };

  const isReady = status === "ready" && width > 0;
  const isRoot = zoomPath.length <= 1;
  const showState = !isReady;
  const stateTitle =
    status === "invalid"
      ? "Invalid profile data"
      : status === "empty"
        ? "No profile data"
        : "Loading flamegraph";
  const stateMessage =
    status === "invalid"
      ? error ?? invalidMessage
      : status === "empty"
        ? emptyMessage
        : "Waiting for the chart container to be sized.";

  return (
    <section className={`flamegraph-panel ${className}`.trim()} aria-label={title}>
      <div className="flamegraph-toolbar">
        <div className="flamegraph-heading">
          <h3 className="flamegraph-title">{title}</h3>
          <span className="flamegraph-hint">
            Click a frame to zoom in · click a breadcrumb to navigate · reset to return
          </span>
        </div>
        <div className="flamegraph-toolbar-actions">{headerExtra}</div>
      </div>

      {isReady && (
        <div className="flamegraph-navbar">
          <nav className="breadcrumb" aria-label="Flamegraph zoom path">
            {zoomPath.length === 0 ? (
              <span className="breadcrumb-current">Root</span>
            ) : (
              zoomPath.map((entry, index) => {
                const isCurrent = index === zoomPath.length - 1;
                const key = `${entry.name}-${index}`;

                if (isCurrent) {
                  return (
                    <span className="breadcrumb-current" key={key} title={entry.name}>
                      {entry.name}
                    </span>
                  );
                }

                return (
                  <span className="breadcrumb-segment" key={key}>
                    <button
                      type="button"
                      className="breadcrumb-button"
                      onClick={() => zoomToEntry(entry)}
                      title={`Zoom to ${entry.name}`}
                    >
                      {entry.name}
                    </button>
                    <span className="breadcrumb-sep" aria-hidden="true">
                      /
                    </span>
                  </span>
                );
              })
            )}
          </nav>
          <button
            type="button"
            className="flamegraph-reset"
            onClick={resetZoom}
            disabled={isRoot}
          >
            {isRoot ? "Root view" : "Reset zoom"}
          </button>
        </div>
      )}

      <div
        ref={containerRef}
        className="flamegraph-container"
        role="group"
        aria-label={`${title} flamegraph`}
        aria-busy={status === "loading"}
        onMouseMove={updateTooltip}
        onMouseLeave={() => setTooltip(null)}
        onScroll={() => setTooltip(null)}
      >
        {showState ? (
          <div
            className={`flamegraph-state ${status}`}
            role={status === "invalid" ? "alert" : "status"}
          >
            <div className="flamegraph-state-icon" aria-hidden="true">
              {status === "invalid" ? "!" : status === "empty" ? "○" : "…"}
            </div>
            <strong>{stateTitle}</strong>
            <p>{stateMessage}</p>
          </div>
        ) : null}
      </div>

      {tooltip ? (
        <div ref={tooltipRef} className="flamegraph-tooltip" role="tooltip">
          <div className="flamegraph-tooltip-name">{tooltip.name}</div>
          {tooltip.self !== null ? (
            <div className="flamegraph-tooltip-row">
              <span>Self samples</span>
              <span>{tooltip.self}</span>
            </div>
          ) : null}
          <div className="flamegraph-tooltip-row">
            <span>Total samples</span>
            <span>{tooltip.total}</span>
          </div>
          <div className="flamegraph-tooltip-row">
            <span>Share of profile</span>
            <span>{tooltip.share.toFixed(1)}%</span>
          </div>
          <div className="flamegraph-tooltip-row">
            <span>Depth</span>
            <span>{tooltip.depth}</span>
          </div>
        </div>
      ) : null}
    </section>
  );
}