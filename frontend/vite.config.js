import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const backend = process.env.VITE_BACKEND_URL || "http://localhost:8000";
const proxy = Object.fromEntries(
  ["/api", "/agent/", "/mcp", "/llms.txt", "/openapi.json", "/.well-known", "/health"].map((path) => [path, { target: backend, changeOrigin: false }])
);

export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy: { ...proxy, "^/agent$": { target: backend } } },
});
