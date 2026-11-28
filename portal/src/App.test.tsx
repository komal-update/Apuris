import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { session } from "./api";
import { PortalAuthProvider } from "./auth/PortalAuthProvider";
import { AppRoutes } from "./App";
import { makeQueryClient } from "./queryClient";

type Handler = (body: unknown) => { status?: number; body?: unknown };

function mockApi(routes: Record<string, Handler>) {
  const calls: { key: string; body: unknown }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (req: Request) => {
      const key = `${req.method} ${new URL(req.url).pathname}`;
      const text = req.method === "GET" ? "" : await req.clone().text();
      const body = text ? JSON.parse(text) : undefined;
      calls.push({ key, body });
      const result = routes[key]?.(body) ?? {
        status: 404,
        body: { error: { code: "not_found", message: "Not found", details: {} } },
      };
      const status = result.status ?? 200;
      return new Response(status === 204 ? null : JSON.stringify(result.body ?? {}), {
        status,
        headers: { "Content-Type": "application/json" },
      });
    }),
  );
  return calls;
}

const BRANDING = { name: "Tunewave", slug: "tunewave", brand_color: "#7c3aed", logo_url: null };
const CUSTOMER = { id: "c1", email: "customer@tunewave.test", full_name: "Demo", tier: null };
const AUTH = {
  customer: CUSTOMER,
  tenant: BRANDING,
  access_token: "a",
  token_type: "bearer",
  expires_in: 900,
};
const base = {
  "GET /api/v1/portal/tenants/tunewave": () => ({ body: BRANDING }),
  "POST /api/v1/portal/auth/refresh": () => ({
    status: 401,
    body: { error: { code: "session_expired", message: "x", details: {} } },
  }),
};

const HOME = {
  has_tree: true,
  categories: [
    {
      id: "cat1",
      slug: "billing",
      title: "Billing",
      description: "",
      icon: null,
      issue_count: 2,
      top_issues: [
        { id: "i1", slug: "charged-twice", title: "I was charged twice", description: "" },
        { id: "i2", slug: "refunds", title: "Where is my refund?", description: "" },
      ],
    },
  ],
};
const ISSUE = {
  id: "i1",
  slug: "charged-twice",
  title: "I was charged twice",
  description: "Two payments for one month.",
  category: { slug: "billing", title: "Billing" },
  group: { slug: "charges", title: "Charges" },
  steps: [
    { step_no: 1, instruction_md: "Check **Account > Payments**.", article: null },
    {
      step_no: 2,
      instruction_md: "Wait 7 days for the hold to drop.",
      article: { slug: "billing-faq", title: "Billing FAQ" },
    },
  ],
  related_articles: [],
};
const help = {
  "GET /api/v1/portal/tenants/tunewave/help": () => ({ body: HOME }),
  "GET /api/v1/portal/tenants/tunewave/help/issues/charged-twice": () => ({ body: ISSUE }),
  "POST /api/v1/portal/tenants/tunewave/help/events": () => ({
    status: 202,
    body: { status: "accepted" },
  }),
  "GET /api/v1/portal/tenants/tunewave/help/search": () => ({
    body: {
      query: "charged",
      issues: [
        {
          slug: "charged-twice",
          title: "I was charged twice",
          context: "Billing \u203a Charges",
          excerpt: "",
          score: 1,
        },
      ],
      articles: [
        {
          slug: "billing-faq",
          title: "Billing FAQ",
          context: "Article",
          excerpt: "How billing works",
          score: 0.5,
        },
      ],
    },
  }),
};

function renderAt(hostname: string, path = "/") {
  const client = makeQueryClient();
  client.setDefaultOptions({ queries: { retry: false } });
  return render(
    <QueryClientProvider client={client}>
      <PortalAuthProvider>
        <MemoryRouter initialEntries={[path]}>
          <AppRoutes hostname={hostname} />
        </MemoryRouter>
      </PortalAuthProvider>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
  session.setAccessToken(null);
});

