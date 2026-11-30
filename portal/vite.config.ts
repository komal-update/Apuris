import react from "@vitejs/plugin-react";
import type { Connect, Plugin } from "vite";
import { defineConfig } from "vitest/config";

// In docker compose the backend is reachable as http://backend:8000.
const apiTarget = process.env.VITE_API_PROXY ?? "http://localhost:8000";
const proxy = Object.fromEntries(
  ["/api", "/healthz", "/readyz"].map((path) => [
    path,
    { target: apiTarget, changeOrigin: false, xfwd: true },
  ]),
);

function widgetPolicy(): Plugin {
  const applyPolicy: Connect.NextHandleFunction = async (req, res, next) => {
    const url = new URL(req.url ?? "/", "http://portal.invalid");
    if (url.pathname !== "/widget/frame") return next();
    const slug = req.headers.host?.split(".")[0] ?? "";
    const key = url.searchParams.get("key") ?? "";
    try {
      const policyUrl = `${apiTarget}/api/v1/portal/tenants/${encodeURIComponent(slug)}/chat/widget/frame-policy?key=${encodeURIComponent(key)}`;
      const policy = await fetch(policyUrl, { signal: AbortSignal.timeout(3000) });
      const csp = policy.headers.get("content-security-policy");
      res.setHeader("Content-Security-Policy", csp ?? "frame-ancestors 'none'");
      res.setHeader("Cache-Control", "no-store");
      if (policy.ok && csp) return next();
    } catch {
      res.setHeader("Content-Security-Policy", "frame-ancestors 'none'");
    }
    res.statusCode = 403;
    res.end("This widget is unavailable.");
  };
  return {
    name: "apuris-widget-frame-policy",
    configureServer(server) {
      server.middlewares.use(applyPolicy);
    },
    configurePreviewServer(server) {
      server.middlewares.use(applyPolicy);
    },
  };
}

export default defineConfig({
  plugins: [react(), widgetPolicy()],
  // Scan the app and the source-linked @apuris/ui package at startup, so Vite knows every
  // dependency before the first request. Otherwise a cold dev server (CI) discovers
  // some on the first page load, re-bundles and answers "504 Outdated Optimize Dep".
  optimizeDeps: {
    entries: ["index.html", "src/**/*.tsx", "../packages/ui/src/**/*.tsx"],
    include: ["@apuris/ui > react-markdown"],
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
