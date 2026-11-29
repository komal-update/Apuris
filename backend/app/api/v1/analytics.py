"""Tenant-scoped dashboard API. KPI/chart data is served from materialized rollups."""

import json
import math
import uuid
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, or_, select

from app.api.deps import DB, Staff, require_permission
from app.core.errors import AppError
from app.core.jobs import enqueue
from app.jobs.analytics import evaluate_alerts as evaluate_alerts_job
from app.models import (
    AlertRule,
    BusinessHours,
    ChatSession,
    ClosureCode,
    CsatResponse,
    Department,
    IssueNode,
    KpiAlert,
    KpiDefinition,
    KpiSnapshotDaily,
    KpiSnapshotHourly,
    Prediction,
    Role,
    SlaSnapshot,
    SlaTimer,
    Ticket,
    TicketEvent,
    User,
    UserRole,
)
from app.services.analytics import bucket_key, metric_values, next_bucket, percent_change

router = APIRouter(prefix="/analytics", tags=["analytics"])
Read = Annotated[Staff, Depends(require_permission("ticket:read"))]
Admin = Annotated[Staff, Depends(require_permission("onboarding:write"))]
DIMENSION_KEYS = {
    "department": "department_id",
    "priority": "priority",
    "channel": "channel",
    "category": "category_id",
    "closure_code": "closure_code_id",
}


class KpiValue(BaseModel):
    code: str
    name: str
    unit: str
    value: float | int | None
    previous: float | int | None
    change_percent: float | None
    sparkline: list[float | int | None] = Field(default_factory=list)


class KpiResponse(BaseModel):
    items: list[KpiValue]
    data_as_of: datetime | None
    grain: Literal["hour", "day"]


class KpiDefinitionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    code: str
    name: str
    unit: str
    description: str
    formula_notes: str


class SeriesPoint(BaseModel):
    at: datetime
    value: float | int | None
    secondary: float | int | None = None


class SeriesResponse(BaseModel):
    code: str
    points: list[SeriesPoint]


class BreakdownItem(BaseModel):
    key: str | None
    label: str
    value: float | int | None


class BreakdownResponse(BaseModel):
    code: str
    dimension: str
    items: list[BreakdownItem]


class HeatmapCell(BaseModel):
    row: str
    column: str
    row_label: str = ""
    column_label: str = ""
    value: float | int | None


class HeatmapResponse(BaseModel):
    code: str
    row_dimension: str
    column_dimension: str
    cells: list[HeatmapCell]


class TicketListItem(BaseModel):
    id: uuid.UUID
    display_id: str
    subject: str
    status: str
    priority: str
    channel: str
    created_at: datetime


class TicketListResponse(BaseModel):
    items: list[TicketListItem]


class AlertRuleIn(BaseModel):
    kpi_code: str
    name: str = Field(min_length=2, max_length=120)
    scope: dict[str, Any] = Field(default_factory=dict)
    condition: dict[str, Any]
    channels: list[Literal["email", "slack"]] = Field(default_factory=list)
    recipients: list[str] = Field(default_factory=list, max_length=20)
    is_active: bool = True


class AlertRuleOut(AlertRuleIn):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID


class AlertOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    rule_id: uuid.UUID
    kpi_code: str
    period_at: datetime
    value: float
    message: str
    at: datetime


def _range(
    from_: datetime | None, to: datetime | None
) -> tuple[datetime, datetime, datetime, datetime]:
    end = to or datetime.now(UTC)
    start = from_ or end - timedelta(days=30)
    if start >= end:
        raise AppError(
            "The start of the reporting range must be before its end.", code="invalid_date_range"
        )
    span = end - start
    return start, end, start - span, start


def _scope_department(staff: Staff, requested: uuid.UUID | None) -> uuid.UUID | None:
    if staff.sees_all_departments:
        return requested
    if staff.user.department_id is None:
        raise AppError(
            "Your account has no department scope.", code="analytics_scope_denied", status_code=403
        )
    if requested is not None and requested != staff.user.department_id:
        raise AppError(
            "Analytics are limited to your department.",
            code="analytics_scope_denied",
            status_code=403,
        )
    return staff.user.department_id