describe("portal", () => {
  it("asks for a tenant address on the bare domain", () => {
    mockApi(base);
    renderAt("localhost");
    expect(screen.getByText(/<company>.localhost:5174/)).toBeInTheDocument();
  });

  it("explains an unknown tenant", async () => {
    mockApi(base);
    renderAt("nope.localhost");
    expect(
      await screen.findByRole("heading", { name: "Help centre not found" }),
    ).toBeInTheDocument();
  });

  it("shows branded topics to anyone, without signing in", async () => {
    mockApi({ ...base, ...help });
    const { container } = renderAt("tunewave.localhost");
    expect(await screen.findByRole("heading", { name: "How can we help?" })).toBeInTheDocument();
    expect(await screen.findByRole("link", { name: /Billing/ })).toHaveAttribute(
      "href",
      "/c/billing",
    );
    expect(screen.getByRole("link", { name: "Sign in" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Your tickets/ })).not.toBeInTheDocument();
    const shell = container.querySelector("[style]") as HTMLElement;
    expect(shell.style.getPropertyValue("--brand")).toBe("#7c3aed");
    expect(document.title).toBe("Tunewave Help Centre");
  });

  it("searches as you type and always offers support", async () => {
    mockApi({ ...base, ...help });
    renderAt("tunewave.localhost");
    await userEvent.type(await screen.findByRole("searchbox"), "charged");
    const results = await screen.findByTestId("search-results");
    expect(results).toHaveTextContent("I was charged twice");
    expect(results).toHaveTextContent("Billing FAQ");
    expect(screen.getByRole("link", { name: /Can't find it\? Contact support/ })).toHaveAttribute(
      "href",
      "/tickets/new",
    );
  });

  it("logs step feedback and hands unresolved issues to support", async () => {
    const calls = mockApi({ ...base, ...help });
    renderAt("tunewave.localhost", "/i/charged-twice");
    expect(await screen.findByRole("heading", { name: "I was charged twice" })).toBeInTheDocument();
    expect(document.title).toBe("I was charged twice | Tunewave Help");
    const stillNeed = screen.getAllByRole("button", { name: "Still need help" });
    await userEvent.click(stillNeed[0]!);
    await userEvent.click(stillNeed[1]!);
    // Signed out: raising a ticket goes through sign-in first.
    expect(
      await screen.findByRole("heading", { name: "Sign in to Tunewave help centre" }),
    ).toBeInTheDocument();
    const events = calls
      .filter((c) => c.key.endsWith("/help/events"))
      .map((c) => c.body as { type: string; step_no?: number });
    expect(events.map((e) => [e.type, e.step_no ?? null])).toEqual([
      ["issue_view", null],
      ["step_not_helped", 1],
      ["step_not_helped", 2],
    ]);
  });

  it("thanks the customer when a step works", async () => {
    mockApi({ ...base, ...help });
    renderAt("tunewave.localhost", "/i/charged-twice");
    await userEvent.click((await screen.findAllByRole("button", { name: "This fixed it" }))[0]!);
    expect(await screen.findByText(/glad that sorted it/)).toBeInTheDocument();
  });

  it("signs in with a password and returns to where the customer was going", async () => {
    const calls = mockApi({
      ...base,
      ...help,
      "POST /api/v1/portal/auth/login": () => ({ body: AUTH }),
    });
    renderAt("tunewave.localhost", "/login?next=%2F");
    await screen.findByRole("heading", { name: "Sign in to Tunewave help centre" });
    await userEvent.type(screen.getByLabelText("Email"), "customer@tunewave.test");
    await userEvent.type(screen.getByLabelText("Password"), "Passw0rd!");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(
      await screen.findByRole("heading", { name: "Hi Demo, how can we help?" }),
    ).toBeInTheDocument();
    expect(calls.find((c) => c.key === "POST /api/v1/portal/auth/login")?.body).toEqual({
      workspace: "tunewave",
      email: "customer@tunewave.test",
      password: "Passw0rd!",
    });
  });

  it("signs in with an emailed code", async () => {
    mockApi({
      ...base,
      ...help,
      "POST /api/v1/portal/auth/otp/request": () => ({ status: 202, body: { status: "accepted" } }),
      "POST /api/v1/portal/auth/otp/verify": (body) =>
        (body as { code: string }).code === "123456"
          ? { body: AUTH }
          : {
              status: 401,
              body: {
                error: {
                  code: "invalid_code",
                  message: "That code is incorrect or has expired.",
                  details: {},
                },
              },
            },
    });
    renderAt("tunewave.localhost", "/login");
    await userEvent.click(await screen.findByRole("button", { name: "Email me a code" }));
    await userEvent.type(screen.getByLabelText("Email"), "customer@tunewave.test");
    await userEvent.click(screen.getAllByRole("button", { name: "Email me a code" })[1]!);
    await userEvent.type(await screen.findByLabelText("6-digit code"), "000000");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByText("That code is incorrect or has expired.")).toBeInTheDocument();
    await userEvent.clear(screen.getByLabelText("6-digit code"));
    await userEvent.type(screen.getByLabelText("6-digit code"), "123456");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(
      await screen.findByRole("heading", { name: "Hi Demo, how can we help?" }),
    ).toBeInTheDocument();
  });

  it("restores a session, shows Your tickets and signs out", async () => {
    mockApi({
      ...base,
      ...help,
      "POST /api/v1/portal/auth/refresh": () => ({
        body: { access_token: "a", token_type: "bearer", expires_in: 900 },
      }),
      "GET /api/v1/portal/me": () => ({ body: { customer: CUSTOMER, tenant: BRANDING } }),
      "POST /api/v1/portal/auth/logout": () => ({ status: 204 }),
    });
    renderAt("tunewave.localhost");
    expect(
      await screen.findByRole("heading", { name: "Hi Demo, how can we help?" }),
    ).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: /Your tickets/ }).length).toBeGreaterThan(0);
    await userEvent.click(screen.getByRole("button", { name: "Sign out" }));
    await waitFor(() => expect(screen.getByRole("link", { name: "Sign in" })).toBeInTheDocument());
  });
});
