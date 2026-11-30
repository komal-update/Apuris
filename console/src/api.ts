import { createApiClient, createAuthSession } from "@apuris/api-client";

// Same-origin: Vite proxies /api to the backend, so the refresh cookie stays first-party.
const baseUrl = window.location.origin;

export const session = createAuthSession({
  baseUrl,
  refreshPath: "/api/v1/auth/refresh",
  // Auth endpoints report their own 401s (wrong password, bad token); don't retry them.
  noRetryPrefixes: [
    "/api/v1/auth/login",
    "/api/v1/auth/signup",
    "/api/v1/auth/refresh",
    "/api/v1/auth/logout",
    "/api/v1/auth/password",
    "/api/v1/auth/invitations",
  ],
});

export const api = createApiClient({
  baseUrl,
  getAccessToken: session.getAccessToken,
  fetch: session.fetch as typeof fetch,
});