def _validate_alert_rule(body: AlertRuleIn) -> None:
    operator = body.condition.get("operator")
    value = body.condition.get("value")
    days = body.condition.get("days", 1)
    if (
        operator not in ("below", "above")
        or isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(float(value))
        or isinstance(days, bool)
        or not isinstance(days, int)
        or not 1 <= days <= 90
    ):
        raise AppError(
            "Choose a below/above condition, a numeric threshold, and 1-90 days.",
            code="invalid_alert_condition",
        )
    if not body.channels:
        raise AppError("Choose at least one delivery channel.", code="alert_channel_required")
    for key, selected in body.scope.items():
        if key not in DIMENSION_KEYS.values():
            raise AppError("Choose a supported dashboard scope.", code="invalid_alert_scope")
        if key in ("department_id", "category_id", "closure_code_id"):
            try:
                uuid.UUID(str(selected))
            except (ValueError, TypeError, AttributeError) as exc:
                raise AppError(
                    "Choose a valid dashboard scope.", code="invalid_alert_scope"
                ) from exc
        elif key == "priority" and selected not in ("P1", "P2", "P3", "P4"):
            raise AppError("Choose a valid priority scope.", code="invalid_alert_scope")
        elif key == "channel" and selected not in ("portal", "email", "chat", "api"):
            raise AppError("Choose a valid channel scope.", code="invalid_alert_scope")

    if "email" in body.channels and not any(
        "@" in recipient and not any(char.isspace() for char in recipient)
        for recipient in body.recipients
    ):
        raise AppError("Add an email recipient for email alerts.", code="alert_email_required")
    if "slack" in body.channels and not any(
        (parsed := urlparse(recipient)).scheme == "https"
        and parsed.netloc == "hooks.slack.com"
        and parsed.path.startswith("/services/")
        for recipient in body.recipients
    ):
        raise AppError(
            "Add a Slack incoming webhook URL to the recipients.", code="slack_webhook_required"
        )


async def _rows(
    db: DB,
    staff: Staff,
    start: datetime,
    end: datetime,
    grain: str,
    department_id: uuid.UUID | None = None,
    priority: str | None = None,
    channel: str | None = None,
    category_id: uuid.UUID | None = None,
    closure_code_id: uuid.UUID | None = None,
) -> list[Any]:
    department_id = _scope_department(staff, department_id)
    model = KpiSnapshotHourly if grain == "hour" else KpiSnapshotDaily
    query = select(model).where(model.bucket_at >= start, model.bucket_at < end)
    filters = {
        "department_id": str(department_id) if department_id else None,
        "priority": priority,
        "channel": channel,
        "category_id": str(category_id) if category_id else None,
        "closure_code_id": str(closure_code_id) if closure_code_id else None,
    }
    for key, value in filters.items():
        if value is not None:
            query = query.where(model.dimensions[key].astext == value)
    return list((await db.scalars(query)).all())


def _filtered_rollup_query(
    model: Any,
    start: datetime | None,
    end: datetime,
    department_id: uuid.UUID | None,
    priority: str | None,
    channel: str | None,
    category_id: uuid.UUID | None,
    closure_code_id: uuid.UUID | None,
) -> Any:
    query = select(model).where(model.bucket_at < end)
    if start is not None:
        query = query.where(model.bucket_at >= start)
    filters = {
        "department_id": str(department_id) if department_id else None,
        "priority": priority,
        "channel": channel,
        "category_id": str(category_id) if category_id else None,
        "closure_code_id": str(closure_code_id) if closure_code_id else None,
    }
    for key, value in filters.items():
        if value is not None:
            query = query.where(model.dimensions[key].astext == value)
    return query


async def _active_agents(db: DB, department_id: uuid.UUID | None) -> int:
    query = (
        select(func.count(func.distinct(User.id)))
        .join(UserRole, UserRole.user_id == User.id)
        .join(Role, Role.id == UserRole.role_id)
        .where(User.is_active.is_(True), Role.name.in_(("agent", "lead")))
    )
    if department_id:
        query = query.where(User.department_id == department_id)
    return int(await db.scalar(query) or 0)


async def _tenant_timezone(db: DB) -> str:
    hours = await db.scalar(select(BusinessHours).where(BusinessHours.department_id.is_(None)))
    return hours.timezone if hours else "Asia/Kolkata"


