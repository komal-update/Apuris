"""SLA risk settings and escalation rule management."""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.api.deps import DB, Staff, require_permission
from app.core.errors import AppError
from app.models import EscalationRule, SlaEscalation

router = APIRouter(prefix="/sla", tags=["sla"])
Admin = Annotated[Staff, Depends(require_permission("onboarding:write"))]
Read = Annotated[Staff, Depends(require_permission("ticket:read"))]


class RuleIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    condition: dict[str, Any]
    actions: list[dict[str, Any]] = Field(min_length=1, max_length=10)
    is_active: bool = True


class RuleOut(RuleIn):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID


class EscalationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    ticket_id: uuid.UUID
    rule_id: uuid.UUID
    level: int
    actions_taken: list[dict[str, Any]]
    at: Any


def _validate_rule(condition: dict[str, Any], actions: list[dict[str, Any]]) -> None:
    allowed_conditions = {"risk_band", "minutes_to_breach_lt", "breached"}
    if not condition or set(condition) - allowed_conditions:
        raise AppError(
            "Use a supported risk band, time-to-breach or breached condition.",
            code="invalid_escalation_condition",
        )
    if condition.get("risk_band") not in (None, "low", "medium", "high"):
        raise AppError(
            "Risk band must be low, medium or high.", code="invalid_escalation_condition"
        )
    if "minutes_to_breach_lt" in condition and float(condition["minutes_to_breach_lt"]) <= 0:
        raise AppError("Minutes to breach must be positive.", code="invalid_escalation_condition")
    allowed_actions = {"notify_lead", "raise_priority", "reassign_queue"}
    if any(
        not isinstance(action, dict) or action.get("type") not in allowed_actions
        for action in actions
    ):
        raise AppError("Choose a supported escalation action.", code="invalid_escalation_action")


@router.get("/escalation-rules", response_model=list[RuleOut])
async def list_rules(db: DB, staff: Read) -> list[RuleOut]:
    rows = await db.scalars(
        select(EscalationRule)
        .where(EscalationRule.tenant_id == staff.tenant.id)
        .order_by(EscalationRule.name)
    )
    return [RuleOut.model_validate(row) for row in rows]


@router.post("/escalation-rules", response_model=RuleOut, status_code=201)
async def create_rule(body: RuleIn, db: DB, staff: Admin) -> RuleOut:
    _validate_rule(body.condition, body.actions)
    row = EscalationRule(tenant_id=staff.tenant.id, **body.model_dump())
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return RuleOut.model_validate(row)


@router.put("/escalation-rules/{rule_id}", response_model=RuleOut)
async def update_rule(rule_id: uuid.UUID, body: RuleIn, db: DB, staff: Admin) -> RuleOut:
    _validate_rule(body.condition, body.actions)
    row = await db.get(EscalationRule, rule_id)
    if row is None or row.tenant_id != staff.tenant.id:
        raise AppError("Escalation rule not found.", code="not_found", status_code=404)
    for key, value in body.model_dump().items():
        setattr(row, key, value)
    await db.commit()
    await db.refresh(row)
    return RuleOut.model_validate(row)


@router.get("/escalations", response_model=list[EscalationOut])
async def list_escalations(db: DB, staff: Read) -> list[EscalationOut]:
    rows = await db.scalars(
        select(SlaEscalation)
        .where(SlaEscalation.tenant_id == staff.tenant.id)
        .order_by(SlaEscalation.at.desc())
        .limit(100)
    )
    return [EscalationOut.model_validate(row) for row in rows]
