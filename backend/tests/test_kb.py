"""Knowledge-base articles (M4)."""

import uuid

from sqlalchemy import select

from app.core.db import get_sessionmaker
from app.core.tenancy import bind_tenant
from app.models import KbArticle
from tests.helpers import add_member, signup
from tests.tree_helpers import customer_headers


async def test_article_lifecycle(client):
    ws = await signup(client)
    resp = await client.post(
        "/api/v1/kb-articles",
        json={"title": "Refund policy", "body_md": "# Refunds\n\nWithin 30 days."},
        headers=ws.headers,
    )
    assert resp.status_code == 201, resp.text
    article = resp.json()
    assert (article["status"], article["slug"]) == ("draft", "refund-policy")
    async with get_sessionmaker()() as db:
        await bind_tenant(db, ws.tenant_id)
        stored = (await db.execute(select(KbArticle))).scalars().one()
        assert stored.embedding is not None
        assert len(stored.embedding) == 384
        first = list(stored.embedding)

    resp = await client.patch(
        f"/api/v1/kb-articles/{article['id']}",
        json={"body_md": "Within 14 days."},
        headers=ws.headers,
    )
    assert resp.status_code == 200
    async with get_sessionmaker()() as db:
        await bind_tenant(db, ws.tenant_id)
        stored = (await db.execute(select(KbArticle))).scalars().one()
        assert list(stored.embedding) != first  # re-embedded on save

    resp = await client.post(f"/api/v1/kb-articles/{article['id']}/publish", headers=ws.headers)
    assert resp.json()["status"] == "published"
    assert resp.json()["published_at"]
    listed = (await client.get("/api/v1/kb-articles?status=published", headers=ws.headers)).json()[
        "items"
    ]
    assert [a["id"] for a in listed] == [article["id"]]
    resp = await client.post(f"/api/v1/kb-articles/{article['id']}/unpublish", headers=ws.headers)
    assert resp.json()["status"] == "draft"
    assert (await client.get("/api/v1/kb-articles?status=published", headers=ws.headers)).json()[
        "items"
    ] == []
    assert (
        await client.delete(f"/api/v1/kb-articles/{article['id']}", headers=ws.headers)
    ).status_code == 204
    assert (
        await client.get(f"/api/v1/kb-articles/{article['id']}", headers=ws.headers)
    ).status_code == 404


async def test_slugs_are_unique_per_tenant(client):
    ws = await signup(client)
    a = (
        await client.post("/api/v1/kb-articles", json={"title": "Same"}, headers=ws.headers)
    ).json()
    b = (
        await client.post("/api/v1/kb-articles", json={"title": "Same"}, headers=ws.headers)
    ).json()
    assert (a["slug"], b["slug"]) == ("same", "same-2")
    other = await signup(client)
    c = (
        await client.post("/api/v1/kb-articles", json={"title": "Same"}, headers=other.headers)
    ).json()
    assert c["slug"] == "same"


async def test_article_validation(client):
    ws = await signup(client)
    for body in [{"title": ""}, {"title": "x" * 161}, {}, {"title": "ok", "body_md": "x" * 50_001}]:
        resp = await client.post("/api/v1/kb-articles", json=body, headers=ws.headers)
        assert resp.status_code == 422, body
    article = (
        await client.post("/api/v1/kb-articles", json={"title": "ok"}, headers=ws.headers)
    ).json()
    resp = await client.patch(
        f"/api/v1/kb-articles/{article['id']}", json={"title": None}, headers=ws.headers
    )
    assert resp.status_code == 422


async def test_agents_read_only_and_auth_required(client, outbox):
    ws = await signup(client)
    agent = await add_member(client, ws, "agent", outbox)
    article = (
        await client.post("/api/v1/kb-articles", json={"title": "Guide"}, headers=ws.headers)
    ).json()
    assert (await client.get("/api/v1/kb-articles", headers=agent.headers)).status_code == 200
    assert (
        await client.get(f"/api/v1/kb-articles/{article['id']}", headers=agent.headers)
    ).status_code == 200
    for method, path, body in [
        ("POST", "/api/v1/kb-articles", {"title": "x"}),
        ("PATCH", f"/api/v1/kb-articles/{article['id']}", {"title": "x"}),
        ("POST", f"/api/v1/kb-articles/{article['id']}/publish", None),
        ("DELETE", f"/api/v1/kb-articles/{article['id']}", None),
    ]:
        assert (
            await client.request(method, path, json=body, headers=agent.headers)
        ).status_code == 403
        assert (await client.request(method, path, json=body)).status_code == 401
    customer = await customer_headers(client, ws)
    assert (await client.get("/api/v1/kb-articles", headers=customer)).status_code == 403


async def test_another_tenants_articles_are_invisible(client):
    a = await signup(client)
    b = await signup(client)
    article = (
        await client.post("/api/v1/kb-articles", json={"title": "Private"}, headers=a.headers)
    ).json()
    assert (await client.get("/api/v1/kb-articles", headers=b.headers)).json()["items"] == []
    for method, path, body in [
        ("GET", f"/api/v1/kb-articles/{article['id']}", None),
        ("PATCH", f"/api/v1/kb-articles/{article['id']}", {"title": "pwned"}),
        ("POST", f"/api/v1/kb-articles/{article['id']}/publish", None),
        ("DELETE", f"/api/v1/kb-articles/{article['id']}", None),
    ]:
        assert (await client.request(method, path, json=body, headers=b.headers)).status_code == 404
    assert (
        await client.get(f"/api/v1/kb-articles/{uuid.uuid4()}", headers=a.headers)
    ).status_code == 404
    still = (await client.get(f"/api/v1/kb-articles/{article['id']}", headers=a.headers)).json()
    assert still["title"] == "Private"
