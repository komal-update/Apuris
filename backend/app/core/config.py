"""Application settings, loaded from environment variables (see /.env.example)."""

import re
from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    env: Literal["dev", "test", "prod"] = "dev"
    log_level: str = "INFO"
    log_json: bool = True

    # Runtime connection: the non-owner `relay_app` role, subject to row-level security.
    database_url: str = "postgresql+asyncpg://relay_app:relay_app@localhost:5432/relay"
    # Migrations and seeding: the `relay_owner` role that owns the tables.
    migration_database_url: str = (
        "postgresql+psycopg://relay_owner:relay_owner@localhost:5432/relay"
    )
    app_db_role: str = "relay_app"
    db_pool_size: int = 10

    redis_url: str = "redis://localhost:6379/0"
    rq_queue: str = "relay-default"

    s3_endpoint_url: str = "http://localhost:9000"
    # Host the browser uses for presigned URLs; the signature covers the host, so it
    # must be the address the browser reaches MinIO at, not the in-cluster one.
    s3_public_endpoint_url: str = "http://localhost:9000"
    s3_access_key: str = "relay"
    s3_secret_key: SecretStr = SecretStr("relay-dev-secret")
    s3_bucket: str = "relay-uploads"
    s3_region: str = "us-east-1"

    cors_origins: list[str] = Field(default_factory=list)
    readiness_timeout_seconds: float = 2.0

    @field_validator("app_db_role")
    @classmethod
    def _safe_identifier(cls, value: str) -> str:
        # Interpolated into GRANT/policy DDL by migrations, so keep it a plain identifier.
        if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", value):
            raise ValueError("app_db_role must be a lowercase SQL identifier")
        return value

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_csv(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
