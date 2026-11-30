# Architecture

> Stage A (M1–M3), Stage B (M4 issue tree, M5 help centre, M6 tickets), Stage C
> (M7 guided assistant, M8 ticket follow-up, M9 AI routing), and Stage D M10
> (agent queue and workspace), M11 (business-time SLA engine and breach risk), and M12
> (rollup-based analytics dashboard and alerting).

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
  B[Beat<br/>every minute] -- enqueue --> R
  B --> PG
  B -- hourly analytics refresh --> R
  W -- rebuild rollups / evaluate alerts --> PG
```

| Component | Role |
| --- | --- |
| **backend** (`backend/app`) | FastAPI app. `api/` routers, `schemas/` Pydantic models, `services/` business logic, `models/` SQLAlchemy tables, `core/` config, DB, logging, errors. |
| **worker** (`app/worker.py`, `app/jobs/`) | RQ worker for long-running jobs (parsing and importing uploads). Same code base and image as the API. |
| **beat** (`app/beat.py`) | Once a minute, per active tenant: closes stale resolved tickets, checks SLA timers, queues pending notifications and schedules analytics rollups hourly. |
| **migrate** | One-shot container: creates the upload bucket and runs Alembic as the owner role, then exits. The API starts only after it succeeds. |
| **console / portal** | React 18 + Vite apps. Talk to the API same-origin through the Vite proxy, which keeps auth cookies first-party. |
| **packages/ui** | Design tokens (CSS variables) and base components shared by both apps. |
| **packages/api-client** | TypeScript types generated from `docs/openapi.json` plus a thin `openapi-fetch` wrapper. |
| **ml** (`apuris_ml`) | Python package used by the API and worker: text cleaning and `redact()`, sentence-transformers embeddings, clustering, naming, the optional LLM client and the issue-tree pipeline. No database code. |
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
| `apuris_owner` | Migrations, seeding, test-database setup | Owns the database and every table; `CREATEDB` |
| `apuris_app` | API and worker at runtime | `SELECT/INSERT/UPDATE/DELETE` through default privileges; **not** an owner, `NOBYPASSRLS` |

Because `apuris_app` neither owns tables nor bypasses RLS, the row-level security
policies always apply to application traffic (see [ADR 0006](decisions/0006-tenant-isolation-with-rls.md)).

## Tenancy and authentication

```mermaid
sequenceDiagram
  participant B as Browser
  participant API as FastAPI
  participant PG as Postgres (as apuris_app)
  B->>API: POST /api/v1/auth/login {workspace, email, password}
  API->>PG: SELECT * FROM apuris_tenant_by_slug('tunewave')  (SECURITY DEFINER)
  API->>PG: BEGIN; set_config('app.tenant_id', tid, true)
  API->>PG: SELECT user WHERE email = … (ORM adds tenant_id = tid; RLS enforces it)
  API-->>B: access token (JWT, 15 min) + Set-Cookie apuris_refresh (httpOnly)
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
| agent | the read permissions, plus `ticket:read` and `ticket:write` |
| viewer | the read permissions, plus `ticket:read` |
| lead | ticket read/write for the lead's department |

Agents and leads have one department assignment and ticket queries enforce it. Owners and
admins can operate across departments. The legacy viewer role remains tenant-wide and read-only.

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

Off unless `APURIS_LLM_PROVIDER` is `anthropic` or `openai`. See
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
  H -->|apuris_tenant_by_slug + bind tenant| PG[(Postgres, RLS)]
  S -->|embed query| M[MiniLM in the API process]
  S -->|tsvector GIN + pgvector HNSW| D[(search_document)]
  P[Publish tree] -->|rebuild issue docs| D
  K[KB save / publish / delete] -->|re-index article| D
