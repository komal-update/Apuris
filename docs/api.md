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

_Authentication, team and onboarding endpoints are documented here as they land in M2
and M3._

## TypeScript client

```ts
import { createApiClient, unwrap } from "@relay/api-client";

const api = createApiClient({ baseUrl: window.location.origin, getAccessToken });
const health = unwrap(await api.GET("/healthz")); // typed; throws ApiError on non-2xx
```
