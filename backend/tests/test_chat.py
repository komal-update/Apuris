"""Scripted conversations and chat ownership, persistence and handoff checks."""

import re
import uuid
from datetime import timedelta
from pathlib import Path

import pytest
import yaml
from httpx import ASGITransport, AsyncClient
from apuris_ml.llm import HeuristicLLM, SupportQuote
from sqlalchemy import select, update

from app.core.db import get_sessionmaker
from app.core.tenancy import bind_tenant
from app.models import BotAttempt, ChatMessage, ChatSession, ChatSettings, KbArticle
from app.services import chat, chat_safety, help_centre, tickets
from tests.helpers import signup
from tests.test_help_centre import template_tenant
from tests.test_tickets import presign_and_put
from tests.tree_helpers import customer_headers

FIXTURES = Path(__file__).resolve().parents[2] / "tests" / "chat_fixtures"
SCENARIOS = [
    item for path in sorted(FIXTURES.glob("*.yaml")) for item in yaml.safe_load(path.read_text())
]
assert len(SCENARIOS) >= 50

ARTICLE = "The tracking page shows the latest courier update for your parcel."


class GroundedLLM(HeuristicLLM):
    enabled = True

    def find_support_quote(self, question, articles, steps):
        assert "courier" in question
        return SupportQuote("track-a-parcel", ARTICLE)


@pytest.fixture(scope="module")
async def shop(app):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
        ws, version = await template_tenant(client)
    issue = next(n for n in version["nodes"] if "marked delivered" in n["title"].lower())
    async with get_sessionmaker()() as db:
        await bind_tenant(db, ws.tenant_id)
        db.add(
            KbArticle(
                tenant_id=ws.tenant_id,
                slug="track-a-parcel",
                title="Track a parcel",
                status="published",
                body_md=ARTICLE,
            )
        )
        await db.commit()
    return ws, issue


def base(ws):
    return f"/api/v1/portal/tenants/{ws.slug}/chat/sessions"


