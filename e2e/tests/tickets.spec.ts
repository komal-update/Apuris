import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

import { customerToken, latestCode, sentEmails, waitForEmail } from "./emails";
import { PASSWORD, signUpViaApi, uniqueSlug } from "./helpers";

const PORTAL = (slug: string) => `http://${slug}.localhost:5174`;
const PNG = Buffer.from(
  "89504e470d0a1a0a0000000d4948445200000001000000010806000000" +
    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082",
  "hex",
);
const DESCRIPTION = "The order arrived yesterday but I still want to cancel it.";

/** A workspace with the e-commerce starter tree published, and one portal customer. */
async function shop(request: APIRequestContext, prefix: string) {
  const slug = uniqueSlug(prefix);
  const token = await signUpViaApi(request, slug);
  const headers = { Authorization: `Bearer ${token}` };
  expect(
    (await request.post("/api/v1/starter-templates/ecommerce/apply", { headers })).ok(),
  ).toBeTruthy();
  const started = await request.post("/api/v1/issue-trees/generate", { headers });
  expect(started.status()).toBe(202);
  const jobId = (await started.json()).job.id as string;
  let versionId = "";
  await expect
    .poll(
      async () => {
        const job = await (
          await request.get(`/api/v1/issue-trees/jobs/${jobId}`, { headers })
        ).json();
        versionId = job.result?.version_id ?? "";
        return job.status;
      },
      { timeout: 60_000 },
    )
    .toBe("succeeded");
  expect(
    (await request.post(`/api/v1/issue-trees/${versionId}/publish`, { headers })).ok(),
  ).toBeTruthy();

  // Staff raising a ticket for an email address creates that customer.
  const customer = `cust-${Date.now().toString(36)}@${slug}.test`;
  const seeded = await request.post("/api/v1/tickets", {
    headers,
    data: { customer_email: customer, subject: "Phone call", description: DESCRIPTION },
  });
  expect(seeded.status()).toBe(201);
  return { slug, headers, customer };
}

async function portalSignIn(page: Page, email: string) {
  const before = sentEmails(email).filter((e) => /sign-in code/.test(e.subject)).length;
  await page.getByRole("button", { name: "Email me a code" }).first().click();
  await page.getByLabel("Email").fill(email);
  await page.getByRole("button", { name: "Email me a code" }).last().click();
  await page.getByLabel("6-digit code").fill(await latestCode(email, before));
  await page.getByRole("button", { name: "Sign in" }).click();
}

// Journeys 2 and 3: a customer raises a ticket from an issue page with an attachment and
// finds it in My tickets; an agent replies and resolves it; the customer is emailed.
test("a customer raises a ticket and an agent resolves it", async ({ page, request }) => {
  const { slug, customer } = await shop(request, "e2e-tix");

  await page.goto(`${PORTAL(slug)}/c/orders`);
  await page.getByRole("link", { name: "I want to cancel my order" }).click();
  await page.getByRole("button", { name: "Still need help" }).first().click();
  // Not signed in yet: sign in, then land back on the form.
  await page.goto(`${PORTAL(slug)}/i/${page.url().split("/i/")[1] ?? ""}`);
  await page.locator('section[aria-labelledby="contact-title"]').getByRole("link").click();
  await portalSignIn(page, customer);

  await expect(page.getByRole("heading", { name: "Contact support" })).toBeVisible();
  await expect(page.getByLabel("What do you need help with?")).toHaveValue(/cancel/);
  await expect(page.getByLabel("Subject")).toHaveValue("I want to cancel my order");
  await page.getByLabel("Describe the problem").fill(DESCRIPTION);
  await page.getByLabel("Attachments").setInputFiles({
    name: "receipt.png",
    mimeType: "image/png",
    buffer: PNG,
  });
  await page.getByRole("button", { name: "Send to support" }).click();
  await expect(page.getByRole("heading", { name: "We've got your request" })).toBeVisible();
  const displayId = (await page.locator("strong", { hasText: /-\d+$/ }).textContent())!.trim();
  await waitForEmail(customer, new RegExp(`received your request ${displayId}`));

  await page.getByRole("link", { name: "All your tickets" }).click();
  await expect(page.getByRole("link", { name: /I want to cancel my order/ })).toBeVisible();
  await page.getByRole("link", { name: /I want to cancel my order/ }).click();
  await expect(page.getByRole("button", { name: "receipt.png" })).toBeVisible();

  // The agent (the workspace owner) works it in the console.
  await page.goto("/login");
  await page.getByLabel("Workspace").fill(slug);
  await page.getByLabel("Work email").fill(`owner@${slug}.test`);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("link", { name: "Tickets" }).click();
  await page.getByRole("link", { name: displayId }).click();
  await expect(page.getByRole("button", { name: "receipt.png" })).toBeVisible();
  await page.getByLabel("Reply to customer").fill("We've cancelled it for you.");
  await page.getByRole("button", { name: "Send reply" }).click();
  await expect(page.getByText("We've cancelled it for you.")).toBeVisible();
  await page.getByRole("button", { name: "Move to In progress" }).click();
  await page.getByLabel("Closure code").selectOption({ label: "Fixed by agent" });
  await page.getByLabel("Resolution note").fill("Cancellation completed.");
  await page.getByRole("button", { name: "Resolve ticket" }).click();
  await expect(page.getByText("Resolved").first()).toBeVisible();

  await waitForEmail(customer, new RegExp(`New reply on ${displayId}`));
  const resolved = await waitForEmail(customer, new RegExp(`${displayId} is resolved`));
  expect(resolved.body).toContain("reopen it within 7 days");
});

// Journey 4: a customer of tenant A can't open tenant B's ticket or attachment by URL.
test("a customer cannot open another tenant's ticket or attachment", async ({ page, request }) => {
  const b = await shop(request, "e2e-tb");
  const tokenB = await customerToken(request, b.slug, b.customer);
  const authB = { Authorization: `Bearer ${tokenB}` };
  const presign = await request.post("/api/v1/portal/tickets/attachments/presign", {
    headers: authB,
    data: { filename: "secret.png", size_bytes: PNG.length },
  });
  const { url, fields, file_key } = await presign.json();
  expect(
    (
      await request.post(url, {
        multipart: { ...fields, file: { name: "secret.png", mimeType: "image/png", buffer: PNG } },
      })
    ).ok(),
  ).toBeTruthy();
  const created = await request.post("/api/v1/portal/tickets", {
    headers: authB,
    data: {
      subject: "Tenant B secret ticket",
      description: DESCRIPTION,
      attachments: [{ file_key, original_name: "secret.png" }],
    },
  });
  expect(created.status()).toBe(201);
  const ticketB = await created.json();
  const download = `/api/v1/portal/tickets/${ticketB.id}/attachments/${ticketB.attachments[0].id}/download`;
  expect((await request.get(download, { headers: authB })).status()).toBe(200);

  // Tenant A's customer gets "not found" for the same URLs.
  const a = await shop(request, "e2e-ta");
  const authA = { Authorization: `Bearer ${await customerToken(request, a.slug, a.customer)}` };
  expect(
    (await request.get(`/api/v1/portal/tickets/${ticketB.id}`, { headers: authA })).status(),
  ).toBe(404);
  expect((await request.get(download, { headers: authA })).status()).toBe(404);

  await page.goto(`${PORTAL(a.slug)}/tickets/${ticketB.id}`);
  await portalSignIn(page, a.customer);
  await expect(page.getByRole("heading", { name: "We couldn't find that page" })).toBeVisible();
  await expect(page.getByText("Tenant B secret ticket")).toHaveCount(0);
});
