"""Authentication for staff users and end customers.

Tokens:
* Access token: a 15-minute JWT naming the principal type (`user` | `customer`), the
  tenant and the session. Every request re-checks that the session is still live.
* Refresh token: `<tenant_id>.<session_id>.<secret>` in an httpOnly cookie. Only the
  secret's hash is stored. It rotates on every use; presenting a superseded token
  (outside a short grace window) revokes the whole session as a likely theft.
"""

import hmac
import json
import logging
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.email import Email
from app.core.errors import AppError, ConflictError, ForbiddenError, UnauthorizedError
from app.core.ratelimit import hit, reset
from app.core.redis import get_redis
from app.core.security import (
    AccessClaims,
    CompositeToken,
    PrincipalType,
    constant_time_equal,
    hash_password,
    hash_token,
    issue_access_token,
    needs_rehash,
    new_secret,
    verify_password,
)
from app.core.tenancy import bind_tenant
from app.models import (
    AuthSession,
    ClosureCode,
    Customer,
    Invitation,
    Permission,
    Role,
    RolePermission,
    Tenant,
    User,
    UserRole,
)
from app.services import audit, onboarding, tenants
from app.services.audit import Actor
from app.services.permissions import DEFAULT_ROLES, PERMISSIONS

logger = logging.getLogger("apuris.auth")

ROTATION_GRACE = timedelta(seconds=20)
CLOSURE_CODE_NAMES = (
    "Fixed by agent",
    "Customer guided",
    "Workaround provided",
    "Known issue",
    "Duplicate",
)


class InvalidCredentials(UnauthorizedError):
    code = "invalid_credentials"

    def __init__(self) -> None:
        super().__init__("The workspace, email or password is incorrect.")


@dataclass(frozen=True)
class ClientInfo:
    ip: str | None
    user_agent: str | None


@dataclass
class IssuedTokens:
    access_token: str
    expires_in: int
    refresh_token: str | None  # None when the cookie shouldn't change


# --- Sessions ---------------------------------------------------------------------------


async def _open_session(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    principal_type: PrincipalType,
    principal_id: uuid.UUID,
    client: ClientInfo,
) -> IssuedTokens:
    settings = get_settings()
    secret = new_secret()
    session = AuthSession(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        principal_type=principal_type,
        principal_id=principal_id,
        refresh_token_hash=hash_token(secret),
        user_agent=(client.user_agent or "")[:400] or None,
        ip=client.ip,
        expires_at=datetime.now(UTC) + timedelta(days=settings.refresh_token_ttl_days),
    )
    db.add(session)
    await db.flush()
    access, ttl = issue_access_token(
        AccessClaims(principal_type, principal_id, tenant_id, session.id)
    )
    return IssuedTokens(access, ttl, CompositeToken(tenant_id, session.id, secret).encode())


async def refresh(
    db: AsyncSession, raw_token: str | None, principal_type: PrincipalType
) -> IssuedTokens:
    token = CompositeToken.parse(raw_token)
    if token is None:
        raise UnauthorizedError("Your session has ended. Sign in again.", code="session_expired")
    await bind_tenant(db, token.tenant_id)
    session = (
        await db.execute(
            select(AuthSession).where(AuthSession.id == token.record_id).with_for_update()
        )
    ).scalar_one_or_none()
    now = datetime.now(UTC)
    if (
        session is None
        or session.principal_type != principal_type
        or session.revoked_at is not None
        or session.expires_at <= now
    ):
        raise UnauthorizedError("Your session has ended. Sign in again.", code="session_expired")

    tenant = await db.get(Tenant, session.tenant_id)
    if tenant is None or tenant.status != "active":
        raise ForbiddenError("This workspace is suspended.", code="tenant_suspended")

    presented = hash_token(token.secret)
    if not constant_time_equal(presented, session.refresh_token_hash):
        in_grace = (
            session.previous_token_hash is not None
            and constant_time_equal(presented, session.previous_token_hash)
            and session.rotated_at is not None
            and now - session.rotated_at < ROTATION_GRACE
        )
        if not in_grace:
            session.revoked_at = now
            audit.record(
                db,
                tenant_id=session.tenant_id,
                actor=Actor(principal_type, session.principal_id),
                action="auth.refresh_token_reused",
                entity="auth_session",
                entity_id=session.id,
            )
            await db.commit()
            raise UnauthorizedError(
                "Your session has ended. Sign in again.", code="session_expired"
            )
        # A concurrent refresh already rotated the cookie; just mint an access token.
        await _ensure_principal_active(db, principal_type, session.principal_id)
        access, ttl = issue_access_token(
            AccessClaims(principal_type, session.principal_id, session.tenant_id, session.id)
        )
        return IssuedTokens(access, ttl, None)

    await _ensure_principal_active(db, principal_type, session.principal_id)
    secret = new_secret()
    session.previous_token_hash = session.refresh_token_hash
    session.refresh_token_hash = hash_token(secret)
    session.rotated_at = now
    access, ttl = issue_access_token(
        AccessClaims(principal_type, session.principal_id, session.tenant_id, session.id)
    )
    await db.flush()
    return IssuedTokens(access, ttl, CompositeToken(session.tenant_id, session.id, secret).encode())


