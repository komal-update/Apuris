import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, IPvAnyAddress

from app.schemas.auth import Email, Name, SizeTier
from app.schemas.common import PatchModel

RoleName = Literal["owner", "admin", "lead", "agent", "viewer"]


class MemberOut(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str
    role: str | None
    department_id: uuid.UUID | None
    is_active: bool
    last_login_at: datetime | None
    created_at: datetime


class MemberList(BaseModel):
    items: list[MemberOut]


class ChangeRoleRequest(BaseModel):
    role: RoleName


class ChangeDepartmentRequest(BaseModel):
    department_id: uuid.UUID | None


class InviteRequest(BaseModel):
    email: Email
    role: RoleName


class InvitationOut(BaseModel):
    id: uuid.UUID
    email: str
    role: str
    expires_at: datetime
    created_at: datetime


class InvitationList(BaseModel):
    items: list[InvitationOut]


class TenantUpdate(PatchModel):
    NOT_NULL = ("name",)

    name: Name | None = None
    industry: str | None = Field(default=None, max_length=60)
    size_tier: SizeTier | None = None
    brand_color: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")
    logo_url: str | None = Field(default=None, max_length=500, pattern=r"^https://")


class AuditEntryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    actor_type: str
    actor_id: uuid.UUID | None
    action: str
    entity: str | None
    entity_id: str | None
    diff: dict[str, Any]
    ip: IPvAnyAddress | None
    at: datetime


class AuditList(BaseModel):
    items: list[AuditEntryOut]
    next_cursor: str | None = Field(
        default=None, description="Pass as `cursor` to get the next page; null on the last page."
    )
