import { expect, test } from "@playwright/test";

import { signUpInBrowser, signUpViaApi, uniqueSlug } from "./helpers";

test("a user of tenant A cannot open tenant B's upload by URL", async ({ page, request }) => {
  // Tenant B uploads a file (through the API, as the browser would).
  const tokenB = await signUpViaApi(request, uniqueSlug("e2e-b"));
  const auth = { Authorization: `Bearer ${tokenB}` };
  const csv = "Description,Created\nTenant B secret ticket,2025-01-01 10:00\n";
  const presign = await request.post("/api/v1/onboarding/uploads/presign", {
    headers: auth,
    data: { filename: "b.csv", size_bytes: csv.length },
  });
  expect(presign.ok()).toBeTruthy();
  const { url, fields, file_key } = await presign.json();
  const stored = await request.post(url, {
    multipart: {
      ...fields,
      file: { name: "b.csv", mimeType: "text/csv", buffer: Buffer.from(csv) },
    },
  });
  expect(stored.ok()).toBeTruthy();
  const registered = await request.post("/api/v1/onboarding/uploads", {
    headers: auth,
    data: { file_key, original_name: "b.csv" },
  });
  expect(registered.status()).toBe(201);
  const uploadB = (await registered.json()).id as string;

  // Tenant B can open it.
  const own = await request.get(`/api/v1/onboarding/uploads/${uploadB}`, { headers: auth });
  expect(own.status()).toBe(200);

  // Tenant A, signed in through the console, gets "not found" for the same URL.
  await signUpInBrowser(page, "E2E Tenant A", uniqueSlug("e2e-a"));
  await page.goto(`/onboarding/uploads/${uploadB}`);
  await expect(page.getByRole("heading", { name: "Upload not found" })).toBeVisible();
  await expect(page.getByText("Tenant B secret ticket")).toHaveCount(0);
});
