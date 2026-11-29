"""Two tenants side by side: neither can read, change or delete the other's data.

Layer 1 goes through every endpoint that takes an ID with tenant A's token and tenant
B's IDs. Layer 2 runs raw SQL as the runtime app role, with no ORM in the way, to show
row-level security holds on its own.
"""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, ProgrammingError

from app.core.db import get_engine
from tests.helpers import add_member, create_customer, signup, upload_file
from tests.isolation.extra_tables import TABLES as ONBOARDING_TABLES

# Every tenant-owned table, so a new table without a policy fails this suite.
TENANT_TABLES = [
    "user",
    "role",
    "role_permission",
    "user_role",
    "customer",
    "auth_session",
    "invitation",
    "api_key",
    "audit_log",
]


@pytest.fixture
async def two_tenants(client, outbox):
    a = await signup(client)
    b = await signup(client)
    await add_member(client, a, "agent", outbox)
    await add_member(client, b, "agent", outbox)
    await client.post(
        "/api/v1/team/invitations",
        json={"email": "pending@b.test", "role": "viewer"},
        headers=b.headers,
    )
    await create_customer(a.tenant_id, "cust@a.test")
    await create_customer(b.tenant_id, "cust@b.test")
    for ws in (a, b):
        upload = await upload_file(client, ws, "t.csv", CSV)
        await client.post(f"/api/v1/onboarding/uploads/{upload['id']}/import", headers=ws.headers)
        await client.post(
            "/api/v1/departments/prefill", json={"upload_id": upload["id"]}, headers=ws.headers
        )
        ws.users["upload_id"] = upload["id"]  # type: ignore[assignment]
    return a, b


CSV = (
    b"Subject,Body,Team,Created\n"
    b"Refund,Please refund,Billing,2024-01-01\n"
    b"Empty,,Billing,2024-01-01\n"
    b"Crash,App crashes,Mobile,2024-01-02\n"
)
ALL_TABLES = [*TENANT_TABLES, *ONBOARDING_TABLES]


# --- Layer 1: endpoints -------------------------------------------------------------------


async def test_listings_only_show_own_tenant(client, two_tenants):
    a, b = two_tenants
    members = (await client.get("/api/v1/team/members", headers=a.headers)).json()["items"]
    assert {m["email"] for m in members} == {a.owner_email, a.users["agent"].email}
    invitations = (await client.get("/api/v1/team/invitations", headers=a.headers)).json()
    assert invitations["items"] == []
    audit = (await client.get("/api/v1/audit-log", headers=a.headers)).json()["items"]
    b_ids = {str(b.owner_id), str(b.users["agent"].id)}
    assert not any(e["actor_id"] in b_ids for e in audit)
    tenant = (await client.get("/api/v1/tenant", headers=a.headers)).json()
    assert tenant["id"] == str(a.tenant_id)


async def test_cannot_change_another_tenants_members(client, two_tenants):
    a, b = two_tenants
    target = b.users["agent"].id
    for method, path, body in [
        ("PATCH", f"/api/v1/team/members/{target}", {"role": "viewer"}),
        ("POST", f"/api/v1/team/members/{target}/deactivate", None),
        ("POST", f"/api/v1/team/members/{b.owner_id}/reactivate", None),
    ]:
        resp = await client.request(method, path, json=body, headers=a.headers)
        assert resp.status_code == 404, (path, resp.text)
    me = await client.get("/api/v1/auth/me", headers=b.users["agent"].headers)
    assert me.json()["roles"] == ["agent"]
    assert me.json()["user"]["is_active"] is True


async def test_cannot_revoke_another_tenants_invitation(client, two_tenants):
    a, b = two_tenants
    pending = (await client.get("/api/v1/team/invitations", headers=b.headers)).json()["items"]
    resp = await client.delete(f"/api/v1/team/invitations/{pending[0]['id']}", headers=a.headers)
    assert resp.status_code == 404
    still = (await client.get("/api/v1/team/invitations", headers=b.headers)).json()["items"]
    assert len(still) == 1


async def test_token_for_one_tenant_cannot_be_replayed_against_another(client, two_tenants):
    """A forged token naming tenant B but signed for A's session gets nowhere."""
    from app.core.security import AccessClaims, decode_access_token, issue_access_token

    a, b = two_tenants
    claims = decode_access_token(a.token)
    forged, _ = issue_access_token(
        AccessClaims("user", claims.principal_id, b.tenant_id, claims.session_id)
    )
    resp = await client.get("/api/v1/team/members", headers={"Authorization": f"Bearer {forged}"})
    assert resp.status_code == 401


