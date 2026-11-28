import { defineConfig, devices } from "@playwright/test";

/**
 * End-to-end tests against the running stack (`docker compose up`, then `make seed` is
 * not required: every test creates its own workspaces). Override the URL with
 * E2E_BASE_URL.
 */
export default defineConfig({
  globalSetup: "./global-setup.ts",
  testDir: "./tests",
  timeout: 90_000,
  expect: { timeout: 15_000 },
  fullyParallel: true,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://localhost:5173",
    trace: "retain-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
});
