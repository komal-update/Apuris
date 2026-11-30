"""Application settings, loaded from environment variables (see /.env.example)."""

import re
from functools import lru_cache
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    env: Literal["dev", "test", "prod"] = "dev"
    log_level: str = "INFO"
    log_json: bool = True

    # Runtime connection: the non-owner `apuris_app` role, subject to row-level security.
    database_url: str = "postgresql+asyncpg://apuris_app:apuris_app@localhost:5432/apuris"
    # Migrations and seeding: the `apuris_owner` role that owns the tables.
    migration_database_url: str = (
        "postgresql+psycopg://apuris_owner:apuris_owner@localhost:5432/apuris"
    )
    app_db_role: str = Field(
        default="apuris_app",
        validation_alias=AliasChoices("APURIS_APP_DB_ROLE", "APP_DB_ROLE"),
    )
    postgres_admin_url: SecretStr = Field(
        default=SecretStr("postgresql+psycopg://postgres:postgres@localhost:5432/postgres"),
        validation_alias=AliasChoices("APURIS_POSTGRES_ADMIN_URL", "POSTGRES_ADMIN_URL"),
    )
    db_pool_size: int = 10

    redis_url: str = "redis://localhost:6379/0"
    # Keep the queue name stable across the rename so pending jobs remain visible.
    rq_queue: str = "relay-default"

    s3_endpoint_url: str = "http://localhost:9000"
    # Host the browser uses for presigned URLs; the signature covers the host, so it
    # must be the address the browser reaches MinIO at, not the in-cluster one.
    s3_public_endpoint_url: str = "http://localhost:9000"
    s3_access_key: str = "apuris"
    s3_secret_key: SecretStr = SecretStr("apuris-dev-secret")
    # Existing installations keep uploaded objects in this bucket; do not rename it.
    s3_bucket: str = "relay-uploads"
    s3_region: str = "us-east-1"
    # "memory" keeps objects in-process; only for tests.
    storage_backend: Literal["s3", "memory"] = "s3"

    cors_origins: list[str] = Field(default_factory=list)
    readiness_timeout_seconds: float = 2.0

    # --- Auth -------------------------------------------------------------------
    jwt_secret: SecretStr = SecretStr("dev-only-change-me-0123456789abcdef")
    access_token_ttl_seconds: int = 15 * 60
    refresh_token_ttl_days: int = 30
    # Browsers treat http://localhost and *.localhost as secure contexts, so Secure
    # cookies work in development too.
    cookie_secure: bool = True
    # Read the client IP from X-Forwarded-For (`trusted_proxy_hops` entries from the
    # right). Enable only when every request reaches the API through proxies you run:
    # a caller who can reach the API directly can write that header themselves.
    # docker compose enables it for the Vite dev proxy.
    trust_forwarded_for: bool = False
    # How many proxies we run in front of the API. The client IP is this many entries
    # from the right of X-Forwarded-For (1: the Vite dev proxy or one load balancer).
    trusted_proxy_hops: int = Field(default=1, ge=1, le=10)
    invitation_ttl_hours: int = 72
    password_reset_ttl_minutes: int = 60
    otp_ttl_minutes: int = 10
    otp_max_attempts: int = 5
    login_rate_limit_per_email: int = 10
    login_rate_limit_per_ip: int = 50
    login_rate_limit_window_seconds: int = 15 * 60

    # --- Links in emails --------------------------------------------------------
    console_base_url: str = "http://localhost:5173"
    # The portal for tenant <slug> is served at {portal_scheme}://<slug>.{portal_base_domain}
    portal_base_domain: str = "localhost:5174"
    portal_scheme: str = "http"

    # --- Email --------------------------------------------------------------------
    # "console" logs emails (development); "smtp" sends them; "memory" is for tests.
    email_backend: Literal["console", "smtp", "memory"] = "console"
    email_from: str = "Apuris <no-reply@apuris.local>"
    smtp_host: str = "localhost"
    smtp_port: int = 1025
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_starttls: bool = False

    # --- Background jobs and uploads ----------------------------------------------
    # When false, jobs run in-process right after the request commits (tests).
    jobs_async: bool = True
    upload_max_bytes: int = 100 * 1024 * 1024
    import_batch_size: int = 5000

    # --- Issue tree and embeddings (M4) -------------------------------------------
    # A sentence-transformers model name, or "hashing" for the deterministic test stand-in.
    embedding_model: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    embedding_batch_size: int = 64
    # Tenants with fewer historical tickets get their industry's starter tree instead.
    tree_min_history: int = 300
    tree_seed: int = 42
    # Search: results found only by meaning need at least this cosine similarity.
    search_min_similarity: float = 0.45
    # Load the embedding model when the API starts, so the first search is fast.
    warm_embeddings: bool = False

    # Stage M9 inference is a separate FastAPI service in compose. Local API tests
    # exercise the configured RuleRouter fallback when that optional service is absent.
    ml_service_url: str = Field(
        default="http://localhost:8001",
        validation_alias=AliasChoices("APURIS_ML_SERVICE_URL", "ML_SERVICE_URL"),
    )
    ml_service_token: SecretStr = Field(
        default=SecretStr("apuris-ml-development-token"),
        validation_alias=AliasChoices("APURIS_ML_SERVICE_TOKEN", "ML_SERVICE_TOKEN"),
    )

    @property
    def sync_database_url(self) -> str:
        """The app-role URL with the psycopg driver, for RQ jobs (which are synchronous)."""
        return self.database_url.replace("+asyncpg", "+psycopg", 1)

    @field_validator("app_db_role")
    @classmethod
    def _safe_identifier(cls, value: str) -> str:
        # Interpolated into GRANT/policy DDL by migrations, so keep it a plain identifier.
        if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", value):
            raise ValueError("app_db_role must be a lowercase SQL identifier")
        return value

    @field_validator("jwt_secret")
    @classmethod
    def _long_secret(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value()) < 32:
            raise ValueError("jwt_secret must be at least 32 characters")
        return value

    @model_validator(mode="after")
    def _no_dev_secret_in_prod(self) -> "Settings":
        if self.env == "prod" and self.jwt_secret.get_secret_value().startswith("dev-only"):
            raise ValueError("Set JWT_SECRET in production")
        return self

    @model_validator(mode="after")
    def _default_app_role_from_database_url(self) -> "Settings":
        # An existing .env may still connect as relay_app. Keep that direct-host setup
        # working until its database URLs are updated; Compose supplies Apuris URLs.
        if "app_db_role" not in self.model_fields_set:
            from sqlalchemy.engine import make_url

            self.app_db_role = make_url(self.database_url).username or "apuris_app"
        return self

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_csv(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
