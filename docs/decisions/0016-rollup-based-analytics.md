# ADR 0016: Rollup-based analytics

**Status:** Accepted

## Context

The company dashboard needs filtered counts, rates, percentiles, time series and
breakdowns over large ticket histories. Querying raw tickets for each chart would make
latency depend on tenant history size and would repeat expensive joins across charts.

## Decision

Store tenant-scoped hourly and daily additive KPI snapshots. An hourly worker rebuilds
the last 48 hours of hourly buckets and the last three days of daily buckets from ticket
events, SLA labels, CSAT, chats and routing facts. This absorbs recent late changes.
Snapshots store business-time duration histograms so filtered medians and p90 values can
be calculated from underlying counts. Backlog is represented by additive deltas.

Dashboard endpoints read snapshots only. Ticket rows are queried only for explicit
drill-through. Each refresh and alert evaluation takes a tenant advisory lock; alert
records are unique per rule and hourly period, and notification delivery uses the
existing outbox.

## Consequences

- Dashboard reads stay bounded by rollup rows rather than the number of tickets.
- Histograms preserve enough information to calculate percentiles after filtering.
- Late changes are corrected by rebuilding recent buckets; older corrections need an
  explicit backfill.
- KPI definitions and formula notes are stored with the schema and surfaced in the API.
- Rollup correctness must be checked against raw source facts for identical filters.
