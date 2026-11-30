"""Delivery interfaces for customer notifications beyond the transactional email outbox."""

import logging
from dataclasses import dataclass
from typing import Protocol

logger = logging.getLogger("apuris.notifications")


@dataclass(frozen=True)
class CustomerNotification:
    destination: str
    template: str
    payload: dict[str, str]


class NotificationChannel(Protocol):
    async def send(self, notification: CustomerNotification) -> None: ...


class WhatsAppSmsStub:
    """Placeholder adapter. It records that a provider would be called, but sends nothing."""

    async def send(self, notification: CustomerNotification) -> None:
        logger.info(
            "notification_provider_stub",
            extra={"channel": "whatsapp_sms", "template": notification.template},
        )
