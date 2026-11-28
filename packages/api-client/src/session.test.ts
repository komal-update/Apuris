import { describe, expect, it, vi } from "vitest";

import { createApiClient } from "./index";
import { createAuthSession } from "./session";

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("createAuthSession", () => {
  it("refreshes once on 401 and retries with the new token", async () => {
    const calls: string[] = [];
    const fetchMock = vi.fn(async (req: Request) => {
      calls.push(`${req.method} ${new URL(req.url).pathname} ${req.headers.get("Authorization")}`);
      if (req.url.endsWith("/refresh")) return json({ access_token: "new" });
      return req.headers.get("Authorization") === "Bearer new"
        ? json({ status: "ok" })
        : json({ error: { code: "token_invalid", message: "x", details: {} } }, 401);
    });
    const session = createAuthSession({
      refreshPath: "/api/v1/auth/refresh",
      noRetryPrefixes: ["/api/v1/auth/login"],
      baseUrl: "http://api.test",
      fetch: fetchMock as unknown as typeof fetch,
    });
    session.setAccessToken("old");
    const api = createApiClient({
      baseUrl: "http://api.test",
      getAccessToken: session.getAccessToken,
      fetch: session.fetch as unknown as typeof fetch,
    });
    const res = await api.GET("/healthz");
    expect(res.response.status).toBe(200);
    expect(session.getAccessToken()).toBe("new");
    expect(calls).toEqual([
      "GET /healthz Bearer old",
      "POST /api/v1/auth/refresh null",
      "GET /healthz Bearer new",
    ]);
  });

  it("shares one refresh between concurrent callers", async () => {
    const fetchMock = vi.fn(async () => json({ access_token: "t" }));
    const session = createAuthSession({
      refreshPath: "/r",
      noRetryPrefixes: [],
      baseUrl: "http://api.test",
      fetch: fetchMock as unknown as typeof fetch,
    });
    const [a, b] = await Promise.all([session.refresh(), session.refresh()]);
    expect(a).toBe("t");
    expect(b).toBe("t");
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("reports expiry when refresh fails", async () => {
    const fetchMock = vi.fn(async () => json({}, 401));
    const session = createAuthSession({
      refreshPath: "/r",
      noRetryPrefixes: [],
      baseUrl: "http://api.test",
      fetch: fetchMock as unknown as typeof fetch,
    });
    const expired = vi.fn();
    session.onExpired(expired);
    session.setAccessToken("old");
    const res = await session.fetch(new Request("http://api.test/x"));
    expect(res.status).toBe(401);
    expect(expired).toHaveBeenCalledOnce();
    expect(session.getAccessToken()).toBeNull();
  });

  it("does not retry excluded paths", async () => {
    const fetchMock = vi.fn(async () => json({}, 401));
    const session = createAuthSession({
      refreshPath: "/r",
      noRetryPrefixes: ["/api/v1/auth/login"],
      fetch: fetchMock as unknown as typeof fetch,
    });
    await session.fetch(new Request("http://api.test/api/v1/auth/login", { method: "POST" }));
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("returns null when the network fails", async () => {
    const session = createAuthSession({
      refreshPath: "/r",
      noRetryPrefixes: [],
      fetch: vi.fn(async () => {
        throw new TypeError("offline");
      }) as unknown as typeof fetch,
    });
    expect(await session.refresh()).toBeNull();
  });
});
