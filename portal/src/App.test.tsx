import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { session } from "./api";
import { PortalAuthProvider } from "./auth/PortalAuthProvider";
import { HomePage } from "./pages/HomePage";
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

function renderAt(hostname: string) {
  const client = makeQueryClient();
  client.setDefaultOptions({ queries: { retry: false } });
  return render(
    <QueryClientProvider client={client}>
      <PortalAuthProvider>
        <HomePage hostname={hostname} />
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

  it("shows a branded login and signs in with a password", async () => {
    const calls = mockApi({ ...base, "POST /api/v1/portal/auth/login": () => ({ body: AUTH }) });
    const { container } = renderAt("tunewave.localhost");
    expect(
      await screen.findByRole("heading", { name: "Sign in to Tunewave help centre" }),
    ).toBeInTheDocument();
    expect((container.firstChild as HTMLElement).style.getPropertyValue("--brand")).toBe("#7c3aed");
    await userEvent.type(screen.getByLabelText("Email"), "customer@tunewave.test");
    await userEvent.type(screen.getByLabelText("Password"), "Passw0rd!");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(
      await screen.findByRole("heading", { name: "Help centre coming soon" }),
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
    renderAt("tunewave.localhost");
    await userEvent.click(await screen.findByRole("button", { name: "Email me a code" }));
    expect(
      screen.getByRole("button", { name: "Email me a code", pressed: true }),
    ).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Email"), "customer@tunewave.test");
    await userEvent.click(screen.getAllByRole("button", { name: "Email me a code" })[1]!);
    await userEvent.type(await screen.findByLabelText("6-digit code"), "000000");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByText("That code is incorrect or has expired.")).toBeInTheDocument();
    await userEvent.clear(screen.getByLabelText("6-digit code"));
    await userEvent.type(screen.getByLabelText("6-digit code"), "123456");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(
      await screen.findByRole("heading", { name: "Help centre coming soon" }),
    ).toBeInTheDocument();
  });

  it("restores a session and signs out", async () => {
    mockApi({
      ...base,
      "POST /api/v1/portal/auth/refresh": () => ({
        body: { access_token: "a", token_type: "bearer", expires_in: 900 },
      }),
      "GET /api/v1/portal/me": () => ({ body: { customer: CUSTOMER, tenant: BRANDING } }),
      "POST /api/v1/portal/auth/logout": () => ({ status: 204 }),
    });
    renderAt("tunewave.localhost");
    expect(await screen.findByText(/signed in as customer@tunewave.test/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Sign out" }));
    await waitFor(() =>
      expect(
        screen.getByRole("heading", { name: "Sign in to Tunewave help centre" }),
      ).toBeInTheDocument(),
    );
  });
});
