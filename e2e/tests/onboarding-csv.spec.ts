import path from "node:path";
import { fileURLToPath } from "node:url";

import { expect, test } from "@playwright/test";

import { signUpInBrowser, uniqueSlug } from "./helpers";

const SAMPLE = path.join(
  path.dirname(fileURLToPath(import.meta.url)),
  "..",
  "fixtures",
  "sample_tickets.csv",
);

test("sign up and finish the onboarding wizard with the sample CSV", async ({ page }) => {
  const slug = uniqueSlug("e2e-csv");
  await signUpInBrowser(page, "E2E Music", slug);
  await page.getByRole("link", { name: "Onboarding", exact: true }).click();

  // 1. Upload: straight to object storage with a presigned POST, then read by the worker.
  await page.locator('input[type="file"]').setInputFiles(SAMPLE);
  await expect(page.getByText(/61 tickets found/)).toBeVisible();
  await page.getByRole("button", { name: "Continue to mapping" }).click();

  // 2. Map: the suggestion from the headers is already right.
  await expect(page.getByLabel("Field for column Description")).toHaveValue("text");
  await expect(page.getByLabel("Field for column Created")).toHaveValue("created_at");
  await page.getByRole("button", { name: "Save mapping and continue" }).click();

  // 3. Validate and import.
  await page.getByRole("button", { name: "Start import" }).click();
  await expect(page.getByText("Rows in file")).toBeVisible();
  await expect(page.getByRole("button", { name: "All rejected rows" })).toBeVisible();
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "All rejected rows" }).click();
  expect((await download).suggestedFilename()).toBe("rejected-all.csv");
  await page.getByRole("button", { name: "Continue to departments" }).click();

  // 4. Departments are prefilled from the file; each needs a description.
  await expect(page.getByRole("form", { name: /^Department billing$/i })).toBeVisible();
  await page.getByRole("button", { name: "Continue to SLA targets" }).click();
  await expect(page.getByText("Write a one-line description.").first()).toBeVisible();
  const forms = page.getByRole("form", { name: /^Department / });
  const count = await forms.count();
  for (let i = 0; i < count; i++) {
    const form = forms.nth(i);
    await form.getByLabel(/^Description/).fill("Tickets about this area of the product.");
    await form.getByRole("button", { name: "Save" }).click();
    await expect(form.getByRole("button", { name: "Save" })).toBeDisabled();
  }
  await page.getByRole("button", { name: "Continue to SLA targets" }).click();

  // 5. SLA targets: keep the defaults, using only the keyboard to submit.
  await expect(page.getByLabel("P1 first reply in hours")).toHaveValue("1");
  await page.getByRole("button", { name: "Save and finish setup" }).focus();
  await page.keyboard.press("Enter");

  await expect(page.getByRole("heading", { name: "Setup complete" })).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Build issue tree (coming in Stage B)" }),
  ).toBeDisabled();

  // Progress persists: reloading resumes at the same place.
  await page.reload();
  await expect(page.getByRole("heading", { name: "Setup complete" })).toBeVisible();
});
