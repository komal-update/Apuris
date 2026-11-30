import { createApiClient, createAuthSession } from "@apuris/api-client";

// Same-origin: Vite proxies /api to the backend, so the refresh cookie stays first-party.
const baseUrl = window.location.origin;

export const session = createAuthSession({
  baseUrl,
  refreshPath: "/api/v1/portal/auth/refresh",
  noRetryPrefixes: ["/api/v1/portal/auth/", "/api/v1/portal/tenants/"],
});

export const api = createApiClient({
  baseUrl,
  getAccessToken: session.getAccessToken,
  fetch: session.fetch as typeof fetch,
});
