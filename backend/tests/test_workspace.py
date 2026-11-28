import pytest

from tests.helpers import add_member, signup


async def test_get_and_update_tenant(client):
    ws = await signup(client)
    resp = await client.get("/api/v1/tenant", headers=ws.headers)
    assert resp.status_code == 200
    assert resp.json()["slug"] == ws.slug
    resp = await client.patch(
        "/api/v1/tenant", json={"brand_color": "#7c3aed", "name": "Renamed"}, headers=ws.headers
    )
    assert resp.status_code == 200
    assert resp.json()["brand_color"] == "#7c3aed"
    audit = await client.get(
        "/api/v1/audit-log", params={"action": "tenant.updated"}, headers=ws.headers
    )
    assert audit.json()["items"][0]["diff"]["name"]["to"] == "Renamed"


@pytest.mark.parametrize(
    "body", [{"brand_color": "red"}, {"logo_url": "http://insecure.test/x.png"}, {"name": ""}]
)
async def test_update_tenant_validation(client, body):
    ws = await signup(client)
    assert (await client.patch("/api/v1/tenant", json=body, headers=ws.headers)).status_code == 422


async def test_workspace_permissions(client, outbox):
    ws = await signup(client)
    viewer = await add_member(client, ws, "viewer", outbox)
    assert (await client.get("/api/v1/tenant", headers=viewer.headers)).status_code == 200
    resp = await client.patch("/api/v1/tenant", json={"name": "X"}, headers=viewer.headers)
    assert resp.status_code == 403
    assert (await client.get("/api/v1/audit-log", headers=viewer.headers)).status_code == 403
    assert (await client.get("/api/v1/tenant")).status_code == 401
    assert (await client.get("/api/v1/audit-log")).status_code == 401


async def test_audit_log_paging(client):
    ws = await signup(client)
    for name in ("A", "B", "C"):
        await client.patch("/api/v1/tenant", json={"name": name}, headers=ws.headers)
    page = await client.get("/api/v1/audit-log", params={"limit": 2}, headers=ws.headers)
    items = page.json()["items"]
    assert len(items) == 2
    older = await client.get(
        "/api/v1/audit-log", params={"before": items[-1]["at"]}, headers=ws.headers
    )
    assert all(i["at"] < items[-1]["at"] for i in older.json()["items"])


async def test_tenant_patch_rejects_null_name_but_clears_optional_fields(client):
    ws = await signup(client)
    resp = await client.patch("/api/v1/tenant", json={"name": None}, headers=ws.headers)
    assert resp.status_code == 422
    resp = await client.patch("/api/v1/tenant", json={"industry": None}, headers=ws.headers)
    assert resp.status_code == 200
    assert resp.json()["industry"] is None
