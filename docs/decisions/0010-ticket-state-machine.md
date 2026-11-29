# 0010: Ticket state machine

**Status:** Accepted, 2026-11-29

## Context
M6 adds real tickets that customers raise and staff work. Later stages build on their
history: the tracking page (M8), the agent workspace (M10), the SLA engine (M11) and
feedback labels for MLOps (M13). Status must mean the same thing everywhere, and every
change must be traceable.

## Decision
1. **Six statuses**: `submitted → with_team → in_progress ⇄ waiting_on_customer →
   resolved → closed`.
2. **One service changes tickets.** `app/services/tickets.transition()` is the only code
   that sets `status`. The allowed moves are one table, `TRANSITIONS`, mapping
   `(from, to)` to the actor types that may make the move:

   | From | To | Who |
   | --- | --- | --- |
   | submitted | with_team | system (after routing), staff |
   | with_team | in_progress | staff |
   | in_progress | waiting_on_customer | staff |
   | waiting_on_customer | in_progress | staff, system (when the customer replies) |
   | in_progress, waiting_on_customer | resolved | staff |
   | resolved | in_progress | staff, customer (reopen, within 7 days) |
   | resolved | closed | staff, customer, system (7 days after resolving) |

   Any other move is `409 invalid_transition`. A known move by the wrong kind of actor is
   `403 transition_not_allowed`. Staff also need `ticket:write`, and customers can only
   reach their own tickets.
3. **Closed is final.** No moves out of it, and no new comments.
4. **Every change is logged** as a `ticket_event` (from, to, actor) and a matching
   `domain_event`, in the same transaction as the change. The service also sets the
   timestamps (`resolved_at`, `closed_at`) and SLA timer `met_at` values that go with each
   move, and queues the customer emails.
5. **Auto-close** runs in the beat process once a minute. It uses the same `transition()`
   call as a system actor, so it is logged like any other change.
6. Detail responses include `allowed_transitions` for the caller, so UIs (now, and M8's
   tracking page) show only valid buttons without copying the rules.

## Consequences
- The rules live in one table that is easy to read and to test exhaustively (the tests
  try every pair of statuses for staff and for customers).
- No direct `UPDATE ticket SET status` anywhere else, including seeds and jobs.
- M11 can add business-hours SLA maths without touching transitions. M10 can add
  macros that call `transition()`.