```

- **Tenant resolution**: the slug in the path goes through `apuris_tenant_by_slug`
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

## Tickets (M6)

Every change to a ticket goes through `app/services/tickets.py`, which writes a
`ticket_event` and a copy in the append-only `domain_event` table in the same
transaction. Status changes follow the state machine in
[ADR 0010](decisions/0010-ticket-state-machine.md).

```mermaid
flowchart LR
  F[Portal form or staff API] --> S[tickets.create]
  S --> R{Router}
  R -- issue picked --> D[issue's default department<br/>routed_by=rule, confidence=purity]
  R -- no issue --> T[Triage department<br/>created on first use]
  S --> SLA[sla_timer x2<br/>from the priority's SLA policy]
  S --> O[notification_outbox row]
  O -. after commit .-> J[outbox job in the worker]
  J --> E[email backend]
```

- **Numbers.** `tenant.ticket_seq` is incremented with `UPDATE … RETURNING`, so the row
  lock keeps numbers unique. `display_id` is `ticket_prefix-number`, for example
  `TW-1001`; the prefix defaults to the first two letters of the slug.
- **Routing** sits behind the `Router` protocol in `app/services/routing.py`; M9 swaps
  in the classifier there without touching callers.
- **SLA timers** are `created_at + minutes` from the priority's policy. Business hours
  are ignored until the M11 engine. The first public staff reply meets the
  first-response timer; resolving meets the resolution timer (reopening clears it).
- **Attachments** use the same presigned-POST flow as uploads, under
  `tenants/<id>/attachments/`. Images and PDFs only, 10 MB each, 5 per message.
  Downloads are 5-minute presigned GET URLs. Customers never see attachments on
  internal notes.
- **Emails** to the customer: created, first staff reply, waiting on customer, resolved,
  reopened. Each is an outbox row written with the change, rendered (HTML and text,
  tenant name and brand colour) and sent by `app/jobs/outbox.py` after commit, with up
  to 5 attempts. Internal notes send nothing.
- **Chat fields.** `source_payload` keeps the issue path, steps tried, and the
  `chat_session_id`, `transcript_ref` and `confirmed_summary` that the M7 chatbot will
  send.

### Data model

```mermaid
erDiagram
  tenant ||--o{ ticket : owns
  customer ||--o{ ticket : raises
  issue_node |o--o{ ticket : "picked for"
  department |o--o{ ticket : "routed to"
  user |o--o{ ticket : "assigned"
  sla_policy |o--o{ ticket : "times"
  ticket ||--o{ ticket_event : logs
  ticket ||--o{ ticket_comment : has
  ticket ||--o{ attachment : has
  ticket_comment |o--o{ attachment : carries
  ticket ||--o{ sla_timer : "is timed by"
  tenant ||--o{ notification_outbox : queues
  tenant ||--o{ domain_event : records

  ticket {
    uuid id PK
    uuid tenant_id FK
    int number "unique per tenant"
    text display_id "TW-1001"
    uuid customer_id FK
    uuid issue_node_id FK
    uuid department_id FK
    uuid assignee_id FK
    uuid sla_policy_id FK
    text subject
    text description
    text priority "P1-P4"
    text status
    text channel "portal|email|chat|api"
    text routed_by "rule|model|human"
    float routing_confidence
    jsonb source_payload
    timestamptz first_responded_at
    timestamptz resolved_at
    timestamptz closed_at
  }
  ticket_event {
    uuid id PK
    uuid ticket_id FK
    text type "created|status|assigned|routed|priority|comment|attachment"
    text from_value
    text to_value
    text actor_type "customer|user|system"
    uuid actor_id
    timestamptz at
  }
  ticket_comment {
    uuid id PK
    uuid ticket_id FK
    text author_type
    uuid author_id
    text body_md
    bool is_internal
  }
  attachment {
    uuid id PK
    uuid ticket_id FK
    uuid comment_id FK
    text file_key
    text original_name
    text mime_type
    bigint size_bytes
    text uploaded_by_type
    uuid uploaded_by_id
  }
  sla_timer {
    uuid id PK
    uuid ticket_id FK
    text kind "first_response|resolution"
    timestamptz due_at
    timestamptz met_at
    bool breached
  }
  notification_outbox {
    uuid id PK
    text channel "email"
    text to
    text template
    jsonb payload
    text status "pending|sent|failed"
    smallint attempts
    timestamptz sent_at
  }
  domain_event {
    uuid id PK
    text type "ticket.<event type>"
    jsonb payload
    timestamptz created_at
  }
```

All seven tables have the tenant RLS policy. The app role can't UPDATE or DELETE
`domain_event`. `apuris_active_tenant_ids()` (SECURITY DEFINER) lets the beat list tenants
without a tenant context.

## Guided assistant (M7)

```mermaid
stateDiagram-v2
  [*] --> GREETING
  GREETING --> MATCHING: describe problem
  GREETING --> STEPS: open from issue
  MATCHING --> CLARIFY: weak match
  CLARIFY --> MATCHING: answer once
  MATCHING --> STEPS: select issue
  MATCHING --> DRAFT: something else or no match after clarification
  STEPS --> STEPS: next reviewed fix, up to three
  STEPS --> SOLVED: fixed
  STEPS --> DRAFT: exhausted fixes
  DRAFT --> SENT: verified customer confirms
  GREETING --> ABANDONED: idle for 30 minutes
  MATCHING --> ABANDONED: idle for 30 minutes
  CLARIFY --> ABANDONED: idle for 30 minutes
  STEPS --> ABANDONED: idle for 30 minutes
  DRAFT --> ABANDONED: idle for 30 minutes
```

```mermaid
erDiagram
  tenant ||--o| chat_settings : configures
  tenant ||--o{ chat_session : serves
  customer o|--o{ chat_session : claims
  chat_session ||--o{ chat_message : contains
  chat_session ||--o{ nav_step : follows
  chat_session ||--o{ bot_attempt : tries
  chat_session ||--o| ticket_draft : prepares
  ticket_draft ||--o| ticket : confirms
  issue_node ||--o{ nav_step : records
  resolution_step o|--o{ bot_attempt : references
```

Chat endpoints use tenant RLS and customer or resume-credential ownership checks. The
API persists redacted transcripts and publishes committed session snapshots over SSE.
Temporary typing indicators live in Redis. Beat expires idle sessions. Ticket confirmation
uses the existing ticket transaction, SLA timers, attachments, domain events and outbox.

## Customer ticket follow-up (M8)

```mermaid
sequenceDiagram
  participant C as Customer portal
  participant API as FastAPI
  participant DB as PostgreSQL
  participant Q as Email outbox
  C->>API: Reply, solve, reopen or close
  API->>DB: Ticket service validates transition and appends events
  API->>Q: Queue enabled customer notifications in the same transaction
  C->>API: SSE /tickets/{id}/events
  API->>DB: Poll only the owned ticket revision
  API-->>C: Ticket changed event; portal reloads its ticket snapshot
  API->>Q: Signed CSAT link after resolution
```

`csat_response` has one row per tenant ticket. Portal ratings require customer
ownership; email ratings use a seven-day signed token bound to tenant, ticket and
customer. Both channels can update the rating for seven days. `notification_preference`
stores ticket update and CSAT email choices. The `NotificationChannel` protocol leaves
an adapter point for messaging providers; the current delivery path uses the email
outbox. Portal event streams are customer-authenticated and scoped to one ticket, with
periodic query refresh as a fallback.

## AI routing (M9)

```mermaid
flowchart LR
  API[FastAPI + MLRouter] -->|tenant, issue path, summary, chat text| ML[ml-service]
  ML -->|live classifier| S3[(MinIO model artifacts)]
  ML --> PG[(PostgreSQL: departments, history, registry)]
  ML -->|prediction + explanation| API
  API -->|below tenant threshold| T[Triage]
  API -->|service timeout/error| R[RuleRouter fallback]
  API -->|label, confidence, explanation| DB[(Ticket + prediction)]
```

The worker and CLI train per-tenant models from imported history and closed tickets
whose department an agent confirmed. Training deduplicates normalized embeddings before
the per-department time holdout. Under 500 unique labelled examples, the service uses
ZeroShot; at larger sizes it compares EmbedLR and TfidfLR against that floor by
validation macro F1. Confidence is temperature calibrated on held-out examples. The
optional GPU Transformer is skipped when unavailable. Classifier artifacts live in
MinIO; the service loads live versions lazily in a bounded LRU cache.

The API's `MLRouter` calls `ml-service` with a 500 ms timeout. Tenant configuration
controls the feature flag and confidence threshold (default 0.60). A lower-confidence
prediction routes to Triage as `model_low_confidence`; transport errors use the existing
RuleRouter. Department and priority predictions include their model version and
explanation in `prediction`. Customer-visible chat drafts show terms and similar
resolved examples; staff ticket detail shows the same routing explanation.

```mermaid
erDiagram
  tenant ||--o{ ml_model : owns
  ml_model ||--o{ model_version : versions
  tenant ||--o| ml_routing_config : configures
  tenant ||--o{ prediction : records
  model_version o|--o{ prediction : explains
  ticket o|--o{ prediction : receives
```

## Agent queue and workspace (M10)

```mermaid
flowchart LR
  Q[Risk-ready queue] --> T[Ticket workspace]
  T --> S[Ticket service/state machine]
  S --> E[(ticket_event + domain_event)]
  S --> F[(feedback_label)]
  E --> W[Staff WebSocket]
  W --> Q
  W --> T
  S --> N[(staff_notification)]
  N --> B[In-app bell]
  S --> O[(notification_outbox)]
  O --> M[Optional email]
```

The queue orders by the latest breach-risk score and uses first-reply deadline as a
tie-breaker. It supports department-safe filters, full-text search, saved views, cursor pages
and bulk mutations. Every mutation still goes through `services/tickets.py`, so state
validation, audit events and durable domain events cannot diverge between single and bulk
actions. A short-lived live token authenticates the staff WebSocket; durable ticket changes
come from `domain_event`, while viewing and typing presence is ephemeral in Redis.

```mermaid
erDiagram
  ticket }o--o| closure_code : closes_with
  ticket ||--o{ feedback_label : teaches
  prediction o|--o{ feedback_label : corrected_by
  user ||--o{ saved_view : owns
  department o|--o{ macro : scopes
  user ||--o| agent_presence : reports
  ticket ||--o{ ticket_link : relates
  user ||--o{ staff_notification : receives
  user ||--o| staff_notification_preference : configures
```

`feedback_label` is append-only training evidence for M13. Department reroutes, priority
changes, triage decisions and explicit routing acceptance record the prediction, correction,
actor, source and reason. Resolving requires an active tenant closure code; duplicate merge
moves comments and attachments through the ticket service and resolves the source as
`Duplicate`.

## Business-time SLA and breach risk (M11)

```mermaid
flowchart LR
  C[Ticket created or changed] --> B[Business-time calculator]
  B --> T[(sla_timer: due, pause, cycle)]
  T --> S[Five-minute scorer]
  S --> R[(sla_risk + timer latest score)]
  S --> P[(sla_snapshot every 30 minutes)]
  M[First reply, resolution, breach] --> P
  P --> L[Offline chronological model training and evaluation]
  E[Minute scheduler] --> D[Breach detector with advisory lock]
  D --> V[(domain_event)]
  D --> X[Escalation rules]
  X --> N[Lead notification / priority / queue]
```

Deadlines use the department schedule when configured and otherwise the tenant default.
The arithmetic walks real UTC minutes while checking local weekdays, overnight periods,
holidays and DST. Waiting-on-customer pauses retain remaining business minutes; priority
and department changes recalculate active targets. Reopening starts a new resolution timer
cycle so its snapshots keep independent labels. A public first agent reply and resolution
stop their respective timers. Detection and snapshot insertion are transaction-safe and
idempotent across workers.

The current scorer is a shared, text-free logistic baseline. `apuris_ml.sla` contains
chronological training support for calibrated logistic and histogram gradient-boosting
models. Run `python -m app.jobs.sla_training <tenant-uuid>` after labelled replay data
exists to compare and register the best tenant model. Snapshot rows store only numeric/categorical features and receive their eventual
breach label when a timer stops or breaches. The pooled startup model and the 15% replay
evaluation need the fictional seeded ticket corpus before their metrics can be reported.

```mermaid
erDiagram
  business_hours ||--o{ sla_policy : schedules
  ticket ||--o{ sla_timer : tracks
  sla_timer ||--o{ sla_snapshot : samples
  sla_timer ||--o{ sla_risk : scores
  sla_timer o|--o| sla_risk : latest_score
  escalation_rule ||--o{ escalation : fires
  ticket ||--o{ escalation : escalates
```

## KPI analytics and alerts (M12)

Ticket, SLA, chat, CSAT, routing and assignment facts are folded into hourly and daily
tenant rollups. The dashboard reads those snapshots for tiles, charts, filters and drill
down. The rollup job rebuilds its recent window on every run, so late status changes,
CSAT edits and late-arriving events correct the affected buckets. It takes a tenant
advisory lock, making concurrent retries safe. The hourly run also evaluates active KPI
alert rules and writes notifications to the existing outbox.

```mermaid
flowchart LR
  T[Ticket events, SLA snapshots, CSAT, chat] --> J[Hourly analytics job]
  J --> L[Rebuild recent hourly and daily buckets]
  L --> H[(kpi_snapshot_hourly)]
  L --> D[(kpi_snapshot_daily)]
  D --> A[Evaluate alert rules]
  A --> O[(Notification outbox)]
  H --> API[Analytics API]
  D --> API
  API --> UI[Company dashboard]
  API --> DT[Ticket drill-through]
```

`kpi_definition` documents each supported formula. Each snapshot stores additive
counts, business-time duration histograms, and the dimensions used by the dashboard:
department, priority, channel, issue category and closure code. Snapshots also carry
weekday and hour dimensions for the busiest-hours heatmap. Backlog is calculated as
cumulative creation and resolution deltas through the selected boundary. Median and p90
durations are merged from histograms, so filtered results do not average precomputed
medians.

```mermaid
erDiagram
  tenant ||--o{ kpi_snapshot_hourly : aggregates
  tenant ||--o{ kpi_snapshot_daily : aggregates
  tenant ||--o{ alert_rule : configures
  alert_rule ||--o{ kpi_alert : fires
  kpi_definition {
    text code UK
    text name
    text unit
    text formula_notes
  }
  kpi_snapshot_hourly {
    uuid tenant_id FK
    timestamptz bucket_at
    jsonb dimensions
    jsonb first_reply_histogram
    jsonb resolution_histogram
    int ticket_created
    int backlog_delta
  }
  kpi_snapshot_daily {
    uuid tenant_id FK
    timestamptz bucket_at
    jsonb dimensions
    int first_reply_met
    int resolution_breached
    int csat_sum
    int chat_sessions
  }
  alert_rule {
    uuid tenant_id FK
    text kpi_code
    jsonb scope
    jsonb condition
    jsonb channels
  }
  kpi_alert {
    uuid tenant_id FK
    uuid rule_id FK
    timestamptz period_at
    float value
  }
```

The API scopes analytics to the tenant and, for agents and leads, their assigned
department. The browser keeps filters in the URL and formats dates in the tenant
timezone. The Overview layout is fixed; chart exports use the same filtered data shown
in each chart.
