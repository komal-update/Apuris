import re
import uuid
from datetime import datetime
from typing import Annotated, Literal

import email_validator
from pydantic import AfterValidator, BaseModel, ConfigDict, EmailStr, Field, StringConstraints

from app.core.config import get_settings

# Demo and test data use the reserved `.test` TLD (owner@tunewave.test), which
# email-validator rejects by default. Allow it everywhere except production.
if get_settings().env != "prod" and "test" in email_validator.SPECIAL_USE_DOMAIN_NAMES:
    email_validator.SPECIAL_USE_DOMAIN_NAMES.remove("test")

RESERVED_SLUGS = frozenset(
    {
        "www",
        "api",
        "app",
        "admin",
        "console",
        "portal",
        "apuris",
        "relay",
        "mail",
        "static",
        "help",
    }
)
_SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?$")


def _check_slug(value: str) -> str:
    value = value.strip().lower()
    if not _SLUG_RE.fullmatch(value):
        raise ValueError(
            "Use 1-40 lowercase letters, digits or hyphens, starting and ending with a "
            "letter or digit."
        )
    if value in RESERVED_SLUGS:
        raise ValueError("This workspace name is reserved.")
    return value


def _check_password(value: str) -> str:
    if not re.search(r"[A-Za-z]", value) or not re.search(r"\d", value):
        raise ValueError("Use at least one letter and one digit.")
    return value


def _lower(value: str) -> str:
    return value.strip().lower()


Slug = Annotated[str, AfterValidator(_check_slug)]
# Login forms accept any workspace string; unknown ones simply fail authentication.
Workspace = Annotated[str, StringConstraints(min_length=1, max_length=40), AfterValidator(_lower)]
Email = Annotated[EmailStr, AfterValidator(_lower)]
Password = Annotated[str, Field(min_length=8, max_length=128), AfterValidator(_check_password)]
LoginPassword = Annotated[str, Field(min_length=1, max_length=128)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
SizeTier = Literal["1-10", "11-50", "51-200", "201-1000", "1000+"]


class SignupRequest(BaseModel):
    company_name: Name
    slug: Slug = Field(description="Workspace name; becomes the portal subdomain.")
    industry: str | None = Field(default=None, max_length=60)
    size_tier: SizeTier | None = None
    full_name: Name
    email: Email
    password: Password


class LoginRequest(BaseModel):
    workspace: Workspace
    email: Email
    password: LoginPassword


class ForgotPasswordRequest(BaseModel):
    workspace: Workspace
    email: Email


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=10, max_length=300)
    password: Password


class AcceptInvitationRequest(BaseModel):
    token: str = Field(min_length=10, max_length=300)
    full_name: Name
    password: Password


class TenantOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str
    industry: str | None
    size_tier: str | None
    status: str
    brand_color: str | None
    logo_url: str | None


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    full_name: str
    department_id: uuid.UUID | None
    is_active: bool
    last_login_at: datetime | None


class MeResponse(BaseModel):
    user: UserOut
    tenant: TenantOut
    roles: list[str]
    permissions: list[str]


class AuthResponse(MeResponse):
    access_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105 - OAuth token type, not a secret
    expires_in: int = Field(description="Access-token lifetime in seconds.")


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105 - OAuth token type, not a secret
    expires_in: int


class InvitationPreview(BaseModel):
    email: str
    role: str
    tenant_name: str
    workspace: str
    expires_at: datetime


class AcceptedResponse(BaseModel):
    """Returned by endpoints that never reveal whether an account exists."""

    status: Literal["accepted"] = "accepted"


# --- Portal (end customers) -----------------------------------------------------------


class PortalBranding(BaseModel):
    name: str
    slug: str
    brand_color: str | None
    logo_url: str | None


class CustomerLoginRequest(BaseModel):
    workspace: Workspace
    email: Email
    password: LoginPassword


class OtpRequest(BaseModel):
    workspace: Workspace
    email: Email


class OtpVerifyRequest(BaseModel):
    workspace: Workspace
    email: Email
    code: Annotated[str, StringConstraints(pattern=r"^\d{6}$")]


class CustomerOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    full_name: str | None
    tier: str | None


class CustomerMeResponse(BaseModel):
    customer: CustomerOut
    tenant: PortalBranding


class CustomerAuthResponse(CustomerMeResponse):
    access_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105 - OAuth token type, not a secret
    expires_in: int
