import { expect, type APIRequestContext, type Page } from "@playwright/test";

export const PASSWORD = "Passw0rd!";

export function uniqueSlug(prefix: string) {
  return `${prefix}-${Date.now().toString(36)}-${Math.floor(Math.random() * 1e4)}`;
}

/** Sign up through the console UI and land on the dashboard. */
export async function signUpInBrowser(page: Page, company: string, slug: string) {
  await page.goto("/signup");
  await page.getByLabel("Company name").fill(company);
  await page.getByLabel("Workspace name").fill(slug);
  await page.getByLabel("Your name").fill("E2E Owner");
  await page.getByLabel("Work email").fill(`owner@${slug}.test`);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Create workspace" }).click();
  await expect(page.getByRole("heading", { name: "Company overview" })).toBeVisible();
}

/** Sign up through the API; returns the access token. */
export async function signUpViaApi(request: APIRequestContext, slug: string) {
  const resp = await request.post("/api/v1/auth/signup", {
    data: {
      company_name: slug,
      slug,
      full_name: "API Owner",
      email: `owner@${slug}.test`,
      password: PASSWORD,
    },
  });
  expect(resp.status()).toBe(201);
  return (await resp.json()).access_token as string;
}
