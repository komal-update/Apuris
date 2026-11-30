"""Liveness (/healthz) and readiness (/readyz) probes."""

import asyncio
import logging
from collections.abc import Awaitable, Callable

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.core.config import get_settings
from app.core.db import get_engine
from app.core.errors import error_body
from app.core.redis import get_redis
from app.core.storage import get_s3
from app.schemas.common import CheckStatus, ErrorResponse, HealthResponse, ReadinessResponse

router = APIRouter(tags=["health"])
logger = logging.getLogger("apuris.health")


async def check_database() -> None:
    async with get_engine().connect() as conn:
        await conn.execute(text("SELECT 1"))


async def check_redis() -> None:
    await get_redis().ping()


async def check_storage() -> None:
    bucket = get_settings().s3_bucket
    await asyncio.to_thread(get_s3().head_bucket, Bucket=bucket)


CHECKS: dict[str, Callable[[], Awaitable[None]]] = {
    "database": check_database,
    "redis": check_redis,
    "storage": check_storage,
}


async def _run(name: str, check: Callable[[], Awaitable[None]]) -> CheckStatus:
    try:
        await asyncio.wait_for(check(), timeout=get_settings().readiness_timeout_seconds)
    except Exception as exc:
        logger.warning("readiness_check_failed", extra={"check": name, "error": repr(exc)})
        return "fail"
    return "ok"


@router.get("/healthz", response_model=HealthResponse, summary="Liveness probe")
async def healthz() -> HealthResponse:
    return HealthResponse()


@router.get(
    "/readyz",
    response_model=ReadinessResponse,
    summary="Readiness probe: checks the database, Redis and object storage",
    responses={503: {"model": ErrorResponse, "description": "A dependency is unavailable"}},
)
async def readyz() -> ReadinessResponse | JSONResponse:
    results = await asyncio.gather(*(_run(name, fn) for name, fn in CHECKS.items()))
    checks = dict(zip(CHECKS, results, strict=True))
    if all(status == "ok" for status in checks.values()):
        return ReadinessResponse(status="ok", checks=checks)
    return JSONResponse(
        error_body("not_ready", "One or more dependencies are unavailable.", {"checks": checks}),
        status_code=503,
    )