async def _ensure_principal_active(
    db: AsyncSession, principal_type: PrincipalType, principal_id: uuid.UUID
) -> None:
    if principal_type == "user":
        user = await db.get(User, principal_id)
        if user is None or not user.is_active:
            raise UnauthorizedError(
                "Your session has ended. Sign in again.", code="session_expired"
            )
    else:
        if await db.get(Customer, principal_id) is None:
            raise UnauthorizedError(
                "Your session has ended. Sign in again.", code="session_expired"
            )


async def logout(db: AsyncSession, raw_token: str | None, principal_type: PrincipalType) -> None:
    token = CompositeToken.parse(raw_token)
    if token is None:
        return
    await bind_tenant(db, token.tenant_id)
    session = await db.get(AuthSession, token.record_id)
    if session is None or session.principal_type != principal_type or session.revoked_at:
        return
    if not constant_time_equal(hash_token(token.secret), session.refresh_token_hash):
        return
    session.revoked_at = datetime.now(UTC)
    audit.record(
        db,
        tenant_id=session.tenant_id,
        actor=Actor(principal_type, session.principal_id),
        action="auth.logout",
        entity="auth_session",
        entity_id=session.id,
    )
    await db.flush()


async def revoke_all_sessions(
    db: AsyncSession, principal_type: PrincipalType, principal_id: uuid.UUID
) -> None:
    await db.execute(
        update(AuthSession)
        .where(
            AuthSession.principal_type == principal_type,
            AuthSession.principal_id == principal_id,
            AuthSession.revoked_at.is_(None),
        )
        .values(revoked_at=datetime.now(UTC))
    )


# --- Staff identity ---------------------------------------------------------------------


@dataclass
class StaffIdentity:
    user: User
    tenant: Tenant
    roles: list[str]
    permissions: list[str]


async def load_identity(db: AsyncSession, user: User) -> StaffIdentity:
    tenant = await tenants.get_current(db, user.tenant_id)
    rows = (
        await db.execute(
            select(Role.name, Permission.code)
            .select_from(UserRole)
            .join(Role, Role.id == UserRole.role_id)
            .outerjoin(RolePermission, RolePermission.role_id == Role.id)
            .outerjoin(Permission, Permission.id == RolePermission.permission_id)
            .where(UserRole.user_id == user.id)
        )
    ).all()
    roles = sorted({name for name, _ in rows})
    permissions = sorted({code for _, code in rows if code})
    return StaffIdentity(user, tenant, roles, permissions)


