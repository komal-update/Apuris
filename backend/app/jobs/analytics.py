"""Rebuild additive KPI rollups and evaluate dashboard alert rules."""

import json
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from apuris_ml.sla import business_minutes_between, holiday_dates
from sqlalchemy import delete, func, or_, select, text
from sqlalchemy.orm import Session, aliased

from app.core.db import get_sync_sessionmaker
from app.core.tenancy import bind_tenant_sync
from app.models import (
    AlertRule,
    BusinessHours,
    ChatSession,
    CsatResponse,
    Department,
    IssueNode,
    KpiAlert,
    KpiSnapshotDaily,
    KpiSnapshotHourly,
    NotificationOutbox,
    Prediction,
    Role,
    SlaPolicy,
    SlaSnapshot,
    SlaTimer,
    Tenant,
    Ticket,
    TicketEvent,
    User,
    UserRole,
)
from app.services.analytics import bucket_key, metric_values, next_bucket

METRICS = (
    "ticket_created",
    "backlog_delta",
    "first_reply_met",
    "first_reply_breached",
    "resolution_met",
    "resolution_breached",
    "resolved_count",
    "reopened",
    "csat_sum",
    "csat_count",
    "chat_sessions",
    "chat_self_solved",
    "chat_abandoned",
    "model_routed",
    "rerouted",
    "triage",
    "assigned",
)
DIMENSIONS = ("department_id", "priority", "channel", "category_id", "closure_code_id")


def _dimension_key(dimensions: dict[str, str | None]) -> str:
    return json.dumps(dimensions, sort_keys=True, separators=(",", ":"))


def _accumulate(
    target: dict[tuple[datetime, str], dict[str, Any]],
    at: datetime | None,
    grain: str,
    timezone: str,
    dimensions: dict[str, str | None],
    changes: dict[str, int],
    histogram: tuple[str, int] | None = None,
) -> None:
    if at is None:
        return
    bucket = bucket_key(at, grain, timezone)
    dim_key = _dimension_key(dimensions)
    row = target.setdefault(
        (bucket, dim_key),
        {"bucket_at": bucket, "dimension_key": dim_key, "dimensions": dimensions}
        | dict.fromkeys(METRICS, 0)
        | {"first_reply_histogram": {}, "resolution_histogram": {}},
    )
    for name, value in changes.items():
        row[name] += value
    if histogram:
        name, minutes = histogram
        hist = row[name]
        hist[str(max(0, minutes))] = hist.get(str(max(0, minutes)), 0) + 1


def _add_events(
    stores: list[tuple[dict[tuple[datetime, str], dict[str, Any]], str, datetime, str]],
    at: datetime | None,
    dims: dict[str, str | None],
    changes: dict[str, int],
    histogram: tuple[str, int] | None = None,
) -> None:
    if at is None:
        return
    for target, grain, cutoff, timezone in stores:
        if at >= cutoff:
            _accumulate(target, at, grain, timezone, dims, changes, histogram)


def _root_categories(db: Any) -> dict[uuid.UUID, uuid.UUID]:
    nodes = list(db.execute(select(IssueNode.id, IssueNode.parent_id, IssueNode.depth)).all())
    parents = {node_id: parent_id for node_id, parent_id, _depth in nodes}
    roots = {node_id: node_id for node_id, _parent, depth in nodes if depth == 1}
    for node_id, _parent, _depth in nodes:
        current = node_id
        seen: set[uuid.UUID] = set()
        while current in parents and parents[current] is not None and current not in seen:
            seen.add(current)
            current = parents[current]
        if current in roots:
            roots[node_id] = current
    return roots


def _dimensions(ticket: Ticket, categories: dict[uuid.UUID, uuid.UUID]) -> dict[str, str | None]:
    category = categories.get(ticket.issue_node_id) if ticket.issue_node_id else None
    return {
        "department_id": str(ticket.department_id) if ticket.department_id else None,
        "priority": ticket.priority,
        "channel": ticket.channel,
        "category_id": str(category) if category else None,
        "closure_code_id": str(ticket.closure_code_id) if ticket.closure_code_id else None,
    }


