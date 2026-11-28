import { chromium, type FullConfig } from "@playwright/test";

/**
 * Open the console and a portal once before the tests, so the Vite dev servers have
 * finished optimising dependencies; a cold server can briefly answer
 * "504 Outdated Optimize Dep" while it does.
 */
export default async function globalSetup(config: FullConfig) {
  const consoleUrl = config.projects[0]?.use.baseURL ?? "http://localhost:5173";
  const portalUrl = process.env.E2E_PORTAL_URL ?? "http://warmup.localhost:5174";
  const browser = await chromium.launch();
  const page = await browser.newPage();
  for (const url of [consoleUrl, portalUrl]) {
    for (let attempt = 0; attempt < 5; attempt++) {
      let failed = false;
      page.removeAllListeners("response");
      page.on("response", (r) => {
        if (r.status() === 504) failed = true;
      });
      await page.goto(url);
      await page.waitForLoadState("networkidle");
      console.log(`warm-up ${url} attempt ${attempt + 1}: ${failed ? "504, retrying" : "ok"}`);
      if (!failed) break;
    }
  }
  await browser.close();
}
