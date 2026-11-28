# 0002: RQ for background jobs

**Status:** Accepted, 2026-11-28

## Context
Stage A needs background jobs for sniffing and importing uploads of up to 100 MB.
The brief allows RQ or Celery, both backed by Redis.

## Decision
Use **RQ**. Jobs are plain functions in `app/jobs/`. They use synchronous SQLAlchemy
with psycopg, set the tenant context explicitly from the job's `tenant_id`, and run
in a dedicated `worker` container.

## Consequences
- Small surface: no broker configuration, no separate result backend, simple local
  debugging. RQ forks per job, which also isolates memory used while parsing large files.
- Nothing in Stage A needs Celery's extras (canvas, beat, multi-broker). If a later
  stage needs periodic tasks (for example SLA-breach scans), `rq-scheduler` or a
  move to Celery can be revisited.
- Jobs must be idempotent and safe to retry. The import pipeline is designed that way.
