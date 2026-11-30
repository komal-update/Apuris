import uuid

import pytest

from app.core.config import get_settings
from tests.helpers import PASSWORD, signup, token_from, unique_slug

LOGIN = "/api/v1/auth/login"


def login_body(ws, **overrides):
    return {"workspace": ws.slug, "email": ws.owner_email, "password": PASSWORD} | overrides


async def test_signup_creates_tenant_owner_and_roles(client):
    slug = unique_slug("acme")
    resp = await client.post(
        "/api/v1/auth/signup",
        json={
            "company_name": "Acme",
            "slug": slug.upper(),
            "full_name": "Ada Owner",
            "email": "Ada@Acme.test",
            "password": PASSWORD,
        },
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()
    assert data["tenant"]["slug"] == slug
    assert data["user"]["email"] == "ada@acme.test"
    assert data["roles"] == ["owner"]
    assert "onboarding:write" in data["permissions"]
    assert data["expires_in"] == 900
    cookie = resp.headers["set-cookie"]
    assert "apuris_refresh=" in cookie
    assert "HttpOnly" in cookie
    assert "Secure" in cookie
    assert "SameSite=lax" in cookie
    assert "Path=/api/v1/auth" in cookie


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("slug", "Bad Slug!"),
        ("slug", "admin"),
        ("slug", "-dash"),
        ("email", "not-an-email"),
        ("password", "short1"),
        ("password", "nodigitshere"),
        ("company_name", ""),
    ],
)
async def test_signup_validation(client, field, value):
    body = {
        "company_name": "Acme",
        "slug": unique_slug(),
        "full_name": "Ada",
        "email": "ada@acme.test",
        "password": PASSWORD,
    } | {field: value}
    resp = await client.post("/api/v1/auth/signup", json=body)
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "validation_error"


async def test_signup_rejects_taken_slug(client):
    ws = await signup(client)
    resp = await client.post(
        "/api/v1/auth/signup",
        json={
            "company_name": "Other",
            "slug": ws.slug,
            "full_name": "Ada",
            "email": "ada@other.test",
            "password": PASSWORD,
        },
    )
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "slug_taken"


async def test_login_success_and_me(client):
    ws = await signup(client)
    resp = await client.post(LOGIN, json=login_body(ws, email=ws.owner_email.upper()))
    assert resp.status_code == 200, resp.text
    token = resp.json()["access_token"]
    me = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["user"]["email"] == ws.owner_email
    assert me.json()["user"]["last_login_at"]


@pytest.mark.parametrize(
    "overrides",
    [{"password": "Wrong-pass1"}, {"email": "nobody@x.test"}, {"workspace": "no-such-workspace"}],
)
async def test_login_failures_are_indistinguishable(client, overrides):
    ws = await signup(client)
    resp = await client.post(LOGIN, json=login_body(ws, **overrides))
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "invalid_credentials"
    assert resp.json()["error"]["message"] == "The workspace, email or password is incorrect."


async def test_failed_and_successful_logins_are_audited(client):
    ws = await signup(client)
    await client.post(LOGIN, json=login_body(ws, password="Wrong-pass1"))
    await client.post(LOGIN, json=login_body(ws))
    resp = await client.get("/api/v1/audit-log", headers=ws.headers)
    actions = [e["action"] for e in resp.json()["items"]]
    assert "auth.login_failed" in actions
    assert actions.count("auth.login") >= 2  # signup + login
    failed = next(e for e in resp.json()["items"] if e["action"] == "auth.login_failed")
    assert failed["diff"] == {"email": ws.owner_email}


async def test_login_validation_error(client):
    resp = await client.post(LOGIN, json={"workspace": "x", "email": "bad"})
    assert resp.status_code == 422


async def test_login_is_rate_limited_per_email(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "login_rate_limit_per_email", 3)
    ws = await signup(client)
    for _ in range(3):
        resp = await client.post(LOGIN, json=login_body(ws, password="Wrong-pass1"))
        assert resp.status_code == 401
    resp = await client.post(LOGIN, json=login_body(ws))
    assert resp.status_code == 429
    assert resp.json()["error"]["code"] == "rate_limited"
    assert resp.json()["error"]["details"]["retry_after_seconds"] > 0


async def test_login_is_rate_limited_per_ip(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "login_rate_limit_per_ip", 2)
    ws = await signup(client)
    for email in ("a@x.test", "b@x.test"):
        await client.post(LOGIN, json=login_body(ws, email=email))
    resp = await client.post(LOGIN, json=login_body(ws))
    assert resp.status_code == 429