async def _backlog_at(
    db: DB,
    end: datetime,
    department_id: uuid.UUID | None,
    priority: str | None,
    channel: str | None,
    category_id: uuid.UUID | None,
    closure_code_id: uuid.UUID | None,
) -> int:
    query = _filtered_rollup_query(
        KpiSnapshotDaily,
        None,
        end,
        department_id,
        priority,
        channel,
        category_id,
        closure_code_id,
    ).with_only_columns(func.coalesce(func.sum(KpiSnapshotDaily.backlog_delta), 0))
    return int(await db.scalar(query) or 0)


@router.get("/kpis", response_model=KpiResponse)
async def kpis(
    db: DB,
    staff: Read,
    from_: datetime | None = Query(default=None, alias="from"),
    to: datetime | None = None,
    grain: Literal["hour", "day"] = "day",
    department_id: uuid.UUID | None = None,
    priority: str | None = None,
    channel: str | None = None,
    category_id: uuid.UUID | None = None,
    closure_code_id: uuid.UUID | None = None,
) -> KpiResponse:
    start, end, previous_start, previous_end = _range(from_, to)
    timezone = await _tenant_timezone(db)
    scoped_department = _scope_department(staff, department_id)
    current_rows = await _rows(
        db,
        staff,
        start,
        end,
        grain,
        scoped_department,
        priority,
        channel,
        category_id,
        closure_code_id,
    )
    previous_rows = await _rows(
        db,
        staff,
        previous_start,
        previous_end,
        grain,
        scoped_department,
        priority,
        channel,
        category_id,
        closure_code_id,
    )
    agents = await _active_agents(db, scoped_department)
    definitions = list((await db.scalars(select(KpiDefinition).order_by(KpiDefinition.code))).all())
    spark_start = bucket_key(max(start, end - timedelta(days=7)), "day", timezone)
    history_rows = await _rows(
        db,
        staff,
        spark_start,
        end,
        "day",
        scoped_department,
        priority,
        channel,
        category_id,
        closure_code_id,
    )
    spark_by_code: dict[str, list[float | int | None]] = {
        definition.code: [] for definition in definitions
    }
    history_by_bucket: dict[datetime, list[Any]] = defaultdict(list)
    for row in history_rows:
        history_by_bucket[row.bucket_at].append(row)
    keys = sorted(history_by_bucket)
    spark_backlog = await _backlog_at(
        db,
        spark_start,
        scoped_department,
        priority,
        channel,
        category_id,
        closure_code_id,
    )
    for key in keys:
        bucket_rows = history_by_bucket[key]
        spark_backlog += sum(row.backlog_delta for row in bucket_rows)
        values = metric_values(bucket_rows, agents)
        values["backlog"] = spark_backlog
        for code in spark_by_code:
            spark_by_code[code].append(values.get(code))
    current_values = metric_values(current_rows, agents)
    previous_values = metric_values(previous_rows, agents)
    # Backlog is a cumulative stock, so include all rollup deltas through each boundary.
    current_values["backlog"] = await _backlog_at(
        db, end, scoped_department, priority, channel, category_id, closure_code_id
    )
    previous_values["backlog"] = await _backlog_at(
        db, previous_end, scoped_department, priority, channel, category_id, closure_code_id
    )
    items = []
    for definition in definitions:
        value = current_values.get(definition.code)
        previous = previous_values.get(definition.code)
        items.append(
            KpiValue(
                code=definition.code,
                name=definition.name,
                unit=definition.unit,
                value=value,
                previous=previous,
                change_percent=percent_change(value, previous),
                sparkline=spark_by_code.get(definition.code, []),
            )
        )
    as_of = max((row.updated_at for row in current_rows), default=None)
    return KpiResponse(items=items, data_as_of=as_of, grain=grain)


@router.get("/definitions", response_model=list[KpiDefinitionOut])
async def kpi_definitions(db: DB, staff: Read) -> list[KpiDefinitionOut]:
    rows = await db.scalars(select(KpiDefinition).order_by(KpiDefinition.name))
    return [KpiDefinitionOut.model_validate(row) for row in rows]


