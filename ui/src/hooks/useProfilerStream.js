/**
 * useProfilerStream
 * -----------------
 * React hook that opens a WebSocket connection to one of the TachyonPulse
 * APM server endpoints and returns the latest message payload plus
 * connection state.
 *
 * Usage — flamegraph stream:
 *   const { data, status, error } = useProfilerStream(
 *     "ws://localhost:8765/ws/flamegraph",
 *     { pid: 12345, interval: 5, hz: 100 }
 *   );
 *
 * Usage — blocker stream:
 *   const { data, status, error } = useProfilerStream(
 *     "ws://localhost:8765/ws/blockers",
 *     { pid: 12345, interval: 2, hz: 100 }
 *   );
 *
 * Returns:
 *   data   — latest parsed JSON payload, or null before the first message.
 *   status — "connecting" | "open" | "closed" | "error"
 *   error  — string description when status is "error", otherwise null.
 *   reconnectCount — how many times the hook has reconnected.
 *
 * The hook reconnects automatically with exponential back-off (up to
 * MAX_BACKOFF_MS) when the socket closes unexpectedly.  Pass a stable
 * ``params`` object (e.g. useMemo) to avoid reconnecting on every render.
 *
 * The socket is closed cleanly when the component unmounts or when the
 * ``url`` / ``params`` reference changes.
 *
 * Security:
 *   - Only ws:// and wss:// URLs are accepted; anything else is rejected
 *     immediately with status "error".
 *   - Query-string parameters are built with URLSearchParams so values are
 *     percent-encoded before being appended to the URL.
 */

import { useCallback, useEffect, useRef, useState } from "react";

const INITIAL_BACKOFF_MS = 500;
const MAX_BACKOFF_MS = 16_000;
const BACKOFF_FACTOR = 2;

/** Validate that url is a WebSocket URL. */
function validateUrl(url) {
  if (typeof url !== "string") return "URL must be a string.";
  if (!url.startsWith("ws://") && !url.startsWith("wss://")) {
    return `URL must start with ws:// or wss://, got: ${url}`;
  }
  return null;
}

/** Append params as a query string to url. */
function buildUrl(url, params) {
  if (!params || Object.keys(params).length === 0) return url;
  const qs = new URLSearchParams(
    Object.entries(params).map(([k, v]) => [k, String(v)])
  ).toString();
  return `${url}?${qs}`;
}

/**
 * @param {string} url        WebSocket endpoint base URL (ws:// or wss://).
 * @param {object} [params]   Query-string parameters to append (pid, hz, interval …).
 * @param {object} [options]
 * @param {boolean} [options.enabled=true]   Set false to disable the connection.
 * @param {number}  [options.maxReconnects]  Hard limit on reconnect attempts (default: Infinity).
 */
export function useProfilerStream(url, params = {}, options = {}) {
  const { enabled = true, maxReconnects = Infinity } = options;

  const [status, setStatus] = useState("connecting");
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [reconnectCount, setReconnectCount] = useState(0);

  const wsRef = useRef(null);
  const backoffRef = useRef(INITIAL_BACKOFF_MS);
  const reconnectAttemptsRef = useRef(0);
  const unmountedRef = useRef(false);
  const timerRef = useRef(null);

  // Stable serialisation of params for the effect dependency
  const paramsKey = JSON.stringify(params);

  const cleanup = useCallback(() => {
    if (timerRef.current != null) {
      clearTimeout(timerRef.current);
      timerRef.current = null;
    }
    if (wsRef.current) {
      // Remove handlers before closing to suppress reconnect on intentional close
      wsRef.current.onclose = null;
      wsRef.current.onerror = null;
      wsRef.current.onmessage = null;
      wsRef.current.onopen = null;
      if (
        wsRef.current.readyState === WebSocket.OPEN ||
        wsRef.current.readyState === WebSocket.CONNECTING
      ) {
        wsRef.current.close(1000, "cleanup");
      }
      wsRef.current = null;
    }
  }, []);

  const connect = useCallback(() => {
    if (unmountedRef.current) return;

    const urlError = validateUrl(url);
    if (urlError) {
      setStatus("error");
      setError(urlError);
      return;
    }

    if (!enabled) {
      setStatus("closed");
      return;
    }

    if (reconnectAttemptsRef.current > maxReconnects) {
      setStatus("error");
      setError(`Max reconnect attempts (${maxReconnects}) reached.`);
      return;
    }

    const fullUrl = buildUrl(url, params);
    let ws;
    try {
      ws = new WebSocket(fullUrl);
    } catch (err) {
      setStatus("error");
      setError(err instanceof Error ? err.message : String(err));
      return;
    }

    wsRef.current = ws;
    setStatus("connecting");

    ws.onopen = () => {
      if (unmountedRef.current) return;
      backoffRef.current = INITIAL_BACKOFF_MS;
      reconnectAttemptsRef.current = 0;
      setStatus("open");
      setError(null);
    };

    ws.onmessage = (event) => {
      if (unmountedRef.current) return;
      try {
        const parsed = JSON.parse(event.data);
        setData(parsed);
        // If the server sends an error field, surface it as a non-fatal error
        if (parsed && typeof parsed.error === "string") {
          setError(parsed.error);
        }
      } catch {
        // Non-JSON message — surface as a warning but don't disconnect
        setError(`Received non-JSON message: ${event.data.slice(0, 120)}`);
      }
    };

    ws.onerror = () => {
      if (unmountedRef.current) return;
      // onerror is always followed by onclose; handle reconnect there.
      setStatus("error");
    };

    ws.onclose = (event) => {
      if (unmountedRef.current) return;

      wsRef.current = null;

      // 1000 = normal closure (intentional); 1001 = going away
      if (event.code === 1000 || event.code === 1001) {
        setStatus("closed");
        return;
      }

      if (reconnectAttemptsRef.current >= maxReconnects) {
        setStatus("error");
        setError(`Connection closed (code ${event.code}) after ${maxReconnects} reconnect attempts.`);
        return;
      }

      const delay = backoffRef.current;
      backoffRef.current = Math.min(backoffRef.current * BACKOFF_FACTOR, MAX_BACKOFF_MS);
      reconnectAttemptsRef.current += 1;

      setStatus("connecting");
      setReconnectCount((n) => n + 1);

      timerRef.current = setTimeout(() => {
        timerRef.current = null;
        connect();
      }, delay);
    };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [url, paramsKey, enabled, maxReconnects]);

  useEffect(() => {
    unmountedRef.current = false;
    connect();

    return () => {
      unmountedRef.current = true;
      cleanup();
    };
  }, [connect, cleanup]);

  return { data, status, error, reconnectCount };
}

export default useProfilerStream;
