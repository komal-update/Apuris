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
os.environ["EMAIL_BACKEND"] = "memory"
# Deterministic stand-in for the sentence-transformers model: no download in tests.
os.environ["EMBEDDING_MODEL"] = "hashing"
os.environ.setdefault("APURIS_LLM_PROVIDER", "none")
# Jobs run in-process right after the request commits, so tests see their results.
os.environ["JOBS_ASYNC"] = "false"
os.environ["STORAGE_BACKEND"] = "memory"

_BASE_APP_URL = os.environ.get(
    "DATABASE_URL", "postgresql+asyncpg://apuris_app:apuris_app@localhost:5432/apuris"
)
_BASE_OWNER_URL = os.environ.get(
    "MIGRATION_DATABASE_URL", "postgresql+psycopg://apuris_owner:apuris_owner@localhost:5432/apuris"
)
TEST_DB_NAME = f"apuris_test_{uuid.uuid4().hex[:10]}"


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
from app.core import redis as core_redis  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.core.email import MemoryEmailBackend, get_email_backend  # noqa: E402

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


@pytest.fixture(scope="session", autouse=True)
async def _engine_lifecycle(database: str) -> AsyncIterator[None]:
    yield
    # Every app-role connection must close before the owner can drop the database.
    await core_db.get_engine().dispose()
    core_db.get_sync_engine().dispose()


@pytest.fixture(scope="session")
def app(_engine_lifecycle: None) -> FastAPI:
    from app.main import create_app

    return create_app()


@pytest.fixture(autouse=True)
async def fake_redis(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[object]:
    """Replace Redis with an in-memory fake, fresh for every test.

    Tests marked `services` keep the real one.
    """
    import fakeredis

    server = fakeredis.FakeServer()
    fake = fakeredis.FakeAsyncRedis(server=server, decode_responses=True)
    monkeypatch.setattr(core_redis, "get_redis", lambda: fake)
    for module in ("app.services.auth", "app.core.ratelimit"):
        monkeypatch.setattr(f"{module}.get_redis", lambda: fake)
    yield fake
    await fake.aclose()


@pytest.fixture
def outbox() -> list:  # type: ignore[type-arg]
    backend = get_email_backend()
    assert isinstance(backend, MemoryEmailBackend)
    backend.outbox.clear()
    return backend.outbox


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    # https so the client stores and returns the Secure refresh cookie.
    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="https://test"
    ) as ac:
        yield ac
