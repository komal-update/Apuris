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
  server: { host: true, port: 5173, strictPort: true, proxy },
  preview: { port: 5173, proxy },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    css: { modules: { classNameStrategy: "non-scoped" } },
  },
});
