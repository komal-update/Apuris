"""Customer emails about their tickets, queued in `notification_outbox`.

`queue()` adds a row to the caller's transaction, so an email exists only if the change
that caused it commits. The outbox job (app/jobs/outbox.py) renders and sends it.
Everything the email needs is stored in the payload, so sending needs no other queries.
"""

import html
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.email import Email
from app.models import Customer, NotificationOutbox, Tenant, Ticket

# template -> (subject, first paragraph). {display_id} etc. come from the payload.
TEMPLATES: dict[str, tuple[str, str]] = {
    "ticket_created": (
        "We've received your request {display_id}",
        'Thanks for getting in touch. Your request "{subject}" is with our {team} team. '
        "We aim to reply by {first_reply_due}.",
    ),
    "first_reply": (
        "New reply on {display_id}",
        'Our team has replied to your request "{subject}".',
    ),
    "waiting_on_customer": (
        "We need a bit more from you on {display_id}",
        'Our team is waiting for your reply on "{subject}" before they can carry on.',
    ),
    "resolved": (
        "Your request {display_id} is resolved",
        "We've marked \"{subject}\" as resolved. If it isn't fixed, you can reopen it "
        "within 7 days.",
    ),
    "reopened": (
        "Your request {display_id} is open again",
        'We\'ve reopened "{subject}" and our team will pick it up again.',
    ),
}


def portal_ticket_url(slug: str, ticket_id: object) -> str:
    settings = get_settings()
    return f"{settings.portal_scheme}://{slug}.{settings.portal_base_domain}/tickets/{ticket_id}"


def queue(
    db: AsyncSession,
    template: str,
    tenant: Tenant,
    ticket: Ticket,
    customer: Customer,
    **extra: str,
) -> None:
    payload = {
        "tenant_name": tenant.name,
        "brand_color": tenant.brand_color or "#4f46e5",
        "customer_name": customer.full_name or "there",
        "display_id": ticket.display_id,
        "subject": ticket.subject,
        "link": portal_ticket_url(tenant.slug, ticket.id),
        **extra,
    }
    db.add(
        NotificationOutbox(
            tenant_id=tenant.id, to=customer.email, template=template, payload=payload
        )
    )


def render(template: str, payload: dict[str, Any]) -> Email:
    """Build the text and HTML versions of one outbox email."""
    subject_t, intro_t = TEMPLATES[template]
    values = {k: str(v) for k, v in payload.items()}
    subject = subject_t.format_map(values)
    intro = intro_t.format_map(values)
    name, link, tenant = values["customer_name"], values["link"], values["tenant_name"]
    text = f"Hi {name},\n\n{intro}\n\nView your request: {link}\n\n{tenant} support\n"

    safe = {k: html.escape(v) for k, v in values.items()}
    page = f"""<!doctype html>
<html><body style="margin:0;padding:24px;background:#f4f4f5;font-family:sans-serif;color:#18181b">
<table role="presentation" width="100%" style="max-width:560px;margin:auto;background:#fff;
border-radius:8px;overflow:hidden">
<tr><td style="background:{safe['brand_color']};color:#fff;padding:16px 24px;font-weight:600">
{safe['tenant_name']}</td></tr>
<tr><td style="padding:24px">
<p>Hi {safe['customer_name']},</p>
<p>{html.escape(intro)}</p>
<p><a href="{safe['link']}" style="display:inline-block;padding:10px 16px;border-radius:6px;
background:{safe['brand_color']};color:#fff;text-decoration:none">View your request</a></p>
<p style="color:#52525b;font-size:13px">{safe['display_id']} · {safe['tenant_name']} support</p>
</td></tr></table></body></html>"""
    return Email(to=values.get("to", ""), subject=subject, body=text, html=page)
