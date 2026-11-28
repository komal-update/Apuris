"""Test harness.

Each test session creates a throwaway database, migrates it as the owner role and
points the app (which connects as the non-owner app role) at it. Postgres, Redis and
MinIO addresses come from the usual environment variables, so the same suite runs in
docker compose, in CI service containers and against local services.
"""

import os
import uuid
from collections.abc import AsyncIterator, Iterator
from urllib.parse import urlsplit, urlunsplit

os.environ["ENV"] = "test"
os.environ.setdefault("LOG_JSON", "true")

_BASE_APP_URL = os.environ.get(
    "DATABASE_URL", "postgresql+asyncpg://relay_app:relay_app@localhost:5432/relay"
)
_BASE_OWNER_URL = os.environ.get(
    "MIGRATION_DATABASE_URL", "postgresql+psycopg://relay_owner:relay_owner@localhost:5432/relay"
)
TEST_DB_NAME = f"relay_test_{uuid.uuid4().hex[:10]}"


def _with_db(url: str, name: str) -> str:
    parts = urlsplit(url)
    return urlunsplit(parts._replace(path=f"/{name}"))


os.environ["DATABASE_URL"] = _with_db(_BASE_APP_URL, TEST_DB_NAME)
os.environ["MIGRATION_DATABASE_URL"] = _with_db(_BASE_OWNER_URL, TEST_DB_NAME)

import pytest  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402

from alembic import command  # noqa: E402
from app.core import db as core_db  # noqa: E402
from app.core.config import get_settings  # noqa: E402

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _owner_admin_engine():  # type: ignore[no-untyped-def]
    # Connect to the maintenance database to create/drop the throwaway one.
    return create_engine(
        _with_db(_BASE_OWNER_URL, "postgres"), isolation_level="AUTOCOMMIT", pool_pre_ping=True
    )


@pytest.fixture(scope="session", autouse=True)
def database() -> Iterator[str]:
    get_settings.cache_clear()
    admin = _owner_admin_engine()
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{TEST_DB_NAME}"'))
    try:
        cfg = Config(os.path.join(BACKEND_DIR, "alembic.ini"))
        cfg.set_main_option("script_location", os.path.join(BACKEND_DIR, "alembic"))
        cfg.set_main_option("sqlalchemy.url", os.environ["MIGRATION_DATABASE_URL"])
        command.upgrade(cfg, "head")
        yield TEST_DB_NAME
    finally:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{TEST_DB_NAME}" WITH (FORCE)'))
        admin.dispose()


@pytest.fixture(scope="session")
async def _engine_lifecycle(database: str) -> AsyncIterator[None]:
    yield
    await core_db.get_engine().dispose()


@pytest.fixture(scope="session")
def app(_engine_lifecycle: None) -> FastAPI:
    from app.main import create_app

    return create_app()


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test"
    ) as ac:
        yield ac
