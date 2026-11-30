import json
import logging

import pytest
from fastapi import APIRouter, FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel

from app.core.errors import AppError, ConflictError
from app.core.logging import JsonFormatter, request_id_ctx
from app.main import create_app


class Payload(BaseModel):
    count: int


@pytest.fixture(scope="module")
def probe_app() -> FastAPI:
    app = create_app()
    router = APIRouter(prefix="/_probe")

    @router.post("/validate")
    async def validate(payload: Payload) -> dict[str, int]:
        return {"count": payload.count}

    @router.get("/app-error")
    async def app_error() -> None:
        raise ConflictError("Slug taken.", code="slug_taken", details={"slug": "acme"})

    @router.get("/unauthorized")
    async def unauthorized() -> None:
        raise AppError("Log in first.", code="unauthenticated", status_code=401)

    @router.get("/boom")
    async def boom() -> None:
        raise RuntimeError("kaboom")

    app.include_router(router)
    return app


@pytest.fixture
async def probe(probe_app):
    async with AsyncClient(
        transport=ASGITransport(app=probe_app, raise_app_exceptions=False),
        base_url="http://test",
    ) as ac:
        yield ac


def _envelope(resp):
    body = resp.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message", "details"}
    return body["error"]


async def test_unknown_route_uses_envelope(probe):
    resp = await probe.get("/nope")
    assert resp.status_code == 404
    assert _envelope(resp)["code"] == "not_found"


async def test_method_not_allowed_uses_envelope(probe):
    resp = await probe.delete("/healthz")
    assert resp.status_code == 405
    assert _envelope(resp)["code"] == "method_not_allowed"


async def test_validation_error_lists_fields(probe):
    resp = await probe.post("/_probe/validate", json={"count": "many"})
    assert resp.status_code == 422
    err = _envelope(resp)
    assert err["code"] == "validation_error"
    assert err["details"]["fields"][0]["loc"] == ["body", "count"]


async def test_app_error_carries_code_and_details(probe):
    resp = await probe.get("/_probe/app-error")
    assert resp.status_code == 409
    err = _envelope(resp)
    assert err == {"code": "slug_taken", "message": "Slug taken.", "details": {"slug": "acme"}}


async def test_401_sets_www_authenticate(probe):
    resp = await probe.get("/_probe/unauthorized")
    assert resp.status_code == 401
    assert resp.headers["www-authenticate"] == "Bearer"


async def test_unhandled_error_is_500_envelope_with_request_id(probe, caplog):
    with caplog.at_level(logging.ERROR, logger="apuris.access"):
        resp = await probe.get("/_probe/boom", headers={"X-Request-ID": "req-12345678"})
    assert resp.status_code == 500
    err = _envelope(resp)
    assert err["code"] == "internal_error"
    assert "kaboom" not in resp.text
    assert err["details"]["request_id"] == "req-12345678"
    assert resp.headers["x-request-id"] == "req-12345678"
    assert any(r.message == "unhandled_error" for r in caplog.records)


async def test_valid_incoming_request_id_is_kept(probe):
    resp = await probe.get("/healthz", headers={"X-Request-ID": "abcDEF-123.456"})
    assert resp.headers["x-request-id"] == "abcDEF-123.456"


async def test_invalid_incoming_request_id_is_replaced(probe):
    resp = await probe.get("/healthz", headers={"X-Request-ID": "bad id with spaces"})
    rid = resp.headers["x-request-id"]
    assert rid != "bad id with spaces"
    assert len(rid) == 32


async def test_access_log_line_has_request_fields(probe, caplog):
    with caplog.at_level(logging.INFO, logger="apuris.access"):
        await probe.get("/nope", headers={"X-Request-ID": "trace-0001"})
    record = next(r for r in caplog.records if r.message == "request")
    assert record.status == 404
    assert record.path == "/nope"
    line = json.loads(JsonFormatter().format(record))
    assert line["method"] == "GET"
    assert line["level"] == "info"
    assert "duration_ms" in line


def test_json_formatter_includes_request_id_and_exception():
    token = request_id_ctx.set("rid-1")
    try:
        try:
            raise ValueError("bad")
        except ValueError:
            record = logging.getLogger("t").makeRecord(
                "t", logging.ERROR, __file__, 1, "failed %s", ("x",), exc_info=True
            )
            import sys

            record.exc_info = sys.exc_info()
        line = json.loads(JsonFormatter().format(record))
    finally:
        request_id_ctx.reset(token)
    assert line["msg"] == "failed x"
    assert line["request_id"] == "rid-1"
    assert "ValueError: bad" in line["exc"]
