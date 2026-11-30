"""Customer emails about their tickets, queued in `notification_outbox`.

`queue()` adds a row to the caller's transaction, so an email exists only if the change
that caused it commits. The outbox job (app/jobs/outbox.py) renders and sends it.
Everything the email needs is stored in the payload, so sending needs no other queries.
"""

import html
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.email import Email
from app.models import Customer, NotificationOutbox, NotificationPreference, Tenant, Ticket

# template -> (subject, first paragraph). {display_id} etc. come from the payload.
TEMPLATES: dict[str, tuple[str, str]] = {
    "kpi_alert": (
        "Apuris dashboard alert",
        "A KPI alert rule fired: {message}",
    ),
    "staff_assigned": (
        "Assigned to you: {display_id}",
        'You were assigned the support request "{subject}".',
    ),
    "staff_customer_reply": (
        "Customer replied: {display_id}",
        'The customer replied to "{subject}".',
    ),
    "staff_mention": (
        "You were mentioned: {display_id}",
        'A teammate mentioned you in a note on "{subject}".',
    ),
    "staff_escalation": (
        "Escalation: {display_id}",
        'The support request "{subject}" has been escalated.',
    ),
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
    "csat_request": (
        "How did we do with {display_id}?",
        'Your request "{subject}" is resolved. Please rate your support experience.',
    ),
}


def portal_ticket_url(slug: str, ticket_id: object) -> str:
    settings = get_settings()
    return f"{settings.portal_scheme}://{slug}.{settings.portal_base_domain}/tickets/{ticket_id}"


def csat_token(tenant_id: object, ticket_id: object, customer_id: object) -> str:
    from datetime import UTC, datetime, timedelta

    import jwt

    return jwt.encode(
        {
            "tid": str(tenant_id),
            "ticket": str(ticket_id),
            "customer": str(customer_id),
            "purpose": "ticket_csat",
            "exp": datetime.now(UTC) + timedelta(days=7),
        },
        get_settings().jwt_secret.get_secret_value(),
        algorithm="HS256",
    )


async def enabled(db: AsyncSession, customer: Customer, preference: str) -> bool:
    row = (
        await db.execute(
            select(NotificationPreference).where(NotificationPreference.customer_id == customer.id)
        )
    ).scalar_one_or_none()
    return getattr(row, preference, True) if row is not None else True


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
    if template == "kpi_alert":
        tenant = values.get("tenant_name", "Apuris")
        safe_intro = html.escape(intro)
        page = f"""<!doctype html>
<html><body style="margin:0;padding:24px;background:#f4f4f5;font-family:sans-serif;color:#18181b">
<table role="presentation" width="100%" style="max-width:560px;margin:auto;background:#fff;border-radius:8px;overflow:hidden">
<tr><td style="background:#4f46e5;color:#fff;padding:16px 24px;font-weight:600">{html.escape(tenant)}</td></tr>
<tr><td style="padding:24px"><p>{safe_intro}</p><p>Open Apuris to review the dashboard alert.</p></td></tr>
</table></body></html>"""
        return Email(
            to=values.get("to", ""),
            subject=subject,
            body=f"{intro}\n\nOpen Apuris to review the dashboard alert.\n",
            html=page,
        )
    name, tenant = values["customer_name"], values["tenant_name"]
    link = values.get("rating_link", values["link"])
    if template == "csat_request":
        action = "Rate your request"
    elif template.startswith("staff_"):
        action = "Open in Apuris"
    else:
        action = "View your request"
    text = f"Hi {name},\n\n{intro}\n\n{action}: {link}\n\n{tenant} support\n"

    safe = {k: html.escape(v) for k, v in values.items()}
    page = f"""<!doctype html>
<html><body style="margin:0;padding:24px;background:#f4f4f5;font-family:sans-serif;color:#18181b">
<table role="presentation" width="100%" style="max-width:560px;margin:auto;background:#fff;
border-radius:8px;overflow:hidden">
<tr><td style="background:{safe["brand_color"]};color:#fff;padding:16px 24px;font-weight:600">
{safe["tenant_name"]}</td></tr>
<tr><td style="padding:24px">
<p>Hi {safe["customer_name"]},</p>
<p>{html.escape(intro)}</p>
<p><a href="{html.escape(link)}" style="display:inline-block;padding:10px 16px;border-radius:6px;
background:{safe["brand_color"]};color:#fff;text-decoration:none">{action}</a></p>
<p style="color:#52525b;font-size:13px">{safe["display_id"]} · {safe["tenant_name"]} support</p>
</td></tr></table></body></html>"""
    return Email(to=values.get("to", ""), subject=subject, body=text, html=page)