async def send(client, url, data, headers, name, value=None):
    response = await client.post(
        url + "/messages",
        headers=headers,
        json={
            "revision": data["revision"],
            "action": name,
            "value": value,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


async def verify(client, url, headers, outbox):
    email = f"first-{uuid.uuid4().hex[:10]}@example.test"
    response = await client.post(url + "/email/request", headers=headers, json={"email": email})
    assert response.status_code == 202, response.text
    code = re.search(r"\b\d{6}\b", outbox[-1].subject).group()
    wrong = "000000" if code != "000000" else "000001"
    assert (
        await client.post(
            url + "/email/verify",
            headers=headers,
            json={
                "email": email,
                "code": wrong,
            },
        )
    ).status_code == 401
    auth = await client.post(
        url + "/email/verify", headers=headers, json={"email": email, "code": code}
    )
    assert auth.status_code == 200, auth.text
    return {"Authorization": f"Bearer {auth.json()['access_token']}"}


@pytest.mark.parametrize("scenario", SCENARIOS, ids=[item["name"] for item in SCENARIOS])
@pytest.mark.parametrize("llm_on", [False, True], ids=["llm-off", "mock-llm"])
async def test_scripted_chat(client, shop, monkeypatch, outbox, scenario, llm_on):
    ws, issue = shop
    monkeypatch.setattr(chat_safety, "get_llm", GroundedLLM if llm_on else HeuristicLLM)

    async def search(db, tenant_id, q, limit=5):
        hit = help_centre.SearchHit(
            "issue", uuid.UUID(issue["id"]), issue["slug"], issue["title"], "", "", 0.9
        )
        article = help_centre.SearchHit(
            "article", uuid.uuid4(), "track-a-parcel", "Track a parcel", "", "", 0.9
        )
        return ([], []) if scenario.get("weak") else ([hit], [article])

    monkeypatch.setattr(help_centre, "search", search)
    response = await client.post(base(ws), json={"query": scenario["query"]})
    assert response.status_code == 201, response.text
    data = response.json()
    url = f"{base(ws)}/{data['id']}"
    headers = {"X-Chat-Resume": data["resume"]}
    expected_sources = ["track-a-parcel"] if llm_on and scenario.get("question") else []
    clarify_seen = data["state"] == "CLARIFY"
    for action in scenario["actions"]:
        if isinstance(action, dict):
            data = await send(client, url, data, headers, "text", action["text"])
            assert data["messages"][-1]["sources"] == expected_sources
            continue
        if action == "weak-text":
            data = await send(client, url, data, headers, "text", "gibberish input twice")
            assert data["state"] == "DRAFT"
            break
        option = next(b for b in data["buttons"] if b["action"] == action)
        data = await send(client, url, data, headers, action, option["value"])
    assert data["state"] == scenario["state"]
    assert clarify_seen == bool(scenario.get("weak"))
    if scenario.get("redacted"):
        assert "buyer@example.test" not in str(data)
        assert "[email]" in str(data)
    if scenario.get("refused"):
        assert any(line["content"] == chat_safety.REFUSAL for line in data["messages"])
    async with get_sessionmaker()() as db:
        await bind_tenant(db, ws.tenant_id)
        attempts = (
            await db.scalars(
                select(BotAttempt).where(BotAttempt.session_id == uuid.UUID(data["id"]))
            )
        ).all()
        assert len(attempts) == scenario["attempts"]
    if scenario.get("verify"):
        await verify(client, url, headers, outbox)


async def test_handoff_validation_privacy_and_idempotency(client, shop, outbox):
    ws, issue = shop
    config = "/api/v1/chat/widget/settings"
    assert (
        await client.put(
            config,
            headers=ws.headers,
            json={
                "allowed_origins": [],
                "retain_original": True,
            },
        )
    ).status_code == 200
    response = await client.post(base(ws), json={"issue_id": issue["id"]})
    assert response.status_code == 201, response.text
    data = response.json()
    url = f"{base(ws)}/{data['id']}"
    headers = {"X-Chat-Resume": data["resume"]}
    assert (await client.get(url)).status_code == 401
    assert (await client.get(url, headers=ws.headers)).status_code == 403
    other = await signup(client)
    assert (await client.get(url.replace(ws.slug, other.slug), headers=headers)).status_code == 404
    oversized = await client.post(
        url + "/messages",
        headers=headers,
        json={
            "action": "text",
            "value": "x" * 2001,
            "revision": data["revision"],
        },
    )
    assert oversized.status_code == 422
    data = await send(client, url, data, headers, "text", "My contact is buyer@example.test")
    for _ in range(3):
        data = await send(client, url, data, headers, "failed")
    assert len(data["draft"]["steps_tried"]) == 3
    assert (await client.post(url + "/draft/confirm", headers=headers)).status_code == 401
    proof = await verify(client, url, headers, outbox)
    assert (await client.get(url, headers=headers)).status_code == 404
    assert (await client.post(url + "/draft/confirm", headers=proof)).status_code == 422
    file = await presign_and_put(client, url + "/draft/uploads/presign", proof)
    assert (
        await client.post(
            url + "/draft/uploads",
            headers=proof,
            json={
                "file_key": file["file_key"],
            },
        )
    ).status_code == 200
    data = (await client.get(url, headers=proof)).json()
    summary = "My package still has not arrived after the suggested fixes."
    edited = await client.patch(
        url + "/draft",
        headers=proof,
        json={
            "summary": summary,
            "blocking": True,
            "consent": True,
            "revision": data["revision"],
        },
    )
    assert edited.status_code == 200, edited.text
    sent = await client.post(url + "/draft/confirm", headers=proof)
    assert sent.status_code == 200, sent.text
    assert sent.json()["outcome"] == "ticket"
    ticket_id = sent.json()["ticket"]["id"]
    duplicate = await client.post(url + "/draft/confirm", headers=proof)
    assert duplicate.json()["ticket"]["id"] == ticket_id
    detail = (await client.get(f"/api/v1/tickets/{ticket_id}", headers=ws.headers)).json()
    assert detail["channel"] == "chat"
    assert detail["source_payload"]["user_summary"] == summary
    assert detail["source_payload"]["chat_session_id"] == data["id"]
    assert detail["source_payload"]["path"] == data["path"]
    assert detail["attachments"][0]["original_name"] == "photo.png"

    async with get_sessionmaker()() as db:
        await bind_tenant(db, ws.tenant_id)
        row = await db.scalar(
            select(ChatMessage).where(
                ChatMessage.session_id == uuid.UUID(data["id"]),
                ChatMessage.sender == "customer",
            )
        )
        assert row.content_redacted.endswith("[email]")
        assert row.content_encrypted
        assert b"buyer@example.test" not in row.content_encrypted
        settings = await db.scalar(select(ChatSettings))
        settings.retain_original = False
        await db.commit()


async def test_claim_existing_customer_and_expire_current_attempt(client, shop):
    ws, issue = shop
    customer = await customer_headers(client, ws, f"returning-{uuid.uuid4().hex[:6]}@example.test")
    data = (await client.post(base(ws), json={})).json()
    url = f"{base(ws)}/{data['id']}"
    headers = {"X-Chat-Resume": data["resume"]}
    data = await send(client, url, data, headers, "else")
    assert (await client.post(url + "/claim", headers=customer)).status_code == 404
    claimed = await client.post(url + "/claim", headers=headers | customer)
    assert claimed.status_code == 200, claimed.text
    assert claimed.json()["email"]
    direct = (await client.post(base(ws), json={"issue_id": issue["id"]}, headers=customer)).json()
    async with get_sessionmaker()() as db:
        await bind_tenant(db, ws.tenant_id)
        await db.execute(
            update(ChatSession)
            .where(ChatSession.id == uuid.UUID(direct["id"]))
            .values(last_activity_at=tickets.now() - timedelta(minutes=31))
        )
        assert await chat.expire_idle(db) == 1
        await db.commit()
    result = (await client.get(f"{base(ws)}/{direct['id']}", headers=customer)).json()
    assert result["outcome"] == "abandoned"


async def test_grounding_rejects_fabricated_answers(monkeypatch):
    class FabricatingLLM(GroundedLLM):
        def find_support_quote(self, question, articles, steps):
            return SupportQuote("track-a-parcel", "Try an unsupported reset procedure.")

    monkeypatch.setattr(chat_safety, "get_llm", FabricatingLLM)
    answer, citations = await chat_safety.answer(
        "Can I reset the device?", {"track-a-parcel": ARTICLE}, []
    )
    assert answer == chat_safety.HANDOFF
    assert citations == []


async def test_widget_origin_and_signed_identity(client, shop):
    import jwt
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    ws, _ = shop
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = (
        private.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode()
    )
    allowed = "https://support.example.test"
    denied = "https://other.example.test"
    updated = await client.put(
        "/api/v1/chat/widget/settings",
        headers=ws.headers,
        json={
            "allowed_origins": [allowed, denied],
            "identity_public_key": pem,
        },
    )
    assert updated.status_code == 200, updated.text
    key = updated.json()["widget_key"]
    header = {"X-Widget-Key": key, "X-Widget-Origin": allowed}
    policy = await client.get(
        base(ws).removesuffix("/sessions") + "/widget/frame-policy", params={"key": key}
    )
    assert policy.status_code == 204
    assert policy.headers["content-security-policy"] == f"frame-ancestors {denied} {allowed}"
    anon = await client.post(base(ws), headers=header, json={"channel": "widget"})
    assert anon.status_code == 201, anon.text
    data = anon.json()
    url = f"{base(ws)}/{data['id']}"
    original = header | {"X-Chat-Resume": data["resume"]}
    assert (
        await client.get(url, headers=original | {"X-Widget-Origin": denied})
    ).status_code == 403
    assert (
        await client.post(
            base(ws),
            headers=header | {"X-Widget-Origin": "https://blocked.test"},
            json={"channel": "widget"},
        )
    ).status_code == 403

    now = int(tickets.now().timestamp())
    claims = {
        "iss": ws.slug,
        "aud": key,
        "sub": "customer-1",
        "email": "new-widget@example.test",
        "iat": now,
        "exp": now + 60,
        "origin": allowed,
    }
    invalid = jwt.encode(claims | {"origin": denied}, private, algorithm="RS256")
    assert (
        await client.post(url + "/identity", headers=original, json={"identity": invalid})
    ).status_code == 401
    signed = jwt.encode(claims, private, algorithm="RS256")
    result = await client.post(url + "/identity", headers=original, json={"identity": signed})
    assert result.status_code == 200, result.text
    assert result.json()["email"] == claims["email"]
    assert (await client.get(url, headers=original)).status_code == 404
    replacement = header | {"X-Chat-Resume": result.json()["resume"]}
    assert (await client.get(url, headers=replacement)).status_code == 200
    other = jwt.encode(
        claims | {"sub": "customer-2", "email": "other-widget@example.test"},
        private,
        algorithm="RS256",
    )
    assert (
        await client.post(url + "/identity", headers=replacement, json={"identity": other})
    ).status_code == 403
