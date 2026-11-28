import { expect, test } from "@playwright/test";

import { signUpInBrowser, uniqueSlug } from "./helpers";

test("a startup onboards with an industry template", async ({ page }) => {
  const slug = uniqueSlug("e2e-tpl");
  await signUpInBrowser(page, "E2E Shop", slug);
  await page.getByRole("link", { name: "Onboarding", exact: true }).click();

  await page.getByRole("button", { name: "Skip: I'm a startup" }).click();
  await page.getByRole("radio", { name: /E-commerce/ }).check();
  await page.getByRole("button", { name: "Use this template" }).click();

  await expect(page.getByRole("heading", { name: "Departments", exact: true })).toBeVisible();
  await expect(page.getByRole("form", { name: "Department Orders" })).toBeVisible();
  await page.getByRole("button", { name: "Continue to SLA targets" }).click();

  await page.getByLabel("P1 first reply in hours").fill("0.5");
  await page.getByRole("button", { name: "Save and finish setup" }).click();
  await expect(page.getByRole("heading", { name: "Setup complete" })).toBeVisible();
  await expect(page.getByText(/e-commerce|ecommerce/i)).toBeVisible();
});
