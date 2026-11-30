"""SLA deadline calculation, lifecycle transitions, breach detection and scoring."""

import io
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import joblib  # type: ignore[import-untyped]
from apuris_ml.sla import (
    RISK_FEATURES,
    add_business_minutes,
    baseline_risk_score,
    business_minutes_between,
    holiday_dates,
)
from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    AgentPresence,
    BusinessHours,
    Customer,
    Department,
    DomainEvent,
    EscalationRule,
    MLModel,
    ModelVersion,
    Role,
    SlaEscalation,
    SlaPolicy,
    SlaRisk,
    SlaSnapshot,
    SlaTimer,
    Ticket,
    User,
    UserRole,
)

RISK_MODEL_CACHE: dict[uuid.UUID, Any] = {}


def utcnow() -> datetime:
    return datetime.now(UTC)


async def _hours(db: AsyncSession, ticket: Ticket) -> BusinessHours | None:
    department = await db.get(Department, ticket.department_id) if ticket.department_id else None
    if department is not None:
        row = (
            await db.execute(
                select(BusinessHours).where(BusinessHours.department_id == department.id)
            )
        ).scalar_one_or_none()
        if row is not None:
            return row
    return (
        await db.execute(
            select(BusinessHours).where(
                BusinessHours.tenant_id == ticket.tenant_id,
                BusinessHours.department_id.is_(None),
            )
        )
    ).scalar_one_or_none()


async def deadline(db: AsyncSession, ticket: Ticket, start: datetime, minutes: int) -> datetime:
    policy = await db.get(SlaPolicy, ticket.sla_policy_id) if ticket.sla_policy_id else None
    hours = await _hours(db, ticket)
    if policy is None or not policy.business_hours_only or hours is None:
        return start + timedelta(minutes=minutes)
    return add_business_minutes(
        start,
        minutes,
        timezone=hours.timezone,
        weekly_schedule=hours.weekly_schedule,
        holidays=holiday_dates(hours.holidays),
    )


