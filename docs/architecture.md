# Architecture

> Stage A (milestones M1–M3). This document grows with each milestone.

## Components

```mermaid
flowchart LR
  subgraph Browser
    C[Console<br/>localhost:5173]
    P[Portal<br/>slug.localhost:5174]
  end
  C -- /api via Vite proxy --> API
  P -- /api via Vite proxy --> API
  C -- presigned PUT --> S3[(MinIO)]
  API[FastAPI backend] --> PG[(PostgreSQL 16)]
  API --> R[(Redis 7)]
  API --> S3
  API -- enqueue --> R
  W[RQ worker] -- dequeue --> R
  W --> PG
  W --> S3
```

| Component | Role |
| --- | --- |
| **backend** (`backend/app`) | FastAPI app. `api/` routers, `schemas/` Pydantic models, `services/` business logic, `models/` SQLAlchemy tables, `core/` config, DB, logging, errors. |
| **worker** (`app/worker.py`, `app/jobs/`) | RQ worker for long-running jobs (parsing and importing uploads). Same code base and image as the API. |
| **migrate** | One-shot container: creates the upload bucket and runs Alembic as the owner role, then exits. The API starts only after it succeeds. |
| **console / portal** | React 18 + Vite apps. Talk to the API same-origin through the Vite proxy, which keeps auth cookies first-party. |
| **packages/ui** | Design tokens (CSS variables) and base components shared by both apps. |
| **packages/api-client** | TypeScript types generated from `docs/openapi.json` plus a thin `openapi-fetch` wrapper. |

## Request lifecycle

1. `RequestContextMiddleware` (outermost) assigns a request ID (it reuses a valid
   incoming `X-Request-ID`), stores it in a context variable and echoes it back in
   the response header.
2. Every log line is JSON and carries `request_id`. One `request` access-log line is
   written per request, with method, path, status and duration.
3. Errors are always rendered as `{"error": {"code", "message", "details"}}`:
   - `AppError` subclasses (`NotFoundError`, `ForbiddenError`, …) carry their own code;
   - Starlette HTTP errors map to a slug of the status phrase (`not_found`, …);
   - request validation failures become `422 validation_error` with
     `details.fields[]`;
   - anything unhandled becomes `500 internal_error` with `details.request_id`
     and never leaks the exception text.

## Health

- `GET /healthz`: liveness. No dependencies are touched.
- `GET /readyz`: readiness. Checks the database (`SELECT 1`), Redis (`PING`) and
  object storage (`HeadBucket`) concurrently, each with a 2 s timeout. Returns
  `503 not_ready` with per-check status if any fail.

## Database roles

| Role | Used by | Privileges |
| --- | --- | --- |
| `postgres` | Container bootstrap only | Superuser |
| `relay_owner` | Migrations, seeding, test-database setup | Owns the database and every table; `CREATEDB` |
| `relay_app` | API and worker at runtime | `SELECT/INSERT/UPDATE/DELETE` through default privileges; **not** an owner, `NOBYPASSRLS` |

Because `relay_app` neither owns tables nor bypasses RLS, the row-level security
policies added in M2 always apply to application traffic (see ADR 0006, coming in M2).

## Data model

_Added in M2 (identity and tenancy) and M3 (onboarding)._
