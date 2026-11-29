"""Tickets (M6): creation and routing, the state machine, comments, attachments,
emails through the outbox, lists, and access control."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select, update

from app.core.db import get_sessionmaker
from app.core.storage import MemoryObjectStore, get_object_store
from app.core.tenancy import bind_tenant
from app.jobs.outbox import deliver_outbox
from app.models import DomainEvent, MLRoutingConfig, NotificationOutbox, Ticket
from app.services import tickets as ticket_service
from app.services.routing import MLRouter, RouteInput
from app.services.tickets import TRANSITIONS
from tests.helpers import add_member, signup
from tests.test_help_centre import template_tenant
from tests.tree_helpers import customer_headers

STATUSES = ["submitted", "with_team", "in_progress", "waiting_on_customer", "resolved", "closed"]
DESCRIPTION = "My order arrived broken and I need help with it."


@pytest.fixture
async def shop(client):
    ws, version = await template_tenant(client)
    leaf = next(n for n in version["nodes"] if n["depth"] == 3 and n["default_department_id"])
    customer = await customer_headers(client, ws, f"cust-{uuid.uuid4().hex[:6]}@x.test")
    return ws, leaf, customer


async def raise_ticket(client, headers, **body):
    payload = {"subject": "Broken order", "description": DESCRIPTION} | body
    resp = await client.post("/api/v1/portal/tickets", json=payload, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


async def set_status(tenant_id, ticket_id, status, resolved_at=None):
    async with get_sessionmaker()() as db:
        await bind_tenant(db, tenant_id)
        await db.execute(
            update(Ticket)
            .where(Ticket.id == uuid.UUID(ticket_id))
            .values(status=status, resolved_at=resolved_at)
        )
        await db.commit()


async def resolution_body(client, ws, to):
    body = {"to": to}
    if to == "resolved":
        codes = (await client.get("/api/v1/tickets/closure-codes", headers=ws.headers)).json()
        body["closure_code_id"] = codes[0]["id"]
    return body


async def presign_and_put(client, url, headers, name="photo.png", data=b"\x89PNG fake"):
    resp = await client.post(url, json={"filename": name, "size_bytes": len(data)}, headers=headers)
    assert resp.status_code == 200, resp.text
    key = resp.json()["file_key"]
    store = get_object_store()
    assert isinstance(store, MemoryObjectStore)
    store.put(key, data)
    return {"file_key": key, "original_name": name}


# --- Create and route -----------------------------------------------------------------


async def test_customer_raises_a_ticket_routed_by_the_issue(client, shop, outbox):
    ws, leaf, customer = shop
    ticket = await raise_ticket(
        client, customer, issue_node_id=leaf["id"], steps_tried=["Restarted the app"]
    )
    assert ticket["status"] == "with_team"
    assert ticket["display_id"].startswith(ws.slug.replace("-", "")[:2].upper() + "-")
    assert ticket["department"]["id"] == leaf["default_department_id"]
    assert ticket["routed_by"] == "rule"
    assert ticket["steps_tried"] == ["Restarted the app"]
    assert len(ticket["issue_path"]) == 3
    assert ticket["issue_path"][-1] == leaf["title"]
    assert ticket["allowed_transitions"] == []
    assert [e["type"] for e in ticket["events"]] == ["created", "status"]
    assert {t["kind"] for t in ticket["sla_timers"]} == {"first_response", "resolution"}
    # The confirmation email went out through the outbox.
    assert outbox[-1].subject == f"We've received your request {ticket['display_id']}"
    assert ticket["department"]["name"] in outbox[-1].body
    assert outbox[-1].html
    assert ws.slug in outbox[-1].html

    staff_view = (await client.get(f"/api/v1/tickets/{ticket['id']}", headers=ws.headers)).json()
    assert [e["type"] for e in staff_view["events"]] == ["created", "routed", "status"]
    assert staff_view["source_payload"]["steps_tried"] == ["Restarted the app"]
    assert staff_view["customer"]["email"].startswith("cust-")

    async with get_sessionmaker()() as db:
        await bind_tenant(db, ws.tenant_id)
        types = list((await db.execute(select(DomainEvent.type))).scalars())
    assert {"ticket.created", "ticket.routed", "ticket.status"} <= set(types)


async def test_ticket_without_an_issue_goes_to_triage(client, shop):
    _ws, _leaf, customer = shop
    first = await raise_ticket(client, customer)
    second = await raise_ticket(client, customer)
    assert first["department"]["name"] == "Triage"
    assert second["department"]["id"] == first["department"]["id"]
    assert int(second["display_id"].split("-")[1]) == int(first["display_id"].split("-")[1]) + 1


async def test_ml_router_falls_back_to_rule_router_on_service_error(client, shop, monkeypatch):
    ws, leaf, _customer = shop

    class UnavailableClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, *_args, **_kwargs):
            raise httpx.ConnectError("ML service unavailable")

    monkeypatch.setattr("app.services.routing.httpx.AsyncClient", UnavailableClient)
    async with get_sessionmaker()() as db:
        await bind_tenant(db, ws.tenant_id)
        db.add(MLRoutingConfig(tenant_id=ws.tenant_id, classifier_enabled=True))
        await db.flush()
        decision = await MLRouter().route(
            db,
            RouteInput(
                tenant_id=ws.tenant_id,
                issue_node_id=uuid.UUID(leaf["id"]),
                subject="Broken order",
                description=DESCRIPTION,
            ),
        )
        assert decision.routed_by == "rule"
        assert str(decision.department_id) == leaf["default_department_id"]


async def test_create_validation(client, shop):
    _ws, leaf, customer = shop
    short = {"subject": "Help", "description": "too short"}
    resp = await client.post("/api/v1/portal/tickets", json=short, headers=customer)
    assert resp.status_code == 422
    bad_issue = {
        "subject": "Help me",
        "description": DESCRIPTION,
        "issue_node_id": str(uuid.uuid4()),
    }
    resp = await client.post("/api/v1/portal/tickets", json=bad_issue, headers=customer)
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "invalid_issue"
    # A group (depth 2) is not an issue.
    group = leaf["parent_id"]
    resp = await client.post(
        "/api/v1/portal/tickets",
        json={"subject": "Help me", "description": DESCRIPTION, "issue_node_id": group},
        headers=customer,
    )
    assert resp.status_code == 400


async def test_staff_raise_a_ticket_for_a_new_customer(client, shop):
    ws, _leaf, _customer = shop
    resp = await client.post(
        "/api/v1/tickets",
        json={
            "customer_email": "New.Person@x.test",
            "subject": "Called about a refund",
            "description": DESCRIPTION,
            "priority": "P1",
        },
        headers=ws.headers,
    )
    assert resp.status_code == 201, resp.text
    ticket = resp.json()
    assert ticket["customer"]["email"] == "new.person@x.test"
    assert ticket["priority"] == "P1"
    assert ticket["channel"] == "email"


async def test_chat_fields_are_kept(client, shop):
    ws, _leaf, customer = shop
    ticket = await raise_ticket(
        client,
        customer,
        chat_session_id="chat-1",
        transcript_ref="s3://transcripts/1",
        confirmed_summary="Charged twice",
    )
    staff_view = (await client.get(f"/api/v1/tickets/{ticket['id']}", headers=ws.headers)).json()
    payload = staff_view["source_payload"]
    assert payload["chat_session_id"] == "chat-1"
    assert payload["confirmed_summary"] == "Charged twice"


# --- Access control -------------------------------------------------------------------


async def test_authentication_and_token_kind(client, shop):
    ws, _leaf, customer = shop
    assert (await client.get("/api/v1/tickets")).status_code == 401
    assert (await client.get("/api/v1/portal/tickets")).status_code == 401
    assert (await client.get("/api/v1/tickets", headers=customer)).status_code == 403
    assert (await client.get("/api/v1/portal/tickets", headers=ws.headers)).status_code == 403


async def test_viewer_reads_but_cannot_change(client, shop, outbox):
    ws, _leaf, customer = shop
    ticket = await raise_ticket(client, customer)
    viewer = await add_member(client, ws, "viewer", outbox)
    resp = await client.get(f"/api/v1/tickets/{ticket['id']}", headers=viewer.headers)
    assert resp.status_code == 200
    resp = await client.post(
        f"/api/v1/tickets/{ticket['id']}/transition",
        json={"to": "in_progress"},
        headers=viewer.headers,
    )
    assert resp.status_code == 403
    resp = await client.post(
        f"/api/v1/tickets/{ticket['id']}/comments", json={"body_md": "hi"}, headers=viewer.headers
    )
    assert resp.status_code == 403


async def test_agent_can_work_tickets(client, shop, outbox):
    ws, _leaf, customer = shop
    ticket = await raise_ticket(client, customer)
    agent = await add_member(client, ws, "agent", outbox)
    assigned = await client.patch(
        f"/api/v1/team/members/{agent.id}/department",
        json={"department_id": ticket["department"]["id"]},
        headers=ws.headers,
    )
    assert assigned.status_code == 200, assigned.text
    resp = await client.post(
        f"/api/v1/tickets/{ticket['id']}/transition",
        json={"to": "in_progress"},
        headers=agent.headers,
    )
    assert resp.status_code == 200, resp.text


async def test_customers_only_see_their_own_tickets(client, shop):
    ws, _leaf, customer = shop
    mine = await raise_ticket(client, customer)
    other = await customer_headers(client, ws, "other@x.test")
    assert (
        await client.get(f"/api/v1/portal/tickets/{mine['id']}", headers=other)
    ).status_code == 404
    listed = (await client.get("/api/v1/portal/tickets", headers=other)).json()
    assert listed["items"] == []
    resp = await client.post(
        f"/api/v1/portal/tickets/{mine['id']}/comments", json={"body_md": "x"}, headers=other
    )
    assert resp.status_code == 404
    listed = (await client.get("/api/v1/portal/tickets", headers=customer)).json()
    assert [t["id"] for t in listed["items"]] == [mine["id"]]


async def test_cross_tenant_access_is_not_found(client, shop):
    _ws, _leaf, customer = shop
    ticket = await raise_ticket(client, customer)
    other_ws, _ = await template_tenant(client)
    other_customer = await customer_headers(client, other_ws, "x@other.test")
    paths = [
        f"/api/v1/tickets/{ticket['id']}",
        f"/api/v1/tickets/{ticket['id']}/comments",
    ]
    for path in paths:
        assert (await client.get(path, headers=other_ws.headers)).status_code == 404
    resp = await client.post(
        f"/api/v1/tickets/{ticket['id']}/transition",
        json={"to": "in_progress"},
        headers=other_ws.headers,
    )
    assert resp.status_code == 404
    resp = await client.get(f"/api/v1/portal/tickets/{ticket['id']}", headers=other_customer)
    assert resp.status_code == 404
    listed = (await client.get("/api/v1/tickets", headers=other_ws.headers)).json()
    assert ticket["id"] not in [t["id"] for t in listed["items"]]


# --- State machine --------------------------------------------------------------------


@pytest.mark.parametrize("old", STATUSES)
async def test_staff_transitions(client, shop, old):
    ws, _leaf, customer = shop
    ticket = await raise_ticket(client, customer)
    resolved_at = datetime.now(UTC) if old == "resolved" else None
    for new in STATUSES:
        await set_status(ws.tenant_id, ticket["id"], old, resolved_at)
        resp = await client.post(
            f"/api/v1/tickets/{ticket['id']}/transition",
            json=await resolution_body(client, ws, new),
            headers=ws.headers,
        )
        who = TRANSITIONS.get((old, new))
        if who is None:
            assert resp.status_code == 409, (old, new)
            assert resp.json()["error"]["code"] == "invalid_transition"
        elif "user" in who:
            assert resp.status_code == 200, (old, new, resp.text)
            assert resp.json()["status"] == new
        else:
            assert resp.status_code == 403, (old, new)


@pytest.mark.parametrize("old", STATUSES)
async def test_customer_transitions(client, shop, old):
    ws, _leaf, customer = shop
    ticket = await raise_ticket(client, customer)
    resolved_at = datetime.now(UTC) if old == "resolved" else None
    for new in STATUSES:
        await set_status(ws.tenant_id, ticket["id"], old, resolved_at)
        move = {"to": new}
        if old == "resolved" and new == "in_progress":
            move["reason"] = "The issue is still happening."
        resp = await client.post(
            f"/api/v1/portal/tickets/{ticket['id']}/transition", json=move, headers=customer
        )
        allowed = "customer" in TRANSITIONS.get((old, new), set())
        if (
            old == "resolved"
            and resolved_at
            and datetime.now(UTC) - resolved_at > timedelta(days=7)
        ):
            allowed = allowed and new != "in_progress"
        assert resp.status_code == (
            200 if allowed else 409 if (old, new) not in TRANSITIONS else 403
        ), (
            old,
            new,
        )


async def test_reopen_only_within_seven_days(client, shop):
    ws, _leaf, customer = shop
    ticket = await raise_ticket(client, customer)
    await set_status(ws.tenant_id, ticket["id"], "resolved", datetime.now(UTC) - timedelta(days=8))
    detail = (await client.get(f"/api/v1/portal/tickets/{ticket['id']}", headers=customer)).json()
    assert detail["allowed_transitions"] == ["closed"]
    resp = await client.post(
        f"/api/v1/portal/tickets/{ticket['id']}/transition",
        json={"to": "in_progress", "reason": "Still broken"},
        headers=customer,
    )
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "reopen_window_passed"


async def test_full_lifecycle_with_emails(client, shop, outbox):
    ws, _leaf, customer = shop
    ticket = await raise_ticket(client, customer)
    url = f"/api/v1/tickets/{ticket['id']}"
    for to in ["in_progress", "waiting_on_customer"]:
        assert (
            await client.post(f"{url}/transition", json={"to": to}, headers=ws.headers)
        ).status_code == 200
    assert "waiting for your reply" in outbox[-1].body
    # The customer's reply moves it back to in progress.
    resp = await client.post(
        f"/api/v1/portal/tickets/{ticket['id']}/comments",
        json={"body_md": "Here's the order number"},
        headers=customer,
    )
    assert resp.status_code == 201
    detail = (await client.get(url, headers=ws.headers)).json()
    assert detail["status"] == "in_progress"
    assert (
        await client.post(
            f"{url}/transition",
            json=await resolution_body(client, ws, "resolved"),
            headers=ws.headers,
        )
    ).status_code == 200
    assert any(email.subject.endswith("is resolved") for email in outbox)
    assert any(email.subject.startswith("How did we do") for email in outbox)
    resp = await client.post(
        f"/api/v1/portal/tickets/{ticket['id']}/transition",
        json={"to": "in_progress", "reason": "The repair did not resolve the issue."},
        headers=customer,
    )
    assert resp.status_code == 200
    assert outbox[-1].subject.endswith("is open again")
    detail = (await client.get(url, headers=ws.headers)).json()
    timers = {t["kind"]: t for t in detail["sla_timers"]}
    assert timers["resolution"]["met_at"] is None
    statuses = [(e["from_value"], e["to_value"]) for e in detail["events"] if e["type"] == "status"]
    assert statuses == [
        ("submitted", "with_team"),
        ("with_team", "in_progress"),
        ("in_progress", "waiting_on_customer"),
        ("waiting_on_customer", "in_progress"),
        ("in_progress", "resolved"),
        ("resolved", "in_progress"),
    ]


async def test_customer_csat_email_link_and_notification_preferences(client, shop, outbox):
    ws, _leaf, customer = shop
    ticket = await raise_ticket(client, customer)
    url = f"/api/v1/tickets/{ticket['id']}/transition"
    for target in ("in_progress", "resolved"):
        response = await client.post(
            url, json=await resolution_body(client, ws, target), headers=ws.headers
        )
        assert response.status_code == 200, response.text
    rating_email = next(email for email in outbox if email.subject.startswith("How did we do"))
    token = rating_email.body.split("csat=")[1].split()[0]
    rated = await client.post(
        f"/api/v1/portal/tickets/csat/{token}", json={"score": 4, "comment": "Great help."}
    )
    assert rated.status_code == 200, rated.text
    assert rated.json()["score"] == 4
    # The signed link can edit its rating but cannot rate a different ticket.
    edited = await client.post(f"/api/v1/portal/tickets/csat/{token}", json={"score": 5})
    assert edited.status_code == 200
    assert edited.json()["score"] == 5
    assert (
        await client.post("/api/v1/portal/tickets/csat/not-a-token", json={"score": 2})
    ).status_code == 400

    prefs_url = "/api/v1/portal/tickets/notification-preferences"
    assert (await client.get(prefs_url, headers=customer)).json() == {
        "ticket_updates": True,
        "csat_requests": True,
    }
    saved = await client.put(
        prefs_url,
        json={"ticket_updates": False, "csat_requests": False},
        headers=customer,
    )
    assert saved.status_code == 200
    assert saved.json() == {"ticket_updates": False, "csat_requests": False}


async def test_auto_close_after_seven_days(client, shop):
    ws, _leaf, customer = shop
    old = await raise_ticket(client, customer)
    fresh = await raise_ticket(client, customer)
    await set_status(ws.tenant_id, old["id"], "resolved", datetime.now(UTC) - timedelta(days=8))
    await set_status(ws.tenant_id, fresh["id"], "resolved", datetime.now(UTC))
    async with get_sessionmaker()() as db:
        await bind_tenant(db, ws.tenant_id)
        assert await ticket_service.close_stale_resolved(db) == 1
        await db.commit()
    detail = (await client.get(f"/api/v1/tickets/{old['id']}", headers=ws.headers)).json()
    assert detail["status"] == "closed"
    assert detail["events"][-1]["actor_type"] == "system"
    detail = (await client.get(f"/api/v1/tickets/{fresh['id']}", headers=ws.headers)).json()
    assert detail["status"] == "resolved"


# --- Comments, assignment, routing changes ---------------------------------------------


async def test_first_reply_and_internal_notes(client, shop, outbox):
    ws, _leaf, customer = shop
    ticket = await raise_ticket(client, customer)
    url = f"/api/v1/tickets/{ticket['id']}/comments"
    sent = len(outbox)
    resp = await client.post(
        url, json={"body_md": "Checking logs", "is_internal": True}, headers=ws.headers
    )
    assert resp.status_code == 201
    assert len(outbox) == sent  # no email for internal notes
    resp = await client.post(url, json={"body_md": "We're on it"}, headers=ws.headers)
    assert resp.status_code == 201
    assert resp.json()["author_name"] == "Olive Owner"
    assert outbox[-1].subject.startswith("New reply on")
    await client.post(url, json={"body_md": "Second reply"}, headers=ws.headers)
    assert outbox[-1].subject.startswith("New reply on")  # unchanged: only the first reply
    assert len(outbox) == sent + 1

    staff = (await client.get(f"/api/v1/tickets/{ticket['id']}", headers=ws.headers)).json()
    assert staff["first_responded_at"] is not None
    assert len(staff["comments"]) == 3
    timers = {t["kind"]: t for t in staff["sla_timers"]}
    assert timers["first_response"]["met_at"] is not None
    mine = (await client.get(f"/api/v1/portal/tickets/{ticket['id']}", headers=customer)).json()
    assert [c["body_md"] for c in mine["comments"]] == ["We're on it", "Second reply"]


async def test_customers_cannot_write_internal_notes(client, shop):
    _ws, _leaf, customer = shop
    ticket = await raise_ticket(client, customer)
    resp = await client.post(
        f"/api/v1/portal/tickets/{ticket['id']}/comments",
        json={"body_md": "sneaky", "is_internal": True},
        headers=customer,
    )
    assert resp.status_code == 201
    assert resp.json()["is_internal"] is False


async def test_no_comments_on_closed_tickets(client, shop):
    ws, _leaf, customer = shop
    ticket = await raise_ticket(client, customer)
    await set_status(ws.tenant_id, ticket["id"], "closed")
    resp = await client.post(
        f"/api/v1/portal/tickets/{ticket['id']}/comments", json={"body_md": "hi"}, headers=customer
    )
    assert resp.status_code == 409


async def test_assign_and_change_department_and_priority(client, shop, outbox):
    ws, leaf, customer = shop
    ticket = await raise_ticket(client, customer)
    url = f"/api/v1/tickets/{ticket['id']}"
    agent = await add_member(client, ws, "agent", outbox)
    resp = await client.post(
        f"{url}/assign", json={"assignee_id": str(agent.id)}, headers=ws.headers
    )
    assert resp.status_code == 200
    assert resp.json()["assignee"]["id"] == str(agent.id)
    resp = await client.post(
        f"{url}/assign", json={"assignee_id": str(uuid.uuid4())}, headers=ws.headers
    )
    assert resp.status_code == 400
    resp = await client.patch(
        url,
        json={
            "department_id": leaf["default_department_id"],
            "priority": "P1",
            "reason": "Correct owning team",
        },
        headers=ws.headers,
    )
    assert resp.status_code == 200, resp.text
    detail = resp.json()
    assert detail["routed_by"] == "human"
    assert detail["priority"] == "P1"
    assert [e["type"] for e in detail["events"]][-3:] == ["assigned", "routed", "priority"]
    assert (await client.patch(url, json={}, headers=ws.headers)).status_code == 400
    resp = await client.patch(url, json={"department_id": str(uuid.uuid4())}, headers=ws.headers)
    assert resp.status_code == 400
    resp = await client.patch(url, json={"priority": "P9"}, headers=ws.headers)
    assert resp.status_code == 422


# --- Attachments ----------------------------------------------------------------------


async def test_attachments_on_create_and_download(client, shop):
    ws, _leaf, customer = shop
    ref = await presign_and_put(client, "/api/v1/portal/tickets/attachments/presign", customer)
    ticket = await raise_ticket(client, customer, attachments=[ref])
    assert [a["original_name"] for a in ticket["attachments"]] == ["photo.png"]
    attachment_id = ticket["attachments"][0]["id"]
    resp = await client.get(
        f"/api/v1/portal/tickets/{ticket['id']}/attachments/{attachment_id}/download",
        headers=customer,
    )
    assert resp.status_code == 200
    assert ref["file_key"] in resp.json()["url"]
    resp = await client.get(
        f"/api/v1/tickets/{ticket['id']}/attachments/{attachment_id}/download", headers=ws.headers
    )
    assert resp.status_code == 200

    # Another customer, or another tenant, gets 404.
    other = await customer_headers(client, ws, "nosy@x.test")
    resp = await client.get(
        f"/api/v1/portal/tickets/{ticket['id']}/attachments/{attachment_id}/download", headers=other
    )
    assert resp.status_code == 404
    other_ws = await signup(client)
    resp = await client.get(
        f"/api/v1/tickets/{ticket['id']}/attachments/{attachment_id}/download",
        headers=other_ws.headers,
    )
    assert resp.status_code == 404


async def test_attachment_validation(client, shop):
    _ws, _leaf, customer = shop
    presign = "/api/v1/portal/tickets/attachments/presign"
    resp = await client.post(
        presign, json={"filename": "run.exe", "size_bytes": 10}, headers=customer
    )
    assert resp.json()["error"]["code"] == "unsupported_file"
    resp = await client.post(
        presign, json={"filename": "big.pdf", "size_bytes": 11 * 1024 * 1024}, headers=customer
    )
    assert resp.json()["error"]["code"] == "file_too_large"
    # A key from another tenant's prefix is refused.
    foreign = {"file_key": f"tenants/{uuid.uuid4()}/attachments/x/a.png", "original_name": "a.png"}
    resp = await client.post(
        "/api/v1/portal/tickets",
        json={"subject": "Help me", "description": DESCRIPTION, "attachments": [foreign]},
        headers=customer,
    )
    assert resp.json()["error"]["code"] == "invalid_file_key"
    # Registered but never uploaded.
    resp = await client.post(
        presign, json={"filename": "a.png", "size_bytes": 10}, headers=customer
    )
    missing = {"file_key": resp.json()["file_key"], "original_name": "a.png"}
    resp = await client.post(
        "/api/v1/portal/tickets",
        json={"subject": "Help me", "description": DESCRIPTION, "attachments": [missing]},
        headers=customer,
    )
    assert resp.json()["error"]["code"] == "upload_missing"
    six = [missing] * 6
    resp = await client.post(
        "/api/v1/portal/tickets",
        json={"subject": "Help me", "description": DESCRIPTION, "attachments": six},
        headers=customer,
    )
    assert resp.status_code == 422


async def test_internal_note_attachments_are_hidden_from_customers(client, shop):
    ws, _leaf, customer = shop
    ticket = await raise_ticket(client, customer)
    ref = await presign_and_put(
        client, "/api/v1/tickets/attachments/presign", ws.headers, "log.pdf"
    )
    resp = await client.post(
        f"/api/v1/tickets/{ticket['id']}/comments",
        json={"body_md": "Internal log", "is_internal": True, "attachments": [ref]},
        headers=ws.headers,
    )
    assert resp.status_code == 201
    staff = (await client.get(f"/api/v1/tickets/{ticket['id']}", headers=ws.headers)).json()
    attachment_id = staff["attachments"][0]["id"]
    mine = (await client.get(f"/api/v1/portal/tickets/{ticket['id']}", headers=customer)).json()
    assert mine["attachments"] == []
    resp = await client.get(
        f"/api/v1/portal/tickets/{ticket['id']}/attachments/{attachment_id}/download",
        headers=customer,
    )
    assert resp.status_code == 404


async def test_staff_register_attachments(client, shop):
    ws, _leaf, customer = shop
    ticket = await raise_ticket(client, customer)
    ref = await presign_and_put(client, "/api/v1/tickets/attachments/presign", ws.headers)
    resp = await client.post(
        f"/api/v1/tickets/{ticket['id']}/attachments",
        json={"attachments": [ref]},
        headers=ws.headers,
    )
    assert resp.status_code == 201
    resp = await client.post(
        f"/api/v1/tickets/{ticket['id']}/attachments",
        json={"attachments": [ref]},
        headers=ws.headers,
    )
    assert resp.json()["error"]["code"] == "file_already_attached"


# --- Lists ----------------------------------------------------------------------------


async def test_staff_list_filters_search_and_cursor(client, shop):
    ws, leaf, customer = shop
    created = [await raise_ticket(client, customer, subject=f"Ticket number {i}") for i in range(5)]
    await raise_ticket(client, customer, subject="Refund question", issue_node_id=leaf["id"])

    page1 = (await client.get("/api/v1/tickets?limit=4", headers=ws.headers)).json()
    assert len(page1["items"]) == 4
    page2 = (
        await client.get(
            f"/api/v1/tickets?limit=4&cursor={page1['next_cursor']}", headers=ws.headers
        )
    ).json()
    assert len(page2["items"]) == 2
    assert page2["next_cursor"] is None
    all_ids = [t["id"] for t in page1["items"] + page2["items"]]
    assert len(set(all_ids)) == 6

    found = (await client.get("/api/v1/tickets?q=refund", headers=ws.headers)).json()
    assert [t["subject"] for t in found["items"]] == ["Refund question"]
    by_id = (
        await client.get(
            f"/api/v1/tickets?q={created[0]['display_id'].lower()}", headers=ws.headers
        )
    ).json()
    assert [t["id"] for t in by_id["items"]] == [created[0]["id"]]
    dept = (
        await client.get(
            f"/api/v1/tickets?department_id={leaf['default_department_id']}", headers=ws.headers
        )
    ).json()
    assert [t["subject"] for t in dept["items"]] == ["Refund question"]
    await set_status(ws.tenant_id, created[0]["id"], "in_progress")
    in_progress = (
        await client.get("/api/v1/tickets?status=in_progress", headers=ws.headers)
    ).json()
    assert [t["id"] for t in in_progress["items"]] == [created[0]["id"]]
    unassigned = (await client.get("/api/v1/tickets?unassigned=true", headers=ws.headers)).json()
    assert len(unassigned["items"]) == 6
    future = (datetime.now(UTC) + timedelta(days=1)).isoformat().replace("+00:00", "Z")
    resp = await client.get("/api/v1/tickets", params={"created_from": future}, headers=ws.headers)
    assert resp.json()["items"] == []
    assert (await client.get("/api/v1/tickets?status=nope", headers=ws.headers)).status_code == 422


# --- Outbox ---------------------------------------------------------------------------


async def test_outbox_retries_then_gives_up(client, shop, monkeypatch):
    ws, _leaf, customer = shop

    async def boom(self, email):
        raise RuntimeError("smtp down")

    from app.core.email import MemoryEmailBackend

    monkeypatch.setattr(MemoryEmailBackend, "send", boom)
    await raise_ticket(client, customer)  # first attempt fails inside the request
    for _ in range(5):
        await asyncio.to_thread(deliver_outbox, str(ws.tenant_id))
    async with get_sessionmaker()() as db:
        await bind_tenant(db, ws.tenant_id)
        row = (await db.execute(select(NotificationOutbox))).scalars().one()
    assert row.status == "failed"
    assert row.attempts == 5
    assert row.last_error == "smtp down"


async def test_outbox_sends_once(client, shop, outbox):
    ws, _leaf, customer = shop
    await raise_ticket(client, customer)
    sent = len(outbox)
    assert await asyncio.to_thread(deliver_outbox, str(ws.tenant_id)) == 0
    assert len(outbox) == sent