@router.get("/series", response_model=SeriesResponse)
async def series(
    db: DB,
    staff: Read,
    code: str,
    from_: datetime | None = Query(default=None, alias="from"),
    to: datetime | None = None,
    grain: Literal["hour", "day"] = "day",
    department_id: uuid.UUID | None = None,
    priority: str | None = None,
    channel: str | None = None,
    category_id: uuid.UUID | None = None,
    closure_code_id: uuid.UUID | None = None,
) -> SeriesResponse:
    start, end, _, _ = _range(from_, to)
    timezone = await _tenant_timezone(db)
    rows = await _rows(
        db, staff, start, end, grain, department_id, priority, channel, category_id, closure_code_id
    )
    by_bucket: dict[datetime, list[Any]] = defaultdict(list)
    for row in rows:
        by_bucket[row.bucket_at].append(row)
    agents = await _active_agents(db, _scope_department(staff, department_id))
    first_bucket = bucket_key(start, grain, timezone)
    running = 0
    if code == "backlog":
        running = await _backlog_at(
            db,
            first_bucket,
            _scope_department(staff, department_id),
            priority,
            channel,
            category_id,
            closure_code_id,
        )
    points = []
    cursor = first_bucket
    while cursor < end:
        values = metric_values(by_bucket.get(cursor, []), agents)
        value = values.get(code)
        if code == "backlog":
            running += sum(row.backlog_delta for row in by_bucket.get(cursor, []))
            value = running
        points.append(SeriesPoint(at=cursor, value=value))
        cursor = next_bucket(cursor, grain, timezone)
    return SeriesResponse(code=code, points=points)


@router.get("/breakdown", response_model=BreakdownResponse)
async def breakdown(
    db: DB,
    staff: Read,
    code: str,
    dimension: Literal["department", "priority", "channel", "category", "closure_code"],
    from_: datetime | None = Query(default=None, alias="from"),
    to: datetime | None = None,
    grain: Literal["hour", "day"] = "day",
    department_id: uuid.UUID | None = None,
    priority: str | None = None,
    channel: str | None = None,
    category_id: uuid.UUID | None = None,
    closure_code_id: uuid.UUID | None = None,
) -> BreakdownResponse:
    start, end, _, _ = _range(from_, to)
    rows = await _rows(
        db, staff, start, end, grain, department_id, priority, channel, category_id, closure_code_id
    )
    key = DIMENSION_KEYS[dimension]
    groups: dict[str | None, list[Any]] = defaultdict(list)
    for row in rows:
        groups[row.dimensions.get(key)].append(row)
    active = await _active_agents(db, _scope_department(staff, department_id))
    labels: dict[str, str] = {}
    if dimension == "department":
        labels = {str(row.id): row.name for row in (await db.scalars(select(Department))).all()}
    elif dimension == "category":
        labels = {
            str(row.id): row.title
            for row in (await db.scalars(select(IssueNode).where(IssueNode.depth == 1))).all()
        }
    elif dimension == "closure_code":
        labels = {str(row.id): row.name for row in (await db.scalars(select(ClosureCode))).all()}
    items = [
        BreakdownItem(
            key=value,
            label=labels.get(value or "", value or "Unspecified"),
            value=metric_values(group, active).get(code),
        )
        for value, group in groups.items()
    ]
    items.sort(key=lambda item: float(item.value or 0), reverse=True)
    return BreakdownResponse(code=code, dimension=dimension, items=items)


@router.get("/heatmap", response_model=HeatmapResponse)
async def heatmap(
    db: DB,
    staff: Read,
    code: str,
    row_dimension: Literal["weekday", "hour", "priority", "closure_code"],
    column_dimension: Literal["weekday", "hour", "priority", "closure_code"],
    from_: datetime | None = Query(default=None, alias="from"),
    to: datetime | None = None,
    department_id: uuid.UUID | None = None,
    priority: str | None = None,
    channel: str | None = None,
    category_id: uuid.UUID | None = None,
    closure_code_id: uuid.UUID | None = None,
) -> HeatmapResponse:
    start, end, _, _ = _range(from_, to)
    rows = await _rows(
        db, staff, start, end, "day", department_id, priority, channel, category_id, closure_code_id
    )
    agents = await _active_agents(db, _scope_department(staff, department_id))
    groups: dict[tuple[str, str], list[Any]] = defaultdict(list)
    for row in rows:
        first = row.dimensions.get(row_dimension)
        second = row.dimensions.get(column_dimension)
        if first is not None and second is not None:
            groups[(str(first), str(second))].append(row)
    cells = [
        HeatmapCell(row=first, column=second, value=metric_values(group, agents).get(code))
        for (first, second), group in groups.items()
    ]
    closure_labels = {
        str(row.id): row.name for row in (await db.scalars(select(ClosureCode))).all()
    }
    weekday_labels = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
    hour_labels = {str(hour): f"{hour:02d}:00" for hour in range(24)}
    for cell in cells:
        cell.row_label = (
            weekday_labels[int(cell.row)]
            if row_dimension == "weekday"
            else (
                hour_labels.get(cell.row, cell.row)
                if row_dimension == "hour"
                else (
                    closure_labels.get(cell.row, cell.row)
                    if row_dimension == "closure_code"
                    else cell.row
                )
            )
        )
        cell.column_label = (
            weekday_labels[int(cell.column)]
            if column_dimension == "weekday"
            else (
                hour_labels.get(cell.column, cell.column)
                if column_dimension == "hour"
                else (
                    closure_labels.get(cell.column, cell.column)
                    if column_dimension == "closure_code"
                    else cell.column
                )
            )
        )
    return HeatmapResponse(
        code=code, row_dimension=row_dimension, column_dimension=column_dimension, cells=cells
    )