async def _create_default_roles(db: AsyncSession, tenant_id: uuid.UUID) -> dict[str, Role]:
    perms = {p.code: p for p in (await db.execute(select(Permission))).scalars()}
    missing = set(PERMISSIONS) - set(perms)
    if missing:  # A migration is missing; fail loudly rather than create weak roles.
        raise RuntimeError(f"Permissions missing from the database: {sorted(missing)}")
    roles: dict[str, Role] = {}
    for name in DEFAULT_ROLES:
        role = Role(id=uuid.uuid4(), tenant_id=tenant_id, name=name)
        db.add(role)
        roles[name] = role
    await db.flush()
    for name, codes in DEFAULT_ROLES.items():
        for code in codes:
            db.add(
                RolePermission(
                    tenant_id=tenant_id, role_id=roles[name].id, permission_id=perms[code].id
                )
            )
    return roles


@dataclass(frozen=True)
class SignupInput:
    company_name: str
    slug: str
    industry: str | None
    size_tier: str | None
    full_name: str
    email: str
    password: str


async def signup(
    db: AsyncSession, data: SignupInput, client: ClientInfo
) -> tuple[StaffIdentity, IssuedTokens]:
    """Create the tenant, its default roles and its owner in one transaction."""
    await hit(f"signup:ip:{client.ip}", 20, 3600)
    if await tenants.find_by_slug(db, data.slug):
        raise ConflictError("That workspace name is taken.", code="slug_taken")

    tenant_id = uuid.uuid4()
    await bind_tenant(db, tenant_id)
    tenant = Tenant(
        id=tenant_id,
        name=data.company_name,
        slug=data.slug,
        industry=data.industry,
        size_tier=data.size_tier,
    )
    db.add(tenant)
    try:
        await db.flush()
    except IntegrityError as exc:  # lost a race for the slug
        await db.rollback()
        raise ConflictError("That workspace name is taken.", code="slug_taken") from exc

    roles = await _create_default_roles(db, tenant_id)
    db.add_all([ClosureCode(tenant_id=tenant_id, name=name) for name in CLOSURE_CODE_NAMES])
    user = User(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        email=data.email,
        full_name=data.full_name,
        password_hash=hash_password(data.password),
        last_login_at=datetime.now(UTC),
    )
    db.add(user)
    await db.flush()
    db.add(UserRole(tenant_id=tenant_id, user_id=user.id, role_id=roles["owner"].id))
    await onboarding.initialise_tenant(db, tenant_id)

    actor = Actor("user", user.id, client.ip)
    audit.record(
        db,
        tenant_id=tenant_id,
        actor=actor,
        action="tenant.created",
        entity="tenant",
        entity_id=tenant_id,
        diff={"name": data.company_name, "slug": data.slug},
    )
    audit.record(
        db,
        tenant_id=tenant_id,
        actor=actor,
        action="auth.login",
        entity="user",
        entity_id=user.id,
        diff={"method": "signup"},
    )
    tokens = await _open_session(
        db, tenant_id=tenant_id, principal_type="user", principal_id=user.id, client=client
    )
    return await load_identity(db, user), tokens


async def _resolve_active_tenant(db: AsyncSession, workspace: str) -> tenants.PublicTenant | None:
    tenant = await tenants.find_by_slug(db, workspace)
    if tenant is None or tenant.status != "active":
        return None
    await bind_tenant(db, tenant.id)
    return tenant


async def _login_rate_limits(scope: str, workspace: str, email: str, ip: str | None) -> None:
    settings = get_settings()
    window = settings.login_rate_limit_window_seconds
    await hit(f"{scope}:ip:{ip}", settings.login_rate_limit_per_ip, window)
    await hit(f"{scope}:email:{workspace}:{email}", settings.login_rate_limit_per_email, window)


