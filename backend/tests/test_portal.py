import pytest

from tests.helpers import PASSWORD, create_customer, signup

OTP_REQUEST = "/api/v1/portal/auth/otp/request"
OTP_VERIFY = "/api/v1/portal/auth/otp/verify"


@pytest.fixture
async def portal(client):
    ws = await signup(client)
    await create_customer(ws.tenant_id, "casey@customer.test")
    return ws


def code_from(outbox):
    import re

    return re.search(r"\b(\d{6})\b", outbox[-1].subject).group(1)


async def test_branding(client, portal):
    await client.patch("/api/v1/tenant", json={"brand_color": "#e11d48"}, headers=portal.headers)
    resp = await client.get(f"/api/v1/portal/tenants/{portal.slug.upper()}")
    assert resp.status_code == 200
    assert resp.json() == {
        "name": f"{portal.slug.title()} Ltd",
        "slug": portal.slug,
        "brand_color": "#e11d48",
        "logo_url": None,
    }
    assert (await client.get("/api/v1/portal/tenants/nope-nope")).status_code == 404


async def test_customer_password_login(client, portal):
    resp = await client.post(
        "/api/v1/portal/auth/login",
        json={"workspace": portal.slug, "email": "casey@customer.test", "password": PASSWORD},
    )
    assert resp.status_code == 200, resp.text
    assert "Path=/api/v1/portal/auth" in resp.headers["set-cookie"]
    token = resp.json()["access_token"]
    me = await client.get("/api/v1/portal/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["customer"]["email"] == "casey@customer.test"

    # Refresh and logout use the portal cookie.
    refreshed = await client.post("/api/v1/portal/auth/refresh")
    assert refreshed.status_code == 200
    assert (await client.post("/api/v1/portal/auth/logout")).status_code == 204
    assert (await client.post("/api/v1/portal/auth/refresh")).status_code == 401


async def test_customer_login_failures(client, portal):
    for body in (
        {"workspace": portal.slug, "email": "casey@customer.test", "password": "Wrong-pass1"},
        {"workspace": portal.slug, "email": portal.owner_email, "password": PASSWORD},
        {"workspace": "missing-ws", "email": "casey@customer.test", "password": PASSWORD},
    ):
        resp = await client.post("/api/v1/portal/auth/login", json=body)
        assert resp.status_code == 401
        assert resp.json()["error"]["code"] == "invalid_credentials"
    resp = await client.post("/api/v1/portal/auth/login", json={"workspace": portal.slug})
    assert resp.status_code == 422


async def test_customers_and_staff_cannot_cross_over(client, portal):
    resp = await client.post(
        "/api/v1/portal/auth/login",
        json={"workspace": portal.slug, "email": "casey@customer.test", "password": PASSWORD},
    )
    customer = {"Authorization": f"Bearer {resp.json()['access_token']}"}
    for path in ("/api/v1/auth/me", "/api/v1/team/members", "/api/v1/tenant"):
        resp = await client.get(path, headers=customer)
        assert resp.status_code == 403, path
        assert resp.json()["error"]["code"] == "staff_only"
    resp = await client.get("/api/v1/portal/me", headers=portal.headers)
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "customer_only"
    # A customer's refresh cookie is not a staff refresh cookie.
    client.cookies.set("relay_refresh", resp.cookies.get("relay_portal_refresh") or "x")
    assert (await client.post("/api/v1/auth/refresh")).status_code == 401
    # Customer emails can't log in to the console either.
    resp = await client.post(
        "/api/v1/auth/login",
        json={"workspace": portal.slug, "email": "casey@customer.test", "password": PASSWORD},
    )
    assert resp.status_code == 401


async def test_portal_me_requires_auth(client):
    assert (await client.get("/api/v1/portal/me")).status_code == 401


async def test_otp_login(client, portal, outbox):
    resp = await client.post(
        OTP_REQUEST, json={"workspace": portal.slug, "email": "Casey@Customer.test"}
    )
    assert resp.status_code == 202
    code = code_from(outbox)
    resp = await client.post(
        OTP_VERIFY, json={"workspace": portal.slug, "email": "casey@customer.test", "code": code}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["customer"]["email"] == "casey@customer.test"
    # Codes are single use.
    resp = await client.post(
        OTP_VERIFY, json={"workspace": portal.slug, "email": "casey@customer.test", "code": code}
    )
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "invalid_code"


async def test_otp_attempts_are_limited(client, portal, outbox):
    await client.post(OTP_REQUEST, json={"workspace": portal.slug, "email": "casey@customer.test"})
    code = code_from(outbox)
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        resp = await client.post(
            OTP_VERIFY,
            json={"workspace": portal.slug, "email": "casey@customer.test", "code": wrong},
        )
        assert resp.status_code == 401
    resp = await client.post(
        OTP_VERIFY, json={"workspace": portal.slug, "email": "casey@customer.test", "code": code}
    )
    assert resp.status_code == 401  # burned after too many attempts


async def test_otp_is_silent_for_unknown_customers(client, portal, outbox):
    for body in (
        {"workspace": portal.slug, "email": "stranger@x.test"},
        {"workspace": "missing-ws", "email": "casey@customer.test"},
    ):
        assert (await client.post(OTP_REQUEST, json=body)).status_code == 202
    assert outbox == []
    resp = await client.post(
        OTP_VERIFY, json={"workspace": "missing-ws", "email": "a@b.test", "code": "123456"}
    )
    assert resp.status_code == 401


async def test_otp_validation(client):
    resp = await client.post(
        OTP_VERIFY, json={"workspace": "x", "email": "a@b.test", "code": "12ab56"}
    )
    assert resp.status_code == 422
