# Architecture

> Stage A (milestones M1–M3).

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
policies always apply to application traffic (see [ADR 0006](decisions/0006-tenant-isolation-with-rls.md)).

## Tenancy and authentication

```mermaid
sequenceDiagram
  participant B as Browser
  participant API as FastAPI
  participant PG as Postgres (as relay_app)
  B->>API: POST /api/v1/auth/login {workspace, email, password}
  API->>PG: SELECT * FROM relay_tenant_by_slug('tunewave')  (SECURITY DEFINER)
  API->>PG: BEGIN; set_config('app.tenant_id', tid, true)
  API->>PG: SELECT user WHERE email = … (ORM adds tenant_id = tid; RLS enforces it)
  API-->>B: access token (JWT, 15 min) + Set-Cookie relay_refresh (httpOnly)
  B->>API: GET /api/v1/team/members  Authorization: Bearer …
  API->>PG: BEGIN; set_config(tid); check auth_session live; query
```

- **Two isolation layers** ([ADR 0006](decisions/0006-tenant-isolation-with-rls.md)):
  the ORM adds the tenant filter to every query on a `TenantScoped` model, and
  PostgreSQL RLS policies on every tenant-owned table compare `tenant_id` with the
  transaction-local `app.tenant_id`.
- **Tokens and sessions** ([ADR 0007](decisions/0007-tokens-and-sessions.md)): staff and
  customer tokens are different principal types; each endpoint accepts one kind.
- **RBAC**: every staff route depends on `require_permission("<area>:<read|write>")`.
  Default roles per tenant:

| Role | Permissions |
| --- | --- |
| owner | everything; the only role that can grant or remove `owner` |
| admin | everything except managing owners |
| agent | `tenant:read`, `team:read`, `onboarding:read` (ticket permissions arrive in Stage B) |
| viewer | `tenant:read`, `team:read`, `onboarding:read` |

- **Audit**: sign-in, failed sign-in, logout, password reset, invitations, role changes,
  (de)activation and workspace changes write `audit_log` rows in the same transaction.

## Data model

UUID primary keys and `created_at`/`updated_at` everywhere; tenant-owned tables carry
`tenant_id` with an RLS policy.

### Identity and tenancy (M2)

```mermaid
erDiagram
  tenant ||--o{ user : has
  tenant ||--o{ role : defines
  tenant ||--o{ customer : serves
  tenant ||--o{ invitation : sends
  tenant ||--o{ api_key : issues
  tenant ||--o{ audit_log : records
  tenant ||--o{ auth_session : holds
  role ||--o{ role_permission : grants
  permission ||--o{ role_permission : "granted by"
  user ||--o{ user_role : has
  role ||--o{ user_role : "assigned via"
  role ||--o{ invitation : "offered in"

  tenant {
    uuid id PK
    text name
    text slug UK
    text industry
    text size_tier
    text status
    text brand_color
    text logo_url
  }
  user {
    uuid id PK
    uuid tenant_id FK
    text email
    text password_hash
    text full_name
    uuid department_id FK
    bool is_active
    timestamptz last_login_at
  }
  role {
    uuid id PK
    uuid tenant_id FK
    text name
  }
  permission {
    uuid id PK
    text code UK
    text description
  }
  role_permission {
    uuid role_id PK
    uuid permission_id PK
    uuid tenant_id
  }
  user_role {
    uuid user_id PK
    uuid role_id PK
    uuid tenant_id
  }
  customer {
    uuid id PK
    uuid tenant_id FK
    text external_user_id
    text email
    text phone
    text password_hash
    text tier
  }
  auth_session {
    uuid id PK
    uuid tenant_id FK
    text principal_type
    uuid principal_id
    text refresh_token_hash
    text previous_token_hash
    inet ip
    timestamptz expires_at
    timestamptz revoked_at
  }
  invitation {
    uuid id PK
    uuid tenant_id FK
    text email
    uuid role_id FK
    text token_hash UK
    timestamptz expires_at
    timestamptz accepted_at
  }
  api_key {
    uuid id PK
    uuid tenant_id FK
    text name
    text key_hash UK
    text_array scopes
    timestamptz revoked_at
  }
  audit_log {
    uuid id PK
    uuid tenant_id FK
    text actor_type
    uuid actor_id
    text action
    text entity
    text entity_id
    jsonb diff
    inet ip
    timestamptz at
  }
```

