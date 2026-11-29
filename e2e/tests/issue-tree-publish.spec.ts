import { expect, test } from "@playwright/test";

import { signUpInBrowser, uniqueSlug } from "./helpers";

const PORTAL = (slug: string) => `http://${slug}.localhost:5174`;

// Journey 1: admin generates a tree, renames and merges nodes, publishes, and the
// change shows in the customer help centre.
test("an admin edits and publishes the issue tree, and customers see it", async ({ page }) => {
  const slug = uniqueSlug("e2e-tree");
  await signUpInBrowser(page, "E2E Tree Shop", slug);

  // A startup without history: onboarding with the e-commerce template.
  await page.getByRole("link", { name: "Onboarding", exact: true }).click();
  await page.getByRole("button", { name: "Skip: I'm a startup" }).click();
  await page.getByRole("radio", { name: /E-commerce/ }).check();
  await page.getByRole("button", { name: "Use this template" }).click();
  await page.getByRole("button", { name: "Continue to SLA targets" }).click();
  await page.getByRole("button", { name: "Save and finish setup" }).click();
  await expect(page.getByRole("heading", { name: "Setup complete" })).toBeVisible();

  // Generate (the job runs in the worker; the page polls its progress).
  await page.getByRole("link", { name: "Issue tree" }).click();
  await page.locator("header").getByRole("button", { name: "Generate tree" }).click();
  await expect(page.getByText("New draft ready.")).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("Ready to publish")).toBeVisible();
  await page.getByRole("button", { name: "Expand all" }).click();

  // Rename inline (double-click, type, Enter).
  await page.getByRole("button", { name: "I want to cancel my order", exact: true }).dblclick();
  const rename = page.getByLabel("Rename issue");
  await rename.fill("Cancel an order I just placed");
  await rename.press("Enter");
  await expect(
    page.getByRole("button", { name: "Cancel an order I just placed", exact: true }),
  ).toBeVisible();

  // Merge "My order is late" into its sibling.
  await page.getByRole("button", { name: "My order is late", exact: true }).click();
  await page
    .getByLabel(/Merge into a sibling/)
    .selectOption({ label: "My parcel is marked delivered but I didn't get it" });
  await page.getByRole("button", { name: "Merge", exact: true }).click();
  await expect(page.getByText(/Merged into/)).toBeVisible();
  await expect(page.getByRole("button", { name: "My order is late", exact: true })).toHaveCount(0);

  // Publish.
  await expect(page.getByText("Ready to publish")).toBeVisible();
  await page.getByRole("button", { name: "Publish", exact: true }).click();
  await expect(page.getByText(/Published v\d/).first()).toBeVisible();

  // The customer help centre shows the published change, no sign-in needed.
  await page.goto(`${PORTAL(slug)}/`);
  await expect(page.getByRole("heading", { name: "How can we help?" })).toBeVisible();
  await page.getByRole("link", { name: /^Orders/ }).click();
  await expect(page.getByRole("link", { name: "Cancel an order I just placed" })).toBeVisible();
  await expect(page.getByText("I want to cancel my order")).toHaveCount(0);
  await page.goto(`${PORTAL(slug)}/c/delivery`);
  await expect(page.getByRole("link", { name: /My parcel is marked delivered/ })).toBeVisible();
  await expect(page.getByText("My order is late")).toHaveCount(0);
  await expect(page).toHaveTitle(/Delivery \| E2E Tree Shop Help/);
});
