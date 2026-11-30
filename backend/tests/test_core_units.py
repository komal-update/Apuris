"""Unit tests for small core helpers."""

import uuid

import pytest

from app.core import email as email_module
from app.core import ratelimit
from app.core.security import CompositeToken, hash_password, needs_rehash, verify_password


def test_password_hashing_round_trip():
    hashed = hash_password("Passw0rd!")
    assert hashed.startswith("$argon2id$")
    assert verify_password(hashed, "Passw0rd!")
    assert not verify_password(hashed, "nope")
    assert not verify_password(None, "Passw0rd!")
    assert not verify_password("not-a-hash", "Passw0rd!")
    assert not needs_rehash(hashed)


@pytest.mark.parametrize(
    "raw", [None, "", "a.b", "a.b.c", f"{uuid.uuid4().hex}.{uuid.uuid4().hex}."]
)
def test_composite_token_rejects_malformed(raw):
    assert CompositeToken.parse(raw) is None


def test_composite_token_round_trip():
    token = CompositeToken(uuid.uuid4(), uuid.uuid4(), "s3cr.et")
    assert CompositeToken.parse(token.encode()) == token


async def test_console_email_backend_logs(caplog):
    caplog.set_level("INFO", logger="apuris.email")
    await email_module.ConsoleEmailBackend().send(email_module.Email("a@b.test", "Hi", "Body"))
    assert caplog.records[-1].msg == "email_sent"


async def test_send_email_never_raises(monkeypatch, caplog):
    class Broken:
        async def send(self, email):
            raise ConnectionError("smtp down")

    monkeypatch.setattr(email_module, "get_email_backend", lambda: Broken())
    await email_module.send_email(email_module.Email("a@b.test", "Hi", "Body"))
    assert any(r.msg == "email_failed" for r in caplog.records)


def test_smtp_backend_sends(monkeypatch):
    sent = []

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            sent.append(("connect", host, port))

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def starttls(self):
            sent.append(("starttls",))

        def login(self, user, password):
            sent.append(("login", user))

        def send_message(self, message):
            sent.append(("send", message["To"], message["Subject"]))

    from pydantic import SecretStr

    from app.core.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(email_module.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(settings, "smtp_starttls", True)
    monkeypatch.setattr(settings, "smtp_username", "mailer")
    monkeypatch.setattr(settings, "smtp_password", SecretStr("pw"))
    email_module.SmtpEmailBackend()._send(email_module.Email("a@b.test", "Hi", "Body"))
    assert sent[-1] == ("send", "a@b.test", "Hi")
    assert ("login", "mailer") in sent


async def test_rate_limit_fails_open_without_redis(monkeypatch):
    class Down:
        def pipeline(self, **_):
            raise ConnectionError("redis down")

        async def delete(self, *_):
            raise ConnectionError("redis down")

    monkeypatch.setattr(ratelimit, "get_redis", lambda: Down())
    assert await ratelimit.hit("k", 1, 60) == 0
    await ratelimit.reset("k")


def test_settings_reject_short_or_dev_secrets():
    from app.core.config import Settings

    with pytest.raises(ValueError, match="at least 32"):
        Settings(jwt_secret="short")
    with pytest.raises(ValueError, match="JWT_SECRET"):
        Settings(env="prod")
    assert Settings(database_url="postgresql+asyncpg://x/y").sync_database_url == (
        "postgresql+psycopg://x/y"
    )


@pytest.mark.parametrize(
    ("header", "hops", "expected"),
    [
        ("198.51.100.1, 203.0.113.7", 1, "203.0.113.7"),  # leftmost is client-written
        ("203.0.113.7", 1, "203.0.113.7"),
        ("a, 203.0.113.7, 10.0.0.2", 2, "203.0.113.7"),
        ("", 1, "10.9.9.9"),
        ("203.0.113.7", 2, "10.9.9.9"),  # fewer entries than trusted proxies: ignore
    ],
)
def test_client_ip_uses_the_trusted_end_of_forwarded_for(monkeypatch, header, hops, expected):
    from starlette.requests import Request

    from app.api.deps import client_info
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "trust_forwarded_for", True)
    monkeypatch.setattr(get_settings(), "trusted_proxy_hops", hops)
    headers = [(b"x-forwarded-for", header.encode())] if header else []
    request = Request({"type": "http", "headers": headers, "client": ("10.9.9.9", 1234)})
    assert client_info(request).ip == expected


def test_forwarded_for_is_ignored_unless_trusted(monkeypatch):
    from starlette.requests import Request

    from app.api.deps import client_info
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "trust_forwarded_for", False)

    request = Request(
        {"type": "http", "headers": [(b"x-forwarded-for", b"1.2.3.4")], "client": ("10.9.9.9", 1)}
    )
    assert client_info(request).ip == "10.9.9.9"
