import { createApiClient } from "@relay/api-client";

// Same-origin: Vite proxies /api to the backend, so the refresh cookie stays first-party.
export const api = createApiClient({ baseUrl: window.location.origin });
