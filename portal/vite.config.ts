import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// In docker compose the backend is reachable as http://backend:8000.
const apiTarget = process.env.VITE_API_PROXY ?? "http://localhost:8000";
const proxy = Object.fromEntries(
  ["/api", "/healthz", "/readyz"].map((path) => [
    path,
    { target: apiTarget, changeOrigin: false, xfwd: true },
  ]),
);

export default defineConfig({
  plugins: [react()],
  // Scan the app and the source-linked @relay/ui package at startup, so Vite knows every
  // dependency before the first request. Otherwise a cold dev server (CI) discovers
  // some on the first page load, re-bundles and answers "504 Outdated Optimize Dep".
  optimizeDeps: {
    entries: ["index.html", "src/**/*.tsx", "../packages/ui/src/**/*.tsx"],
    include: ["@relay/ui > react-markdown"],
  },
  server: {
    host: true,
    // Tenant portals are served on <slug>.localhost (see docs/decisions/0004).
    allowedHosts: [".localhost"],
    port: 5174,
    strictPort: true,
    proxy,
  },
  preview: { host: true, port: 5174, strictPort: true, allowedHosts: [".localhost"], proxy },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    css: { modules: { classNameStrategy: "non-scoped" } },
  },
});
