/**
 * Typed client for the Apuris API. `schema.d.ts` is generated from /docs/openapi.json
 * (`pnpm gen:api`); CI fails if it is stale.
 */
import createClient, { type Middleware } from "openapi-fetch";

import type { components, paths } from "./schema";

export type { components, paths };
export type Schemas = components["schemas"];

export interface ErrorEnvelope {
  error: { code: string; message: string; details: Record<string, unknown> };
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: Record<string, unknown>;

  constructor(status: number, body: unknown) {
    const envelope = isEnvelope(body) ? body.error : null;
    super(envelope?.message ?? `Request failed with status ${status}`);
    this.name = "ApiError";
    this.status = status;
    this.code = envelope?.code ?? "http_error";
    this.details = envelope?.details ?? {};
  }

  /** Field-level messages from a 422 validation_error, keyed by the last loc segment. */
  fieldErrors(): Record<string, string> {
    const fields = this.details.fields;
    if (!Array.isArray(fields)) return {};
    const out: Record<string, string> = {};
    for (const f of fields as Array<{ loc?: string[]; msg?: string }>) {
      const key = f.loc?.[f.loc.length - 1];
      if (key && f.msg && !(key in out)) out[key] = f.msg;
    }
    return out;
  }
}

function isEnvelope(body: unknown): body is ErrorEnvelope {
  return (
    typeof body === "object" &&
    body !== null &&
    "error" in body &&
    typeof (body as ErrorEnvelope).error?.code === "string"
  );
}

export interface ClientOptions {
  baseUrl?: string;
  /** Returns the current bearer token, if any. */
  getAccessToken?: () => string | null;
  fetch?: typeof fetch;
}

export function createApiClient(options: ClientOptions = {}) {
  const client = createClient<paths>({
    baseUrl: options.baseUrl ?? "",
    credentials: "include",
    // Resolve fetch per call (not at creation) so test stubs and polyfills apply.
    fetch: options.fetch ?? ((input: Request) => globalThis.fetch(input)),
  });
  const auth: Middleware = {
    onRequest({ request }) {
      const token = options.getAccessToken?.();
      if (token) request.headers.set("Authorization", `Bearer ${token}`);
      return request;
    },
  };
  client.use(auth);
  return client;
}

export type ApiClient = ReturnType<typeof createApiClient>;

/** Turn an openapi-fetch result into data or a thrown ApiError. */
export function unwrap<T>(result: { data?: T; error?: unknown; response: Response }): T {
  if (result.response.ok) return result.data as T;
  throw new ApiError(result.response.status, result.error);
}

export { createAuthSession, type AuthSession, type AuthSessionOptions } from "./session";