def _elapsed_minutes(
    ticket: Ticket,
    start: datetime,
    end: datetime,
    policies: dict[uuid.UUID, SlaPolicy],
    department_hours: dict[uuid.UUID, BusinessHours],
    tenant_hours: BusinessHours | None,
) -> int:
    policy = policies.get(ticket.sla_policy_id) if ticket.sla_policy_id else None
    hours = department_hours.get(ticket.department_id) if ticket.department_id else None
    hours = hours or tenant_hours
    if policy is None or not policy.business_hours_only or hours is None:
        return max(0, int((end - start).total_seconds() // 60))
    return business_minutes_between(
        start,
        end,
        timezone=hours.timezone,
        weekly_schedule=hours.weekly_schedule,
        holidays=holiday_dates(hours.holidays),
    )


@contextmanager
def _session(tenant_id: uuid.UUID) -> Iterator[Session]:
    with get_sync_sessionmaker()() as db:
        bind_tenant_sync(db, tenant_id)
        yield db


def refresh_rollups(tenant_id_raw: str) -> dict[str, int]:
    """Replace recent buckets from source facts; safe to retry after worker failure."""
    tenant_id = uuid.UUID(tenant_id_raw)
    now = datetime.now(UTC)
    with _session(tenant_id) as db:
        if not db.execute(
            text(
                "SELECT pg_try_advisory_xact_lock(hashtext('apuris-kpi-rollups'), hashtext(:tenant_id))"
            ),
            {"tenant_id": str(tenant_id)},
        ).scalar_one():
            return {"hourly_rows": 0, "daily_rows": 0}
        categories = _root_categories(db)
        department_names: dict[uuid.UUID, str] = {}
        for department_id, department_name in db.execute(select(Department.id, Department.name)):
            department_names[department_id] = department_name
        policies = {row.id: row for row in db.scalars(select(SlaPolicy))}
        business_hours = list(db.scalars(select(BusinessHours)))
        department_hours = {row.department_id: row for row in business_hours if row.department_id}
        tenant_hours = next((row for row in business_hours if row.department_id is None), None)
        timezone = ZoneInfo(tenant_hours.timezone) if tenant_hours else ZoneInfo("Asia/Kolkata")
        timezone_name = timezone.key
        hourly_start = bucket_key(now - timedelta(hours=48), "hour", timezone_name)
        daily_start = bucket_key(now - timedelta(days=3), "day", timezone_name)
        has_daily_rows = db.execute(select(KpiSnapshotDaily.id).limit(1)).first() is not None
        if not has_daily_rows:
            earliest = db.execute(
                select(Ticket.created_at).order_by(Ticket.created_at).limit(1)
            ).scalar_one_or_none()
            if earliest:
                daily_start = bucket_key(earliest, "day", timezone_name)
                hourly_start = bucket_key(earliest, "hour", timezone_name)
        db.execute(delete(KpiSnapshotHourly).where(KpiSnapshotHourly.bucket_at >= hourly_start))
        db.execute(delete(KpiSnapshotDaily).where(KpiSnapshotDaily.bucket_at >= daily_start))
        hourly: dict[tuple[datetime, str], dict[str, Any]] = {}
        daily: dict[tuple[datetime, str], dict[str, Any]] = {}
        stores = [
            (hourly, "hour", hourly_start, timezone_name),
            (daily, "day", daily_start, timezone_name),
        ]
        cutoff = min(hourly_start, daily_start)
        model_ticket_ids = set(
            db.scalars(
                select(Prediction.ticket_id).where(
                    Prediction.task == "department", Prediction.ticket_id.is_not(None)
                )
            )
        )

        first_timer, resolution_timer = aliased(SlaTimer), aliased(SlaTimer)
        ticket_query = (
            select(Ticket, first_timer, resolution_timer)
            .outerjoin(
                first_timer,
                (first_timer.ticket_id == Ticket.id) & (first_timer.kind == "first_response"),
            )
            .outerjoin(
                resolution_timer,
                (resolution_timer.ticket_id == Ticket.id) & (resolution_timer.kind == "resolution"),
            )
            .where(
                or_(
                    Ticket.created_at >= cutoff,
                    Ticket.first_responded_at >= cutoff,
                    Ticket.resolved_at >= cutoff,
                    first_timer.due_at >= cutoff,
                    resolution_timer.due_at >= cutoff,
                )
            )
            .order_by(Ticket.created_at)
        )
        for ticket, _first, resolution in db.execute(ticket_query).yield_per(1000):
            dims = _dimensions(ticket, categories)
            created_local = ticket.created_at.astimezone(timezone)
            created_dims = dims | {
                "weekday": str(created_local.weekday()),
                "hour": str(created_local.hour),
            }
            _add_events(
                stores,
                ticket.created_at,
                created_dims,
                {
                    "ticket_created": 1,
                    "backlog_delta": 1,
                    "model_routed": int(ticket.id in model_ticket_ids),
                    "triage": int(
                        ticket.routed_by == "model_low_confidence"
                        or department_names.get(ticket.department_id) == "Triage"
                    ),
                },
            )

            if resolution is not None:
                if ticket.resolved_at is not None and ticket.resolution_business_minutes is None:
                    ticket.resolution_business_minutes = _elapsed_minutes(
                        ticket,
                        ticket.created_at,
                        ticket.resolved_at,
                        policies,
                        department_hours,
                        tenant_hours,
                    )
                if (
                    ticket.resolved_at is not None
                    and ticket.resolution_business_minutes is not None
                ):
                    _add_events(
                        stores,
                        ticket.resolved_at,
                        dims,
                        {},
                        ("resolution_histogram", ticket.resolution_business_minutes),
                    )
            if (
                ticket.first_responded_at is not None
                and ticket.first_response_business_minutes is None
            ):
                ticket.first_response_business_minutes = _elapsed_minutes(
                    ticket,
                    ticket.created_at,
                    ticket.first_responded_at,
                    policies,
                    department_hours,
                    tenant_hours,
                )
            if (
                ticket.first_responded_at is not None
                and ticket.first_response_business_minutes is not None
            ):
                _add_events(
                    stores,
                    ticket.first_responded_at,
                    dims,
                    {},
                    ("first_reply_histogram", ticket.first_response_business_minutes),
                )

        # CSAT is unique per ticket; it is queried separately to avoid multiplying ticket rows.
        csat_query = (
            select(CsatResponse, Ticket)
            .join(Ticket, Ticket.id == CsatResponse.ticket_id)
            .where(CsatResponse.at >= cutoff)
        )
        for response, ticket in db.execute(csat_query).yield_per(1000):
            _add_events(
                stores,
                response.at,
                _dimensions(ticket, categories),
                {
                    "csat_sum": response.score,
                    "csat_count": 1,
                },
            )

        event_query = (
            select(TicketEvent, Ticket)
            .join(Ticket, Ticket.id == TicketEvent.ticket_id)
            .where(TicketEvent.at >= cutoff)
        )
        for event, ticket in db.execute(event_query).yield_per(2000):
            dims = _dimensions(ticket, categories)
            if (
                event.type == "status"
                and event.to_value in ("resolved", "closed")
                and event.from_value not in ("resolved", "closed")
            ):
                _add_events(
                    stores,
                    event.at,
                    dims,
                    {
                        "backlog_delta": -1,
                        "resolved_count": int(event.to_value == "resolved"),
                    },
                )
            elif (
                event.type == "status"
                and event.from_value in ("resolved", "closed")
                and event.to_value not in ("resolved", "closed")
            ):
                _add_events(
                    stores,
                    event.at,
                    dims,
                    {
                        "reopened": 1,
                        "backlog_delta": 1,
                    },
                )
            elif event.type == "routed" and event.actor_type == "user":
                _add_events(stores, event.at, dims, {"rerouted": 1})
            elif event.type == "assigned" and event.actor_type == "user":
                _add_events(stores, event.at, dims, {"assigned": 1})

        snapshots = db.execute(
            select(SlaSnapshot, SlaTimer, Ticket)
            .join(SlaTimer, SlaTimer.id == SlaSnapshot.timer_id)
            .join(Ticket, Ticket.id == SlaSnapshot.ticket_id)
            .where(SlaSnapshot.label_at >= cutoff, SlaSnapshot.breached.is_not(None))
        )
        for snapshot, timer, ticket in snapshots.yield_per(2000):
            field = "first_reply" if timer.kind == "first_response" else "resolution"
            change = {
                f"{field}_met": int(not snapshot.breached),
                f"{field}_breached": int(snapshot.breached),
            }
            _add_events(stores, snapshot.label_at, _dimensions(ticket, categories), change)

        sessions = db.scalars(
            select(ChatSession).where(
                ChatSession.started_at >= cutoff, ChatSession.issue_node_id.is_not(None)
            )
        )
        for session in sessions.yield_per(2000):
            category = categories.get(session.issue_node_id) if session.issue_node_id else None
            dims = {
                "department_id": None,
                "priority": None,
                "channel": session.channel,
                "category_id": str(category) if category else None,
                "closure_code_id": None,
            }
            _add_events(
                stores,
                session.started_at,
                dims,
                {
                    "chat_sessions": 1,
                    "chat_self_solved": int(session.outcome == "self_solved"),
                    "chat_abandoned": int(session.outcome == "abandoned"),
                },
            )

        for model, aggregates in ((KpiSnapshotHourly, hourly), (KpiSnapshotDaily, daily)):
            db.add_all(model(tenant_id=tenant_id, **values) for values in aggregates.values())
        db.commit()
        return {"hourly_rows": len(hourly), "daily_rows": len(daily)}


def evaluate_alerts(tenant_id_raw: str) -> int:
    """Evaluate active KPI rules once per hour, queueing email and Slack deliveries."""
    tenant_id = uuid.UUID(tenant_id_raw)
    created = 0
    with _session(tenant_id) as db:
        now = datetime.now(UTC)
        if not db.execute(
            text(
                "SELECT pg_try_advisory_xact_lock(hashtext('apuris-kpi-alerts'), hashtext(:tenant_id))"
            ),
            {"tenant_id": str(tenant_id)},
        ).scalar_one():
            return 0
        period = now.replace(minute=0, second=0, microsecond=0)
        rules = list(db.scalars(select(AlertRule).where(AlertRule.is_active.is_(True))))
        tenant = db.get(Tenant, tenant_id)
        tenant_hours = db.scalar(select(BusinessHours).where(BusinessHours.department_id.is_(None)))
        timezone_name = tenant_hours.timezone if tenant_hours else "Asia/Kolkata"
        for rule in rules:
            days = max(1, min(90, int(rule.condition.get("days", 1))))
            range_start = bucket_key(now - timedelta(days=days), "day", timezone_name)
            range_end = next_bucket(bucket_key(now, "day", timezone_name), "day", timezone_name)
            rows = list(
                db.scalars(
                    select(KpiSnapshotDaily).where(
                        KpiSnapshotDaily.bucket_at >= range_start,
                        KpiSnapshotDaily.bucket_at < range_end,
                    )
                )
            )
            scope = rule.scope or {}
            rows = [
                row
                for row in rows
                if all(
                    row.dimensions.get(key) == (str(value) if value is not None else None)
                    for key, value in scope.items()
                    if key in DIMENSIONS
                )
            ]
            staff_query = (
                select(func.count(func.distinct(User.id)))
                .join(UserRole, UserRole.user_id == User.id)
                .join(Role, Role.id == UserRole.role_id)
                .where(User.is_active.is_(True), Role.name.in_(("agent", "lead")))
            )
            if scope.get("department_id"):
                staff_query = staff_query.where(User.department_id == scope["department_id"])
            active_agents = int(db.scalar(staff_query) or 0)
            value = metric_values(rows, active_agents).get(rule.kpi_code)
            if value is None:
                continue
            condition = rule.condition
            operator = condition.get("operator", "below")
            threshold = float(condition.get("value", 0))
            fires = float(value) < threshold if operator == "below" else float(value) > threshold
            if not fires:
                continue
            existing = db.execute(
                select(KpiAlert.id).where(KpiAlert.rule_id == rule.id, KpiAlert.period_at == period)
            ).first()
            if existing:
                continue
            message = (
                f"{rule.name}: {rule.kpi_code} is {value:g}, threshold {operator} {threshold:g}."
            )
            db.add(
                KpiAlert(
                    tenant_id=tenant_id,
                    rule_id=rule.id,
                    kpi_code=rule.kpi_code,
                    period_at=period,
                    value=float(value),
                    message=message,
                    notified_at=now,
                )
            )
            for channel in rule.channels:
                for recipient in rule.recipients:
                    if channel == "email" and "@" in recipient:
                        db.add(
                            NotificationOutbox(
                                tenant_id=tenant_id,
                                channel="email",
                                to=recipient,
                                template="kpi_alert",
                                payload={
                                    "tenant_name": tenant.name if tenant else "Apuris",
                                    "brand_color": "#4f46e5",
                                    "message": message,
                                },
                            )
                        )
                    elif channel == "slack" and recipient.startswith("https://hooks.slack.com/"):
                        db.add(
                            NotificationOutbox(
                                tenant_id=tenant_id,
                                channel="slack",
                                to=recipient,
                                template="kpi_alert",
                                payload={"message": message},
                            )
                        )
            created += 1
        db.commit()
    return created


def refresh_analytics(tenant_id_raw: str) -> dict[str, int]:
    """Refresh both grains, then evaluate rules against the committed daily rollup."""
    rows = refresh_rollups(tenant_id_raw)
    rows["alerts"] = evaluate_alerts(tenant_id_raw)
    return rows