@router.get("/decomposition", response_model=BreakdownResponse)
async def decomposition(
    db: DB,
    staff: Read,
    code: str,
    path: str = "[]",
    from_: datetime | None = Query(default=None, alias="from"),
    to: datetime | None = None,
    grain: Literal["hour", "day"] = "day",
    department_id: uuid.UUID | None = None,
    priority: str | None = None,
    channel: str | None = None,
    category_id: uuid.UUID | None = None,
    closure_code_id: uuid.UUID | None = None,
) -> BreakdownResponse:
    try:
        selection: dict[str, str] = json.loads(path)
        if not isinstance(selection, dict):
            raise ValueError
    except ValueError as exc:
        raise AppError("Path must be a JSON object.", code="invalid_decomposition_path") from exc
    levels = ["category", "department", "priority", "closure_code"]
    current = next((item for item in levels if item not in selection), levels[-1])
    start, end, _, _ = _range(from_, to)
    rows = await _rows(
        db, staff, start, end, grain, department_id, priority, channel, category_id, closure_code_id
    )
    for level, value in selection.items():
        if level not in DIMENSION_KEYS:
            raise AppError("Unsupported decomposition level.", code="invalid_decomposition_path")
        rows = [row for row in rows if row.dimensions.get(DIMENSION_KEYS[level]) == value]
    key = DIMENSION_KEYS[current]
    groups: dict[str | None, list[Any]] = defaultdict(list)
    for row in rows:
        groups[row.dimensions.get(key)].append(row)
    active = await _active_agents(db, _scope_department(staff, department_id))
    if all(level in selection for level in levels):
        return BreakdownResponse(code=code, dimension="closure_code", items=[])
    labels: dict[str, str] = {}
    if current == "department":
        labels = {str(row.id): row.name for row in (await db.scalars(select(Department))).all()}
    elif current == "category":
        labels = {
            str(row.id): row.title
            for row in (await db.scalars(select(IssueNode).where(IssueNode.depth == 1))).all()
        }
    elif current == "closure_code":
        labels = {str(row.id): row.name for row in (await db.scalars(select(ClosureCode))).all()}
    items = [
        BreakdownItem(
            key=value,
            label=labels.get(value or "", value or "Unspecified"),
            value=metric_values(group, active).get(code),
        )
        for value, group in groups.items()
    ]
    items.sort(key=lambda item: float(item.value or 0), reverse=True)
    return BreakdownResponse(code=code, dimension=current, items=items)


