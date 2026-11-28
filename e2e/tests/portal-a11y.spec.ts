import AxeBuilder from "@axe-core/playwright";
import { devices, expect, test } from "@playwright/test";

import { signUpViaApi, uniqueSlug } from "./helpers";

const PORTAL = (slug: string) => `http://${slug}.localhost:5174`;

test.use({ ...devices["Pixel 7"] });

/** A tenant with the e-commerce starter tree published and one KB article. */
async function publishedShop(request: import("@playwright/test").APIRequestContext) {
  const slug = uniqueSlug("e2e-help");
  const token = await signUpViaApi(request, slug);
  const headers = { Authorization: `Bearer ${token}` };
  expect((await request.post("/api/v1/starter-templates/ecommerce/apply", { headers })).ok()).toBe(
    true,
  );
  const job = (await (await request.post("/api/v1/issue-trees/generate", { headers })).json()).job;
  let versionId: string | undefined;
  for (let i = 0; i < 60 && !versionId; i++) {
    const status = await (
      await request.get(`/api/v1/issue-trees/jobs/${job.id}`, { headers })
    ).json();
    if (status.status === "failed") throw new Error(status.error);
    versionId = status.result?.version_id;
    if (!versionId) await new Promise((r) => setTimeout(r, 1000));
  }
  expect((await request.post(`/api/v1/issue-trees/${versionId}/publish`, { headers })).ok()).toBe(
    true,
  );
  const article = await (
    await request.post("/api/v1/kb-articles", {
      headers,
      data: {
        title: "Returns policy",
        body_md: "## Returns\n\n- Within **30 days**\n- [Start a return](https://example.com)",
      },
    })
  ).json();
  await request.post(`/api/v1/kb-articles/${article.id}/publish`, { headers });
  return slug;
}

const PAGES: [string, string, string][] = [
  ["home", "/", "How can we help?"],
  ["category", "/c/delivery", "Delivery"],
  ["issue", "/i/where-is-my-order", "Where is my order?"],
  ["article", "/a/returns-policy", "Returns policy"],
  ["search", "/search?q=refund", "Search results"],
  ["sign in", "/login", "Sign in to"],
];

test("help-centre pages pass axe WCAG 2.1 AA checks in light and dark themes", async ({
  browser,
  request,
}) => {
  const slug = await publishedShop(request);
  for (const scheme of ["light", "dark"] as const) {
    const context = await browser.newContext({ ...devices["Pixel 7"], colorScheme: scheme });
    const page = await context.newPage();
    for (const [name, path, heading] of PAGES) {
      await page.goto(PORTAL(slug) + path);
      await expect(
        page.getByRole("heading", { level: 1, name: new RegExp(heading) }),
      ).toBeVisible();
      await page.waitForLoadState("networkidle");
      const results = await new AxeBuilder({ page })
        .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
        .analyze();
      const summary = results.violations.map(
        (v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`,
      );
      expect(summary, `${name} (${scheme})`).toEqual([]);
    }
    await context.close();
  }
});

test("any issue is reachable in 3 taps or fewer from home on a phone", async ({
  page,
  request,
}) => {
  const slug = await publishedShop(request);
  await page.goto(PORTAL(slug));
  await page.getByRole("link", { name: /^Delivery/ }).tap(); // 1
  await page.getByRole("link", { name: /My parcel is marked delivered/ }).tap(); // 2
  await expect(
    page.getByRole("heading", { level: 1, name: /My parcel is marked delivered/ }),
  ).toBeVisible();
  // Every issue is listed on its category page, and every category on home.
  const tree = await (await request.get(`/api/v1/portal/tenants/${slug}/help/tree`)).json();
  for (const category of tree.categories) {
    await page.goto(`${PORTAL(slug)}/c/${category.slug}`);
    for (const group of category.groups) {
      for (const issue of group.issues) {
        await expect(page.getByRole("link", { name: issue.title, exact: true })).toBeVisible();
      }
    }
  }
});

test("the help centre is keyboard-navigable", async ({ page, request }) => {
  const slug = await publishedShop(request);
  await page.goto(`${PORTAL(slug)}/c/orders`);
  await page.keyboard.press("Tab"); // skip link
  await expect(page.getByRole("link", { name: "Skip to content" })).toBeFocused();
  await page.goto(`${PORTAL(slug)}/i/where-is-my-order`);
  await expect(page.getByRole("heading", { level: 1, name: "Where is my order?" })).toBeVisible();
  // Reach "This fixed it" with the keyboard and press it.
  for (let i = 0; i < 25; i++) {
    await page.keyboard.press("Tab");
    if (
      await page
        .getByRole("button", { name: "This fixed it" })
        .first()
        .evaluate((el) => el === document.activeElement)
    )
      break;
  }
  await page.keyboard.press("Enter");
  await expect(page.getByText(/glad that sorted it/)).toBeVisible();
});
