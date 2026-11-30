"""Password hashing (argon2id), access tokens (JWT) and opaque secret tokens."""

import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from app.core.config import get_settings

PrincipalType = Literal["user", "customer"]

_hasher = PasswordHasher()  # argon2id with the library's current recommended parameters
# Verified against when the account doesn't exist, so timing doesn't reveal which emails
# are registered.
_DUMMY_HASH = _hasher.hash("apuris-timing-equaliser")
_JWT_ALG = "HS256"


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and bool(password_hash)
    except (VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)


def hash_token(token: str) -> str:
    """SHA-256 of a high-entropy token. Stored instead of the token itself."""
    return hashlib.sha256(token.encode()).hexdigest()


def new_secret() -> str:
    return secrets.token_urlsafe(32)


def constant_time_equal(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


@dataclass(frozen=True)
class AccessClaims:
    principal_type: PrincipalType
    principal_id: uuid.UUID
    tenant_id: uuid.UUID
    session_id: uuid.UUID


def issue_access_token(claims: AccessClaims) -> tuple[str, int]:
    settings = get_settings()
    now = datetime.now(UTC)
    ttl = settings.access_token_ttl_seconds
    payload = {
        "sub": str(claims.principal_id),
        "typ": claims.principal_type,
        "tid": str(claims.tenant_id),
        "sid": str(claims.session_id),
        "iat": now,
        "exp": now + timedelta(seconds=ttl),
        "iss": "apuris",
    }
    token = jwt.encode(payload, settings.jwt_secret.get_secret_value(), algorithm=_JWT_ALG)
    return token, ttl


def decode_access_token(token: str) -> AccessClaims | None:
    try:
        payload = jwt.decode(
            token,
            get_settings().jwt_secret.get_secret_value(),
            algorithms=[_JWT_ALG],
            # Existing access tokens remain valid until they expire during the rename.
            issuer=["apuris", "relay"],
            options={"require": ["exp", "sub", "typ", "tid", "sid"]},
        )
        typ = payload["typ"]
        if typ not in ("user", "customer"):
            return None
        return AccessClaims(
            principal_type=typ,
            principal_id=uuid.UUID(payload["sub"]),
            tenant_id=uuid.UUID(payload["tid"]),
            session_id=uuid.UUID(payload["sid"]),
        )
    except (jwt.PyJWTError, ValueError, KeyError):
        return None


@dataclass(frozen=True)
class CompositeToken:
    """`<tenant_id>.<record_id>.<secret>`: lets the server set the tenant context
    before looking the record up, so lookups stay under row-level security."""

    tenant_id: uuid.UUID
    record_id: uuid.UUID
    secret: str

    def encode(self) -> str:
        return f"{self.tenant_id.hex}.{self.record_id.hex}.{self.secret}"

    @classmethod
    def parse(cls, raw: str | None) -> "CompositeToken | None":
        if not raw:
            return None
        parts = raw.split(".", 2)
        if len(parts) != 3 or not parts[2]:
            return None
        try:
            return cls(uuid.UUID(parts[0]), uuid.UUID(parts[1]), parts[2])
        except ValueError:
            return None
