"""Pluggable outgoing email. `EMAIL_BACKEND=console` (development) logs every message."""

import asyncio
import logging
import smtplib
from dataclasses import dataclass
from email.message import EmailMessage
from functools import lru_cache
from typing import Protocol

from app.core.config import get_settings

logger = logging.getLogger("apuris.email")


@dataclass(frozen=True)
class Email:
    to: str
    subject: str
    body: str
    html: str | None = None


class EmailBackend(Protocol):
    async def send(self, email: Email) -> None: ...


class ConsoleEmailBackend:
    """Writes the message to the log instead of sending it."""

    async def send(self, email: Email) -> None:
        logger.info(
            "email_sent", extra={"to": email.to, "subject": email.subject, "body": email.body}
        )


class MemoryEmailBackend:
    """Keeps messages in a list; used by the test suite."""

    def __init__(self) -> None:
        self.outbox: list[Email] = []

    async def send(self, email: Email) -> None:
        self.outbox.append(email)


class SmtpEmailBackend:
    async def send(self, email: Email) -> None:
        await asyncio.to_thread(self._send, email)

    def _send(self, email: Email) -> None:
        settings = get_settings()
        message = EmailMessage()
        message["From"] = settings.email_from
        message["To"] = email.to
        message["Subject"] = email.subject
        message.set_content(email.body)
        if email.html:
            message.add_alternative(email.html, subtype="html")
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as smtp:
            if settings.smtp_starttls:
                smtp.starttls()
            if settings.smtp_username and settings.smtp_password:
                smtp.login(settings.smtp_username, settings.smtp_password.get_secret_value())
            smtp.send_message(message)


@lru_cache
def get_email_backend() -> EmailBackend:
    backend = get_settings().email_backend
    if backend == "smtp":
        return SmtpEmailBackend()
    if backend == "memory":
        return MemoryEmailBackend()
    return ConsoleEmailBackend()


async def send_email(email: Email) -> None:
    """Send, but never fail the request because the mail server is down."""
    try:
        await get_email_backend().send(email)
    except Exception:
        logger.exception("email_failed", extra={"to": email.to, "subject": email.subject})
