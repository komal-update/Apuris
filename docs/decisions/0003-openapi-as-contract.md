# 0003: OpenAPI schema as the API contract

**Status:** Accepted, 2026-11-28

## Context
The two frontends need types that match the API without hand-written duplicates.

## Decision
- FastAPI's generated schema is the source of truth. `scripts/export_openapi.py`
  writes `docs/openapi.json` without starting a server or touching a database.
- `openapi-typescript` turns it into `packages/api-client/src/schema.d.ts`, used by
  an `openapi-fetch` client. Both generated files are committed.
- CI regenerates both and fails on any diff.
- Every route declares `4XX`/`5XX` responses with the `ErrorResponse` model, so the
  client knows the error envelope.
- Operation IDs are the Python function names.

## Consequences
- Frontends type-check against the real API shape. A backend change that breaks
  them fails CI in the same PR.
- Generated files appear in diffs. They are excluded from linting and formatting.
- `openapi-fetch` keeps the runtime small (no generated functions). Data fetching
  stays in TanStack Query hooks inside each app.
