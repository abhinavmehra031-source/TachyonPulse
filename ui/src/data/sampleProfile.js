/**
 * Static demo profile for the TachyonPulse dashboard.
 *
 * This is NOT live backend data. It mirrors the hierarchical JSON format
 * expected by d3-flame-graph:
 *
 *   { name, value, children: [...] }
 *
 * `value` is the cumulative sample count for a node, including its children
 * (d3-flame-graph's default selfValue=false behavior). Replace this module
 * with data from the backend's /ws/flamegraph stream later.
 */

export const sampleProfile = {
  name: "demo-process:18000",
  value: 12480,
  children: [
    {
      name: "async_worker",
      value: 5200,
      children: [
        {
          name: "async_chain_handler",
          value: 2400,
          children: [
            {
              name: "_level1",
              value: 1800,
              children: [
                {
                  name: "_level2",
                  value: 1200,
                  children: [
                    {
                      name: "_level3",
                      value: 600,
                      children: [{ name: "asyncio.sleep", value: 600 }],
                    },
                  ],
                },
              ],
            },
          ],
        },
        {
          name: "json_load_handler",
          value: 1800,
          children: [{ name: "json.loads", value: 1800 }],
        },
        {
          name: "block_handler",
          value: 1000,
          children: [{ name: "time.sleep", value: 1000 }],
        },
      ],
    },
    {
      name: "sync_worker",
      value: 4400,
      children: [
        {
          name: "prime_sieve",
          value: 2200,
          children: [{ name: "isqrt", value: 2200 }],
        },
        {
          name: "db_poll",
          value: 1400,
          children: [{ name: "socket.recv", value: 1400 }],
        },
        {
          name: "file_sync",
          value: 800,
          children: [{ name: "os.fsync", value: 800 }],
        },
      ],
    },
    {
      name: "event_loop",
      value: 2400,
      children: [
        {
          name: "_run_once",
          value: 1600,
          children: [{ name: "select", value: 1600 }],
        },
        {
          name: "_run_timers",
          value: 500,
          children: [{ name: "timer_callback", value: 500 }],
        },
        {
          name: "_process_events",
          value: 300,
          children: [{ name: "call_soon", value: 300 }],
        },
      ],
    },
    {
      name: "gc",
      value: 480,
      children: [{ name: "gc.collect", value: 480 }],
    },
  ],
};

export const demoProfileMeta = {
  label: "Demo profile",
  process: "demo-process:18000",
  sampledAt: "2026-12-22T13:45:00Z",
  windowSeconds: 12.4,
  totalSamples: 12480,
  threadCount: 8,
  activeTasks: 42,
  cpuUsagePercent: 37.5,
  note:
    "Static demo data for dashboard scaffolding. Not captured from a live process.",
};