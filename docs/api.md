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
| 503 | `jobs_unavailable` when a background job couldn't be queued (the upload is marked `failed`; retry) |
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
| POST | `/auth/refresh` | cookie | Rotate the `apuris_refresh` cookie and return a new access token. |
| POST | `/auth/logout` | cookie | Revoke the session and clear the cookie (`204`). |
| GET | `/auth/me` | staff | User, tenant, roles and permissions. |
| POST | `/auth/password/forgot` | public | Email a reset link (`202`). |
| POST | `/auth/password/reset` | public | `{token, password}`; signs out every session (`204`). `400 invalid_token`. |
| GET | `/auth/invitations/{token}` | public | Who an invitation is for. `400 invitation_invalid / invitation_used / invitation_expired`. |
| POST | `/auth/invitations/accept` | public | `{token, full_name, password}`; creates the user and signs in (`201`). |

Login, refresh and invitation responses (`AuthResponse`) contain `access_token`,
`expires_in` (seconds), `user`, `tenant`, `roles` and `permissions`, and set the
httpOnly refresh cookie.

During the Relay-to-Apuris upgrade, refresh endpoints also accept the previous
`relay_refresh` and `relay_portal_refresh` cookies. A successful refresh issues the new
cookie name, and logout clears both names.

#### Team (`/api/v1/team`)

| Method | Path | Permission | Description |
| --- | --- | --- | --- |
| GET | `/team/members` | `team:read` | Members with their role and status. |
| PATCH | `/team/members/{id}` | `team:write` | `{role}`. `403 cannot_change_self`, `403 owner_required`, `409 last_owner`. Role and status changes in a workspace run one at a time, so the last-owner rule holds under concurrent requests. |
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
| GET | `/audit-log` | `audit:read` | Newest first; `?action=`, `?limit=` (≤ 200). The response's `next_cursor` goes back as `?cursor=` for the next page (`null` on the last). `400 invalid_cursor`. |

#### Portal (`/api/v1/portal`)

| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| GET | `/portal/tenants/{slug}` | public | Branding: name, slug, brand colour, logo. |
| POST | `/portal/auth/login` | public | `{workspace, email, password}`. |
| POST | `/portal/auth/otp/request` | public | Email a 6-digit code valid for 10 minutes (`202`). |
| POST | `/portal/auth/otp/verify` | public | `{workspace, email, code}`. At most 5 attempts per code, counted atomically, plus per-IP and per-email rate limits. `401 invalid_code`, `429 rate_limited`. |
| POST | `/portal/auth/refresh` | cookie | Rotate `apuris_portal_refresh`. |
| POST | `/portal/auth/logout` | cookie | `204`. |
| GET | `/portal/me` | customer | The signed-in customer and their tenant's branding. |

### Onboarding

Every route is tenant-scoped. Reads need `onboarding:read` (every role); changes need
`onboarding:write` (owner, admin). IDs from another tenant return `404`.

#### Wizard state

| Method | Path | Description |
| --- | --- | --- |
| GET | `/onboarding/state` | `current_step`, `completed_steps`, template info, `active_upload_id` and `summary` counts. |
| PATCH | `/onboarding/state` | `{complete_step}` validates and advances (`400 step_incomplete`, with `details`); `{current_step}` moves to a reached step (`400 step_locked`). |

#### Uploads

| Method | Path | Description |
| --- | --- | --- |
| POST | `/onboarding/uploads/presign` | `{filename, size_bytes}` gives `{url, fields, file_key, expires_in}`. POST the file to `url` as multipart with `fields` first. `.csv`/`.xlsx` only (`400 unsupported_file`), up to 100 MB (`400 file_too_large`). |
| POST | `/onboarding/uploads` | `{file_key, original_name}` registers the file and queues profiling (`201`). `400 invalid_file_key` / `upload_missing`. |
| GET | `/onboarding/uploads` | Newest first. |
| GET | `/onboarding/uploads/{id}` | Status (`uploaded` → `needs_mapping` → `validating` → `ready`, or `failed`), `profile` (columns with 3 examples, 20 sample rows, suggested mapping), `column_mapping`, `validation_report`. |
| POST | `/onboarding/uploads/{id}/mapping` | `{mapping: {"<column>": "title" \| "text" \| "department" \| "priority" \| "created_at" \| "resolved_at" \| "channel" \| "external_id" \| "ignore"}}`. `text` and `created_at` are required; each field is used once (`400 invalid_mapping`). |
| POST | `/onboarding/uploads/{id}/import` | Queue the import (`202`). Re-running replaces the upload's rows. `400 import_running` (unless the last run started more than the 15-minute job timeout ago, which counts as abandoned) / `mapping_required`. |
| GET | `/onboarding/uploads/{id}/rejected.csv` | Rejected rows with `row_number` and `reason`; `?reason=empty_text\|unparseable_date\|duplicate`. |