async def login(
    db: AsyncSession, workspace: str, email: str, password: str, client: ClientInfo
) -> tuple[StaffIdentity, IssuedTokens]:
    await _login_rate_limits("login", workspace, email, client.ip)
    tenant = await _resolve_active_tenant(db, workspace)
    if tenant is None:
        verify_password(None, password)  # equalise timing with the not-found path
        raise InvalidCredentials()

    user = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
    # Always run argon2 (on a dummy hash for unknown emails) so the response time
    # doesn't reveal which emails have accounts.
    password_ok = verify_password(user.password_hash if user else None, password)
    if user is None or not password_ok:
        audit.record(
            db,
            tenant_id=tenant.id,
            actor=Actor("user", user.id if user else None, client.ip),
            action="auth.login_failed",
            entity="user",
            entity_id=user.id if user else None,
            diff={"email": email},
        )
        await db.commit()
        raise InvalidCredentials()
    if not user.is_active:
        raise ForbiddenError("This account has been deactivated.", code="account_deactivated")

    await reset(f"login:email:{workspace}:{email}")
    if user.password_hash and needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
    user.last_login_at = datetime.now(UTC)
    audit.record(
        db,
        tenant_id=tenant.id,
        actor=Actor("user", user.id, client.ip),
        action="auth.login",
        entity="user",
        entity_id=user.id,
        diff={"method": "password"},
    )
    tokens = await _open_session(
        db, tenant_id=tenant.id, principal_type="user", principal_id=user.id, client=client
    )
    return await load_identity(db, user), tokens


# --- Password reset ---------------------------------------------------------------------


def _reset_key(token: str) -> str:
    return f"pwreset:{hash_token(token)}"


async def request_password_reset(
    db: AsyncSession, workspace: str, email: str, client: ClientInfo
) -> Email | None:
    """Prepare a single-use reset link. Returns the email to send, or None when the
    account doesn't exist. The caller sends it after responding, so both cases answer in
    the same time and the response doesn't reveal whether the account exists."""
    settings = get_settings()
    await hit(f"pwreset:ip:{client.ip}", 20, 3600)
    await hit(f"pwreset:email:{workspace}:{email}", 5, 3600)
    tenant = await _resolve_active_tenant(db, workspace)
    if tenant is None:
        return None
    user = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if user is None or not user.is_active:
        return None
    token = new_secret()
    await get_redis().set(
        _reset_key(token),
        json.dumps({"tenant_id": str(tenant.id), "user_id": str(user.id)}),
        ex=settings.password_reset_ttl_minutes * 60,
    )
    audit.record(
        db,
        tenant_id=tenant.id,
        actor=Actor("user", user.id, client.ip),
        action="auth.password_reset_requested",
        entity="user",
        entity_id=user.id,
    )
    await db.commit()
    return Email(
        to=user.email,
        subject=f"Reset your {tenant.name} password on Apuris",
        body=(
            f"Hi {user.full_name},\n\nSomeone asked to reset your password for the "
            f"{tenant.name} workspace. Use this link within "
            f"{settings.password_reset_ttl_minutes} minutes:\n\n"
            f"{settings.console_base_url}/reset-password?token={token}\n\n"
            "If this wasn't you, ignore this email."
        ),
    )


async def reset_password(
    db: AsyncSession, token: str, new_password: str, client: ClientInfo
) -> None:
    raw = await get_redis().getdel(_reset_key(token))
    if raw is None:
        raise AppError("This reset link is invalid or has expired.", code="invalid_token")
    data = json.loads(raw)
    tenant_id, user_id = uuid.UUID(data["tenant_id"]), uuid.UUID(data["user_id"])
    await bind_tenant(db, tenant_id)
    user = await db.get(User, user_id)
    if user is None or not user.is_active:
        raise AppError("This reset link is invalid or has expired.", code="invalid_token")
    user.password_hash = hash_password(new_password)
    await revoke_all_sessions(db, "user", user.id)
    audit.record(
        db,
        tenant_id=tenant_id,
        actor=Actor("user", user.id, client.ip),
        action="auth.password_reset",
        entity="user",
        entity_id=user.id,
    )
    await db.flush()


# --- Invitations ------------------------------------------------------------------------


async def _load_invitation(db: AsyncSession, raw_token: str) -> tuple[Invitation, Role, Tenant]:
    invalid = AppError("This invitation link is invalid.", code="invitation_invalid")
    token = CompositeToken.parse(raw_token)
    if token is None:
        raise invalid
    await bind_tenant(db, token.tenant_id)
    invitation = await db.get(Invitation, token.record_id)
    if invitation is None or not constant_time_equal(
        hash_token(token.secret), invitation.token_hash
    ):
        raise invalid
    if invitation.accepted_at or invitation.revoked_at:
        raise AppError("This invitation has already been used.", code="invitation_used")
    if invitation.expires_at <= datetime.now(UTC):
        raise AppError("This invitation has expired. Ask for a new one.", code="invitation_expired")
    role = await db.get(Role, invitation.role_id)
    tenant = await tenants.get_current(db, invitation.tenant_id)
    if role is None or tenant.status != "active":
        raise invalid
    return invitation, role, tenant