async def remaining_business_minutes(
    db: AsyncSession, ticket: Ticket, timer: SlaTimer, at: datetime | None = None
) -> int:
    current = at or utcnow()
    if timer.paused_at is not None:
        return max(0, timer.remaining_minutes or 0)
    hours = await _hours(db, ticket)
    policy = await db.get(SlaPolicy, ticket.sla_policy_id) if ticket.sla_policy_id else None
    if policy is None or not policy.business_hours_only or hours is None:
        return max(0, int((timer.due_at - current).total_seconds() // 60))
    return business_minutes_between(
        current,
        timer.due_at,
        timezone=hours.timezone,
        weekly_schedule=hours.weekly_schedule,
        holidays=holiday_dates(hours.holidays),
    )


async def elapsed_business_minutes(
    db: AsyncSession, ticket: Ticket, start: datetime, end: datetime
) -> int:
    policy = await db.get(SlaPolicy, ticket.sla_policy_id) if ticket.sla_policy_id else None
    hours = await _hours(db, ticket)
    if policy is None or not policy.business_hours_only or hours is None:
        return max(0, int((end - start).total_seconds() // 60))
    return business_minutes_between(
        start,
        end,
        timezone=hours.timezone,
        weekly_schedule=hours.weekly_schedule,
        holidays=holiday_dates(hours.holidays),
    )


async def targets(db: AsyncSession, ticket: Ticket) -> dict[str, int]:
    policy = (
        await db.execute(select(SlaPolicy).where(SlaPolicy.priority == ticket.priority))
    ).scalar_one_or_none()
    ticket.sla_policy_id = policy.id if policy else None
    if policy is None:
        return {}
    return {"first_response": policy.first_response_mins, "resolution": policy.resolution_mins}


async def create_timers(db: AsyncSession, ticket: Ticket) -> SlaTimer | None:
    limits = await targets(db, ticket)
    first: SlaTimer | None = None
    for kind, minutes in limits.items():
        timer = SlaTimer(
            tenant_id=ticket.tenant_id,
            ticket_id=ticket.id,
            kind=kind,
            due_at=await deadline(db, ticket, ticket.created_at, minutes),
            remaining_minutes=minutes,
        )
        db.add(timer)
        await db.flush()
        await _record_snapshot(db, ticket, timer, ticket.created_at)
        if kind == "first_response":
            first = timer
    await db.flush()
    return first


async def recompute_timers(db: AsyncSession, ticket: Ticket) -> None:
    limits = await targets(db, ticket)
    timers = list(
        (
            await db.scalars(
                select(SlaTimer).where(SlaTimer.ticket_id == ticket.id).with_for_update()
            )
        ).all()
    )
    at = utcnow()
    for timer in timers:
        if timer.met_at is not None or timer.kind not in limits:
            continue
        minutes = limits[timer.kind]
        timer.remaining_minutes = minutes
        if timer.paused_at is None:
            timer.due_at = await deadline(db, ticket, at, minutes)
        timer.breached = False


async def set_waiting(db: AsyncSession, ticket: Ticket, waiting: bool, at: datetime) -> None:
    timers = list(
        (
            await db.scalars(
                select(SlaTimer)
                .where(SlaTimer.ticket_id == ticket.id, SlaTimer.met_at.is_(None))
                .with_for_update()
            )
        ).all()
    )
    hours = await _hours(db, ticket)
    policy = await db.get(SlaPolicy, ticket.sla_policy_id) if ticket.sla_policy_id else None
    for timer in timers:
        if waiting and timer.paused_at is None:
            if hours is not None and policy and policy.business_hours_only:
                timer.remaining_minutes = business_minutes_between(
                    at,
                    timer.due_at,
                    timezone=hours.timezone,
                    weekly_schedule=hours.weekly_schedule,
                    holidays=holiday_dates(hours.holidays),
                )
            else:
                timer.remaining_minutes = max(0, int((timer.due_at - at).total_seconds() // 60))
            timer.paused_at = at
        elif not waiting and timer.paused_at is not None:
            paused = max(0, int((at - timer.paused_at).total_seconds() // 60))
            timer.paused_minutes += paused
            remaining = max(0, timer.remaining_minutes or 0)
            timer.due_at = await deadline(db, ticket, at, remaining)
            timer.paused_at = None


async def stop(db: AsyncSession, ticket: Ticket, kind: str, at: datetime) -> None:
    timer = (
        await db.execute(
            select(SlaTimer)
            .where(SlaTimer.ticket_id == ticket.id, SlaTimer.kind == kind)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if timer is None or timer.met_at is not None:
        return
    if timer.due_at <= at and timer.paused_at is None:
        timer.breached = True
    timer.met_at = at
    await db.execute(
        update(SlaSnapshot)
        .where(
            SlaSnapshot.timer_id == timer.id,
            SlaSnapshot.cycle == timer.cycle,
            SlaSnapshot.breached.is_(None),
        )
        .values(breached=timer.breached, label_at=at)
    )


async def breached(db: AsyncSession, tenant_id: uuid.UUID, at: datetime | None = None) -> int:
    """Mark due running timers; the transaction advisory lock makes workers exclusive."""
    now = at or utcnow()
    lock = await db.execute(text("SELECT pg_try_advisory_xact_lock(hashtext('apuris-sla-breach'))"))
    if not lock.scalar_one():
        return 0
    rows = await db.execute(
        select(SlaTimer, Ticket)
        .join(Ticket, Ticket.id == SlaTimer.ticket_id)
        .where(
            SlaTimer.tenant_id == tenant_id,
            SlaTimer.breached.is_(False),
            SlaTimer.met_at.is_(None),
            SlaTimer.paused_at.is_(None),
            SlaTimer.due_at <= now,
            Ticket.status.not_in(("resolved", "closed")),
        )
        .with_for_update(skip_locked=True)
    )
    count = 0
    for timer, ticket in rows:
        timer.breached = True
        await db.execute(
            update(SlaSnapshot)
            .where(
                SlaSnapshot.timer_id == timer.id,
                SlaSnapshot.cycle == timer.cycle,
                SlaSnapshot.breached.is_(None),
            )
            .values(breached=True, label_at=now)
        )
        db.add(
            DomainEvent(
                tenant_id=tenant_id,
                type="sla.breached",
                payload={
                    "ticket_id": str(ticket.id),
                    "timer_id": str(timer.id),
                    "kind": timer.kind,
                },
            )
        )
        count += 1
    await db.flush()
    return count


async def risk_features(
    db: AsyncSession, ticket: Ticket, timer: SlaTimer, now: datetime
) -> dict[str, float]:
    remaining = max(0.0, (timer.due_at - now).total_seconds() / 60)
    allocated = max(1.0, float(timer.remaining_minutes or 1))
    used = max(0.0, min(1.0, 1.0 - remaining / allocated))
    features = {
        "priority": float({"P4": 0, "P3": 1, "P2": 2, "P1": 3}.get(ticket.priority, 1)),
        "minutes_remaining": remaining,
        "fraction_used": used,
        "routing_confidence": float(ticket.routing_confidence or 0.0),
        "reopens": float(int(ticket.source_payload.get("reopen_count", 0))),
        "department_load": 0.0,
        "online_agent_load": 0.0,
        "department_breach_rate_7d": 0.0,
        "hour": float(now.hour),
        "weekday": float(now.weekday()),
        "text_length": float(len(ticket.subject) + len(ticket.description)),
        "sentiment": 0.0,
        "customer_tier": 0.0,
        "channel": float({"portal": 0, "email": 1, "chat": 2, "api": 3}.get(ticket.channel, 0)),
        "issue_node": 0.0,
        "department": float(ticket.department_id.int % 10000 if ticket.department_id else 0),
    }
    active_status = ("submitted", "with_team", "in_progress", "waiting_on_customer")
    if ticket.department_id:
        features["department_load"] = float(
            await db.scalar(
                select(func.count(Ticket.id)).where(
                    Ticket.department_id == ticket.department_id,
                    Ticket.status.in_(active_status),
                    Ticket.created_at <= now,
                )
            )
            or 0
        )
        presence = (
            await db.execute(
                select(
                    func.count(AgentPresence.id), func.coalesce(func.sum(AgentPresence.capacity), 0)
                )
                .join(User, User.id == AgentPresence.user_id)
                .where(User.department_id == ticket.department_id, AgentPresence.status == "online")
            )
        ).one()
        assigned = await db.scalar(
            select(func.count(Ticket.id)).where(
                Ticket.department_id == ticket.department_id,
                Ticket.assignee_id.is_not(None),
                Ticket.status.in_(active_status),
                Ticket.created_at <= now,
            )
        )
        features["online_agent_load"] = float(assigned or 0) / max(1, int(presence[1] or 0))
        recent_timers = await db.execute(
            select(
                func.count(SlaTimer.id), func.count(SlaTimer.id).filter(SlaTimer.breached.is_(True))
            )
            .join(Ticket, Ticket.id == SlaTimer.ticket_id)
            .where(
                Ticket.department_id == ticket.department_id,
                SlaTimer.due_at >= now - timedelta(days=7),
                SlaTimer.met_at.is_not(None),
                SlaTimer.kind == timer.kind,
            )
        )
        total, breached_count = recent_timers.one()
        features["department_breach_rate_7d"] = float(breached_count or 0) / max(1, int(total or 0))
    customer = await db.get(Customer, ticket.customer_id)
    features["customer_tier"] = (
        float(
            {"basic": 0, "standard": 1, "premium": 2, "enterprise": 3}.get(
                (customer.tier or "").casefold(), 0
            )
        )
        if customer
        else 0.0
    )
    positive = {"great", "good", "thanks", "fixed", "love", "working", "resolved"}
    negative = {"broken", "bad", "failed", "error", "angry", "slow", "lost", "urgent"}
    tokens = set(ticket.description.casefold().split())
    features["sentiment"] = float(len(tokens & positive) - len(tokens & negative))
    if ticket.issue_node_id:
        historical = await db.execute(
            select(
                func.count(SlaSnapshot.id),
                func.count(SlaSnapshot.id).filter(SlaSnapshot.breached.is_(True)),
            )
            .join(Ticket, Ticket.id == SlaSnapshot.ticket_id)
            .where(
                Ticket.issue_node_id == ticket.issue_node_id,
                SlaSnapshot.breached.is_not(None),
                SlaSnapshot.slot_at < now,
                SlaSnapshot.slot_at >= now - timedelta(days=30),
            )
        )
        sample_count, issue_breaches = historical.one()
        features["issue_node"] = float(issue_breaches or 0) / max(1, int(sample_count or 0))
    return features


async def _record_snapshot(db: AsyncSession, ticket: Ticket, timer: SlaTimer, at: datetime) -> None:
    slot = at.astimezone(UTC).replace(minute=(at.minute // 30) * 30, second=0, microsecond=0)
    statement = (
        insert(SlaSnapshot)
        .values(
            tenant_id=ticket.tenant_id,
            ticket_id=ticket.id,
            timer_id=timer.id,
            cycle=timer.cycle,
            slot_at=slot,
            features=await risk_features(db, ticket, timer, at),
        )
        .on_conflict_do_nothing(constraint="uq_sla_snapshot_timer_id_cycle_slot_at")
    )
    await db.execute(statement)


def baseline_probability(features: dict[str, float]) -> float:
    return baseline_risk_score(features)


def risk_band(probability: float, thresholds: dict[str, Any] | None = None) -> str:
    config = thresholds or {"medium": 0.4, "high": 0.7}
    if probability >= float(config.get("high", 0.7)):
        return "high"
    if probability >= float(config.get("medium", 0.4)):
        return "medium"
    return "low"


def explain(features: dict[str, float]) -> list[dict[str, str]]:
    used = int(features["fraction_used"] * 100)
    remaining = int(features["minutes_remaining"])
    priority = int(features["priority"])
    drivers = [
        {"label": f"{used}% of the SLA time used", "impact": "risk"},
        {
            "label": f"{remaining} minutes remain",
            "impact": "risk" if remaining < 60 else "protective",
        },
    ]
    if priority >= 2:
        drivers.append({"label": "High priority ticket", "impact": "risk"})
    elif features["routing_confidence"] < 0.5:
        drivers.append({"label": "Routing confidence is low", "impact": "risk"})
    return drivers[:3]


async def score_tenant(db: AsyncSession, tenant_id: uuid.UUID, at: datetime | None = None) -> int:
    now = at or utcnow()
    rows = await db.execute(
        select(Ticket, SlaTimer)
        .join(SlaTimer, SlaTimer.ticket_id == Ticket.id)
        .where(
            Ticket.tenant_id == tenant_id,
            Ticket.status.not_in(("resolved", "closed")),
            SlaTimer.met_at.is_(None),
            SlaTimer.paused_at.is_(None),
        )
    )
    hours = (
        await db.execute(select(BusinessHours).where(BusinessHours.department_id.is_(None)))
    ).scalar_one_or_none()
    thresholds = hours.risk_thresholds if hours else None
    model_row = (
        await db.execute(
            select(MLModel).where(MLModel.tenant_id == tenant_id, MLModel.task == "sla_risk")
        )
    ).scalar_one_or_none()
    model_version = None
    classifier = None
    if model_row is not None:
        model_version = (
            await db.execute(
                select(ModelVersion).where(
                    ModelVersion.model_id == model_row.id, ModelVersion.is_live.is_(True)
                )
            )
        ).scalar_one_or_none()
    if model_version and model_version.artifact_uri:
        classifier = RISK_MODEL_CACHE.get(model_version.id)
        if classifier is None:
            from app.core.storage import get_object_store

            artifact = b"".join(get_object_store().open(model_version.artifact_uri))
            classifier = joblib.load(io.BytesIO(artifact))
            RISK_MODEL_CACHE[model_version.id] = classifier
    count = 0
    for ticket, timer in rows:
        if now.minute % 30 < 5:
            await _record_snapshot(db, ticket, timer, now)
        features = await risk_features(db, ticket, timer, now)
        probability = (
            float(
                classifier.predict_proba([[features.get(name, 0.0) for name in RISK_FEATURES]])[0][
                    1
                ]
            )
            if classifier is not None
            else baseline_probability(features)
        )
        score = SlaRisk(
            tenant_id=tenant_id,
            ticket_id=ticket.id,
            timer_id=timer.id,
            probability=probability,
            band=risk_band(probability, thresholds),
            drivers=explain(features),
            model_version_id=model_version.id if model_version else None,
            at=now,
        )
        db.add(score)
        await db.flush()
        timer.latest_risk_score_id = score.id
        count += 1
    return count


def rule_matches(
    condition: dict[str, Any], probability: float, band: str, timer: SlaTimer, now: datetime
) -> bool:
    if "risk_band" in condition and condition["risk_band"] != band:
        return False
    if "minutes_to_breach_lt" in condition and (timer.due_at - now).total_seconds() / 60 >= float(
        condition["minutes_to_breach_lt"]
    ):
        return False
    if condition.get("breached") is True and not timer.breached:
        return False
    return bool(condition)


async def fire_escalations(
    db: AsyncSession, tenant_id: uuid.UUID, now: datetime | None = None
) -> int:
    current = now or utcnow()
    rules = list(
        (await db.scalars(select(EscalationRule).where(EscalationRule.is_active.is_(True)))).all()
    )
    rows = await db.execute(
        select(Ticket, SlaTimer)
        .join(SlaTimer, SlaTimer.ticket_id == Ticket.id)
        .where(Ticket.tenant_id == tenant_id, Ticket.status.not_in(("resolved", "closed")))
    )
    count = 0
    for ticket, timer in rows:
        score = (
            await db.get(SlaRisk, timer.latest_risk_score_id)
            if timer.latest_risk_score_id
            else None
        )
        probability = score.probability if score else 0.0
        band = score.band if score else "low"
        for rule in rules:
            if not rule_matches(rule.condition, probability, band, timer, current):
                continue
            statement = (
                insert(SlaEscalation)
                .values(
                    tenant_id=tenant_id,
                    ticket_id=ticket.id,
                    rule_id=rule.id,
                    level=1,
                    actions_taken=rule.actions,
                    at=current,
                )
                .on_conflict_do_nothing(constraint="uq_escalation_ticket_id_rule_id_level")
                .returning(SlaEscalation.id)
            )
            if (await db.execute(statement)).scalar_one_or_none() is not None:
                db.add(
                    DomainEvent(
                        tenant_id=tenant_id,
                        type="sla.escalated",
                        payload={
                            "ticket_id": str(ticket.id),
                            "rule_id": str(rule.id),
                            "actions": rule.actions,
                        },
                    )
                )
                for action in rule.actions:
                    action_type = action.get("type") if isinstance(action, dict) else None
                    if action_type == "notify_lead":
                        lead_rows = await db.scalars(
                            select(User)
                            .join(UserRole, UserRole.user_id == User.id)
                            .join(Role, Role.id == UserRole.role_id)
                            .where(Role.name == "lead", User.is_active.is_(True))
                        )
                        from app.services.tickets import _notify_staff

                        for lead in lead_rows:
                            if lead.department_id in (None, ticket.department_id):
                                await _notify_staff(db, lead, ticket, "escalation")
                    elif action_type == "raise_priority":
                        next_priority = {"P4": "P3", "P3": "P2", "P2": "P1"}.get(ticket.priority)
                        if next_priority:
                            from app.services.audit import Actor
                            from app.services.tickets import set_priority

                            await set_priority(db, ticket, next_priority, Actor.system())
                    elif action_type == "reassign_queue" and ticket.assignee_id is not None:
                        from app.services.audit import Actor
                        from app.services.tickets import _event

                        old_assignee = await db.get(User, ticket.assignee_id)
                        ticket.assignee_id = None
                        _event(
                            db,
                            ticket,
                            "assigned",
                            Actor.system(),
                            old_assignee.full_name if old_assignee else None,
                            None,
                        )
                count += 1
    await db.flush()
    return count
