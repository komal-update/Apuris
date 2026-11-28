import uuid

import pytest

from tests.helpers import PASSWORD, add_member, signup, token_from


async def test_invitation_flow(client, outbox):
    ws = await signup(client)
    resp = await client.post(
        "/api/v1/team/invitations",
        json={"email": "New.Agent@Example.test", "role": "agent"},
        headers=ws.headers,
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["email"] == "new.agent@example.test"
    assert outbox[-1].to == "new.agent@example.test"
    token = token_from(outbox[-1].body)

    preview = await client.get(f"/api/v1/auth/invitations/{token}")
    assert preview.status_code == 200
    assert preview.json()["role"] == "agent"
    assert preview.json()["workspace"] == ws.slug

    pending = await client.get("/api/v1/team/invitations", headers=ws.headers)
    assert [i["email"] for i in pending.json()["items"]] == ["new.agent@example.test"]

    resp = await client.post(
        "/api/v1/auth/invitations/accept",
        json={"token": token, "full_name": "Nia Agent", "password": PASSWORD},
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["roles"] == ["agent"]
    assert "team:write" not in resp.json()["permissions"]

    # Single use.
    again = await client.post(
        "/api/v1/auth/invitations/accept",
        json={"token": token, "full_name": "Nia Agent", "password": PASSWORD},
    )
    assert again.status_code == 400
    assert again.json()["error"]["code"] == "invitation_used"

    members = await client.get("/api/v1/team/members", headers=ws.headers)
    assert {m["role"] for m in members.json()["items"]} == {"owner", "agent"}
    audit = await client.get("/api/v1/audit-log", headers=ws.headers)
    actions = {e["action"] for e in audit.json()["items"]}
    assert {"invitation.created", "invitation.accepted"} <= actions


@pytest.mark.parametrize("token", ["short", "x" * 40, f"{uuid.uuid4().hex}.{uuid.uuid4().hex}.s"])
async def test_invalid_invitation_tokens(client, token):
    resp = await client.get(f"/api/v1/auth/invitations/{token}")
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "invitation_invalid"


async def test_expired_invitation(client, outbox, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "invitation_ttl_hours", -1)
    ws = await signup(client)
    await client.post(
        "/api/v1/team/invitations",
        json={"email": "late@x.test", "role": "viewer"},
        headers=ws.headers,
    )
    resp = await client.get(f"/api/v1/auth/invitations/{token_from(outbox[-1].body)}")
    assert resp.json()["error"]["code"] == "invitation_expired"


async def test_new_invitation_replaces_pending_one(client, outbox):
    ws = await signup(client)
    for role in ("viewer", "agent"):
        await client.post(
            "/api/v1/team/invitations",
            json={"email": "twice@x.test", "role": role},
            headers=ws.headers,
        )
    first, second = token_from(outbox[0].body), token_from(outbox[1].body)
    assert (await client.get(f"/api/v1/auth/invitations/{first}")).status_code == 400
    assert (await client.get(f"/api/v1/auth/invitations/{second}")).json()["role"] == "agent"


async def test_cannot_invite_existing_member(client):
    ws = await signup(client)
    resp = await client.post(
        "/api/v1/team/invitations",
        json={"email": ws.owner_email, "role": "admin"},
        headers=ws.headers,
    )
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "already_member"


async def test_revoke_invitation(client, outbox):
    ws = await signup(client)
    resp = await client.post(
        "/api/v1/team/invitations",
        json={"email": "gone@x.test", "role": "viewer"},
        headers=ws.headers,
    )
    inv_id = resp.json()["id"]
    assert (
        await client.delete(f"/api/v1/team/invitations/{inv_id}", headers=ws.headers)
    ).status_code == 204
    token = token_from(outbox[-1].body)
    assert (await client.get(f"/api/v1/auth/invitations/{token}")).status_code == 400
    assert (
        await client.delete(f"/api/v1/team/invitations/{inv_id}", headers=ws.headers)
    ).status_code == 404


async def test_invite_validation(client):
    ws = await signup(client)
    resp = await client.post(
        "/api/v1/team/invitations",
        json={"email": "x@x.test", "role": "superuser"},
        headers=ws.headers,
    )
    assert resp.status_code == 422


@pytest.mark.parametrize("role", ["agent", "viewer"])
async def test_read_only_roles_cannot_manage_the_team(client, outbox, role):
    ws = await signup(client)
    member = await add_member(client, ws, role, outbox)
    assert (await client.get("/api/v1/team/members", headers=member.headers)).status_code == 200
    resp = await client.post(
        "/api/v1/team/invitations",
        json={"email": "x@x.test", "role": "viewer"},
        headers=member.headers,
    )
    assert resp.status_code == 403
    assert resp.json()["error"] == {
        "code": "permission_denied",
        "message": "You don't have permission to do this.",
        "details": {"permission": "team:write"},
    }
    resp = await client.patch(
        f"/api/v1/team/members/{ws.owner_id}", json={"role": "viewer"}, headers=member.headers
    )
    assert resp.status_code == 403


async def test_team_endpoints_require_auth(client):
    for method, path in [
        ("GET", "/api/v1/team/members"),
        ("GET", "/api/v1/team/invitations"),
        ("POST", "/api/v1/team/invitations"),
        ("PATCH", f"/api/v1/team/members/{uuid.uuid4()}"),
        ("POST", f"/api/v1/team/members/{uuid.uuid4()}/deactivate"),
    ]:
        resp = await client.request(method, path, json={})
        assert resp.status_code == 401, path


async def test_change_role(client, outbox):
    ws = await signup(client)
    agent = await add_member(client, ws, "agent", outbox)
    resp = await client.patch(
        f"/api/v1/team/members/{agent.id}", json={"role": "admin"}, headers=ws.headers
    )
    assert resp.status_code == 200
    assert resp.json()["role"] == "admin"
    me = await client.get("/api/v1/auth/me", headers=agent.headers)
    assert me.json()["roles"] == ["admin"]
    audit = await client.get(
        "/api/v1/audit-log", params={"action": "member.role_changed"}, headers=ws.headers
    )
    assert audit.json()["items"][0]["diff"] == {"role": {"from": "agent", "to": "admin"}}


async def test_role_change_rules(client, outbox):
    ws = await signup(client)
    admin = await add_member(client, ws, "admin", outbox)
    agent = await add_member(client, ws, "agent", outbox)

    # Nobody changes their own role.
    resp = await client.patch(
        f"/api/v1/team/members/{ws.owner_id}", json={"role": "admin"}, headers=ws.headers
    )
    assert resp.json()["error"]["code"] == "cannot_change_self"
    # Only owners grant or remove the owner role.
    resp = await client.patch(
        f"/api/v1/team/members/{agent.id}", json={"role": "owner"}, headers=admin.headers
    )
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "owner_required"
    resp = await client.patch(
        f"/api/v1/team/members/{ws.owner_id}", json={"role": "viewer"}, headers=admin.headers
    )
    assert resp.json()["error"]["code"] == "owner_required"
    resp = await client.post(
        "/api/v1/team/invitations",
        json={"email": "o@x.test", "role": "owner"},
        headers=admin.headers,
    )
    assert resp.json()["error"]["code"] == "owner_required"
    # Admins can manage non-owners.
    resp = await client.patch(
        f"/api/v1/team/members/{agent.id}", json={"role": "viewer"}, headers=admin.headers
    )
    assert resp.status_code == 200
    # Unknown member.
    resp = await client.patch(
        f"/api/v1/team/members/{uuid.uuid4()}", json={"role": "viewer"}, headers=ws.headers
    )
    assert resp.status_code == 404


async def test_owner_role_is_always_held_by_someone(client, outbox):
    ws = await signup(client)
    second = await add_member(client, ws, "owner", outbox)
    admin = await add_member(client, ws, "admin", outbox)
    # With two owners, one owner can demote the other.
    resp = await client.patch(
        f"/api/v1/team/members/{second.id}", json={"role": "admin"}, headers=ws.headers
    )
    assert resp.status_code == 200
    # The remaining owner can't demote or deactivate themself, and admins can't touch them.
    resp = await client.post(f"/api/v1/team/members/{ws.owner_id}/deactivate", headers=ws.headers)
    assert resp.json()["error"]["code"] == "cannot_change_self"
    resp = await client.post(
        f"/api/v1/team/members/{ws.owner_id}/deactivate", headers=admin.headers
    )
    assert resp.json()["error"]["code"] == "owner_required"


async def test_last_owner_guard_in_service(client, outbox):
    """Defence in depth: the service refuses to leave a workspace without an owner."""
    from app.core.db import get_sessionmaker
    from app.core.errors import ConflictError
    from app.core.tenancy import bind_tenant
    from app.models import User
    from app.services import auth as auth_service
    from app.services import team

    ws = await signup(client)
    admin = await add_member(client, ws, "admin", outbox)
    async with get_sessionmaker()() as db:
        await bind_tenant(db, ws.tenant_id)
        actor = await auth_service.load_identity(db, await db.get(User, admin.id))
        actor.roles = ["owner"]  # pretend a concurrent change made the admin an owner
        with pytest.raises(ConflictError):
            await team.set_active(db, actor, ws.owner_id, False, None)
        with pytest.raises(ConflictError):
            await team.change_role(db, actor, ws.owner_id, "viewer", None)


async def test_deactivate_and_reactivate(client, outbox):
    ws = await signup(client)
    viewer = await add_member(client, ws, "viewer", outbox)
    resp = await client.post(f"/api/v1/team/members/{viewer.id}/deactivate", headers=ws.headers)
    assert resp.status_code == 200
    assert resp.json()["is_active"] is False
    assert (await client.get("/api/v1/auth/me", headers=viewer.headers)).status_code == 401
    resp = await client.post(f"/api/v1/team/members/{viewer.id}/reactivate", headers=ws.headers)
    assert resp.json()["is_active"] is True
    resp = await client.post(
        "/api/v1/auth/login",
        json={"workspace": ws.slug, "email": viewer.email, "password": PASSWORD},
    )
    assert resp.status_code == 200
    resp = await client.post(f"/api/v1/team/members/{ws.owner_id}/deactivate", headers=ws.headers)
    assert resp.json()["error"]["code"] == "cannot_change_self"