@router.get("/tickets", response_model=TicketListResponse)
async def drillthrough_tickets(
    db: DB,
    staff: Read,
    from_: datetime | None = Query(default=None, alias="from"),
    to: datetime | None = None,
    department_id: uuid.UUID | None = None,
    priority: str | None = None,
    channel: str | None = None,
    category_id: uuid.UUID | None = None,
    closure_code_id: uuid.UUID | None = None,
    code: str | None = None,
    weekday: int | None = Query(default=None, ge=0, le=6),
    hour: int | None = Query(default=None, ge=0, le=23),
    limit: int = Query(default=100, ge=1, le=500),
) -> TicketListResponse:
    start, end, _, _ = _range(from_, to)
    scoped = _scope_department(staff, department_id)
    query = select(Ticket)
    if code == "backlog":
        query = query.where(Ticket.created_at < end, Ticket.status.not_in(("resolved", "closed")))
    elif code in (
        "sla_breaches",
        "first_reply_sla_met",
        "resolution_sla_met",
        "first_reply_median",
        "first_reply_p90",
        "resolution_median",
        "resolution_p90",
        "csat_average",
        "csat_response_rate",
        "reopened",
        "ai_routing_accuracy",
        "triage_rate",
        "tickets_per_agent",
        "chat_deflection_rate",
        "chats_abandoned",
    ):
        pass
    else:
        query = query.where(Ticket.created_at >= start, Ticket.created_at < end)
    if code in ("sla_breaches", "first_reply_sla_met", "resolution_sla_met"):
        query = (
            query.join(SlaSnapshot, SlaSnapshot.ticket_id == Ticket.id)
            .join(SlaTimer, SlaTimer.id == SlaSnapshot.timer_id)
            .where(SlaSnapshot.label_at >= start, SlaSnapshot.label_at < end)
        )
        if code == "sla_breaches":
            query = query.where(SlaSnapshot.breached.is_(True))
        else:
            query = query.where(SlaSnapshot.breached.is_(False))
            query = query.where(
                SlaTimer.kind
                == ("first_response" if code == "first_reply_sla_met" else "resolution")
            )
    if code in ("csat_average", "csat_response_rate"):
        query = query.join(CsatResponse, CsatResponse.ticket_id == Ticket.id).where(
            CsatResponse.at >= start, CsatResponse.at < end
        )
    if code in (
        "first_reply_median",
        "first_reply_p90",
        "resolution_median",
        "resolution_p90",
    ):
        kind = "first_response" if code.startswith("first_reply") else "resolution"
        query = query.join(SlaTimer, SlaTimer.ticket_id == Ticket.id).where(
            SlaTimer.kind == kind,
            SlaTimer.met_at >= start,
            SlaTimer.met_at < end,
        )
    if code == "reopened":
        query = query.join(TicketEvent, TicketEvent.ticket_id == Ticket.id).where(
            TicketEvent.type == "status",
            TicketEvent.from_value.in_(("resolved", "closed")),
            TicketEvent.to_value.not_in(("resolved", "closed")),
            TicketEvent.at >= start,
            TicketEvent.at < end,
        )
    if code == "tickets_per_agent":
        query = query.join(TicketEvent, TicketEvent.ticket_id == Ticket.id).where(
            TicketEvent.type == "assigned",
            TicketEvent.at >= start,
            TicketEvent.at < end,
        )
    if code == "ai_routing_accuracy":
        query = query.join(Prediction, Prediction.ticket_id == Ticket.id).where(
            Prediction.task == "department"
        )
        rerouted_after_prediction = (
            select(TicketEvent.id)
            .where(
                TicketEvent.ticket_id == Ticket.id,
                TicketEvent.type == "routed",
                TicketEvent.actor_type == "user",
                TicketEvent.at >= Prediction.at,
            )
            .exists()
        )
        query = query.where(~rerouted_after_prediction)
    if code == "triage_rate":
        query = query.outerjoin(Department, Department.id == Ticket.department_id).where(
            or_(Ticket.routed_by == "model_low_confidence", Department.name == "Triage")
        )
    if code in ("chat_deflection_rate", "chats_abandoned"):
        query = query.join(ChatSession, ChatSession.ticket_id == Ticket.id).where(
            ChatSession.started_at >= start,
            ChatSession.started_at < end,
        )
    if scoped:
        query = query.where(Ticket.department_id == scoped)
    if priority:
        query = query.where(Ticket.priority == priority)
    if channel:
        query = query.where(Ticket.channel == channel)
    if category_id:
        issue_nodes = (await db.execute(select(IssueNode.id, IssueNode.parent_id))).tuples().all()
        parents: dict[uuid.UUID, uuid.UUID | None] = dict(issue_nodes)

        def root(node_id: uuid.UUID) -> uuid.UUID:
            seen: set[uuid.UUID] = set()
            while node_id not in seen:
                parent = parents.get(node_id)
                if parent is None:
                    break
                seen.add(node_id)
                node_id = parent
            return node_id

        selected_root = root(category_id) if category_id in parents else category_id
        descendants = [node_id for node_id in parents if root(node_id) == selected_root]
        query = query.where(Ticket.issue_node_id.in_(descendants or [category_id]))
    if closure_code_id:
        query = query.where(Ticket.closure_code_id == closure_code_id)
    if weekday is not None or hour is not None:
        timezone = await _tenant_timezone(db)
        local_time = func.timezone(timezone, Ticket.created_at)
        if weekday is not None:
            query = query.where(func.extract("isodow", local_time) == weekday + 1)
        if hour is not None:
            query = query.where(func.extract("hour", local_time) == hour)
    rows = list(
        (await db.scalars(query.distinct().order_by(Ticket.created_at.desc()).limit(limit))).all()
    )
    return TicketListResponse(
        items=[
            TicketListItem(
                id=row.id,
                display_id=row.display_id,
                subject=row.subject,
                status=row.status,
                priority=row.priority,
                channel=row.channel,
                created_at=row.created_at,
            )
            for row in rows
        ]
    )


