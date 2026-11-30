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
    client.cookies.set("apuris_refresh", resp.cookies.get("apuris_portal_refresh") or "x")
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


async def test_concurrent_otp_guesses_are_limited(client, portal, outbox, monkeypatch):
    """Parallel guesses can't share a stale attempt count."""
    import asyncio

    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "login_rate_limit_per_email", 1000)
    monkeypatch.setattr(get_settings(), "login_rate_limit_per_ip", 1000)
    await client.post(OTP_REQUEST, json={"workspace": portal.slug, "email": "casey@customer.test"})
    code = code_from(outbox)
    wrong = [f"{n:06d}" for n in range(30) if f"{n:06d}" != code][:25]
    results = await asyncio.gather(
        *(
            client.post(
                OTP_VERIFY,
                json={"workspace": portal.slug, "email": "casey@customer.test", "code": guess},
            )
            for guess in wrong
        )
    )
    assert {r.status_code for r in results} == {401}
    resp = await client.post(
        OTP_VERIFY, json={"workspace": portal.slug, "email": "casey@customer.test", "code": code}
    )
    assert resp.status_code == 401  # the code was burned after 5 attempts


async def test_a_code_signs_in_only_once_even_concurrently(client, portal, outbox):
    import asyncio

    await client.post(OTP_REQUEST, json={"workspace": portal.slug, "email": "casey@customer.test"})
    body = {"workspace": portal.slug, "email": "casey@customer.test", "code": code_from(outbox)}
    results = await asyncio.gather(*(client.post(OTP_VERIFY, json=body) for _ in range(4)))
    assert sorted(r.status_code for r in results) == [200, 401, 401, 401]


async def test_otp_verify_is_rate_limited(client, portal, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "login_rate_limit_per_email", 3)
    body = {"workspace": portal.slug, "email": "casey@customer.test", "code": "123456"}
    for _ in range(3):
        assert (await client.post(OTP_VERIFY, json=body)).status_code == 401
    resp = await client.post(OTP_VERIFY, json=body)
    assert resp.status_code == 429


@pytest.fixture
async def real_redis(monkeypatch):
    """Use the real Redis (docker compose, CI): fakeredis never interleaves requests, so
    races only show up against a real server."""
    from redis.asyncio import Redis

    from app.core.config import get_settings

    real = Redis.from_url(get_settings().redis_url, decode_responses=True)
    for module in ("app.services.auth", "app.core.ratelimit"):
        monkeypatch.setattr(f"{module}.get_redis", lambda: real)
    yield real
    await real.aclose()


@pytest.mark.services
async def test_concurrent_otp_guesses_are_limited_on_real_redis(
    client, portal, outbox, real_redis, monkeypatch
):
    import asyncio

    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "login_rate_limit_per_email", 1000)
    monkeypatch.setattr(get_settings(), "login_rate_limit_per_ip", 1000)
    await client.post(OTP_REQUEST, json={"workspace": portal.slug, "email": "casey@customer.test"})
    code = code_from(outbox)
    wrong = [f"{n:06d}" for n in range(40) if f"{n:06d}" != code][:30]

    import app.services.auth as auth_service

    compared = []
    real_digest = auth_service._otp_digest

    def counting_digest(*args):
        compared.append(args[-1])
        return real_digest(*args)

    monkeypatch.setattr(auth_service, "_otp_digest", counting_digest)
    await asyncio.gather(
        *(
            client.post(
                OTP_VERIFY,
                json={"workspace": portal.slug, "email": "casey@customer.test", "code": guess},
            )
            for guess in wrong
        )
    )
    assert len(compared) <= get_settings().otp_max_attempts, f"{len(compared)} guesses checked"
    resp = await client.post(
        OTP_VERIFY, json={"workspace": portal.slug, "email": "casey@customer.test", "code": code}
    )
    assert resp.status_code == 401  # burned


async def test_verify_without_a_live_code_leaves_nothing_behind(client, portal, fake_redis):
    from app.services import auth as auth_service

    resp = await client.post(
        OTP_VERIFY,
        json={"workspace": portal.slug, "email": "casey@customer.test", "code": "123456"},
    )
    assert resp.status_code == 401
    key = auth_service._otp_key(portal.tenant_id, "casey@customer.test")
    assert await fake_redis.exists(key) == 0  # no stray counter without a TTL


async def test_failed_check_keeps_a_code_requested_meanwhile(client, portal, outbox, fake_redis):
    """The clean-up after finding no live code removes only the counter, never a code
    that a concurrent request has just stored."""
    from app.services import auth as auth_service

    key = auth_service._otp_key(portal.tenant_id, "casey@customer.test")
    original_hdel = fake_redis.hdel

    async def hdel_after_new_code(name, *fields):
        # A new code arrives between the failed check and its clean-up.
        await client.post(
            OTP_REQUEST, json={"workspace": portal.slug, "email": "casey@customer.test"}
        )
        return await original_hdel(name, *fields)

    fake_redis.hdel = hdel_after_new_code
    try:
        resp = await client.post(
            OTP_VERIFY,
            json={"workspace": portal.slug, "email": "casey@customer.test", "code": "000001"},
        )
    finally:
        fake_redis.hdel = original_hdel
    assert resp.status_code == 401
    assert await fake_redis.hget(key, "digest") is not None
    resp = await client.post(
        OTP_VERIFY,
        json={"workspace": portal.slug, "email": "casey@customer.test", "code": code_from(outbox)},
    )
    assert resp.status_code == 200, resp.text
