# 0008: Ticket upload and import pipeline

**Status:** Accepted, 2026-11-28

## Context
Companies upload up to 100 MB of past tickets as CSV or XLSX. Files come from many
helpdesks, so encodings, delimiters, column names, date formats and priority values
vary. The API must stay responsive, and an 18,000-row import must finish in under two
minutes.

## Decision
1. **Browser to storage directly.** `POST /onboarding/uploads/presign` returns a
   presigned **POST policy** (not a PUT URL) for `tenants/<tenant_id>/uploads/<uuid>/<name>`.
   The policy pins the key and content type and carries a `content-length-range` of
   1 B to 100 MB, so storage itself rejects oversized files. The browser then calls
   `POST /onboarding/uploads`; the API checks the key is under the caller's tenant
   prefix and that the object exists, and checks the size again.
2. **Profiling job** (`app.jobs.onboarding.profile_upload`, RQ). Downloads the file to
   a temp dir and detects the encoding (BOM, strict UTF-8, then charset-normalizer) and
   delimiter (`csv.Sniffer`, then a frequency fallback). It counts rows by streaming,
   keeps 20 sample rows and 3 example values per column, and suggests a mapping from
   header synonyms. XLSX is read with openpyxl in read-only mode. Status becomes
   `needs_mapping`, or `failed` with a readable error.
3. **Import job** (`import_upload`). It applies the saved mapping row by row
   (`app.services.ingest.RowValidator`) and rejects rows for empty text, unparseable
   dates or duplicates (same subject + body + created time). Unknown priority values
   are counted and imported without a priority, and distinct department values are
   collected. Valid rows go into `historical_ticket` with bulk `INSERT`s of 5,000.
   Rejected rows, with their reason, go to `<file_key>.rejected.csv` in storage.
4. **Never stuck.** If a job can't be queued, the upload is marked `failed` and the API
   returns `503 jobs_unavailable`. Every step of the job up to its commit is inside its
   error handling. An upload still `validating` after the 15-minute job timeout (a dead
   worker) may be imported again.
5. **Idempotency.** The whole import is one transaction that starts by deleting that
   upload's rows. A re-run replaces them; a failed run leaves the previous import in
   place.
6. **Dates.** Each date column picks the format that parses most of its first 500
   values, so `03/04/2025` is read consistently within a file (day-first or
   month-first). Values without a time zone are stored as UTC.
7. **Departments.** Raw values are normalised in Python (trimmed, single-spaced,
   case-folded) and the key is stored on each ticket (`department_key`), so alias
   matching never re-normalises in SQL. Values map through `department_alias`. Prefill, merge, alias edits and every import
   re-run one `UPDATE … FROM department_alias` to back-fill
   `historical_ticket.department_id`.
8. Jobs connect as the app role and bind the tenant from their arguments, so RLS
   applies to them too. In tests, `JOBS_ASYNC=false` runs them in-process right after
   the request commits, and `STORAGE_BACKEND=memory` replaces MinIO.

## Consequences
- The API never streams uploads; MinIO must allow CORS from the console origin (the
  default allows all origins).
- Very wide or long files are bounded: 100 MB and at most 1,000,000 rows.
- An import of the 18,000-row seed file takes about 2 seconds locally
  (`tests/test_onboarding.py::test_importing_18000_rows_is_fast` fails above 120 s).
