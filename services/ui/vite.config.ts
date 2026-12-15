import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// /api/* is proxied to agent-api so the browser needs no CORS setup.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: { "/api": { target: process.env.AGENT_API_URL ?? "http://127.0.0.1:8002", rewrite: (p) => p.replace(/^\/api/, "") } },
  },
});