async def preview_invitation(db: AsyncSession, raw_token: str) -> tuple[Invitation, Role, Tenant]:
    return await _load_invitation(db, raw_token)


async def accept_invitation(
    db: AsyncSession, raw_token: str, full_name: str, password: str, client: ClientInfo
) -> tuple[StaffIdentity, IssuedTokens]:
    invitation, role, tenant = await _load_invitation(db, raw_token)
    existing = (
        await db.execute(select(User).where(User.email == invitation.email))
    ).scalar_one_or_none()
    if existing is not None:
        raise ConflictError("This email already has an account here.", code="already_member")
    user = User(
        id=uuid.uuid4(),
        tenant_id=tenant.id,
        email=invitation.email,
        full_name=full_name,
        password_hash=hash_password(password),
        last_login_at=datetime.now(UTC),
    )
    db.add(user)
    await db.flush()
    db.add(UserRole(tenant_id=tenant.id, user_id=user.id, role_id=role.id))
    invitation.accepted_at = datetime.now(UTC)
    actor = Actor("user", user.id, client.ip)
    audit.record(
        db,
        tenant_id=tenant.id,
        actor=actor,
        action="invitation.accepted",
        entity="invitation",
        entity_id=invitation.id,
        diff={"email": invitation.email, "role": role.name},
    )
    audit.record(
        db,
        tenant_id=tenant.id,
        actor=actor,
        action="auth.login",
        entity="user",
        entity_id=user.id,
        diff={"method": "invitation"},
    )
    tokens = await _open_session(
        db, tenant_id=tenant.id, principal_type="user", principal_id=user.id, client=client
    )
    return await load_identity(db, user), tokens


# --- Customers (portal) -----------------------------------------------------------------


async def customer_login(
    db: AsyncSession, workspace: str, email: str, password: str, client: ClientInfo
) -> tuple[Customer, tenants.PublicTenant, IssuedTokens]:
    await _login_rate_limits("portal-login", workspace, email, client.ip)
    tenant = await _resolve_active_tenant(db, workspace)
    if tenant is None:
        verify_password(None, password)
        raise InvalidCredentials()
    customer = (
        await db.execute(select(Customer).where(Customer.email == email))
    ).scalar_one_or_none()
    password_ok = verify_password(customer.password_hash if customer else None, password)
    if customer is None or not password_ok:
        audit.record(
            db,
            tenant_id=tenant.id,
            actor=Actor("customer", customer.id if customer else None, client.ip),
            action="auth.login_failed",
            entity="customer",
            entity_id=customer.id if customer else None,
            diff={"email": email},
        )
        await db.commit()
        raise InvalidCredentials()
    await reset(f"portal-login:email:{workspace}:{email}")
    return customer, tenant, await _customer_signed_in(db, tenant, customer, client, "password")


async def _customer_signed_in(
    db: AsyncSession,
    tenant: tenants.PublicTenant,
    customer: Customer,
    client: ClientInfo,
    method: str,
) -> IssuedTokens:
    customer.last_login_at = datetime.now(UTC)
    audit.record(
        db,
        tenant_id=tenant.id,
        actor=Actor("customer", customer.id, client.ip),
        action="auth.login",
        entity="customer",
        entity_id=customer.id,
        diff={"method": method},
    )
    return await _open_session(
        db,
        tenant_id=tenant.id,
        principal_type="customer",
        principal_id=customer.id,
        client=client,
    )


def _otp_key(tenant_id: uuid.UUID, email: str) -> str:
    return f"otp:{tenant_id}:{sha256(email.encode()).hexdigest()}"


