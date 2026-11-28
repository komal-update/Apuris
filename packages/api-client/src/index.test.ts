import { describe, expect, it, vi } from "vitest";

import { ApiError, createApiClient, unwrap } from "./index";

describe("ApiError", () => {
  it("reads the error envelope", () => {
    const err = new ApiError(409, {
      error: { code: "slug_taken", message: "Taken", details: { slug: "x" } },
    });
    expect(err.code).toBe("slug_taken");
    expect(err.message).toBe("Taken");
    expect(err.details).toEqual({ slug: "x" });
  });

  it("falls back when the body is not an envelope", () => {
    const err = new ApiError(502, "<html>");
    expect(err.code).toBe("http_error");
    expect(err.message).toMatch(/502/);
  });

  it("maps validation errors to fields", () => {
    const err = new ApiError(422, {
      error: {
        code: "validation_error",
        message: "Invalid",
        details: { fields: [{ loc: ["body", "email"], msg: "bad email", type: "x" }] },
      },
    });
    expect(err.fieldErrors()).toEqual({ email: "bad email" });
  });
});

describe("createApiClient", () => {
  it("sends the bearer token and unwraps responses", async () => {
    const fetchMock = vi.fn(async (req: Request) => {
      expect(req.headers.get("Authorization")).toBe("Bearer abc");
      return new Response(JSON.stringify({ status: "ok" }), {
        headers: { "Content-Type": "application/json" },
      });
    });
    const client = createApiClient({
      baseUrl: "http://api.test",
      getAccessToken: () => "abc",
      fetch: fetchMock as unknown as typeof fetch,
    });
    const data = unwrap(await client.GET("/healthz"));
    expect(data).toEqual({ status: "ok" });
  });

  it("throws ApiError on failure", async () => {
    const fetchMock = vi.fn(
      async () =>
        new Response(JSON.stringify({ error: { code: "not_ready", message: "no", details: {} } }), {
          status: 503,
          headers: { "Content-Type": "application/json" },
        }),
    );
    const client = createApiClient({
      fetch: fetchMock as unknown as typeof fetch,
      baseUrl: "http://x",
    });
    expect(() => unwrap({ response: new Response(null, { status: 401 }) })).toThrow(ApiError);
    await expect(client.GET("/readyz").then(unwrap)).rejects.toMatchObject({ code: "not_ready" });
  });
});
