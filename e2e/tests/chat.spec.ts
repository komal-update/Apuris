import { expect, test, type APIRequestContext } from "@playwright/test";

import { latestCode, sentEmails } from "./emails";
import { signUpViaApi, uniqueSlug } from "./helpers";

async function publishedShop(request: APIRequestContext) {
  const slug = uniqueSlug("e2e-chat");
  const token = await signUpViaApi(request, slug);
  const headers = { Authorization: `Bearer ${token}` };
  expect((await request.post("/api/v1/starter-templates/ecommerce/apply", { headers })).ok()).toBe(
    true,
  );
  const started = await request.post("/api/v1/issue-trees/generate", { headers });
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
  expect((await request.post(`/api/v1/issue-trees/${versionId}/publish`, { headers })).ok()).toBe(
    true,
  );
  return { slug, headers, portal: `http://${slug}.localhost:5174` };
}

test("pick a suggested issue and solve it at the second step after a reload", async ({
  page,
  request,
}) => {
  const { portal } = await publishedShop(request);
  await page.goto(`${portal}/chat`);
  await page.getByLabel("Your message").fill("I want to cancel my order");
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await page.getByRole("button", { name: "I want to cancel my order", exact: true }).click();
  await page.getByRole("button", { name: "Still not working" }).click();
  await expect(page.getByText("Step 2", { exact: true })).toBeVisible();
  await page.reload();
  await expect(page.getByText("Step 2", { exact: true })).toBeVisible();
  const secondTab = await page.context().newPage();
  await secondTab.goto(`${portal}/chat`);
  await expect(secondTab.getByText("Step 2", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "That fixed it" }).click();
  await expect(page.getByText("Glad that fixed it! Was this helpful?")).toBeVisible();
  await expect(secondTab.getByText("Glad that fixed it! Was this helpful?")).toBeVisible();
  await secondTab.close();
  await page.getByRole("button", { name: "Helpful", exact: true }).click();
  await expect(page.getByText("Thanks for the feedback.")).toBeVisible();
});

test("edit a draft, send it, track live updates and rate the resolved ticket", async ({
  page,
  request,
}) => {
  const { slug, headers, portal } = await publishedShop(request);
  const email = `visitor@${slug}.test`;
  const summary = "I need to cancel my order but the order page does not give me the option.";
  await page.goto(`${portal}/c/orders`);
  await page.getByRole("link", { name: "I want to cancel my order" }).click();
  await page.getByRole("link", { name: "Chat about this" }).click();
  await page.getByRole("button", { name: "Still not working" }).click();
  await page.getByRole("button", { name: "Still not working" }).click();
  await page.getByRole("textbox", { name: "Summary", exact: true }).fill(summary);
  await page.getByRole("button", { name: "Save draft" }).click();
  const before = sentEmails(email).filter((message) => /sign-in code/.test(message.subject)).length;
  await page.getByLabel("Your email").fill(email);
  await page.getByRole("button", { name: "Email me a code" }).click();
  await page.getByLabel("Email code").fill(await latestCode(email, before));
  await page.getByRole("button", { name: "Verify email" }).click();
  await expect(page.getByText(`We’ll reply to ${email}.`)).toBeVisible();
  await expect(page.getByRole("textbox", { name: "Summary", exact: true })).toHaveValue(summary);
  await page.getByLabel("I agree to share this summary and attachments with support").check();
  await page.getByRole("button", { name: "Send request" }).click();
  await page.getByRole("link", { name: "Track this ticket" }).click();
  await expect(page.getByRole("heading", { name: summary })).toBeVisible();
  const ticketId = page.url().split("/tickets/")[1];
  expect(ticketId).toBeTruthy();

  const inProgress = await request.post(`/api/v1/tickets/${ticketId}/transition`, {
    headers,
    data: { to: "in_progress" },
  });
  expect(inProgress.ok()).toBe(true);
  const reply = await request.post(`/api/v1/tickets/${ticketId}/comments`, {
    headers,
    data: { body_md: "We've checked the order and are fixing this now." },
  });
  expect(reply.status()).toBe(201);
  await expect(page.getByText("We've checked the order and are fixing this now.")).toBeVisible();
  const closureCodes = await request.get("/api/v1/tickets/closure-codes", { headers });
  expect(closureCodes.ok()).toBe(true);
  const fixedCode = ((await closureCodes.json()) as { id: string; name: string }[]).find(
    (code) => code.name === "Fixed by agent",
  );
  expect(fixedCode).toBeTruthy();
  const resolved = await request.post(`/api/v1/tickets/${ticketId}/transition`, {
    headers,
    data: {
      to: "resolved",
      closure_code_id: fixedCode!.id,
      resolution_note: "Order cancellation is being handled.",
    },
  });
  expect(resolved.ok()).toBe(true);
  await expect(page.getByText("Resolved").first()).toBeVisible();
  await page.getByRole("radio", { name: "4" }).check();
  await page.getByRole("button", { name: "Send rating" }).click();
  await expect(page.getByText("Your current rating is 4/5.")).toBeVisible();
});

test("widget accepts its configured origin and blocks another origin", async ({
  page,
  request,
}) => {
  const { headers, portal } = await publishedShop(request);
  const allowed = "http://allowed.localhost:5173";
  const denied = "http://blocked.localhost:5173";
  const settings = await request.put("/api/v1/chat/widget/settings", {
    headers,
    data: {
      allowed_origins: [allowed],
    },
  });
  expect(settings.ok()).toBe(true);
  const key = (await settings.json()).widget_key as string;
  for (const origin of [allowed, denied]) {
    await page.route(`${origin}/chat-widget-demo`, (route) =>
      route.fulfill({
        contentType: "text/html",
        body: `<!doctype html><title>Widget demo</title><script src="${portal}/widget.js" data-apuris-key="${key}" async></script>`,
      }),
    );
  }
  await page.goto(`${allowed}/chat-widget-demo`);
  await page.getByRole("button", { name: "Chat with support" }).click();
  const frame = page.frameLocator("iframe[title='Support assistant']");
  await expect(frame.getByRole("heading", { name: "Support assistant" })).toBeVisible();
  await expect(frame.getByText("Hi! Tell me what you need help with.")).toBeVisible();

  await page.goto(`${denied}/chat-widget-demo`);
  const blocked = page.getByRole("button", { name: "Chat with support" });
  await blocked.click();
  await expect(blocked).toHaveAttribute("aria-expanded", "true");
  await expect(page.locator("iframe[title='Support assistant']")).toBeVisible();
  await expect(
    page.frameLocator("iframe[title='Support assistant']").getByRole("heading"),
  ).toHaveCount(0);
});
