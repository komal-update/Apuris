"""Tenant widget configuration and customer identity assertions."""

import secrets
from urllib.parse import urlsplit

import jwt
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from cryptography.hazmat.primitives.serialization import load_pem_public_key
from pydantic import EmailStr, TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, ForbiddenError, UnauthorizedError
from app.models import ChatSettings, Customer
from app.services.tenants import PublicTenant


def origin(value: str) -> str:
    try:
        url = urlsplit(value)
        host = url.hostname or ""
        port = url.port
        local = host == "localhost" or host.endswith(".localhost") or host in {"127.0.0.1", "::1"}
        if (
            not host
            or (url.scheme != "https" and not (url.scheme == "http" and local))
            or url.username
            or url.password
            or url.path not in ("", "/")
            or url.query
            or url.fragment
            or any(c in value for c in " \r\n\t;*,")
            or any(c not in "abcdefghijklmnopqrstuvwxyz0123456789.-:" for c in host)
        ):
            raise ValueError
    except ValueError as exc:
        raise AppError(
            "Use exact HTTPS origins or HTTP localhost origins.", status_code=422
        ) from exc
    display = f"[{host}]" if ":" in host else host
    suffix = f":{port}" if port and (url.scheme, port) not in {("https", 443), ("http", 80)} else ""
    return f"{url.scheme}://{display}{suffix}"


def public_key(value: str) -> RSAPublicKey:
    try:
        key = load_pem_public_key(value.encode())
    except (TypeError, ValueError) as exc:
        raise AppError("Enter an RSA public key in PEM format.", status_code=422) from exc
    if not isinstance(key, RSAPublicKey) or key.key_size < 2048:
        raise AppError("Use an RSA public key of at least 2048 bits.", status_code=422)
    return key


def authorize(config: ChatSettings | None, key: str | None, parent: str | None) -> ChatSettings:
    if (
        not config
        or not key
        or not secrets.compare_digest(config.widget_key, key)
        or (parent is not None and parent not in config.allowed_origins)
    ):
        raise ForbiddenError("This widget is unavailable on this site.")
    return config


async def identity(
    db: AsyncSession,
    tenant: PublicTenant,
    config: ChatSettings,
    token: str,
    parent: str,
) -> Customer:
    denied = UnauthorizedError("This widget identity is invalid or has expired.")
    if not config.identity_public_key:
        raise denied
    try:
        claims = jwt.decode(
            token,
            public_key(config.identity_public_key),
            algorithms=["RS256"],
            audience=config.widget_key,
            issuer=tenant.slug,
            options={"require": ["exp", "iat", "sub", "email", "origin"]},
        )
        subject = claims["sub"]
        if (
            len(subject) > 120
            or not subject.strip()
            or claims["origin"] != parent
            or (claims["exp"] - claims["iat"] > 300)
        ):
            raise denied
        email = TypeAdapter(EmailStr).validate_python(claims["email"]).lower()
    except (jwt.PyJWTError, TypeError, ValueError, ValidationError) as exc:
        raise denied from exc
    existing = await db.scalar(select(Customer).where(Customer.external_user_id == subject))
    if existing:
        if existing.email != email:
            raise denied
        return existing
    # The tenant's configured issuer asserts ownership of this email.
    await db.execute(
        insert(Customer)
        .values(
            tenant_id=tenant.id,
            email=email,
            external_user_id=subject,
        )
        .on_conflict_do_nothing()
    )
    customer = await db.scalar(select(Customer).where(Customer.email == email).with_for_update())
    if customer is None or customer.external_user_id not in (None, subject):
        raise denied
    customer.external_user_id = subject
    return customer
