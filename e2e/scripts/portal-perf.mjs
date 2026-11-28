// Portal load time on a throttled "slow 4G" profile (Lighthouse: 150 ms RTT, 1.6 Mbps
// down, 675 kbps up), with and without 4x CPU slowdown. Budget: content < 2 s.
import { chromium, devices } from "@playwright/test";
// Run against a production build: see e2e/README.md ("Performance").
const base = process.env.PORTAL_URL ?? "http://tunewave.localhost:4174";
const browser = await chromium.launch();
for (const cpu of [1, 4]) {
  for (const [name, path, heading] of [
    ["home", "/", "How can we help?"],
    ["issue", "/i/double-charge-this-month", "Double charge this month"],
  ]) {
    const ctx = await browser.newContext({ ...devices["Pixel 7"] });
    const page = await ctx.newPage();
    const cdp = await ctx.newCDPSession(page);
    await cdp.send("Network.enable");
    await cdp.send("Network.emulateNetworkConditions", {
      offline: false,
      latency: 150,
      downloadThroughput: (1638.4 * 1024) / 8,
      uploadThroughput: (675 * 1024) / 8,
    });
    await cdp.send("Emulation.setCPUThrottlingRate", { rate: cpu });
    let bytes = 0;
    page.on("response", async (r) => {
      try {
        bytes += (await r.body()).length;
      } catch {
        /* redirects and aborted requests have no body */
      }
    });
    const t0 = Date.now();
    await page.goto(base + path);
    await page.getByRole("heading", { name: heading }).waitFor();
    const ready = Date.now() - t0;
    const fcp = await page.evaluate(
      () => performance.getEntriesByName("first-contentful-paint")[0]?.startTime ?? -1,
    );
    console.log(
      `${name} cpu x${cpu}: content ready ${ready} ms, FCP ${Math.round(fcp)} ms, ${Math.round(bytes / 1024)} kB transferred`,
    );
    await ctx.close();
  }
}
await browser.close();
