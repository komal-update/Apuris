# API

FastAPI's generated schema is the source of truth. It is exported to
[`openapi.json`](openapi.json) (`make openapi`) and CI fails if the committed copy
is stale. The interactive reference is served at `http://localhost:8000/docs`.

## Conventions

- **Base path**: every business route lives under `/api/v1` and is tenant-scoped.
  Health probes are at the root.
- **IDs**: UUIDs.
- **Timestamps**: ISO 8601 with a UTC offset.
- **Request ID**: send `X-Request-ID` (8–128 chars of `[A-Za-z0-9._-]`) to correlate
  logs. Otherwise one is generated. It is always returned in the response header.
- **Operation IDs**: the Python function name (for example `healthz`), so the
  generated client has readable names.

### Errors

Every non-2xx response has the same shape:

```json
{
  "error": {
    "code": "validation_error",
    "message": "The request is invalid.",
    "details": { "fields": [{ "loc": ["body", "email"], "msg": "…", "type": "…" }] }
  }
}
```

| Status | Typical `code` |
| --- | --- |
| 401 | `unauthenticated` |
| 403 | `forbidden`, `permission_denied` |
| 404 | `not_found` |
| 409 | `conflict`, plus specific codes such as `slug_taken` |
| 422 | `validation_error` |
| 429 | `rate_limited` |
| 500 | `internal_error`, with `details.request_id` |
| 503 | `not_ready`, with `details.checks` |

## Endpoints

### Health

| Method | Path | Description |
| --- | --- | --- |
| GET | `/healthz` | Liveness: `{"status": "ok"}` |
| GET | `/readyz` | Readiness: `{"status": "ok", "checks": {"database": "ok", "redis": "ok", "storage": "ok"}}` or `503` |

### Authentication

Two principal types use the API: **staff** (company users, console) and **customers**
(portal). Send the access token as `Authorization: Bearer <token>`. Each endpoint
accepts one type only; the other gets `403 staff_only` or `403 customer_only`.
Missing or invalid tokens get `401` (`unauthenticated`, `token_invalid`,
`session_expired`). Staff routes also check a permission and return
`403 permission_denied` with `details.permission` when it's missing.

Endpoints marked *public* take no token. Endpoints that could reveal whether an account
exists always answer `202 {"status": "accepted"}`.

#### Staff (`/api/v1/auth`)

| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| POST | `/auth/signup` | public | Create a tenant, its default roles and its owner; signs in (`201`). `409 slug_taken`. |
| POST | `/auth/login` | public | `{workspace, email, password}`. `401 invalid_credentials`, `403 account_deactivated`, `429 rate_limited`. |
| POST | `/auth/refresh` | cookie | Rotate the `relay_refresh` cookie and return a new access token. |
| POST | `/auth/logout` | cookie | Revoke the session and clear the cookie (`204`). |
| GET | `/auth/me` | staff | User, tenant, roles and permissions. |
| POST | `/auth/password/forgot` | public | Email a reset link (`202`). |
| POST | `/auth/password/reset` | public | `{token, password}`; signs out every session (`204`). `400 invalid_token`. |
| GET | `/auth/invitations/{token}` | public | Who an invitation is for. `400 invitation_invalid / invitation_used / invitation_expired`. |
| POST | `/auth/invitations/accept` | public | `{token, full_name, password}`; creates the user and signs in (`201`). |

Login, refresh and invitation responses (`AuthResponse`) contain `access_token`,
`expires_in` (seconds), `user`, `tenant`, `roles` and `permissions`, and set the
httpOnly refresh cookie.

#### Team (`/api/v1/team`)

| Method | Path | Permission | Description |
| --- | --- | --- | --- |
| GET | `/team/members` | `team:read` | Members with their role and status. |
| PATCH | `/team/members/{id}` | `team:write` | `{role}`. `403 cannot_change_self`, `403 owner_required`, `409 last_owner`. |
| POST | `/team/members/{id}/deactivate` | `team:write` | Deactivate and sign out everywhere. |
| POST | `/team/members/{id}/reactivate` | `team:write` | |
| GET | `/team/invitations` | `team:read` | Pending invitations. |
| POST | `/team/invitations` | `team:write` | `{email, role}`; emails a link (`201`). `409 already_member`. |
| DELETE | `/team/invitations/{id}` | `team:write` | Revoke (`204`). |

#### Workspace

| Method | Path | Permission | Description |
| --- | --- | --- | --- |
| GET | `/tenant` | `tenant:read` | The current workspace. |
| PATCH | `/tenant` | `tenant:write` | Name, industry, size tier, brand colour, logo URL. |
| GET | `/audit-log` | `audit:read` | Newest first; `?action=`, `?before=`, `?limit=` (≤ 200). |

#### Portal (`/api/v1/portal`)

| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| GET | `/portal/tenants/{slug}` | public | Branding: name, slug, brand colour, logo. |
| POST | `/portal/auth/login` | public | `{workspace, email, password}`. |
| POST | `/portal/auth/otp/request` | public | Email a 6-digit code valid for 10 minutes (`202`). |
| POST | `/portal/auth/otp/verify` | public | `{workspace, email, code}`. At most 5 attempts per code. `401 invalid_code`. |
| POST | `/portal/auth/refresh` | cookie | Rotate `relay_portal_refresh`. |
| POST | `/portal/auth/logout` | cookie | `204`. |
| GET | `/portal/me` | customer | The signed-in customer and their tenant's branding. |

## TypeScript client

```ts
import { createApiClient, createAuthSession, unwrap } from "@relay/api-client";

const session = createAuthSession({
  baseUrl: window.location.origin,
  refreshPath: "/api/v1/auth/refresh",
  noRetryPrefixes: ["/api/v1/auth/login"],
});
const api = createApiClient({
  baseUrl: window.location.origin,
  getAccessToken: session.getAccessToken,
  fetch: session.fetch, // refreshes once and retries on 401
});
const me = unwrap(await api.GET("/api/v1/auth/me")); // typed; throws ApiError on non-2xx
```
