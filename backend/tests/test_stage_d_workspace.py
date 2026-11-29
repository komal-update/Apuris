import uuid

import pytest
from sqlalchemy import select, update

from app.core.db import get_sessionmaker
from app.core.tenancy import bind_tenant
from app.models import FeedbackLabel, Prediction, SlaTimer, Ticket
from tests.helpers import add_member
from tests.test_help_centre import template_tenant
from tests.test_tickets import DESCRIPTION, raise_ticket
from tests.tree_helpers import customer_headers


@pytest.fixture
async def workspace_ticket(client):
    ws, version = await template_tenant(client)
    leaves = [
        node for node in version["nodes"] if node["depth"] == 3 and node["default_department_id"]
    ]
    customer = await customer_headers(client, ws, f"m10-{uuid.uuid4().hex[:6]}@x.test")
    ticket = await raise_ticket(
        client,
        customer,
        issue_node_id=leaves[0]["id"],
        subject="Stage D workspace ticket",
        description=DESCRIPTION,
    )
    departments = (await client.get("/api/v1/departments", headers=ws.headers)).json()["items"]
    return ws, ticket, departments


async def add_prediction(tenant_id, ticket_id, task, label):
    async with get_sessionmaker()() as db:
        await bind_tenant(db, tenant_id)
        db.add(
            Prediction(
                tenant_id=tenant_id,
                ticket_id=uuid.UUID(ticket_id),
                task=task,
                label=label,
                confidence=0.55,
                explanation={"terms": ["fixture"]},
            )
        )
        await db.commit()


async def test_every_model_review_action_writes_feedback(client, workspace_ticket):
    ws, ticket, departments = workspace_ticket
    current = ticket["department"]["id"]
    alternative = next(row["id"] for row in departments if row["id"] != current)
    await add_prediction(ws.tenant_id, ticket["id"], "department", current)

    accepted = await client.post(
        f"/api/v1/tickets/{ticket['id']}/routing-review",
        json={"accept": True},
        headers=ws.headers,
    )
    assert accepted.status_code == 200, accepted.text
    rerouted = await client.patch(
        f"/api/v1/tickets/{ticket['id']}",
        json={"department_id": alternative, "reason": "Playback owns this issue"},
        headers=ws.headers,
    )
    assert rerouted.status_code == 200, rerouted.text

    await add_prediction(ws.tenant_id, ticket["id"], "priority", "P3")
    priority = await client.patch(
        f"/api/v1/tickets/{ticket['id']}", json={"priority": "P2"}, headers=ws.headers
    )
    assert priority.status_code == 200, priority.text

    async with get_sessionmaker()() as db:
        await bind_tenant(db, ws.tenant_id)
        await db.execute(
            update(Ticket)
            .where(Ticket.id == uuid.UUID(ticket["id"]))
            .values(routed_by="model_low_confidence")
        )
        await db.commit()
    triaged = await client.post(
        f"/api/v1/tickets/{ticket['id']}/routing-review",
        json={"department_id": current, "reason": "Confirmed by triage"},
        headers=ws.headers,
    )
    assert triaged.status_code == 200, triaged.text

    async with get_sessionmaker()() as db:
        await bind_tenant(db, ws.tenant_id)
        labels = list(
            (
                await db.scalars(
                    select(FeedbackLabel).where(FeedbackLabel.ticket_id == uuid.UUID(ticket["id"]))
                )
            ).all()
        )
    assert {row.source for row in labels} == {
        "review",
        "reroute",
        "priority_change",
        "triage_assign",
    }


async def test_resolution_requires_closure_code(client, workspace_ticket):
    ws, ticket, _ = workspace_ticket
    url = f"/api/v1/tickets/{ticket['id']}/transition"
    assert (
        await client.post(url, json={"to": "in_progress"}, headers=ws.headers)
    ).status_code == 200
    missing = await client.post(url, json={"to": "resolved"}, headers=ws.headers)
    assert missing.status_code == 400
    assert missing.json()["error"]["code"] == "closure_code_required"
    codes = (await client.get("/api/v1/tickets/closure-codes", headers=ws.headers)).json()
    resolved = await client.post(
        url,
        json={
            "to": "resolved",
            "closure_code_id": codes[0]["id"],
            "resolution_note": "Customer confirmed the fix.",
        },
        headers=ws.headers,
    )
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["closure_code"]["id"] == codes[0]["id"]


