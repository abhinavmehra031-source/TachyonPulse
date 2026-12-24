import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    host: true,
    port: 5173,
    proxy: {
      // REST API endpoints
      "/api": {
        target: "http://127.0.0.1:8765",
        changeOrigin: true,
      },
      // WebSocket streams — flamegraph and blockers
      "/ws": {
        target: "ws://127.0.0.1:8765",
        ws: true,
        changeOrigin: true,
      },
      // Direct REST endpoints served by the APM server
      "/health": {
        target: "http://127.0.0.1:8765",
        changeOrigin: true,
      },
      "/snapshot": {
        target: "http://127.0.0.1:8765",
        changeOrigin: true,
      },
      "/d3json": {
        target: "http://127.0.0.1:8765",
        changeOrigin: true,
      },
      "/diff": {
        target: "http://127.0.0.1:8765",
        changeOrigin: true,
      },
    },
  },
  build: {
    outDir: "dist",
    sourcemap: true,
  },
});