@router.get("/alert-rules", response_model=list[AlertRuleOut])
async def list_alert_rules(db: DB, staff: Read) -> list[AlertRuleOut]:
    query = select(AlertRule).where(AlertRule.tenant_id == staff.tenant.id)
    if not staff.sees_all_departments:
        department_id = _scope_department(staff, None)
        query = query.where(
            AlertRule.scope["department_id"].astext.is_(None)
            | (AlertRule.scope["department_id"].astext == str(department_id))
        )
    rows = await db.scalars(query.order_by(AlertRule.name))
    return [AlertRuleOut.model_validate(row) for row in rows]


@router.post("/alert-rules", response_model=AlertRuleOut, status_code=status.HTTP_201_CREATED)
async def create_alert_rule(body: AlertRuleIn, db: DB, staff: Admin) -> AlertRuleOut:
    definition = (
        await db.execute(select(KpiDefinition).where(KpiDefinition.code == body.kpi_code))
    ).scalar_one_or_none()
    if definition is None:
        raise AppError("Choose a known KPI.", code="invalid_kpi_code")
    _validate_alert_rule(body)
    row = AlertRule(tenant_id=staff.tenant.id, **body.model_dump())
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return AlertRuleOut.model_validate(row)


@router.put("/alert-rules/{rule_id}", response_model=AlertRuleOut)
async def update_alert_rule(
    rule_id: uuid.UUID, body: AlertRuleIn, db: DB, staff: Admin
) -> AlertRuleOut:
    row = await db.get(AlertRule, rule_id)
    if row is None or row.tenant_id != staff.tenant.id:
        raise AppError("Alert rule not found.", code="alert_rule_not_found", status_code=404)
    definition = await db.scalar(
        select(KpiDefinition.id).where(KpiDefinition.code == body.kpi_code)
    )
    if definition is None:
        raise AppError("Choose a known KPI.", code="invalid_kpi_code")
    _validate_alert_rule(body)
    for key, value in body.model_dump(exclude={"is_active"}).items():
        setattr(row, key, value)
    row.is_active = body.is_active
    await db.commit()
    await db.refresh(row)
    return AlertRuleOut.model_validate(row)


@router.delete("/alert-rules/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_alert_rule(rule_id: uuid.UUID, db: DB, staff: Admin) -> None:
    row = await db.get(AlertRule, rule_id)
    if row is None or row.tenant_id != staff.tenant.id:
        raise AppError("Alert rule not found.", code="alert_rule_not_found", status_code=404)
    await db.delete(row)
    await db.commit()


@router.get("/alerts", response_model=list[AlertOut])
async def list_alerts(db: DB, staff: Read) -> list[AlertOut]:
    query = (
        select(KpiAlert)
        .join(AlertRule, AlertRule.id == KpiAlert.rule_id)
        .where(KpiAlert.tenant_id == staff.tenant.id)
    )
    if not staff.sees_all_departments:
        department_id = _scope_department(staff, None)
        query = query.where(
            AlertRule.scope["department_id"].astext.is_(None)
            | (AlertRule.scope["department_id"].astext == str(department_id))
        )
    rows = await db.scalars(query.order_by(KpiAlert.at.desc()).limit(100))
    return [AlertOut.model_validate(row) for row in rows]


@router.post("/alerts/evaluate", status_code=202)
async def evaluate_alerts_now(db: DB, staff: Admin) -> dict[str, str]:
    await db.commit()
    # The worker reads durable rollups and writes alert/outbox rows asynchronously.
    await enqueue(evaluate_alerts_job, str(staff.tenant.id))
    return {"status": "scheduled", "tenant_id": str(staff.tenant.id)}