async def test_same_email_in_two_tenants_is_two_accounts(client):
    a = await signup(client, email="shared@person.test")
    b = await signup(client, email="shared@person.test")
    assert a.owner_id != b.owner_id
    for ws in (a, b):
        resp = await client.post(
            "/api/v1/auth/login",
            json={"workspace": ws.slug, "email": "shared@person.test", "password": "Passw0rd!"},
        )
        assert resp.json()["tenant"]["id"] == str(ws.tenant_id)


# --- Layer 2: raw SQL as the app role -----------------------------------------------------


async def _as_app(tenant_id: uuid.UUID | None, sql: str, params: dict | None = None):
    async with get_engine().connect() as conn, conn.begin():
        if tenant_id is not None:
            await conn.execute(
                text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tenant_id)}
            )
        result = await conn.execute(text(sql), params or {})
        return result.all() if result.returns_rows else result.rowcount


async def test_app_role_is_not_owner_and_cannot_bypass_rls():
    rows = await _as_app(
        None,
        "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user",
    )
    assert rows == [(False, False)]
    owners = await _as_app(
        None,
        "SELECT count(*) FROM pg_tables WHERE schemaname = 'public' AND tableowner = current_user",
    )
    assert owners == [(0,)]


@pytest.mark.parametrize("table", ["tenant", *TENANT_TABLES, *ONBOARDING_TABLES])
async def test_every_tenant_table_has_rls_enabled(table):
    rows = await _as_app(
        None,
        "SELECT c.relrowsecurity, count(p.polname) FROM pg_class c "
        "LEFT JOIN pg_policy p ON p.polrelid = c.oid "
        "WHERE c.relname = :t AND c.relnamespace = 'public'::regnamespace "
        "GROUP BY c.relrowsecurity",
        {"t": table},
    )
    assert rows == [(True, 1)]


async def test_all_public_tables_are_covered_by_this_suite():
    rows = await _as_app(
        None,
        "SELECT tablename FROM pg_tables WHERE schemaname = 'public' "
        "AND tablename NOT IN ('alembic_version', 'permission', 'kpi_definition')",
    )
    from tests.isolation import extra_tables

    assert {r[0] for r in rows} == {"tenant", *TENANT_TABLES, *extra_tables.TABLES}


@pytest.mark.parametrize("table", ["tenant", *TENANT_TABLES, *ONBOARDING_TABLES])
async def test_no_tenant_context_sees_nothing(two_tenants, table):
    assert await _as_app(None, f'SELECT count(*) FROM "{table}"') == [(0,)]


@pytest.mark.parametrize("table", [*TENANT_TABLES, *ONBOARDING_TABLES])
async def test_raw_reads_are_scoped(two_tenants, table):
    a, b = two_tenants
    rows = await _as_app(a.tenant_id, f'SELECT DISTINCT tenant_id FROM "{table}"')
    assert {r[0] for r in rows} <= {a.tenant_id}
    rows = await _as_app(
        a.tenant_id, f'SELECT count(*) FROM "{table}" WHERE tenant_id = :b', {"b": b.tenant_id}
    )
    assert rows == [(0,)]


async def test_raw_tenant_row_is_scoped(two_tenants):
    a, _ = two_tenants
    rows = await _as_app(a.tenant_id, "SELECT id FROM tenant")
    assert rows == [(a.tenant_id,)]


@pytest.mark.parametrize(
    ("table", "column", "value"),
    [
        ("user", "full_name", "'pwned'"),
        ("customer", "tier", "'pwned'"),
        ("role", "name", "'pwned'"),
        ("auth_session", "revoked_at", "now()"),
        ("tenant", "name", "'pwned'"),
        ("department", "description", "'pwned'"),
        ("department_alias", "raw_value", "'pwned'"),
        ("sla_policy", "first_response_mins", "1"),
        ("business_hours", "timezone", "'UTC'"),
        ("dataset_upload", "status", "'failed'"),
        ("historical_ticket", "body", "'pwned'"),
        ("onboarding_state", "current_step", "'done'"),
    ],
)
async def test_raw_updates_and_deletes_cannot_touch_other_tenant(two_tenants, table, column, value):
    a, b = two_tenants
    key = "id" if table == "tenant" else "tenant_id"
    updated = await _as_app(
        a.tenant_id, f'UPDATE "{table}" SET {column} = {value} WHERE {key} = :b', {"b": b.tenant_id}
    )
    assert updated == 0
    if table != "tenant":
        deleted = await _as_app(
            a.tenant_id, f'DELETE FROM "{table}" WHERE tenant_id = :b', {"b": b.tenant_id}
        )
        assert deleted == 0
    remaining = await _as_app(b.tenant_id, f'SELECT count(*) FROM "{table}"')
    assert remaining[0][0] > 0


async def test_raw_insert_into_other_tenant_is_rejected(two_tenants):
    a, b = two_tenants
    with pytest.raises(DBAPIError, match="row-level security"):
        await _as_app(
            a.tenant_id,
            "INSERT INTO customer (tenant_id, email) VALUES (:b, 'sneaky@x.test')",
            {"b": b.tenant_id},
        )


