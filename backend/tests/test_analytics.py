import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from app.core.db import get_sessionmaker
from app.core.tenancy import bind_tenant
from app.jobs.analytics import refresh_analytics, refresh_rollups
from app.models import KpiAlert, NotificationOutbox, Ticket, User
from app.services.analytics import (
    bucket_key,
    metric_values,
    next_bucket,
    percent_change,
    percentile,
)
from tests.helpers import add_member
from tests.test_help_centre import template_tenant
from tests.test_tickets import DESCRIPTION, raise_ticket
from tests.tree_helpers import customer_headers


def test_rollup_kpi_formulas_match_raw_fact_counts():
    row = SimpleNamespace(
        ticket_created=10,
        backlog_delta=3,
        first_reply_met=7,
        first_reply_breached=3,
        resolution_met=5,
        resolution_breached=5,
        resolved_count=8,
        reopened=2,
        csat_sum=32,
        csat_count=8,
        chat_sessions=20,
        chat_self_solved=6,
        chat_abandoned=4,
        model_routed=10,
        rerouted=2,
        triage=1,
        assigned=9,
        first_reply_histogram={"5": 2, "10": 5, "20": 3},
        resolution_histogram={"60": 4, "120": 4},
    )
    values = metric_values([row], active_agents=5)
    assert values == {
        "tickets_created": 10,
        "backlog": 3,
        "first_reply_median": 10.0,
        "first_reply_p90": 20.0,
        "resolution_median": 60.0,
        "resolution_p90": 120.0,
        "first_reply_sla_met": 70.0,
        "resolution_sla_met": 50.0,
        "sla_breaches": 8,
        "reopened": 25.0,
        "csat_average": 4.0,
        "csat_response_rate": 100.0,
        "chat_deflection_rate": 30.0,
        "chats_abandoned": 20.0,
        "ai_routing_accuracy": 80.0,
        "triage_rate": 10.0,
        "tickets_per_agent": 2.0,
    }


@pytest.mark.parametrize(("fraction", "expected"), [(0.5, 10.0), (0.9, 20.0), (0, 5.0), (1, 20.0)])
def test_histogram_percentile_boundaries(fraction, expected):
    from collections import Counter

    assert percentile(Counter({5: 2, 10: 5, 20: 3}), fraction) == expected


def test_analytics_time_helpers_normalize_utc_and_zero_previous_is_undefined():
    stamp = datetime(2026, 1, 2, 3, 4, tzinfo=UTC)
    assert bucket_key(stamp, "hour") == datetime(2026, 1, 2, 3, tzinfo=UTC)
    assert bucket_key(stamp, "day") == datetime(2026, 1, 2, tzinfo=UTC)
    assert percent_change(12, 10) == 20
    assert percent_change(1, 0) is None


def test_daily_rollups_use_tenant_timezone_and_step_across_dst():
    ist_ticket = datetime(2026, 1, 1, 20, tzinfo=UTC)
    assert bucket_key(ist_ticket, "day", "Asia/Kolkata") == datetime(2026, 1, 1, 18, 30, tzinfo=UTC)
    new_york_start = datetime(2026, 3, 8, 5, tzinfo=UTC)
    assert next_bucket(new_york_start, "day", "America/New_York") == datetime(
        2026, 3, 9, 4, tzinfo=UTC
    )


@pytest.fixture
async def analytics_ticket(client, outbox):
    workspace, version = await template_tenant(client)
    leaf = next(
        node for node in version["nodes"] if node["depth"] == 3 and node["default_department_id"]
    )
    customer = await customer_headers(client, workspace, "analytics-customer@example.test")
    ticket = await raise_ticket(
        client,
        customer,
        issue_node_id=leaf["id"],
        subject="Analytics fact ticket",
        description=DESCRIPTION,
    )
    return workspace, ticket


async def test_rollup_api_matches_ticket_sql_and_enforces_auth(client, analytics_ticket):
    workspace, ticket = analytics_ticket
    assert (await client.get("/api/v1/analytics/kpis")).status_code == 401

    refreshed = refresh_rollups(str(workspace.tenant_id))
    assert refreshed["daily_rows"] > 0
    start = datetime.fromisoformat(ticket["created_at"].replace("Z", "+00:00")) - timedelta(days=1)
    end = datetime.now(UTC) + timedelta(minutes=1)
    response = await client.get(
        "/api/v1/analytics/kpis",
        params={"from": start.isoformat(), "to": end.isoformat()},
        headers=workspace.headers,
    )
    assert response.status_code == 200, response.text
    actual = {item["code"]: item["value"] for item in response.json()["items"]}
    async with get_sessionmaker()() as db:
        await bind_tenant(db, workspace.tenant_id)
        expected = await db.scalar(
            select(func.count(Ticket.id)).where(Ticket.created_at >= start, Ticket.created_at < end)
        )
    assert actual["tickets_created"] == expected == 1
    assert actual["backlog"] == 1


async def test_agent_analytics_is_limited_to_assigned_department(client, analytics_ticket, outbox):
    workspace, _ticket = analytics_ticket
    agent = await add_member(client, workspace, "agent", outbox)
    departments = (await client.get("/api/v1/departments", headers=workspace.headers)).json()[
        "items"
    ]
    async with get_sessionmaker()() as db:
        await bind_tenant(db, workspace.tenant_id)
        member = await db.get(User, agent.id)
        member.department_id = uuid.UUID(departments[0]["id"])
        await db.commit()
    other_id = next(row["id"] for row in departments if row["id"] != departments[0]["id"])
    denied = await client.get(
        "/api/v1/analytics/kpis", params={"department_id": other_id}, headers=agent.headers
    )
    assert denied.status_code == 403
    allowed = await client.get("/api/v1/analytics/kpis", headers=agent.headers)
    assert allowed.status_code == 200, allowed.text


async def test_alert_rule_refresh_is_idempotent_and_queues_email(client, analytics_ticket, outbox):
    workspace, _ticket = analytics_ticket
    created = await client.post(
        "/api/v1/analytics/alert-rules",
        headers=workspace.headers,
        json={
            "name": "Low ticket volume",
            "kpi_code": "tickets_created",
            "condition": {"operator": "below", "value": 2, "days": 1},
            "channels": ["email"],
            "recipients": ["manager@example.test"],
        },
    )
    assert created.status_code == 201, created.text
    refresh_analytics(str(workspace.tenant_id))
    first = await client.get("/api/v1/analytics/alerts", headers=workspace.headers)
    assert first.status_code == 200
    assert len(first.json()) == 1
    refresh_analytics(str(workspace.tenant_id))
    second = await client.get("/api/v1/analytics/alerts", headers=workspace.headers)
    assert len(second.json()) == 1
    async with get_sessionmaker()() as db:
        await bind_tenant(db, workspace.tenant_id)
        alert_count = await db.scalar(select(func.count(KpiAlert.id)))
        outbox_count = await db.scalar(
            select(func.count(NotificationOutbox.id)).where(
                NotificationOutbox.template == "kpi_alert"
            )
        )
    assert alert_count == 1
    assert outbox_count == 1