async def test_deactivated_user_cannot_log_in(client, outbox):
    from tests.helpers import add_member

    ws = await signup(client)
    agent = await add_member(client, ws, "agent", outbox)
    await client.post(f"/api/v1/team/members/{agent.id}/deactivate", headers=ws.headers)
    resp = await client.post(
        LOGIN, json={"workspace": ws.slug, "email": agent.email, "password": PASSWORD}
    )
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "account_deactivated"
    # Their existing access token stops working immediately.
    me = await client.get("/api/v1/auth/me", headers=agent.headers)
    assert me.status_code == 401


async def test_me_requires_a_valid_token(client):
    resp = await client.get("/api/v1/auth/me")
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "unauthenticated"
    assert resp.headers["www-authenticate"] == "Bearer"
    resp = await client.get("/api/v1/auth/me", headers={"Authorization": "Bearer nonsense"})
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "token_invalid"


async def test_expired_access_token_is_rejected(client, monkeypatch):
    ws = await signup(client)
    monkeypatch.setattr(get_settings(), "access_token_ttl_seconds", -1)
    resp = await client.post(LOGIN, json=login_body(ws))
    token = resp.json()["access_token"]
    resp = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 401


async def test_refresh_rotates_the_cookie(client):
    ws = await signup(client)
    first = ws.refresh_cookie
    client.cookies.set("apuris_refresh", first)
    resp = await client.post("/api/v1/auth/refresh")
    assert resp.status_code == 200, resp.text
    second = resp.cookies.get("apuris_refresh")
    assert second
    assert second != first
    me = await client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {resp.json()['access_token']}"}
    )
    assert me.status_code == 200


async def test_reusing_a_rotated_refresh_token_revokes_the_session(client, monkeypatch):
    from app.services import auth as auth_service

    monkeypatch.setattr(auth_service, "ROTATION_GRACE", auth_service.timedelta(0))
    ws = await signup(client)
    client.cookies.set("apuris_refresh", ws.refresh_cookie)
    resp = await client.post("/api/v1/auth/refresh")
    newest = resp.cookies.get("apuris_refresh")
    client.cookies.clear()

    client.cookies.set("apuris_refresh", ws.refresh_cookie)  # the stolen, older token
    resp = await client.post("/api/v1/auth/refresh")
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "session_expired"
    client.cookies.clear()

    client.cookies.set("apuris_refresh", newest)  # the legitimate one is dead too
    assert (await client.post("/api/v1/auth/refresh")).status_code == 401
    assert (await client.get("/api/v1/auth/me", headers=ws.headers)).status_code == 401


async def test_concurrent_refresh_within_grace_window_is_tolerated(client):
    ws = await signup(client)
    client.cookies.set("apuris_refresh", ws.refresh_cookie)
    assert (await client.post("/api/v1/auth/refresh")).status_code == 200
    client.cookies.clear()
    client.cookies.set("apuris_refresh", ws.refresh_cookie)
    resp = await client.post("/api/v1/auth/refresh")
    assert resp.status_code == 200
    assert "set-cookie" not in resp.headers


@pytest.mark.parametrize(
    "cookie", [None, "garbage", f"{uuid.uuid4().hex}.{uuid.uuid4().hex}.secret"]
)
async def test_refresh_without_a_valid_cookie(client, cookie):
    if cookie:
        client.cookies.set("apuris_refresh", cookie)
    resp = await client.post("/api/v1/auth/refresh")
    assert resp.status_code == 401


async def test_logout_revokes_the_session(client):
    ws = await signup(client)
    client.cookies.set("apuris_refresh", ws.refresh_cookie)
    resp = await client.post("/api/v1/auth/logout")
    assert resp.status_code == 204
    assert 'apuris_refresh=""' in resp.headers["set-cookie"]
    client.cookies.set("apuris_refresh", ws.refresh_cookie)
    assert (await client.post("/api/v1/auth/refresh")).status_code == 401
    assert (await client.get("/api/v1/auth/me", headers=ws.headers)).status_code == 401


async def test_logout_without_cookie_is_a_no_op(client):
    assert (await client.post("/api/v1/auth/logout")).status_code == 204