async def test_sla_pause_reply_resolution_and_reopen_cycle(client, workspace_ticket):
    ws, ticket, _ = workspace_ticket
    url = f"/api/v1/tickets/{ticket['id']}"
    timers = await client.get(url, headers=ws.headers)
    assert timers.status_code == 200
    timer_rows = timers.json()["sla_timers"]
    if not timer_rows:
        pytest.skip("tenant fixture has no SLA policy")
    await client.post(f"{url}/transition", json={"to": "in_progress"}, headers=ws.headers)
    paused = await client.post(
        f"{url}/transition", json={"to": "waiting_on_customer"}, headers=ws.headers
    )
    assert paused.status_code == 200
    async with get_sessionmaker()() as db:
        await bind_tenant(db, ws.tenant_id)
        rows = list(
            (
                await db.scalars(
                    select(SlaTimer).where(SlaTimer.ticket_id == uuid.UUID(ticket["id"]))
                )
            ).all()
        )
        assert all(row.paused_at is not None for row in rows if row.met_at is None)

    resumed = await client.post(
        f"{url}/transition", json={"to": "in_progress"}, headers=ws.headers
    )
    assert resumed.status_code == 200
    reply = await client.post(
        f"{url}/comments", json={"body_md": "I have checked the issue."}, headers=ws.headers
    )
    assert reply.status_code == 201
    codes = (await client.get("/api/v1/tickets/closure-codes", headers=ws.headers)).json()
    resolved = await client.post(
        f"{url}/transition",
        json={"to": "resolved", "closure_code_id": codes[0]["id"]},
        headers=ws.headers,
    )
    assert resolved.status_code == 200
    reopen = await client.post(
        f"{url}/transition", json={"to": "in_progress"}, headers=ws.headers
    )
    assert reopen.status_code == 200
    detail = (await client.get(url, headers=ws.headers)).json()
    timer_by_kind = {timer["kind"]: timer for timer in detail["sla_timers"]}
    assert timer_by_kind["first_response"]["met_at"] is not None
    assert timer_by_kind["resolution"]["met_at"] is None
    async with get_sessionmaker()() as db:
        await bind_tenant(db, ws.tenant_id)
        resolution_timer = (
            await db.execute(
                select(SlaTimer).where(
                    SlaTimer.ticket_id == uuid.UUID(ticket["id"]),
                    SlaTimer.kind == "resolution",
                )
            )
        ).scalar_one()
        assert resolution_timer.cycle == 2


async def test_escalation_rule_validation_and_tenant_scope(client, workspace_ticket):
    ws, _, _ = workspace_ticket
    url = "/api/v1/sla/escalation-rules"
    assert (await client.get(url)).status_code == 401
    invalid = await client.post(
        url,
        json={
            "name": "Bad rule",
            "condition": {"unknown": True},
            "actions": [{"type": "notify_lead"}],
        },
        headers=ws.headers,
    )
    assert invalid.status_code == 400
    created = await client.post(
        url,
        json={
            "name": "High risk",
            "condition": {"risk_band": "high"},
            "actions": [{"type": "notify_lead"}],
        },
        headers=ws.headers,
    )
    assert created.status_code == 201, created.text
    assert len((await client.get(url, headers=ws.headers)).json()) == 1


async def test_agent_cannot_see_another_department(client, workspace_ticket, outbox):
    ws, ticket, departments = workspace_ticket
    agent = await add_member(client, ws, "agent", outbox)
    other = next(row["id"] for row in departments if row["id"] != ticket["department"]["id"])
    changed = await client.patch(
        f"/api/v1/team/members/{agent.id}/department",
        json={"department_id": other},
        headers=ws.headers,
    )
    assert changed.status_code == 200, changed.text
    assert (
        await client.get(f"/api/v1/tickets/{ticket['id']}", headers=agent.headers)
    ).status_code == 404
    listed = (await client.get("/api/v1/tickets", headers=agent.headers)).json()["items"]
    assert ticket["id"] not in {row["id"] for row in listed}


async def test_saved_views_macros_and_collision_detection(client, workspace_ticket):
    ws, ticket, _ = workspace_ticket
    assert (await client.get("/api/v1/saved-views")).status_code == 401
    created_view = await client.post(
        "/api/v1/saved-views",
        json={
            "name": "Urgent work",
            "filters": {"priority": "P1"},
            "sort": "first_reply_due",
            "shared": True,
            "is_default": False,
        },
        headers=ws.headers,
    )
    assert created_view.status_code == 201, created_view.text
    assert created_view.json()["user_id"] is None

    invalid = await client.post(
        "/api/v1/macros",
        json={"title": "Unsafe", "body_md": "Hi {{customer.password}}", "actions": {}},
        headers=ws.headers,
    )
    assert invalid.status_code == 400
    macro = await client.post(
        "/api/v1/macros",
        json={
            "title": "Greeting",
            "body_md": "Hi {{customer.first_name}}, this is {{agent.first_name}} on {{ticket.id}}.",
            "actions": {"priority": "P2"},
        },
        headers=ws.headers,
    )
    assert macro.status_code == 201, macro.text
    preview = await client.get(
        f"/api/v1/tickets/{ticket['id']}/macros/{macro.json()['id']}/preview",
        headers=ws.headers,
    )
    assert preview.status_code == 200
    assert ticket["display_id"] in preview.json()["body_md"]

    detail = await client.get(f"/api/v1/tickets/{ticket['id']}", headers=ws.headers)
    stale_revision = detail.json()["revision"]
    await client.post(
        f"/api/v1/tickets/{ticket['id']}/comments",
        json={"body_md": "A teammate replied first."},
        headers=ws.headers,
    )
    stale = await client.post(
        f"/api/v1/tickets/{ticket['id']}/comments",
        json={"body_md": "This must not send.", "expected_revision": stale_revision},
        headers=ws.headers,
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "ticket_changed"
