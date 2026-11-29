"""Request dependencies: database session, authentication and permission checks.

* `current_staff` accepts only staff access tokens; `current_customer` only customer
  ones. A valid token of the wrong kind gets 403 (`staff_only` / `customer_only`), so
  customers can never call staff endpoints and vice versa.
* `require_permission("onboarding:write")` wraps `current_staff` and returns 403
  `permission_denied` when the caller's roles don't grant the code.
* Both bind the database session to the caller's tenant before any query runs.
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.db import get_sessionmaker
from app.core.errors import ForbiddenError, UnauthorizedError
from app.core.security import AccessClaims, decode_access_token
from app.core.tenancy import bind_tenant
from app.models import AuthSession, Customer, Tenant, User
from app.services.audit import Actor
from app.services.auth import ClientInfo, StaffIdentity, load_identity
from app.services.tenants import PublicTenant, get_current


async def get_db() -> AsyncIterator[AsyncSession]:
    async with get_sessionmaker()() as session:
        yield session


DB = Annotated[AsyncSession, Depends(get_db)]

_bearer = HTTPBearer(auto_error=False, description="Access token from /auth/login")


def client_info(request: Request) -> ClientInfo:
    ip = request.client.host if request.client else None
    settings = get_settings()
    if settings.trust_forwarded_for:
        # Each proxy appends the address it received the request from, so only the
        # last `trusted_proxy_hops` entries were written by proxies we run. Anything to
        # their left came from the client and could be forged to dodge per-IP limits.
        hops = [h.strip() for h in request.headers.get("x-forwarded-for", "").split(",")]
        hops = [h for h in hops if h]
        if len(hops) >= settings.trusted_proxy_hops:
            ip = hops[-settings.trusted_proxy_hops]
    return ClientInfo(ip=ip or None, user_agent=request.headers.get("user-agent"))


Client = Annotated[ClientInfo, Depends(client_info)]


async def _claims(
    db: AsyncSession, credentials: HTTPAuthorizationCredentials | None
) -> AccessClaims:
    if credentials is None:
        raise UnauthorizedError("Sign in to continue.")
    claims = decode_access_token(credentials.credentials)
    if claims is None:
        raise UnauthorizedError("Your session has expired. Sign in again.", code="token_invalid")
    await bind_tenant(db, claims.tenant_id)
    session = await db.get(AuthSession, claims.session_id)
    if (
        session is None
        or session.revoked_at is not None
        or session.expires_at <= datetime.now(UTC)
        or session.principal_id != claims.principal_id
    ):
        raise UnauthorizedError("Your session has ended. Sign in again.", code="session_expired")
    tenant = await db.get(Tenant, claims.tenant_id)
    if tenant is None or tenant.status != "active":
        # Suspending a tenant ends its existing sessions too, not just new logins.
        raise ForbiddenError("This workspace is suspended.", code="tenant_suspended")
    return claims


@dataclass
class Staff(StaffIdentity):
    session_id: object = None
    ip: str | None = None

    @property
    def actor(self) -> Actor:
        return Actor("user", self.user.id, self.ip)

    def can(self, permission: str) -> bool:
        return permission in self.permissions

    @property
    def sees_all_departments(self) -> bool:
        # Stage D constrains operational agent/lead queues. The legacy read-only
        # viewer role remains tenant-wide and still cannot mutate tickets.
        return bool({"owner", "admin", "viewer"} & set(self.roles))

    @property
    def department_id(self) -> object | None:
        return self.user.department_id


async def current_staff(
    request: Request,
    db: DB,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Staff:
    claims = await _claims(db, credentials)
    if claims.principal_type != "user":
        raise ForbiddenError("This endpoint is for company staff.", code="staff_only")
    user = await db.get(User, claims.principal_id)
    if user is None or not user.is_active:
        raise UnauthorizedError("Your session has ended. Sign in again.", code="session_expired")
    identity = await load_identity(db, user)
    return Staff(
        user=identity.user,
        tenant=identity.tenant,
        roles=identity.roles,
        permissions=identity.permissions,
        session_id=claims.session_id,
        ip=client_info(request).ip,
    )


CurrentStaff = Annotated[Staff, Depends(current_staff)]


def require_permission(permission: str) -> Callable[..., Awaitable[Staff]]:
    async def dependency(staff: CurrentStaff) -> Staff:
        if not staff.can(permission):
            raise ForbiddenError(
                "You don't have permission to do this.",
                code="permission_denied",
                details={"permission": permission},
            )
        return staff

    dependency.__name__ = f"require_{permission.replace(':', '_')}"
    return dependency


@dataclass
class PortalCustomer:
    customer: Customer
    tenant: PublicTenant
    session_id: object


async def current_customer(
    db: DB,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> PortalCustomer:
    claims = await _claims(db, credentials)
    if claims.principal_type != "customer":
        raise ForbiddenError("This endpoint is for customers.", code="customer_only")
    customer = await db.get(Customer, claims.principal_id)
    if customer is None:
        raise UnauthorizedError("Your session has ended. Sign in again.", code="session_expired")
    tenant = await get_current(db, claims.tenant_id)
    public = PublicTenant(
        tenant.id, tenant.name, tenant.slug, tenant.status, tenant.brand_color, tenant.logo_url
    )
    return PortalCustomer(customer, public, claims.session_id)


CurrentCustomer = Annotated[PortalCustomer, Depends(current_customer)]
