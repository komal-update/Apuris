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
  // Pre-bundle dependencies that are only imported from the source-linked workspace
  // packages (@relay/ui), so a fresh dev server doesn't discover them on the first
  // page load and answer "504 Outdated Optimize Dep" while it re-bundles.
  optimizeDeps: {
    include: [
      "@relay/ui > react-markdown",
      "react-dom/client",
      "react-router-dom",
      "@tanstack/react-query",
    ],
  },
  server: {
    host: true,
    // Tenant portals are served on <slug>.localhost (see docs/decisions/0004).
    allowedHosts: [".localhost"],
    port: 5174,
    strictPort: true,
    proxy,
  },
  preview: { port: 5174, allowedHosts: [".localhost"], proxy },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    css: { modules: { classNameStrategy: "non-scoped" } },
  },
});