async def test_raw_update_cannot_move_rows_to_another_tenant(two_tenants):
    a, b = two_tenants
    with pytest.raises(DBAPIError, match="row-level security"):
        await _as_app(a.tenant_id, "UPDATE customer SET tenant_id = :b", {"b": b.tenant_id})


async def test_audit_log_is_append_only_for_the_app(two_tenants):
    a, _ = two_tenants
    with pytest.raises(ProgrammingError, match="permission denied"):
        await _as_app(a.tenant_id, "UPDATE audit_log SET action = 'x'")
    with pytest.raises(ProgrammingError, match="permission denied"):
        await _as_app(a.tenant_id, "DELETE FROM audit_log")


async def test_permission_catalogue_is_read_only_for_the_app():
    with pytest.raises(ProgrammingError, match="permission denied"):
        await _as_app(None, "INSERT INTO permission (code) VALUES ('evil:all')")


async def test_tenant_context_does_not_leak_between_transactions(two_tenants):
    a, _ = two_tenants
    async with get_engine().connect() as conn:
        async with conn.begin():
            await conn.execute(
                text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(a.tenant_id)}
            )
            assert (await conn.execute(text("SELECT count(*) FROM tenant"))).scalar() == 1
        async with conn.begin():
            assert (await conn.execute(text("SELECT count(*) FROM tenant"))).scalar() == 0


async def test_customer_ids_are_scoped(two_tenants):
    from tests.helpers import customer_ids

    a, b = two_tenants
    a_ids, b_ids = await customer_ids(a.tenant_id), await customer_ids(b.tenant_id)
    assert len(a_ids) == 1
    assert len(b_ids) == 1
    assert set(a_ids).isdisjoint(b_ids)


# --- Onboarding endpoints -----------------------------------------------------------------


async def test_cannot_open_another_tenants_upload_by_url(client, two_tenants):
    a, b = two_tenants
    b_upload = b.users["upload_id"]
    for method, path in [
        ("GET", f"/api/v1/onboarding/uploads/{b_upload}"),
        ("GET", f"/api/v1/onboarding/uploads/{b_upload}/rejected.csv"),
        ("POST", f"/api/v1/onboarding/uploads/{b_upload}/import"),
    ]:
        resp = await client.request(method, path, headers=a.headers)
        assert resp.status_code == 404, (path, resp.text)
    resp = await client.post(
        f"/api/v1/onboarding/uploads/{b_upload}/mapping",
        json={"mapping": {"Body": "text", "Created": "created_at"}},
        headers=a.headers,
    )
    assert resp.status_code == 404
    resp = await client.post(
        "/api/v1/departments/prefill", json={"upload_id": b_upload}, headers=a.headers
    )
    assert resp.status_code == 404
    listing = (await client.get("/api/v1/onboarding/uploads", headers=a.headers)).json()["items"]
    assert [u["id"] for u in listing] == [a.users["upload_id"]]


async def test_cannot_touch_another_tenants_departments(client, two_tenants):
    a, b = two_tenants
    b_depts = (await client.get("/api/v1/departments", headers=b.headers)).json()["items"]
    a_depts = (await client.get("/api/v1/departments", headers=a.headers)).json()["items"]
    assert {d["id"] for d in a_depts}.isdisjoint({d["id"] for d in b_depts})
    target = b_depts[0]["id"]
    resp = await client.patch(
        f"/api/v1/departments/{target}", json={"name": "pwned"}, headers=a.headers
    )
    assert resp.status_code == 404
    assert (
        await client.delete(f"/api/v1/departments/{target}", headers=a.headers)
    ).status_code == 404
    resp = await client.post(
        "/api/v1/departments/merge",
        json={"source_id": target, "target_id": a_depts[0]["id"]},
        headers=a.headers,
    )
    assert resp.status_code == 404
    after = (await client.get("/api/v1/departments", headers=b.headers)).json()["items"]
    assert after == b_depts


async def test_onboarding_state_and_sla_are_per_tenant(client, two_tenants):
    a, b = two_tenants
    policies = [
        {"priority": p, "first_response_mins": 5, "resolution_mins": 10}
        for p in ("P1", "P2", "P3", "P4")
    ]
    await client.put("/api/v1/sla-policies", json={"items": policies}, headers=a.headers)
    b_sla = (await client.get("/api/v1/sla-policies", headers=b.headers)).json()["items"]
    assert b_sla[0]["first_response_mins"] == 60
    a_state = (await client.get("/api/v1/onboarding/state", headers=a.headers)).json()
    b_state = (await client.get("/api/v1/onboarding/state", headers=b.headers)).json()
    assert a_state["active_upload_id"] != b_state["active_upload_id"]
    assert a_state["summary"]["tickets_imported"] == 2
