# 0014: Business-time SLA calculation

**Status:** Accepted

## Context

Ticket SLA targets must follow department schedules, tenant timezone, holidays, overnight
shifts and daylight-saving transitions. Tickets can pause while waiting for a customer,
and may be reopened.

## Decision

Keep schedule arithmetic in the pure `apuris_ml.sla` module. Walk elapsed time in UTC and
check each minute against the local schedule. Store active deadlines and pause state on
`sla_timer`; preserve remaining business minutes on pause and increment a timer cycle on
reopen. A transaction-scoped PostgreSQL advisory lock protects the minute breach detector.

## Consequences

The same deterministic calculation can be reused by the API, worker and replay tooling.
The minute walk favors clear DST behavior over maximum throughput; normal support targets
require only a small number of iterations. Department-specific schedules override the
tenant default.
