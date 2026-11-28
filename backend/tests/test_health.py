import asyncio

import pytest

from app.api import health


async def test_healthz_ok(client):
    resp = await client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
    assert resp.headers["x-request-id"]


async def test_database_check_runs_against_real_db():
    await health.check_database()


@pytest.fixture
def fake_checks(monkeypatch):
    calls: dict[str, object] = {}

    def install(**behaviours):
        async def make(name):
            outcome = behaviours.get(name, "ok")
            if outcome == "raise":
                raise ConnectionError(f"{name} down")
            if outcome == "hang":
                await asyncio.sleep(10)

        checks = {name: (lambda n=name: make(n)) for name in ("database", "redis", "storage")}
        monkeypatch.setattr(health, "CHECKS", checks)
        return calls

    return install


async def test_readyz_all_ok(client, fake_checks):
    fake_checks()
    resp = await client.get("/readyz")
    assert resp.status_code == 200
    assert resp.json() == {
        "status": "ok",
        "checks": {"database": "ok", "redis": "ok", "storage": "ok"},
    }


async def test_readyz_reports_failed_dependency(client, fake_checks):
    fake_checks(redis="raise")
    resp = await client.get("/readyz")
    assert resp.status_code == 503
    body = resp.json()["error"]
    assert body["code"] == "not_ready"
    assert body["details"]["checks"] == {"database": "ok", "redis": "fail", "storage": "ok"}


async def test_readyz_times_out_slow_dependency(client, fake_checks, monkeypatch):
    monkeypatch.setattr(health.get_settings(), "readiness_timeout_seconds", 0.05)
    fake_checks(storage="hang")
    resp = await client.get("/readyz")
    assert resp.status_code == 503
    assert resp.json()["error"]["details"]["checks"]["storage"] == "fail"


@pytest.mark.services
async def test_readyz_against_real_services(client):
    """Runs where Redis and MinIO are reachable (docker compose, CI)."""
    resp = await client.get("/readyz")
    assert resp.status_code == 200, resp.text
