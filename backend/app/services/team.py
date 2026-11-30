"""Team management: members, roles and invitations."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.email import Email, send_email
from app.core.errors import ConflictError, ForbiddenError, NotFoundError, UnauthorizedError
from app.core.security import CompositeToken, hash_token, new_secret
from app.models import Department, Invitation, Role, Tenant, User, UserRole
from app.services import audit
from app.services.audit import Actor
from app.services.auth import StaffIdentity, revoke_all_sessions
from app.services.permissions import DEFAULT_ROLES, ROLE_ORDER


async def _roles_by_name(db: AsyncSession) -> dict[str, Role]:
    return {r.name: r for r in (await db.execute(select(Role))).scalars()}


async def list_members(db: AsyncSession) -> list[tuple[User, str | None]]:
    rows = (
        await db.execute(
            select(User, Role.name)
            .outerjoin(UserRole, UserRole.user_id == User.id)
            .outerjoin(Role, Role.id == UserRole.role_id)
            .order_by(User.created_at)
        )
    ).all()
    # One role per member in Stage A; if several, show the most privileged.
    best: dict[uuid.UUID, tuple[User, str | None]] = {}
    for user, role in rows:
        current = best.get(user.id)
        if current is None or (
            role is not None
            and (current[1] is None or ROLE_ORDER.index(role) < ROLE_ORDER.index(current[1]))
        ):
            best[user.id] = (user, role)
    return list(best.values())


async def _member(db: AsyncSession, member_id: uuid.UUID) -> tuple[User, list[str]]:
    user = await db.get(User, member_id)
    if user is None:
        raise NotFoundError("Team member not found.")
    names = (
        await db.execute(
            select(Role.name)
            .join(UserRole, UserRole.role_id == Role.id)
            .where(UserRole.user_id == member_id)
        )
    ).scalars()
    return user, list(names)


async def _active_owner_count(db: AsyncSession) -> int:
    return int(
        (
            await db.execute(
                select(func.count())
                .select_from(UserRole)
                .join(Role, Role.id == UserRole.role_id)
                .join(User, User.id == UserRole.user_id)
                .where(Role.name == "owner", User.is_active.is_(True))
            )
        ).scalar_one()
    )


def _require_owner_for(actor: StaffIdentity, *roles: str | None) -> None:
    if "owner" in roles and "owner" not in actor.roles:
        raise ForbiddenError(
            "Only an owner can grant or remove the owner role.", code="owner_required"
        )


async def _lock_membership(db: AsyncSession, actor: StaffIdentity) -> None:
    """Serialise role and status changes within one tenant.

    The last-owner rule counts owners and then writes, so two owners demoting or
    deactivating each other at the same moment could both pass the check. A
    transaction-scoped advisory lock per tenant makes the second request wait for the
    first to commit and then see its effect. The actor is re-checked under the lock in
    case the other request just removed their access.
    """
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"apuris:membership:{actor.tenant.id}"},
    )
    await db.refresh(actor.user, ["is_active"])
    if not actor.user.is_active:
        raise UnauthorizedError("Your session has ended. Sign in again.", code="session_expired")
    current = await _member(db, actor.user.id)
    actor.roles = sorted(current[1])
    if not any("team:write" in DEFAULT_ROLES.get(role, []) for role in actor.roles):
        raise ForbiddenError(
            "You don't have permission to do this.",
            code="permission_denied",
            details={"permission": "team:write"},
        )


async def change_role(
    db: AsyncSession, actor: StaffIdentity, member_id: uuid.UUID, role_name: str, ip: str | None
) -> tuple[User, str]:
    if member_id == actor.user.id:
        raise ForbiddenError("You can't change your own role.", code="cannot_change_self")
    await _lock_membership(db, actor)
    user, current = await _member(db, member_id)
    previous = current[0] if current else None
    _require_owner_for(actor, previous, role_name)
    if previous == role_name:
        return user, role_name
    if previous == "owner" and user.is_active and await _active_owner_count(db) <= 1:
        raise ConflictError("A workspace needs at least one owner.", code="last_owner")
    roles = await _roles_by_name(db)
    await db.execute(delete(UserRole).where(UserRole.user_id == user.id))
    db.add(UserRole(tenant_id=user.tenant_id, user_id=user.id, role_id=roles[role_name].id))
    audit.record(
        db,
        tenant_id=user.tenant_id,
        actor=Actor("user", actor.user.id, ip),
        action="member.role_changed",
        entity="user",
        entity_id=user.id,
        diff={"role": {"from": previous, "to": role_name}},
    )
    await db.flush()
    return user, role_name


async def set_active(
    db: AsyncSession, actor: StaffIdentity, member_id: uuid.UUID, active: bool, ip: str | None
) -> tuple[User, str | None]:
    if member_id == actor.user.id:
        raise ForbiddenError("You can't deactivate yourself.", code="cannot_change_self")
    await _lock_membership(db, actor)
    user, current = await _member(db, member_id)
    role = current[0] if current else None
    _require_owner_for(actor, role)
    if user.is_active == active:
        return user, role
    if not active and role == "owner" and await _active_owner_count(db) <= 1:
        raise ConflictError("A workspace needs at least one owner.", code="last_owner")
    user.is_active = active
    if not active:
        await revoke_all_sessions(db, "user", user.id)
    audit.record(
        db,
        tenant_id=user.tenant_id,
        actor=Actor("user", actor.user.id, ip),
        action="member.reactivated" if active else "member.deactivated",
        entity="user",
        entity_id=user.id,
    )
    await db.flush()
    return user, role


async def set_department(
    db: AsyncSession,
    actor: StaffIdentity,
    member_id: uuid.UUID,
    department_id: uuid.UUID | None,
    ip: str | None,
) -> tuple[User, str | None]:
    user, roles = await _member(db, member_id)
    if department_id is not None:
        department = await db.get(Department, department_id)
        if department is None or not department.is_active:
            raise NotFoundError("Department not found.")
    previous = user.department_id
    user.department_id = department_id
    audit.record(
        db,
        tenant_id=user.tenant_id,
        actor=Actor("user", actor.user.id, ip),
        action="member.department_changed",
        entity="user",
        entity_id=user.id,
        diff={
            "department_id": {
                "from": str(previous) if previous else None,
                "to": str(department_id) if department_id else None,
            }
        },
    )
    await db.flush()
    return user, roles[0] if roles else None


async def list_invitations(db: AsyncSession) -> list[tuple[Invitation, str]]:
    now = datetime.now(UTC)
    rows = (
        await db.execute(
            select(Invitation, Role.name)
            .join(Role, Role.id == Invitation.role_id)
            .where(
                Invitation.accepted_at.is_(None),
                Invitation.revoked_at.is_(None),
                Invitation.expires_at > now,
            )
            .order_by(Invitation.created_at.desc())
        )
    ).all()
    return [(inv, name) for inv, name in rows]


async def invite(
    db: AsyncSession, actor: StaffIdentity, email: str, role_name: str, ip: str | None
) -> tuple[Invitation, str]:
    """Create an invitation and email its single-use link. Returns it with its link."""
    settings = get_settings()
    _require_owner_for(actor, role_name)
    member = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if member is not None:
        raise ConflictError("This person is already on the team.", code="already_member")

    now = datetime.now(UTC)
    # A new invitation replaces any pending one for the same address.
    pending = (
        await db.execute(
            select(Invitation).where(
                Invitation.email == email,
                Invitation.accepted_at.is_(None),
                Invitation.revoked_at.is_(None),
            )
        )
    ).scalars()
    for old in pending:
        old.revoked_at = now

    roles = await _roles_by_name(db)
    secret = new_secret()
    invitation = Invitation(
        id=uuid.uuid4(),
        tenant_id=actor.tenant.id,
        email=email,
        role_id=roles[role_name].id,
        token_hash=hash_token(secret),
        invited_by=actor.user.id,
        expires_at=now + timedelta(hours=settings.invitation_ttl_hours),
    )
    db.add(invitation)
    audit.record(
        db,
        tenant_id=actor.tenant.id,
        actor=Actor("user", actor.user.id, ip),
        action="invitation.created",
        entity="invitation",
        entity_id=invitation.id,
        diff={"email": email, "role": role_name},
    )
    await db.flush()
    token = CompositeToken(actor.tenant.id, invitation.id, secret).encode()
    link = f"{settings.console_base_url}/accept-invite?token={token}"
    return invitation, link


async def send_invitation_email(tenant: Tenant, inviter: User, email: str, link: str) -> None:
    hours = get_settings().invitation_ttl_hours
    await send_email(
        Email(
            to=email,
            subject=f"{inviter.full_name} invited you to {tenant.name} on Apuris",
            body=(
                f"{inviter.full_name} invited you to join the {tenant.name} workspace on "
                f"Apuris.\n\nSet your password with this link (valid for {hours} hours):\n\n"
                f"{link}\n"
            ),
        )
    )


async def revoke_invitation(
    db: AsyncSession, actor: StaffIdentity, invitation_id: uuid.UUID, ip: str | None
) -> None:
    invitation = await db.get(Invitation, invitation_id)
    if invitation is None or invitation.accepted_at or invitation.revoked_at:
        raise NotFoundError("Invitation not found.")
    role = await db.get(Role, invitation.role_id)
    _require_owner_for(actor, role.name if role else None)
    invitation.revoked_at = datetime.now(UTC)
    audit.record(
        db,
        tenant_id=actor.tenant.id,
        actor=Actor("user", actor.user.id, ip),
        action="invitation.revoked",
        entity="invitation",
        entity_id=invitation.id,
        diff={"email": invitation.email},
    )
    await db.flush()