def _otp_digest(tenant_id: uuid.UUID, email: str, code: str) -> str:
    key = get_settings().jwt_secret.get_secret_value().encode()
    return hmac.new(key, f"{tenant_id}:{email}:{code}".encode(), sha256).hexdigest()


async def request_customer_otp(
    db: AsyncSession,
    workspace: str,
    email: str,
    client: ClientInfo,
    *,
    chat_id: uuid.UUID | None = None,
) -> Email | None:
    """Prepare a 6-digit sign-in code. Returns the email to send, or None when the
    customer doesn't exist (the caller sends it after responding, as for resets)."""
    settings = get_settings()
    await hit(f"otp:ip:{client.ip}", 30, 3600)
    await hit(f"otp:email:{workspace}:{email}", 5, 3600)
    tenant = await _resolve_active_tenant(db, workspace)
    if tenant is None:
        return None
    customer = (
        await db.execute(select(Customer).where(Customer.email == email))
    ).scalar_one_or_none()
    if customer is None and chat_id is None:
        return None
    code = f"{secrets.randbelow(1_000_000):06d}"
    key = _otp_key(tenant.id, email)
    if chat_id is not None:
        key += f":chat:{chat_id}"
    async with get_redis().pipeline(transaction=True) as pipe:
        pipe.delete(key)  # a new code replaces the old one and its attempt count
        pipe.hset(key, mapping={"digest": _otp_digest(tenant.id, email, code), "attempts": 0})
        pipe.expire(key, settings.otp_ttl_minutes * 60)
        await pipe.execute()
    return Email(
        to=email,
        subject=f"Your {tenant.name} sign-in code: {code}",
        body=(
            f"Your sign-in code for the {tenant.name} help centre is {code}.\n\n"
            f"It expires in {settings.otp_ttl_minutes} minutes. If you didn't ask for "
            "it, ignore this email."
        ),
    )


async def verify_customer_otp(
    db: AsyncSession,
    workspace: str,
    email: str,
    code: str,
    client: ClientInfo,
    *,
    chat_id: uuid.UUID | None = None,
) -> tuple[Customer, tenants.PublicTenant, IssuedTokens]:
    """Check an emailed code. Each code can be checked at most `otp_max_attempts` times,
    even by concurrent requests: the attempt is counted atomically before comparing."""
    settings = get_settings()
    invalid = UnauthorizedError("That code is incorrect or has expired.", code="invalid_code")
    await _login_rate_limits("otp-verify", workspace, email, client.ip)
    tenant = await _resolve_active_tenant(db, workspace)
    if tenant is None:
        raise invalid
    redis = get_redis()
    key = _otp_key(tenant.id, email)
    if chat_id is not None:
        key += f":chat:{chat_id}"
    async with redis.pipeline(transaction=True) as pipe:
        pipe.hincrby(key, "attempts", 1)
        pipe.hget(key, "digest")
        attempts, digest = await pipe.execute()
    if digest is None:
        # No live code. Remove only the counter HINCRBY created (an empty hash vanishes
        # by itself): deleting the whole key could wipe a code requested a moment ago.
        await redis.hdel(key, "attempts")
        raise invalid
    if int(attempts) > settings.otp_max_attempts:
        await redis.delete(key)
        raise invalid
    if not hmac.compare_digest(digest, _otp_digest(tenant.id, email, code)):
        if int(attempts) >= settings.otp_max_attempts:
            await redis.delete(key)  # that was the last allowed attempt
        raise invalid
    # Single use: only the request that removes the code signs in.
    if not await redis.delete(key):
        raise invalid
    customer = (
        await db.execute(select(Customer).where(Customer.email == email))
    ).scalar_one_or_none()
    if customer is None and chat_id is not None:
        await db.execute(
            pg_insert(Customer)
            .values(tenant_id=tenant.id, email=email)
            .on_conflict_do_nothing(index_elements=[Customer.tenant_id, Customer.email])
        )
        customer = (
            await db.execute(select(Customer).where(Customer.email == email))
        ).scalar_one_or_none()
    if customer is None:
        raise invalid
    return (
        customer,
        tenant,
        await _customer_signed_in(db, tenant, customer, client, "otp"),
    )
