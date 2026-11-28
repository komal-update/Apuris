import { vi } from "vitest";

type Handler = (req: Request, body: unknown) => { status?: number; body?: unknown } | undefined;

/**
 * Stub global fetch with a tiny router: keys are "METHOD /path" (path without the
 * query string). Unmatched requests return 404 so tests notice missing handlers.
 */
export function mockApi(routes: Record<string, Handler>) {
  const calls: { method: string; path: string; body: unknown }[] = [];
  const fetchMock = vi.fn(async (input: Request) => {
    const url = new URL(input.url);
    const text = input.method === "GET" ? "" : await input.clone().text();
    const body = text ? (JSON.parse(text) as unknown) : undefined;
    const key = `${input.method} ${url.pathname}`;
    calls.push({ method: input.method, path: url.pathname, body });
    const handler = routes[key];
    const result = handler
      ? handler(input, body)
      : {
          status: 404,
          body: { error: { code: "not_found", message: `No mock for ${key}`, details: {} } },
        };
    const status = result?.status ?? 200;
    return new Response(status === 204 ? null : JSON.stringify(result?.body ?? {}), {
      status,
      headers: { "Content-Type": "application/json" },
    });
  });
  vi.stubGlobal("fetch", fetchMock);
  return calls;
}

export const ME = {
  user: {
    id: "u1",
    email: "owner@tunewave.test",
    full_name: "Maya Fernandes",
    is_active: true,
    last_login_at: null,
  },
  tenant: {
    id: "t1",
    name: "Tunewave",
    slug: "tunewave",
    industry: "music_streaming",
    size_tier: "201-1000",
    status: "active",
    brand_color: "#7c3aed",
    logo_url: null,
  },
  roles: ["owner"],
  permissions: [
    "audit:read",
    "onboarding:read",
    "onboarding:write",
    "team:read",
    "team:write",
    "tenant:read",
    "tenant:write",
  ],
};

export const AUTH = { ...ME, access_token: "access-1", token_type: "bearer", expires_in: 900 };

export const signedIn = {
  "POST /api/v1/auth/refresh": () => ({
    body: { access_token: "access-1", token_type: "bearer", expires_in: 900 },
  }),
  "GET /api/v1/auth/me": () => ({ body: ME }),
};

export const signedOut = {
  "POST /api/v1/auth/refresh": () => ({
    status: 401,
    body: { error: { code: "session_expired", message: "Sign in again.", details: {} } },
  }),
};