`validation_report` after an import:

```json
{
  "rows_total": 18000, "rows_imported": 17584, "rows_rejected": 416,
  "empty_text": 134, "unparseable_dates": 84, "duplicates": 198,
  "unknown_priority": {"count": 165, "values": {"ASAP": 165}},
  "departments": [{"value": "billing", "count": 2121}, {"value": "playback eng", "count": 1202}],
  "took_seconds": 1.33
}
```

#### Departments

| Method | Path | Description |
| --- | --- | --- |
| GET | `/departments` | With `aliases` (raw values mapped here) and `ticket_count`. |
| POST | `/departments` | `{name, description, email_alias?, aliases?}` (`201`). The description is required. `409 name_taken`. |
| PATCH | `/departments/{id}` | Any of `name`, `description`, `email_alias`, `is_active`, `aliases` (replaces the list; moving an alias from another department is allowed). |
| DELETE | `/departments/{id}` | `204`; its tickets and users become unassigned. |
| POST | `/departments/merge` | `{source_id, target_id}`: the source's aliases, tickets and users move to the target and the source is deleted. |
| POST | `/departments/prefill` | `{upload_id}`: one department per unmapped raw value from a finished import (empty descriptions). `400 upload_not_ready`. |

#### SLA targets and business hours

| Method | Path | Description |
| --- | --- | --- |
| GET | `/sla-policies` | P1–P4. |
| PUT | `/sla-policies` | `{items: [{priority, first_response_mins, resolution_mins, business_hours_only}]}`, exactly one per priority; resolution must be longer than first response. |
| GET | `/business-hours` | Tenant-wide schedule. |
| PUT | `/business-hours` | `{timezone, weekly_schedule: {"mon": [{"start": "09:00", "end": "18:00"}], …}, holidays: [{date, name}]}`. IANA time zone; periods must not overlap. |

#### Starter templates

| Method | Path | Description |
| --- | --- | --- |
| GET | `/starter-templates` | `music_streaming`, `ecommerce`, `fintech`, `saas`, each with departments and descriptions. |
| POST | `/starter-templates/{key}/apply` | Creates the template's departments (existing names are kept, and reactivated if inactive), marks the upload/map/validate steps complete and returns the new state. |

### Issue tree (M4)

`issue_tree:read` (every staff role) for GETs, `issue_tree:write` (owner, admin) for
the rest. Only drafts can change: `409 version_locked` otherwise.