async def test_password_reset_flow(client, outbox):
    ws = await signup(client)
    resp = await client.post(
        "/api/v1/auth/password/forgot", json={"workspace": ws.slug, "email": ws.owner_email}
    )
    assert resp.status_code == 202
    assert len(outbox) == 1
    assert outbox[0].to == ws.owner_email
    token = token_from(outbox[0].body)

    new_password = "N3w-password"
    resp = await client.post(
        "/api/v1/auth/password/reset", json={"token": token, "password": new_password}
    )
    assert resp.status_code == 204
    # Every existing session is signed out.
    assert (await client.get("/api/v1/auth/me", headers=ws.headers)).status_code == 401
    assert (await client.post(LOGIN, json=login_body(ws))).status_code == 401
    resp = await client.post(LOGIN, json=login_body(ws, password=new_password))
    assert resp.status_code == 200
    # Tokens are single use.
    resp = await client.post(
        "/api/v1/auth/password/reset", json={"token": token, "password": new_password}
    )
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "invalid_token"


async def test_forgot_password_does_not_reveal_unknown_accounts(client, outbox):
    ws = await signup(client)
    for body in (
        {"workspace": ws.slug, "email": "nobody@x.test"},
        {"workspace": "missing-workspace", "email": ws.owner_email},
    ):
        resp = await client.post("/api/v1/auth/password/forgot", json=body)
        assert resp.status_code == 202
    assert outbox == []


async def test_reset_password_validation(client):
    resp = await client.post(
        "/api/v1/auth/password/reset", json={"token": "x" * 20, "password": "weak"}
    )
    assert resp.status_code == 422


async def test_spoofed_forwarded_for_does_not_dodge_ip_limit(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "trust_forwarded_for", True)
    monkeypatch.setattr(get_settings(), "login_rate_limit_per_ip", 2)
    ws = await signup(client)
    for i in range(2):
        resp = await client.post(
            LOGIN,
            json=login_body(ws, email=f"x{i}@x.test"),
            headers={"X-Forwarded-For": f"198.51.100.{i}, 203.0.113.7"},
        )
        assert resp.status_code == 401
    resp = await client.post(
        LOGIN, json=login_body(ws), headers={"X-Forwarded-For": "198.51.100.99, 203.0.113.7"}
    )
    assert resp.status_code == 429


async def test_unknown_email_still_runs_the_password_hash(client, monkeypatch):
    """Timing must not reveal which emails have accounts."""
    from app.services import auth as auth_service

    calls = []
    real = auth_service.verify_password

    def spy(password_hash, password):
        calls.append(password_hash)
        return real(password_hash, password)

    monkeypatch.setattr(auth_service, "verify_password", spy)
    ws = await signup(client)
    resp = await client.post(LOGIN, json=login_body(ws, email="nobody@x.test"))
    assert resp.status_code == 401
    assert calls == [None]  # the dummy hash was verified, not skipped


async def test_reset_service_returns_the_email_instead_of_sending_it(client, outbox):
    from app.core.db import get_sessionmaker
    from app.services import auth as auth_service

    ws = await signup(client)
    async with get_sessionmaker()() as db:
        email = await auth_service.request_password_reset(
            db, ws.slug, ws.owner_email, auth_service.ClientInfo(None, None)
        )
    assert email is not None
    assert email.to == ws.owner_email
    assert outbox == []  # the route sends it after responding
    async with get_sessionmaker()() as db:
        missing = await auth_service.request_password_reset(
            db, ws.slug, "nobody@x.test", auth_service.ClientInfo(None, None)
        )
    assert missing is None


async def _suspend(tenant_id):
    from sqlalchemy import text

    from app.core.db import get_sessionmaker
    from app.core.tenancy import bind_tenant

    async with get_sessionmaker()() as db:
        await bind_tenant(db, tenant_id)
        await db.execute(text("UPDATE tenant SET status = 'suspended'"))
        await db.commit()


async def test_suspending_a_tenant_ends_existing_sessions(client):
    from tests.helpers import create_customer

    ws = await signup(client)
    await create_customer(ws.tenant_id, "c@x.test")
    customer = await client.post(
        "/api/v1/portal/auth/login",
        json={"workspace": ws.slug, "email": "c@x.test", "password": PASSWORD},
    )
    portal_cookie = customer.cookies.get("apuris_portal_refresh")
    customer_headers = {"Authorization": f"Bearer {customer.json()['access_token']}"}
    client.cookies.clear()

    await _suspend(ws.tenant_id)

    resp = await client.get("/api/v1/auth/me", headers=ws.headers)
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "tenant_suspended"
    assert (await client.get("/api/v1/portal/me", headers=customer_headers)).status_code == 403
    client.cookies.set("apuris_refresh", ws.refresh_cookie)
    resp = await client.post("/api/v1/auth/refresh")
    assert resp.json()["error"]["code"] == "tenant_suspended"
    client.cookies.clear()
    client.cookies.set("apuris_portal_refresh", portal_cookie)
    assert (await client.post("/api/v1/portal/auth/refresh")).status_code == 403
