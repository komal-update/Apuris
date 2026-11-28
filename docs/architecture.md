# Architecture

> Stage A (milestones M1–M3) and Stage B (M4 issue tree, M5 help centre; M6 in progress).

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
| **ml** (`relay_ml`) | Python package used by the API and worker: text cleaning and `redact()`, sentence-transformers embeddings, clustering, naming, the optional LLM client and the issue-tree pipeline. No database code. |
| **PostgreSQL + pgvector** | `vector(384)` columns for ticket, KB and node-centroid embeddings. The extension is created by the bootstrap superuser (`infra/postgres/init`). |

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


## Issue tree (M4)

### Generation pipeline

```mermaid
flowchart TD
  A[POST /issue-trees/generate] --> B{active job?}
  B -- yes --> R[return that job]
  B -- no --> C[job_run queued, enqueue]
  C --> W[worker: generate_issue_tree]
  W --> H{historical tickets ≥ 300?}
  H -- no --> T[copy starter tree for template / industry<br/>draft, source = template]
  H -- yes --> L[load tickets + stored embeddings]
  L --> CL["clean: strip quotes, signatures, greetings<br/>redact() emails, phones, URLs, IDs<br/>drop near-empty"]
  CL --> E["embed distinct texts (MiniLM-L12 multilingual, 384-d)<br/>reuse stored vectors; commit new ones in batches"]
  E --> U[UMAP 10-d, cosine]
  U --> HD["HDBSCAN leaves<br/>min_cluster_size = max(15, n/400)<br/>retry smaller if &lt; 10, merge closest if &gt; 40"]
  HD --> N["attach noise to nearest leaf (cosine ≥ 0.6)"]
  N --> AG["Ward linkage on leaf centroids:<br/>4-8 categories (silhouette), 2-4 groups each"]
  AG --> NM["name nodes: c-TF-IDF keywords → customer-voice subject;<br/>LLM title + description if enabled"]
  NM --> D["leaf defaults: majority department (+ purity), majority priority<br/>fix steps: LLM draft or placeholder, needs_review"]
  D --> S["one transaction: archive old draft, write version,<br/>nodes, steps, issue_node_ticket, stats, coverage"]
  T --> S2[draft version]
  S --> S2
  W -. stage + % .-> P[(job_run)]
  P -. polled .-> UI[console progress bar]
```

### Versions

`draft` → `published` → `archived`. At most one draft and one published version per
tenant (partial unique indexes). Only drafts are editable (`409 version_locked`).
"New draft from published" and "restore as draft" copy nodes, steps and ticket
assignments into a new draft; a new draft or generation archives the old draft.
Publishing validates (every active issue has a title, a default team and a reviewed
step; no active category or group is empty), archives the previous published version
and copies the version's assignments to `historical_ticket.issue_node_id`.

### Data model

```mermaid
erDiagram
  tenant ||--o{ issue_tree_version : has
  issue_tree_version ||--o{ issue_node : contains
  issue_node |o--o{ issue_node : "parent of"
  issue_node ||--o{ resolution_step : "fixed by"
  kb_article |o--o{ resolution_step : "linked from"
  issue_node ||--o{ issue_node_ticket : groups
  historical_ticket ||--o{ issue_node_ticket : "assigned in"
  issue_tree_version ||--o{ issue_node_ticket : scopes
  department |o--o{ issue_node : "default team"
  issue_node |o--o{ historical_ticket : "published label"
  tenant ||--o{ job_run : runs

  issue_tree_version {
    uuid id PK
    uuid tenant_id FK
    int version_no
    text status "draft|published|archived"
    text source "generated|template|manual"
    numeric coverage_pct
    jsonb stats
    uuid created_by FK
    uuid based_on_id FK
    uuid job_id
    timestamptz published_at
  }
  issue_node {
    uuid id PK
    uuid tenant_id FK
    uuid version_id FK
    uuid parent_id FK
    smallint depth "1-3"
    text title
    text slug "unique per version"
    text description
    text icon
    int sort_order
    uuid default_department_id FK
    text default_priority
    bool is_active
    text source "generated|edited|manual"
    int ticket_count
    text_array keywords
    vector centroid "384"
    float department_purity
    uuid lineage_id
  }
  resolution_step {
    uuid id PK
    uuid tenant_id FK
    uuid issue_node_id FK
    smallint step_no "1-3"
    text instruction_md
    uuid kb_article_id FK
    bool needs_review
  }
  kb_article {
    uuid id PK
    uuid tenant_id FK
    text title
    text slug "unique per tenant"
    text body_md
    text status "draft|published"
    vector embedding "384"
    uuid updated_by FK
    timestamptz published_at
  }
  issue_node_ticket {
    uuid version_id PK
    uuid historical_ticket_id PK
    uuid issue_node_id FK
    uuid tenant_id FK
  }
  job_run {
    uuid id PK
    uuid tenant_id FK
    text kind
    text status "queued|running|succeeded|failed"
    text stage
    float progress
    text error
    jsonb result
  }
```