| Method | Path | Description |
| --- | --- | --- |
| GET | `/api/v1/issue-trees` | Versions, newest first |
| POST | `/api/v1/issue-trees/generate` | `202` with `{job, created}`; returns the running job instead of starting another |
| GET | `/api/v1/issue-trees/jobs/active` | The queued or running generation job, or `null` |
| GET | `/api/v1/issue-trees/jobs/{job_id}` | Status, `stage`, `progress` (0-100), `result.version_id` |
| POST | `/api/v1/issue-trees/draft` | `201`: new draft copied from the published version (`404` if none) |
| GET | `/api/v1/issue-trees/{version_id}` | The version with `stats` and every node (with steps), parents first |
| GET | `/api/v1/issue-trees/{version_id}/validation` | `{valid, problems[{node_id, code, message}]}` |
| POST | `/api/v1/issue-trees/{version_id}/publish` | `422 tree_invalid` with `details.problems` if not valid |
| POST | `/api/v1/issue-trees/{version_id}/restore` | `201`: copy of that version as the new draft |
| POST | `/api/v1/issue-nodes` | Add a node under `parent_id` (or a category when null) |
| GET / PATCH / DELETE | `/api/v1/issue-nodes/{node_id}` | Read; rename, describe, `is_active`, `default_department_id`, `default_priority`; delete with children |
| POST | `/api/v1/issue-nodes/{node_id}/move` | `{parent_id, position}`; the parent must be one level up (`422 invalid_parent`) |
| POST | `/api/v1/issue-nodes/reorder` | `{version_id, parent_id, ordered_ids}`: every child exactly once |
| POST | `/api/v1/issue-nodes/merge` | `{source_id, target_id}` siblings; tickets/children and steps move to the target |
| POST | `/api/v1/issue-nodes/{node_id}/split` | `{ticket_ids, title}`: those tickets move to a new sibling issue |
| GET | `/api/v1/issue-nodes/{node_id}/sample-tickets?limit=10` | Example historical tickets (closest to the centroid first) |
| PUT | `/api/v1/issue-nodes/{node_id}/steps` | Replace an issue's steps (max 3, optional `kb_article_id`); clears `needs_review` |

### Knowledge base (M4)

`kb:read` for GETs, `kb:write` (owner, admin) for changes. Articles are embedded on
every save.

| Method | Path | Description |
| --- | --- | --- |
| GET | `/api/v1/kb-articles?status=` | Articles, recently updated first |
| POST | `/api/v1/kb-articles` | `{title, body_md}`: a draft |
| GET / PATCH / DELETE | `/api/v1/kb-articles/{article_id}` | Read, edit, delete |
| POST | `/api/v1/kb-articles/{article_id}/publish` · `/unpublish` | Change status |

### Help centre (M5, public)

No authentication: the tenant is the portal subdomain's slug. Unknown tenants are 404.
Only the published tree's visible nodes and published articles are returned.

| Method | Path | Description |
| --- | --- | --- |
| GET | `/api/v1/portal/tenants/{slug}/help` | `{has_tree, categories[{slug, title, description, issue_count, top_issues}]}` |
| GET | `/api/v1/portal/tenants/{slug}/help/tree` | Every visible category › group › issue (for pickers) |
| GET | `/api/v1/portal/tenants/{slug}/help/categories/{category_slug}` | Groups with their issues |
| GET | `/api/v1/portal/tenants/{slug}/help/issues/{issue_slug}` | Title, description, breadcrumbs, steps (with published article links), related articles |
| GET | `/api/v1/portal/tenants/{slug}/help/articles/{article_slug}` | Markdown body and related issues |
| GET | `/api/v1/portal/tenants/{slug}/help/search?q=&limit=5` | `{issues[], articles[]}` with `title, slug, context, excerpt, score`; `q` 1-200 chars |
| POST | `/api/v1/portal/tenants/{slug}/help/events` | `202`. `{type: issue_view, step_helped or step_not_helped, issue_id, step_no?, session_id?}`; a customer token, if sent, attributes the event |

### Tickets (M6)

Staff routes need `ticket:read` (GET) or `ticket:write`. Customer routes take a portal
customer token and only ever return the caller's own tickets. Another customer's or
another tenant's ticket is `404`. Status changes that the state machine doesn't allow
are `409 invalid_transition`, and moves the caller may not make are
`403 transition_not_allowed` (see [ADR 0010](decisions/0010-ticket-state-machine.md)).

