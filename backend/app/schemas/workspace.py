import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class SavedViewIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    filters: dict[str, Any] = Field(default_factory=dict)
    sort: Literal["first_reply_due", "created"] = "first_reply_due"
    shared: bool = False
    is_default: bool = False


class SavedViewOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID | None
    name: str
    filters: dict[str, Any]
    sort: str
    is_default: bool


class MacroIn(BaseModel):
    department_id: uuid.UUID | None = None
    title: str = Field(min_length=1, max_length=120)
    body_md: str = Field(min_length=1, max_length=20_000)
    actions: dict[str, Any] = Field(default_factory=dict)


class MacroOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    department_id: uuid.UUID | None
    title: str
    body_md: str
    actions: dict[str, Any]
    usage_count: int


class MacroPreviewOut(BaseModel):
    body_md: str
    actions: dict[str, Any]


class MacroApplyIn(BaseModel):
    is_internal: bool = False
    expected_revision: int | None = Field(default=None, ge=1)


class PresenceIn(BaseModel):
    status: Literal["online", "away", "offline"]
    capacity: int = Field(default=10, ge=1, le=100)


class PresenceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: uuid.UUID
    status: str
    capacity: int
    last_seen_at: datetime


class NotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    type: str
    ticket_id: uuid.UUID | None
    payload: dict[str, Any]
    read_at: datetime | None
    created_at: datetime


class NotificationList(BaseModel):
    items: list[NotificationOut]
    unread: int


class NotificationPreferenceIn(BaseModel):
    assignment_email: bool = True
    customer_reply_email: bool = True
    mention_email: bool = True
    escalation_email: bool = True


class NotificationPreferenceOut(NotificationPreferenceIn):
    model_config = ConfigDict(from_attributes=True)


class LiveTokenOut(BaseModel):
    token: str
    expires_in: int
