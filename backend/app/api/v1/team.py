"""Team members, roles and invitations."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Response, status

from app.api.deps import DB, Staff, require_permission
from app.models import Invitation, User
from app.schemas.team import (
    ChangeDepartmentRequest,
    ChangeRoleRequest,
    InvitationList,
    InvitationOut,
    InviteRequest,
    MemberList,
    MemberOut,
)
from app.services import team

router = APIRouter(prefix="/team", tags=["team"])

TeamRead = Annotated[Staff, Depends(require_permission("team:read"))]
TeamWrite = Annotated[Staff, Depends(require_permission("team:write"))]


def _member(user: User, role: str | None) -> MemberOut:
    return MemberOut(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=role,
        department_id=user.department_id,
        is_active=user.is_active,
        last_login_at=user.last_login_at,
        created_at=user.created_at,
    )


def _invitation(invitation: Invitation, role: str) -> InvitationOut:
    return InvitationOut(
        id=invitation.id,
        email=invitation.email,
        role=role,
        expires_at=invitation.expires_at,
        created_at=invitation.created_at,
    )


@router.get("/members", response_model=MemberList, summary="List team members")
async def list_members(db: DB, _: TeamRead) -> MemberList:
    return MemberList(items=[_member(u, r) for u, r in await team.list_members(db)])


@router.patch(
    "/members/{member_id}", response_model=MemberOut, summary="Change a team member's role"
)
async def change_member_role(
    member_id: uuid.UUID, body: ChangeRoleRequest, db: DB, staff: TeamWrite
) -> MemberOut:
    user, role = await team.change_role(db, staff, member_id, body.role, staff.ip)
    await db.commit()
    return _member(user, role)


@router.patch(
    "/members/{member_id}/department",
    response_model=MemberOut,
    summary="Assign a team member to a department",
)
async def change_member_department(
    member_id: uuid.UUID, body: ChangeDepartmentRequest, db: DB, staff: TeamWrite
) -> MemberOut:
    user, role = await team.set_department(db, staff, member_id, body.department_id, staff.ip)
    await db.commit()
    return _member(user, role)


@router.post(
    "/members/{member_id}/deactivate",
    response_model=MemberOut,
    summary="Deactivate a team member and sign them out everywhere",
)
async def deactivate_member(member_id: uuid.UUID, db: DB, staff: TeamWrite) -> MemberOut:
    user, role = await team.set_active(db, staff, member_id, False, staff.ip)
    await db.commit()
    return _member(user, role)


@router.post(
    "/members/{member_id}/reactivate", response_model=MemberOut, summary="Reactivate a member"
)
async def reactivate_member(member_id: uuid.UUID, db: DB, staff: TeamWrite) -> MemberOut:
    user, role = await team.set_active(db, staff, member_id, True, staff.ip)
    await db.commit()
    return _member(user, role)


@router.get("/invitations", response_model=InvitationList, summary="List pending invitations")
async def list_invitations(db: DB, _: TeamRead) -> InvitationList:
    return InvitationList(items=[_invitation(i, r) for i, r in await team.list_invitations(db)])


@router.post(
    "/invitations",
    response_model=InvitationOut,
    status_code=status.HTTP_201_CREATED,
    summary="Invite someone by email",
)
async def create_invitation(body: InviteRequest, db: DB, staff: TeamWrite) -> InvitationOut:
    invitation, link = await team.invite(db, staff, body.email, body.role, staff.ip)
    await db.commit()
    await team.send_invitation_email(staff.tenant, staff.user, invitation.email, link)
    return _invitation(invitation, body.role)


@router.delete(
    "/invitations/{invitation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Revoke a pending invitation",
)
async def revoke_invitation(invitation_id: uuid.UUID, db: DB, staff: TeamWrite) -> Response:
    await team.revoke_invitation(db, staff, invitation_id, staff.ip)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