| Method | Path | Description |
| --- | --- | --- |
| GET | `/api/v1/tickets` | Newest first. Filters: `status`, `department_id`, `priority`, `assignee_id`, `unassigned`, `created_from`, `created_to`, `q` (display ID or text). `cursor` is the previous page's `next_cursor`; `limit` 1-100 |
| POST | `/api/v1/tickets` | Raise a ticket for `customer_email` (created if new); optional `priority`, `channel` |
| GET | `/api/v1/tickets/{id}` | Detail: customer, issue path, steps tried, comments (with internal notes), attachments, events, SLA timers, `allowed_transitions` |
| POST | `/api/v1/tickets/{id}/transition` | `{to}` |
| POST | `/api/v1/tickets/{id}/assign` | `{assignee_id}` (null unassigns) |
| PATCH | `/api/v1/tickets/{id}` | `{department_id?, priority?}`; a department change sets `routed_by=human` |
| GET, POST | `/api/v1/tickets/{id}/comments` | `{body_md, is_internal, attachments[]}`; the first public reply emails the customer |
| POST | `/api/v1/tickets/attachments/presign` | `{filename, size_bytes}` → presigned POST (`url`, `fields`, `file_key`) |
| POST | `/api/v1/tickets/{id}/attachments` | `{attachments: [{file_key, original_name}]}` after uploading |
| GET | `/api/v1/tickets/{id}/attachments/{attachment_id}/download` | `{url, expires_in}`, valid for 5 minutes |
| GET | `/api/v1/portal/tickets` | My tickets |
| POST | `/api/v1/portal/tickets` | `{issue_node_id?, subject, description (≥15 chars), steps_tried[], attachments[] (≤5), chat_session_id?, transcript_ref?, confirmed_summary?}` |
| GET | `/api/v1/portal/tickets/{id}` | My ticket, without internal notes, their attachments or internal events |
| POST | `/api/v1/portal/tickets/{id}/comments` | Reply; it moves a ticket that is waiting on the customer back to in progress |
| POST | `/api/v1/portal/tickets/{id}/transition` | Only `resolved → in_progress` (reopen, within 7 days) or `resolved → closed` |
| POST | `/api/v1/portal/tickets/attachments/presign` | As for staff |
| GET | `/api/v1/portal/tickets/{id}/attachments/{attachment_id}/download` | As for staff |

Attachment codes: `unsupported_file` (images and PDFs only), `file_too_large` (10 MB),
`too_many_files`, `invalid_file_key`, `upload_missing`, `file_already_attached`.

## TypeScript client