`historical_ticket` gains `issue_node_id` (the published leaf) and `embedding vector(384)`.
Every new table has the tenant RLS policy. Permissions: `issue_tree:read`, `kb:read`
(every role), `issue_tree:write`, `kb:write` (owner, admin).

### LLM (optional)

Off unless `RELAY_LLM_PROVIDER` is `anthropic` or `openai`. See
[ADR 0009](decisions/0009-issue-tree-clustering-and-optional-llm.md).


## Customer help centre (M5)

The portal (`<slug>.localhost:5174`) is a public help centre; signing in is only needed
to raise or view tickets.

```mermaid
flowchart LR
  V[Visitor's browser<br/>slug.localhost] -->|GET /portal/tenants/slug| B[branding]
  V -->|GET .../help, /categories, /issues, /articles| H[help_centre service]
  V -->|GET .../help/search?q=| S[hybrid search]
  V -->|POST .../help/events| E[(help_event)]
  H -->|relay_tenant_by_slug + bind tenant| PG[(Postgres, RLS)]
  S -->|embed query| M[MiniLM in the API process]
  S -->|tsvector GIN + pgvector HNSW| D[(search_document)]
  P[Publish tree] -->|rebuild issue docs| D
  K[KB save / publish / delete] -->|re-index article| D
```

- **Tenant resolution**: the slug in the path goes through `relay_tenant_by_slug`
  (SECURITY DEFINER); unknown or suspended tenants are 404. The session is then bound
  to the tenant, so RLS applies to every query, as for signed-in requests.
- **Visibility**: only the published version, and only nodes that are active with
  active ancestors; categories and groups with no visible issue are hidden. Only
  published KB articles; a fix step's article link is dropped while the article is a
  draft.
- **Search index** (`search_document`): one row per visible issue (title, description
  and steps as body, "Category › Group" as context, plus keywords and up to 12 distinct
  redacted customer phrasings from its tickets as a search-only `phrases` field) and
  per published article. The stored tsvector weighs title A, body B, context C,
  phrases D. Issue rows are rebuilt on publish; article rows on every KB change.
- **Ranking**: `score = 0.55 × cosine similarity + 0.45 × ts_rank_cd` (normalised),
  +0.1 for a word match. The query matches word prefixes (`refun` finds "refund"), all
  words first, then any word. Items found only by meaning need similarity ≥
  `SEARCH_MIN_SIMILARITY` (0.45). The customer phrasings let Hinglish queries ("paisa
  cut gaya") find the right issue, which the embedding alone doesn't. Warm queries take
  30-70 ms on the seed tenant; the API loads the model at startup
  (`WARM_EMBEDDINGS`).
- **Events** (`help_event`): `issue_view`, `step_helped`, `step_not_helped`, with the
  issue's `lineage_id` (stable across tree versions), an anonymous per-tab session ID
  and, when a customer token is sent, the customer. They feed the deflection metric
  later.
- **Portal**: mobile-first React pages (home, category, issue, article, search, sign-in)
  under one tenant layout; any issue is two taps from home. Brand colour via
  `brandStyle()`, which also derives AA-safe brand text colours for light and dark
  themes. Page titles and meta descriptions are set per page. axe (WCAG 2.1 AA) runs
  on every page type in both themes in the E2E suite.

```mermaid
erDiagram
  tenant ||--o{ search_document : indexes
  tenant ||--o{ help_event : records
  issue_node |o--o{ help_event : about
  customer |o--o{ help_event : "by (optional)"

  search_document {
    uuid id PK
    uuid tenant_id FK
    text kind "issue|article"
    uuid ref_id "issue_node or kb_article"
    text slug
    text title
    text body
    text context
    text phrases "search-only"
    tsvector tsv "generated, GIN"
    vector embedding "384, HNSW"
  }
  help_event {
    uuid id PK
    uuid tenant_id FK
    text type "issue_view|step_helped|step_not_helped"
    uuid issue_node_id FK
    uuid issue_lineage_id
    smallint step_no
    uuid customer_id FK
    text session_id
    timestamptz created_at
  }
```
