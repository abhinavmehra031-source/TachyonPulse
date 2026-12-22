import { useEffect, useRef, useState } from "react";
import * as d3 from "d3";
import { flamegraph } from "d3-flame-graph";
import "d3-flame-graph/dist/d3-flamegraph.css";

/**
 * Reusable flamegraph visualization backed by d3-flame-graph.
 *
 * Props:
 *   data   - hierarchical flamegraph data compatible with d3-flame-graph
 *            ({ name, value, children[] })
 *   height - graph height in px
 *   title  - optional title shown above the graph
 *   onClick - optional click handler receiving a d3-hierarchy node
 */
export default function Flamegraph({ data, height = 420, title = "Stack profile", onClick }) {
  const containerRef = useRef(null);
  const [width, setWidth] = useState(0);

  // Track the container width so the chart stays responsive.
  useEffect(() => {
    const el = containerRef.current;
    if (!el) {
      return undefined;
    }

    const observer = new ResizeObserver((entries) => {
      const entry = entries[0];
      if (!entry) {
        return;
      }
      setWidth(Math.max(320, Math.floor(entry.contentRect.width)));
    });

    observer.observe(el);
    setWidth(Math.max(320, Math.floor(el.clientWidth)));

    return () => observer.disconnect();
  }, []);

  // Build/refresh the d3-flame-graph chart when data or size changes.
  useEffect(() => {
    const el = containerRef.current;
    if (!el || width <= 0 || !data) {
      return undefined;
    }

    const chart = flamegraph()
      .width(width)
      .height(height)
      .cellHeight(18)
      .minHeight(180)
      .title(title);

    if (typeof onClick === "function") {
      chart.onClick(onClick);
    }

    d3.select(el).datum(data).call(chart);

    return () => {
      chart.destroy();
    };
  }, [data, width, height, title, onClick]);

  return (
    <div className="flamegraph-panel">
      <div className="flamegraph-container" ref={containerRef} role="img" aria-label={title} />
    </div>
  );
}