```ts
import { createApiClient, createAuthSession, unwrap } from "@apuris/api-client";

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

## Guided assistant (M7)

The chat prefix is `/api/v1/portal/tenants/{slug}/chat`. Anonymous callers send
`X-Chat-Resume` with the secret returned at creation. Signed-in portal customers use a
customer bearer token. Widget calls also send `X-Widget-Key` and `X-Widget-Origin`.

| Method | Path below prefix | Operation |
| --- | --- | --- |
| POST | `/sessions` | Start from a greeting, issue ID or search query. |
| GET | `/sessions/{id}` | Resume from a snapshot with the latest revision. |
| POST | `/sessions/{id}/messages` | Submit text or the action and value of a quick reply, plus revision. |
| GET | `/sessions/{id}/events?cursor={revision}` | SSE with `chat` snapshots and `typing` events. Reconnect with the last revision. |
| POST | `/sessions/{id}/claim` | Attach an anonymous draft to the signed-in customer. |
| POST | `/sessions/{id}/email/request`, `/email/verify` | Verify an email and claim the draft. A first-time verified email creates a customer. |
| POST | `/sessions/{id}/identity` | Verify a signed widget identity when resuming a chat. |
| PATCH | `/sessions/{id}/draft` | Edit summary, blocking and consent with the latest revision. |
| POST | `/sessions/{id}/draft/uploads/presign`, `/draft/uploads` | Presign and register a draft-scoped screenshot. |
| POST | `/sessions/{id}/draft/confirm` | Send the verified, consented draft. Retried requests return the same ticket. |

Workspace owners/admins manage the widget with `GET/PUT /api/v1/chat/widget/settings`.
Configure exact HTTPS origins or loopback HTTP origins and copy the script from
**Console → Settings → Chat and widget**. The portal applies the backend's dynamic
`frame-ancestors` policy to `/widget/frame`. Static hosting must apply the same
policy to that route before serving the portal document.
The upgraded widget loader also accepts existing `data-relay-key` and
`data-relay-identity` snippets and the previous `relay-widget:*` message names.

For a signed-in widget, set `data-apuris-identity` before loading the script. The company
backend signs an RS256 JWT with the private half of the configured RSA public key.
Required claims are `iss` (tenant slug), `aud` (widget key), `sub` (stable external
customer ID), `email`, `origin` (exact embedding origin), `iat` and `exp`. The
maximum assertion lifetime is five minutes. Keep the private key on the company backend.

## Ticket tracking and CSAT (M8)

All `/portal/tickets` routes require the customer bearer token and are scoped to that
customer. A ticket owned by someone else returns `404`.

| Method | Path | Description |
| --- | --- | --- |
| GET | `/portal/tickets` | My tickets, open first then recent. |
| GET | `/portal/tickets/{ticket_id}` | Ticket detail, public conversation, status events, SLA timer and chat transcript. |
| GET | `/portal/tickets/{ticket_id}/events` | Customer-scoped SSE; `ticket` events prompt the client to reload. Streams for up to 55 seconds. |
| POST | `/portal/tickets/{ticket_id}/comments` | Reply with optional attachments. |
| POST | `/portal/tickets/{ticket_id}/transition` | Mark solved, reopen with `{to: "in_progress", reason}`, or close a resolved ticket. |
| POST | `/portal/tickets/{ticket_id}/csat` | Submit or edit a 1–5 rating and optional comment. |
| POST | `/portal/tickets/csat/{token}` | Submit or edit a rating from a seven-day, tenant/ticket/customer-bound email link; no login required. |
| GET / PUT | `/portal/tickets/notification-preferences` | Read or update ticket-update and CSAT email choices. |

CSAT is only accepted for resolved tickets within seven days. One row is kept per
ticket; its rating can be edited for seven days after the first submission.

## Routing (M9)

Routing settings are limited to workspace owners and admins (`onboarding:write`).

| Method | Path | Description |
| --- | --- | --- |
| GET | `/routing/settings` | Feature flag, threshold, live department and priority strategies, metrics and latest training job. |
| PATCH | `/routing/settings` | Update `classifier_enabled` and/or `confidence_threshold` (`0`–`1`, default `0.60`). |
| POST | `/routing/retrain` | Queue a per-tenant training job (`202`), returning its status and progress. |

The private Compose service exposes `GET /healthz` and `POST /classify` on the internal
network only. The backend authenticates with `X-Apuris-ML-Key` and sends the matching
`X-Apuris-Tenant-ID`; during upgrades it also accepts `X-Relay-ML-Key` and
`X-Relay-Tenant-ID`. A tenant header/body mismatch returns `403`. The request accepts
`{tenant_id, text, issue_node_id?}`. The response contains the department, priority,
confidence, model versions, contributing terms and similar resolved tickets. Artifacts
are loaded lazily from MinIO; no model file is returned to the browser.

Run training directly with `python -m apuris_ml.routing.train --tenant <slug>`. The
console's **Routing → Retrain routing** action submits the same worker job.

## Agent queue and workspace (M10)

All routes require a staff bearer token. Ticket routes require `ticket:read` or
`ticket:write`; agent and lead results are restricted to their assigned department.

| Method | Path | Description |
| --- | --- | --- |
| GET | `/tickets` | Filtered cursor queue. Console defaults to `sort=risk` (risk score, then first-reply deadline); supports status, department, priority, assignee, channel, risk band, dates, unassigned, low confidence and text search. |
| POST | `/tickets/bulk` | Assign, change status/priority, or move department for up to 100 tickets. |
| POST | `/tickets/{id}/routing-review` | Accept a model route or choose another department with a required reason; writes feedback. |
| GET | `/tickets/closure-codes` | Active tenant closure codes. |
| POST | `/tickets/{id}/links` | Link a related or duplicate ticket. |
| POST | `/tickets/{id}/merge` | Move the duplicate conversation and resolve it with the Duplicate closure code. |
| GET / POST | `/saved-views` | List or create personal/shared queue views. |
| DELETE | `/saved-views/{id}` | Delete an owned view; admins may delete shared views. |
| GET / POST | `/macros` | List applicable macros or create one with validated variables/actions. |
| GET | `/tickets/{id}/macros/{macro_id}/preview` | Render customer, ticket and agent variables. |
| POST | `/tickets/{id}/macros/{macro_id}/apply` | Add the rendered reply/note and apply macro actions with collision checking. |
| PUT | `/presence` | Set online/away/offline state and assignment capacity. |
| GET | `/notifications` | Latest 50 staff notifications and unread count. |
| POST | `/notifications/{id}/read` | Mark one notification read. |
| GET / PUT | `/notification-preferences` | Configure optional assignment, reply, mention and escalation emails. |
| POST | `/live/token` | Mint a 60-second staff WebSocket token. |
| WS | `/live?token=…` | Durable ticket changes plus ephemeral viewing/typing presence. |

Comment and macro requests accept `expected_revision`. A stale revision returns `409
ticket_changed`, allowing the console to warn before a reply is sent over newer work.

## SLA engine and breach risk (M11)

SLA administration requires `onboarding:write`; escalation history and ticket risk require
`ticket:read`. All paths are tenant-scoped.

| Method | Path | Description |
| --- | --- | --- |
| GET / PUT | `/business-hours?department_id=…` | Read or replace tenant-default or department timezone, weekly hours, holiday dates and medium/high risk thresholds. |
| GET | `/tickets/{id}` | Includes per-timer breach state, risk probability, band and plain-language drivers. |
| POST | Internal ML `/sla-risk` | Authenticated service endpoint for text-free feature scoring and risk banding. |
| GET / POST | `/sla/escalation-rules` | List or create rules with a supported condition and action set. |
| PUT | `/sla/escalation-rules/{rule_id}` | Update one tenant-owned escalation rule. |
| GET | `/sla/escalations` | Latest 100 escalation records. |

The minute worker marks overdue active timers and checks escalation rules. Every fifth
minute it writes risk scores; 30-minute feature snapshots are labelled when the timer
stops or breaches. The current deployment serves the shared logistic baseline until a
seeded replay has enough labelled snapshots to train a live artifact.

## KPI analytics and alerts (M12)

Analytics routes require staff `ticket:read`; agents and leads are restricted to their
assigned department, while owners and admins may query all departments. Every endpoint
is tenant-scoped. `from` and `to` are ISO timestamps; omitted dates default to the last
30 days. Supported dashboard filters are `department_id`, `priority`, `channel`,
`category_id` and `closure_code_id`.

| Method | Path | Description |
| --- | --- | --- |
| GET | `/analytics/definitions` | KPI names, units and formula notes. |
| GET | `/analytics/kpis` | Current and previous period values, percentage changes, sparklines and rollup freshness; accepts `grain=hour|day`. |
| GET | `/analytics/series` | Time series for a `code`, including cumulative backlog. |
| GET | `/analytics/breakdown` | KPI grouped by department, priority, channel, category or closure code. |
| GET | `/analytics/heatmap` | KPI grouped by weekday/hour, priority or closure code. |
| GET | `/analytics/decomposition` | Next level of category → department → priority → closure code for a JSON `path`. |
| GET | `/analytics/tickets` | Up to 500 matching tickets for chart drill-through. |
| GET / POST | `/analytics/alert-rules` | List rules or create a rule; creation requires `onboarding:write`. |
| PUT / DELETE | `/analytics/alert-rules/{rule_id}` | Update or remove a tenant-owned rule; requires `onboarding:write`. |
| GET | `/analytics/alerts` | Latest alert history visible to the caller's department scope. |
| POST | `/analytics/alerts/evaluate` | Schedule an immediate evaluation; requires `onboarding:write`. |

Alert conditions accept `operator` (`below` or `above`), a numeric `value`, and a
1–90-day window. `scope` may select a department, priority, channel, category or closure
code. Select at least one delivery channel; email recipients are addresses and Slack
recipients are HTTPS incoming webhook URLs. Hourly evaluation writes an idempotent alert
record and queues delivery through the notification outbox.

The console's **Company overview** has date presets, shared filters in the URL, KPI tiles,
time-series and breakdown charts, a decomposition tree, heatmaps, ticket drill-through,
CSV export and accessible data tables. **Analytics alerts** edits rules and lists recent
alerts. The dashboard is served only from `kpi_snapshot_hourly` and
`kpi_snapshot_daily`; raw tickets are read only when the user drills through to ticket
rows.