Constraints: `UNIQUE (tenant_id, email)` on `user` and `customer`;
`UNIQUE (tenant_id, name)` on `role`.

### Onboarding (M3)

```mermaid
erDiagram
  tenant ||--|| onboarding_state : tracks
  tenant ||--o{ department : has
  tenant ||--o{ sla_policy : sets
  tenant ||--o{ business_hours : keeps
  tenant ||--o{ dataset_upload : uploads
  department ||--o{ department_alias : "known as"
  department ||--o{ historical_ticket : routes
  department ||--o{ user : employs
  department |o--o{ business_hours : "may override"
  dataset_upload ||--o{ historical_ticket : contains
  dataset_upload |o--o| onboarding_state : "active in"

  department {
    uuid id PK
    uuid tenant_id FK
    text name
    text description
    text email_alias
    bool is_active
  }
  department_alias {
    uuid id PK
    uuid tenant_id FK
    text raw_value
    uuid department_id FK
  }
  business_hours {
    uuid id PK
    uuid tenant_id FK
    uuid department_id FK
    text timezone
    jsonb weekly_schedule
    jsonb holidays
  }
  sla_policy {
    uuid id PK
    uuid tenant_id FK
    text priority
    int first_response_mins
    int resolution_mins
    bool business_hours_only
  }
  dataset_upload {
    uuid id PK
    uuid tenant_id FK
    text file_key UK
    text original_name
    bigint size_bytes
    int row_count
    text status
    jsonb column_mapping
    jsonb validation_report
    jsonb profile
    uuid uploaded_by FK
  }
  historical_ticket {
    uuid id PK
    uuid tenant_id FK
    uuid upload_id FK
    text external_id
    text subject
    text body
    uuid department_id FK
    text raw_department
    text priority
    text channel
    timestamptz opened_at
    timestamptz resolved_at
  }
  onboarding_state {
    uuid tenant_id PK
    text current_step
    jsonb completed_steps
    bool used_starter_template
    text starter_template_key
    uuid active_upload_id FK
  }
```

Constraints: `UNIQUE (tenant_id, name)` on `department`;
`UNIQUE (tenant_id, raw_value)` on `department_alias`; `UNIQUE (tenant_id, priority)`
and `resolution_mins > first_response_mins` on `sla_policy`; one tenant-wide
`business_hours` row (`department_id IS NULL`). `historical_ticket` is indexed on
`(tenant_id, upload_id)` and `(tenant_id, department_id)`.

## Onboarding flow

```mermaid
sequenceDiagram
  participant B as Console
  participant API
  participant S3 as MinIO
  participant Q as Redis (RQ)
  participant W as Worker
  B->>API: POST /onboarding/uploads/presign {filename, size}
  API-->>B: presigned POST (key under tenants/<tid>/, ≤ 100 MB)
  B->>S3: POST file
  B->>API: POST /onboarding/uploads {file_key}
  API->>Q: profile_upload(upload, tenant)
  W->>S3: download; sniff encoding + delimiter; count; sample 20 rows
  W-->>API: status needs_mapping, profile, suggested mapping
  B->>API: POST …/mapping, then POST …/import
  API->>Q: import_upload(upload, tenant)
  W->>W: delete old rows; validate; INSERT in batches of 5,000; back-fill departments
  W->>S3: rejected rows CSV
  B->>API: POST /departments/prefill, edit, merge; PUT /sla-policies, /business-hours
```

The wizard's position lives in `onboarding_state`, so users resume where they left.
Steps: `upload` → `map` → `validate` → `departments` → `sla` → `done`. Completing a
step is checked on the server: a readable file, a valid mapping, a finished import,
at least one department with every description filled in, and four SLA policies. The
"Skip: I'm a startup" path applies a starter template (`backend/app/seed/templates/`).
That creates departments with descriptions and marks the three data steps complete.
Sign-up creates the wizard state, the default SLA targets (P1 1h/8h, P2 4h/24h,
P3 8h/72h, P4 24h/120h) and business hours (Asia/Kolkata, Mon–Fri 09:00–18:00).
Only `onboarding:write` (owner, admin) can change anything; agents and viewers can
view.
