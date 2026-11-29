import csv
import io
import time
import uuid

import pytest

from app.core.storage import get_object_store
from app.seed import tunewave
from tests.helpers import add_member, signup, upload_file

CSV = (
    b"Ticket ID,Subject,Description,Team,Priority,Created,Resolved,Channel\n"
    b"T-1,Charged twice,I was charged twice,Billing,P1,2024-01-01 10:00,2024-01-01 12:00,email\n"
    b"T-2,Charged twice,I was charged twice,Billing,P1,2024-01-01 10:00,,email\n"
    b"T-3,Empty,,Billing,P2,2024-01-02 10:00,,chat\n"
    b"T-4,Bad date,Playback stops,Playback,P3,not a date,,chat\n"
    b"T-5,Crash,App crashes,mobile,ASAP,2024-01-03 09:00,,in-app\n"
    b"T-6,Lyrics,Lyrics missing,Content,Low,2024-01-04 09:00,2024-01-05 09:00,email\n"
    b"T-7,Refund,Refund please,billing ,High,2024-01-05 09:00,,web\n"
)


async def import_csv(client, ws, data=CSV, name="tickets.csv"):
    upload = await upload_file(client, ws, name, data)
    assert upload["status"] == "needs_mapping", upload
    resp = await client.post(
        f"/api/v1/onboarding/uploads/{upload['id']}/mapping",
        json={"mapping": upload["profile"]["suggested_mapping"]},
        headers=ws.headers,
    )
    assert resp.status_code == 200, resp.text
    resp = await client.post(
        f"/api/v1/onboarding/uploads/{upload['id']}/import", headers=ws.headers
    )
    assert resp.status_code == 202, resp.text
    detail = await client.get(f"/api/v1/onboarding/uploads/{upload['id']}", headers=ws.headers)
    return detail.json()


async def state(client, ws):
    return (await client.get("/api/v1/onboarding/state", headers=ws.headers)).json()


async def complete(client, ws, step):
    return await client.patch(
        "/api/v1/onboarding/state", json={"complete_step": step}, headers=ws.headers
    )


# --- State --------------------------------------------------------------------------------


async def test_new_tenant_starts_at_upload_with_sla_defaults(client):
    ws = await signup(client)
    s = await state(client, ws)
    assert s["current_step"] == "upload"
    assert s["completed_steps"] == []
    assert s["summary"] == {"tickets_imported": 0, "departments": 0, "sla_policies": 4}
    sla = (await client.get("/api/v1/sla-policies", headers=ws.headers)).json()["items"]
    assert [(p["priority"], p["first_response_mins"], p["resolution_mins"]) for p in sla] == [
        ("P1", 60, 480),
        ("P2", 240, 1440),
        ("P3", 480, 4320),
        ("P4", 1440, 7200),
    ]
    hours = (await client.get("/api/v1/business-hours", headers=ws.headers)).json()
    assert hours["timezone"] == "Asia/Kolkata"
    assert hours["weekly_schedule"]["mon"] == [{"start": "09:00", "end": "18:00"}]
    assert hours["weekly_schedule"]["sun"] == []


async def test_steps_cannot_be_completed_early_or_skipped(client):
    ws = await signup(client)
    resp = await complete(client, ws, "upload")
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "step_incomplete"
    resp = await client.patch(
        "/api/v1/onboarding/state", json={"current_step": "sla"}, headers=ws.headers
    )
    assert resp.json()["error"]["code"] == "step_locked"
    resp = await client.patch(
        "/api/v1/onboarding/state", json={"current_step": "done"}, headers=ws.headers
    )
    assert resp.json()["error"]["code"] == "step_incomplete"
    resp = await client.patch("/api/v1/onboarding/state", json={}, headers=ws.headers)
    assert resp.status_code == 422


# --- The full wizard ------------------------------------------------------------------------


async def test_full_wizard_with_csv(client):
    ws = await signup(client)
    upload = await upload_file(client, ws, "tickets.csv", CSV)
    profile = upload["profile"]
    assert upload["row_count"] == 7
    assert profile["delimiter"] == ","
    assert len(profile["sample_rows"]) == 7
    assert profile["columns"][1] == {
        "name": "Subject",
        "examples": ["Charged twice", "Empty", "Bad date"],
    }
    assert profile["suggested_mapping"]["Description"] == "text"
    assert (await complete(client, ws, "upload")).json()["current_step"] == "map"

    # Mapping must include ticket text and created time.
    resp = await client.post(
        f"/api/v1/onboarding/uploads/{upload['id']}/mapping",
        json={"mapping": {"Subject": "title"}},
        headers=ws.headers,
    )
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "invalid_mapping"
    resp = await client.post(
        f"/api/v1/onboarding/uploads/{upload['id']}/mapping",
        json={"mapping": {"Subject": "nonsense"}},
        headers=ws.headers,
    )
    assert resp.status_code == 422
    resp = await client.post(
        f"/api/v1/onboarding/uploads/{upload['id']}/mapping",
        json={"mapping": profile["suggested_mapping"]},
        headers=ws.headers,
    )
    assert resp.status_code == 200
    assert (await complete(client, ws, "map")).json()["current_step"] == "validate"
    assert (await complete(client, ws, "validate")).status_code == 400

    resp = await client.post(
        f"/api/v1/onboarding/uploads/{upload['id']}/import", headers=ws.headers
    )
    assert resp.json()["status"] == "validating"
    detail = (
        await client.get(f"/api/v1/onboarding/uploads/{upload['id']}", headers=ws.headers)
    ).json()
    assert detail["status"] == "ready"
    report = detail["validation_report"]
    assert report["rows_total"] == 7
    assert report["rows_imported"] == 4
    assert report["empty_text"] == 1
    assert report["unparseable_dates"] == 1
    assert report["duplicates"] == 1
    assert report["unknown_priority"] == {"count": 1, "values": {"ASAP": 1}}
    assert {d["value"]: d["count"] for d in report["departments"]} == {
        "Billing": 2,
        "mobile": 1,
        "Content": 1,
    }
    assert (await complete(client, ws, "validate")).json()["current_step"] == "departments"

    # Rejected rows download, all or by reason.
    resp = await client.get(
        f"/api/v1/onboarding/uploads/{upload['id']}/rejected.csv", headers=ws.headers
    )
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/csv")
    rows = list(csv.reader(io.StringIO(resp.text)))
    assert rows[0][:3] == ["row_number", "reason", "Ticket ID"]
    assert sorted(r[1] for r in rows[1:]) == ["duplicate", "empty_text", "unparseable_date"]
    resp = await client.get(
        f"/api/v1/onboarding/uploads/{upload['id']}/rejected.csv",
        params={"reason": "duplicate"},
        headers=ws.headers,
    )
    rows = list(csv.reader(io.StringIO(resp.text)))
    assert [r[2] for r in rows[1:]] == ["T-2"]

    # Departments: prefill from the import, then tidy up.
    assert (await complete(client, ws, "departments")).json()["error"]["code"] == "step_incomplete"
    resp = await client.post(
        "/api/v1/departments/prefill", json={"upload_id": upload["id"]}, headers=ws.headers
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["created"] == 3
    depts = {d["name"]: d for d in resp.json()["items"]}
    assert depts["Billing"]["ticket_count"] == 2
    assert depts["Billing"]["aliases"] == ["billing"]
    # Prefilled departments need descriptions before the step completes.
    resp = await complete(client, ws, "departments")
    assert set(resp.json()["error"]["details"]["departments"]) == {"Billing", "mobile", "Content"}

    resp = await client.patch(
        f"/api/v1/departments/{depts['mobile']['id']}",
        json={"name": "Mobile & Devices", "description": "Apps and devices."},
        headers=ws.headers,
    )
    assert resp.status_code == 200
    resp = await client.post(
        "/api/v1/departments",
        json={
            "name": "Playback Engineering",
            "description": "Playback problems.",
            "aliases": ["Playback"],
        },
        headers=ws.headers,
    )
    assert resp.status_code == 201
    playback = resp.json()
    resp = await client.post(
        "/api/v1/departments/merge",
        json={"source_id": depts["Content"]["id"], "target_id": playback["id"]},
        headers=ws.headers,
    )
    assert resp.status_code == 200
    merged = resp.json()
    assert sorted(merged["aliases"]) == ["content", "playback"]
    assert merged["ticket_count"] == 1  # the Content ticket; the Playback one was rejected
    await client.patch(
        f"/api/v1/departments/{depts['Billing']['id']}",
        json={"description": "Charges and refunds."},
        headers=ws.headers,
    )
    assert (await complete(client, ws, "departments")).json()["current_step"] == "sla"

    # SLA and business hours.
    policies = [
        {
            "priority": "P1",
            "first_response_mins": 30,
            "resolution_mins": 240,
            "business_hours_only": False,
        },
        {"priority": "P2", "first_response_mins": 240, "resolution_mins": 1440},
        {"priority": "P3", "first_response_mins": 480, "resolution_mins": 4320},
        {"priority": "P4", "first_response_mins": 1440, "resolution_mins": 7200},
    ]
    resp = await client.put("/api/v1/sla-policies", json={"items": policies}, headers=ws.headers)
    assert resp.status_code == 200
    assert resp.json()["items"][0]["first_response_mins"] == 30
    schedule = {
        d: [{"start": "10:00", "end": "19:00"}] for d in ("mon", "tue", "wed", "thu", "fri")
    }
    resp = await client.put(
        "/api/v1/business-hours",
        json={
            "timezone": "Europe/Lisbon",
            "weekly_schedule": schedule,
            "holidays": [{"date": "2026-12-25", "name": "Christmas"}],
        },
        headers=ws.headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["holidays"] == [{"date": "2026-12-25", "name": "Christmas"}]
    final = (await complete(client, ws, "sla")).json()
    assert final["current_step"] == "done"
    assert final["completed_steps"] == ["upload", "map", "validate", "departments", "sla"]
    assert final["summary"] == {"tickets_imported": 4, "departments": 3, "sla_policies": 4}

    # Every onboarding change is audited.
    audit = (
        await client.get("/api/v1/audit-log", params={"limit": 200}, headers=ws.headers)
    ).json()
    actions = {e["action"] for e in audit["items"]}
    assert {
        "onboarding.upload_registered",
        "onboarding.mapping_saved",
        "onboarding.import_started",
        "onboarding.import_completed",
        "onboarding.departments_prefilled",
        "onboarding.department_created",
        "onboarding.department_updated",
        "onboarding.departments_merged",
        "onboarding.sla_updated",
        "onboarding.business_hours_updated",
        "onboarding.state_changed",
    } <= actions


async def test_wizard_resumes_where_it_was_left(client):
    ws = await signup(client)
    upload = await upload_file(client, ws, "tickets.csv", CSV)
    await complete(client, ws, "upload")
    s = await state(client, ws)
    assert s["current_step"] == "map"
    assert s["active_upload_id"] == upload["id"]
    # Going back to a completed step and returning works.
    resp = await client.patch(
        "/api/v1/onboarding/state", json={"current_step": "upload"}, headers=ws.headers
    )
    assert resp.json()["current_step"] == "upload"
    resp = await client.patch(
        "/api/v1/onboarding/state", json={"current_step": "map"}, headers=ws.headers
    )
    assert resp.json()["current_step"] == "map"


async def test_reimport_is_idempotent_and_replaces_rows(client):
    ws = await signup(client)
    first = await import_csv(client, ws)
    again = await client.post(
        f"/api/v1/onboarding/uploads/{first['id']}/import", headers=ws.headers
    )
    assert again.status_code == 202
    s = await state(client, ws)
    assert s["summary"]["tickets_imported"] == 4
    # Changing the mapping and re-importing replaces the rows.
    mapping = dict(first["column_mapping"]) | {"Priority": "ignore"}
    await client.post(
        f"/api/v1/onboarding/uploads/{first['id']}/mapping",
        json={"mapping": mapping},
        headers=ws.headers,
    )
    await client.post(f"/api/v1/onboarding/uploads/{first['id']}/import", headers=ws.headers)
    detail = (
        await client.get(f"/api/v1/onboarding/uploads/{first['id']}", headers=ws.headers)
    ).json()
    assert detail["validation_report"]["unknown_priority"]["count"] == 0
    assert (await state(client, ws))["summary"]["tickets_imported"] == 4


async def test_existing_aliases_are_applied_on_import(client):
    ws = await signup(client)
    await client.post(
        "/api/v1/departments",
        json={"name": "Billing", "description": "Money.", "aliases": ["billing"]},
        headers=ws.headers,
    )
    await import_csv(client, ws)
    depts = (await client.get("/api/v1/departments", headers=ws.headers)).json()["items"]
    assert depts[0]["ticket_count"] == 2


async def test_xlsx_upload(client):
    from datetime import datetime

    from openpyxl import Workbook

    wb = Workbook()
    sheet = wb.active
    sheet.append(["Summary", "Details", "Opened"])
    sheet.append(["Crash", "App crashes on launch", datetime(2024, 2, 1, 8, 0)])
    sheet.append(["Refund", "Please refund", "02/03/2024 10:00"])
    buffer = io.BytesIO()
    wb.save(buffer)
    detail = await import_csv(client, ws := await signup(client), buffer.getvalue(), "tickets.xlsx")
    assert detail["status"] == "ready"
    assert detail["validation_report"]["rows_imported"] == 2
    assert ws


async def test_unreadable_file_fails_with_a_message(client):
    ws = await signup(client)
    upload = await upload_file(client, ws, "broken.xlsx", b"not a workbook")
    assert upload["status"] == "failed"
    assert "readable" in upload["validation_report"]["error"]
    upload = await upload_file(client, ws, "empty.csv", b"Subject,Body\n")
    assert upload["status"] == "failed"


async def test_presign_and_register_validation(client):
    ws = await signup(client)
    resp = await client.post(
        "/api/v1/onboarding/uploads/presign",
        json={"filename": "x.pdf", "size_bytes": 10},
        headers=ws.headers,
    )
    assert resp.status_code == 400
    resp = await client.post(
        "/api/v1/onboarding/uploads/presign",
        json={"filename": "x.csv", "size_bytes": 101 * 1024 * 1024},
        headers=ws.headers,
    )
    assert resp.json()["error"]["code"] == "file_too_large"
    resp = await client.post(
        "/api/v1/onboarding/uploads/presign",
        json={"filename": "x.csv", "size_bytes": 0},
        headers=ws.headers,
    )
    assert resp.status_code == 422
    resp = await client.post(
        "/api/v1/onboarding/uploads/presign",
        json={"filename": "../../etc/x.csv", "size_bytes": 5},
        headers=ws.headers,
    )
    key = resp.json()["file_key"]
    assert key.startswith(f"tenants/{ws.tenant_id}/uploads/")
    assert key.endswith("/x.csv")
    resp = await client.post(
        "/api/v1/onboarding/uploads",
        json={"file_key": key, "original_name": "x.csv"},
        headers=ws.headers,
    )
    assert resp.json()["error"]["code"] == "upload_missing"


async def test_cannot_register_another_tenants_file(client):
    a, b = await signup(client), await signup(client)
    resp = await client.post(
        "/api/v1/onboarding/uploads/presign",
        json={"filename": "x.csv", "size_bytes": 5},
        headers=b.headers,
    )
    key = resp.json()["file_key"]
    get_object_store().put(key, b"a,b\n1,2\n")
    resp = await client.post(
        "/api/v1/onboarding/uploads",
        json={"file_key": key, "original_name": "x.csv"},
        headers=a.headers,
    )
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "invalid_file_key"


async def test_mapping_and_import_preconditions(client):
    ws = await signup(client)
    resp = await client.post(
        f"/api/v1/onboarding/uploads/{uuid.uuid4()}/import", headers=ws.headers
    )
    assert resp.status_code == 404
    upload = await upload_file(client, ws, "t.csv", b"Body,Created\nhello,2024-01-01\n")
    # The profile job already saved the suggested mapping, so import can run.
    resp = await client.post(
        f"/api/v1/onboarding/uploads/{upload['id']}/import", headers=ws.headers
    )
    assert resp.status_code == 202
    resp = await client.get(
        f"/api/v1/onboarding/uploads/{upload['id']}/rejected.csv", headers=ws.headers
    )
    assert resp.status_code == 404  # nothing rejected
    listing = await client.get("/api/v1/onboarding/uploads", headers=ws.headers)
    assert [u["id"] for u in listing.json()["items"]] == [upload["id"]]


# --- Departments ----------------------------------------------------------------------------


async def test_department_crud_and_validation(client):
    ws = await signup(client)
    for body in (
        {"name": "", "description": "x"},
        {"name": "X", "description": ""},
        {"name": "X", "description": "x", "email_alias": "nope"},
    ):
        assert (
            await client.post("/api/v1/departments", json=body, headers=ws.headers)
        ).status_code == 422
    resp = await client.post(
        "/api/v1/departments",
        json={"name": "Billing", "description": "Money.", "email_alias": "billing@co.test"},
        headers=ws.headers,
    )
    dept = resp.json()
    resp = await client.post(
        "/api/v1/departments", json={"name": "Billing", "description": "Dup."}, headers=ws.headers
    )
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "name_taken"
    resp = await client.patch(
        f"/api/v1/departments/{dept['id']}", json={"is_active": False}, headers=ws.headers
    )
    assert resp.json()["is_active"] is False
    resp = await client.post(
        "/api/v1/departments/merge",
        json={"source_id": dept["id"], "target_id": dept["id"]},
        headers=ws.headers,
    )
    assert resp.json()["error"]["code"] == "same_department"
    assert (
        await client.delete(f"/api/v1/departments/{dept['id']}", headers=ws.headers)
    ).status_code == 204
    assert (
        await client.delete(f"/api/v1/departments/{dept['id']}", headers=ws.headers)
    ).status_code == 404
    assert (
        await client.patch(f"/api/v1/departments/{uuid.uuid4()}", json={}, headers=ws.headers)
    ).status_code == 404


async def test_deleting_a_department_unassigns_its_tickets(client):
    ws = await signup(client)
    upload = await import_csv(client, ws)
    resp = await client.post(
        "/api/v1/departments/prefill", json={"upload_id": upload["id"]}, headers=ws.headers
    )
    billing = next(d for d in resp.json()["items"] if d["name"] == "Billing")
    await client.delete(f"/api/v1/departments/{billing['id']}", headers=ws.headers)
    # Prefilling again recreates it, since its aliases went with it.
    resp = await client.post(
        "/api/v1/departments/prefill", json={"upload_id": upload["id"]}, headers=ws.headers
    )
    assert resp.json()["created"] == 1


async def test_prefill_needs_a_finished_import(client):
    ws = await signup(client)
    upload = await upload_file(client, ws, "t.csv", CSV)
    resp = await client.post(
        "/api/v1/departments/prefill", json={"upload_id": upload["id"]}, headers=ws.headers
    )
    assert resp.json()["error"]["code"] == "upload_not_ready"
    resp = await client.post(
        "/api/v1/departments/prefill", json={"upload_id": str(uuid.uuid4())}, headers=ws.headers
    )
    assert resp.status_code == 404


async def test_moving_an_alias_between_departments(client):
    ws = await signup(client)
    a = (
        await client.post(
            "/api/v1/departments",
            json={"name": "A", "description": "a", "aliases": ["x"]},
            headers=ws.headers,
        )
    ).json()
    b = (
        await client.post(
            "/api/v1/departments", json={"name": "B", "description": "b"}, headers=ws.headers
        )
    ).json()
    resp = await client.patch(
        f"/api/v1/departments/{b['id']}", json={"aliases": ["X "]}, headers=ws.headers
    )
    assert resp.json()["aliases"] == ["x"]
    depts = {
        d["name"]: d
        for d in (await client.get("/api/v1/departments", headers=ws.headers)).json()["items"]
    }
    assert depts["A"]["aliases"] == []
    assert a


# --- SLA and business hours -----------------------------------------------------------------


@pytest.mark.parametrize(
    "items",
    [
        [{"priority": "P1", "first_response_mins": 60, "resolution_mins": 30}],
        [
            {"priority": p, "first_response_mins": 60, "resolution_mins": 60}
            for p in ("P1", "P2", "P3", "P4")
        ],
        [{"priority": "P1", "first_response_mins": 10, "resolution_mins": 20}] * 4,
        [
            {"priority": p, "first_response_mins": 0, "resolution_mins": 20}
            for p in ("P1", "P2", "P3", "P4")
        ],
    ],
)
async def test_sla_validation(client, items):
    ws = await signup(client)
    resp = await client.put("/api/v1/sla-policies", json={"items": items}, headers=ws.headers)
    assert resp.status_code == 422


@pytest.mark.parametrize(
    "body",
    [
        {"timezone": "Mars/Olympus", "weekly_schedule": {}},
        {"timezone": "UTC", "weekly_schedule": {"mon": [{"start": "9am", "end": "18:00"}]}},
        {
            "timezone": "UTC",
            "weekly_schedule": {
                "mon": [{"start": "09:00", "end": "13:00"}, {"start": "12:00", "end": "18:00"}]
            },
        },
        {"timezone": "UTC", "weekly_schedule": {"funday": []}},
    ],
)
async def test_business_hours_validation(client, body):
    ws = await signup(client)
    assert (
        await client.put("/api/v1/business-hours", json=body, headers=ws.headers)
    ).status_code == 422


async def test_business_hours_accept_overnight_shift(client):
    ws = await signup(client)
    response = await client.put(
        "/api/v1/business-hours",
        json={"timezone": "UTC", "weekly_schedule": {"mon": [{"start": "22:00", "end": "06:00"}]}},
        headers=ws.headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["weekly_schedule"]["mon"] == [{"start": "22:00", "end": "06:00"}]


# --- Starter templates ----------------------------------------------------------------------


async def test_startup_path_with_template(client):
    ws = await signup(client)
    templates = (await client.get("/api/v1/starter-templates", headers=ws.headers)).json()["items"]
    assert {t["key"] for t in templates} == {"music_streaming", "ecommerce", "fintech", "saas"}
    assert all(d["description"] for t in templates for d in t["departments"])
    resp = await client.post("/api/v1/starter-templates/ecommerce/apply", headers=ws.headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["departments_created"] == 6
    assert body["state"]["current_step"] == "departments"
    assert body["state"]["used_starter_template"] is True
    assert body["state"]["starter_template_key"] == "ecommerce"
    assert (await complete(client, ws, "departments")).json()["current_step"] == "sla"
    assert (await complete(client, ws, "sla")).json()["current_step"] == "done"
    # Applying again doesn't duplicate departments.
    again = await client.post("/api/v1/starter-templates/ecommerce/apply", headers=ws.headers)
    assert again.json()["departments_created"] == 0
    assert (
        await client.post("/api/v1/starter-templates/nope/apply", headers=ws.headers)
    ).status_code == 404


# --- Permissions ----------------------------------------------------------------------------

WRITE_ENDPOINTS = [
    ("PATCH", "/api/v1/onboarding/state", {"complete_step": "upload"}),
    ("POST", "/api/v1/onboarding/uploads/presign", {"filename": "x.csv", "size_bytes": 5}),
    ("POST", "/api/v1/onboarding/uploads", {"file_key": "k", "original_name": "x.csv"}),
    ("POST", "/api/v1/onboarding/uploads/{id}/mapping", {"mapping": {}}),
    ("POST", "/api/v1/onboarding/uploads/{id}/import", None),
    ("POST", "/api/v1/departments", {"name": "X", "description": "x"}),
    ("PATCH", "/api/v1/departments/{id}", {"name": "Y"}),
    ("DELETE", "/api/v1/departments/{id}", None),
    ("POST", "/api/v1/departments/merge", {"source_id": "{id}", "target_id": "{id}"}),
    ("POST", "/api/v1/departments/prefill", {"upload_id": "{id}"}),
    ("PUT", "/api/v1/sla-policies", {"items": []}),
    ("PUT", "/api/v1/business-hours", {"weekly_schedule": {}}),
    ("POST", "/api/v1/starter-templates/saas/apply", None),
]
READ_ENDPOINTS = [
    "/api/v1/onboarding/state",
    "/api/v1/onboarding/uploads",
    "/api/v1/onboarding/uploads/{id}",
    "/api/v1/departments",
    "/api/v1/sla-policies",
    "/api/v1/business-hours",
    "/api/v1/starter-templates",
]


def _fill(value, ident):
    if isinstance(value, str):
        return value.replace("{id}", ident)
    if isinstance(value, dict):
        return {k: _fill(v, ident) for k, v in value.items()}
    return value


@pytest.mark.parametrize("role", ["agent", "viewer"])
async def test_agents_and_viewers_can_view_but_not_edit(client, outbox, role):
    ws = await signup(client)
    upload = await upload_file(client, ws, "t.csv", CSV)
    member = await add_member(client, ws, role, outbox)
    for path in READ_ENDPOINTS:
        resp = await client.get(_fill(path, upload["id"]), headers=member.headers)
        assert resp.status_code == 200, (path, resp.text)
    for method, path, body in WRITE_ENDPOINTS:
        resp = await client.request(
            method,
            _fill(path, upload["id"]),
            json=_fill(body, upload["id"]),
            headers=member.headers,
        )
        assert resp.status_code == 403, (method, path, resp.text)
        assert resp.json()["error"]["details"] == {"permission": "onboarding:write"}


async def test_onboarding_endpoints_require_auth(client):
    ident = str(uuid.uuid4())
    for path in READ_ENDPOINTS:
        assert (await client.get(_fill(path, ident))).status_code == 401, path
    for method, path, body in WRITE_ENDPOINTS:
        resp = await client.request(method, _fill(path, ident), json=_fill(body, ident))
        assert resp.status_code == 401, path
    assert (await client.get(f"/api/v1/onboarding/uploads/{ident}/rejected.csv")).status_code == 401


# --- Performance ----------------------------------------------------------------------------


async def test_importing_18000_rows_is_fast(client, tmp_path):
    ws = await signup(client)
    data = tunewave.generate(tmp_path / "tunewave.csv").read_bytes()
    started = time.monotonic()
    detail = await import_csv(client, ws, data)
    elapsed = time.monotonic() - started
    report = detail["validation_report"]
    assert detail["status"] == "ready"
    assert report["rows_total"] == 18_000
    assert 17_000 < report["rows_imported"] < 18_000
    assert report["empty_text"] > 0
    assert report["unparseable_dates"] > 0
    assert report["duplicates"] > 0
    assert report["unknown_priority"]["values"].get("ASAP", 0) > 0
    assert elapsed < 120, f"import took {elapsed:.1f}s"


# --- Review fixes ---------------------------------------------------------------------------


async def test_departments_match_unicode_and_long_values(client):
    """Alias keys and ticket keys come from the same Python normaliser (ß, NBSP), and
    values longer than a department name still map."""
    ws = await signup(client)
    long_value = "Escalations " + "x" * 110
    data = (
        "Body,Created,Team\n"
        "a,2024-01-01,Kundendienst Straße\n"
        "b,2024-01-02,Billing\u00a0Team\n"
        f"c,2024-01-03,{long_value}\n"
        "d,2024-01-04,KUNDENDIENST STRASSE\n"
    ).encode()
    upload = await import_csv(client, ws, data)
    resp = await client.post(
        "/api/v1/departments/prefill", json={"upload_id": upload["id"]}, headers=ws.headers
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["created"] == 3
    counts = {d["name"]: d["ticket_count"] for d in resp.json()["items"]}
    assert counts["Kundendienst Straße"] == 2
    assert counts["Billing Team"] == 1
    assert counts[long_value[:80].strip()] == 1
    assert (await state(client, ws))["summary"]["tickets_imported"] == 4


async def test_failed_enqueue_marks_upload_failed_and_can_retry(client, monkeypatch):
    import app.worker
    from app.core.config import get_settings

    ws = await signup(client)
    upload = await upload_file(client, ws, "tickets.csv", CSV)

    class DownQueue:
        def enqueue(self, *args, **kwargs):
            raise ConnectionError("redis down")

    monkeypatch.setattr(get_settings(), "jobs_async", True)
    monkeypatch.setattr(app.worker, "get_queue", lambda: DownQueue())
    resp = await client.post(
        f"/api/v1/onboarding/uploads/{upload['id']}/import", headers=ws.headers
    )
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "jobs_unavailable"
    detail = (
        await client.get(f"/api/v1/onboarding/uploads/{upload['id']}", headers=ws.headers)
    ).json()
    assert detail["status"] == "failed"
    assert "unavailable" in detail["validation_report"]["error"]

    monkeypatch.setattr(get_settings(), "jobs_async", False)
    resp = await client.post(
        f"/api/v1/onboarding/uploads/{upload['id']}/import", headers=ws.headers
    )
    assert resp.status_code == 202
    detail = (
        await client.get(f"/api/v1/onboarding/uploads/{upload['id']}", headers=ws.headers)
    ).json()
    assert detail["status"] == "ready"


async def _force_validating(ws, upload_id, minutes_ago):
    from sqlalchemy import text

    from app.core.db import get_sessionmaker
    from app.core.tenancy import bind_tenant

    async with get_sessionmaker()() as db:
        await bind_tenant(db, ws.tenant_id)
        await db.execute(
            text(
                "UPDATE dataset_upload SET status = 'validating', "
                "updated_at = now() - make_interval(mins => :m) WHERE id = :id"
            ),
            {"m": minutes_ago, "id": upload_id},
        )
        await db.commit()


async def test_abandoned_import_can_be_restarted(client):
    ws = await signup(client)
    upload = await upload_file(client, ws, "tickets.csv", CSV)
    await _force_validating(ws, upload["id"], minutes_ago=1)
    resp = await client.post(
        f"/api/v1/onboarding/uploads/{upload['id']}/import", headers=ws.headers
    )
    assert resp.json()["error"]["code"] == "import_running"
    # Older than the job timeout: the job is gone, so a new import may start.
    await _force_validating(ws, upload["id"], minutes_ago=30)
    resp = await client.post(
        f"/api/v1/onboarding/uploads/{upload['id']}/import", headers=ws.headers
    )
    assert resp.status_code == 202
    detail = (
        await client.get(f"/api/v1/onboarding/uploads/{upload['id']}", headers=ws.headers)
    ).json()
    assert detail["status"] == "ready"


async def test_error_after_inserting_rows_marks_upload_failed(client, monkeypatch):
    import app.jobs.onboarding as jobs_module

    def broken_backfill(db, tenant_id):
        raise RuntimeError("database hiccup")

    monkeypatch.setattr(jobs_module, "backfill_sync", broken_backfill)
    ws = await signup(client)
    detail = await import_csv(client, ws)
    assert detail["status"] == "failed"
    assert "stopped unexpectedly" in detail["validation_report"]["error"]
    assert (await state(client, ws))["summary"]["tickets_imported"] == 0  # rolled back


@pytest.mark.parametrize("field", ["name", "description", "is_active", "aliases"])
async def test_department_patch_rejects_null_for_required_fields(client, field):
    ws = await signup(client)
    dept = (
        await client.post(
            "/api/v1/departments",
            json={"name": "Billing", "description": "Money."},
            headers=ws.headers,
        )
    ).json()
    resp = await client.patch(
        f"/api/v1/departments/{dept['id']}", json={field: None}, headers=ws.headers
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["error"]["code"] == "validation_error"


async def test_department_patch_can_clear_email_alias(client):
    ws = await signup(client)
    dept = (
        await client.post(
            "/api/v1/departments",
            json={"name": "Billing", "description": "Money.", "email_alias": "b@co.test"},
            headers=ws.headers,
        )
    ).json()
    resp = await client.patch(
        f"/api/v1/departments/{dept['id']}", json={"email_alias": None}, headers=ws.headers
    )
    assert resp.status_code == 200
    assert resp.json()["email_alias"] is None


async def test_template_reactivates_matching_inactive_departments(client):
    ws = await signup(client)
    dept = (
        await client.post(
            "/api/v1/departments",
            json={"name": "billing & plans", "description": "Our own wording."},
            headers=ws.headers,
        )
    ).json()
    await client.patch(
        f"/api/v1/departments/{dept['id']}", json={"is_active": False}, headers=ws.headers
    )
    resp = await client.post("/api/v1/starter-templates/saas/apply", headers=ws.headers)
    assert resp.status_code == 200
    assert resp.json()["departments_created"] == 4  # five in the template, one existed
    depts = {
        d["name"]: d
        for d in (await client.get("/api/v1/departments", headers=ws.headers)).json()["items"]
    }
    assert depts["billing & plans"]["is_active"] is True
    assert depts["billing & plans"]["description"] == "Our own wording."  # kept
    assert (await complete(client, ws, "departments")).json()["current_step"] == "sla"


async def test_template_with_only_inactive_matches_can_still_finish(client):
    ws = await signup(client)
    ids = []
    for item in (await client.get("/api/v1/starter-templates", headers=ws.headers)).json()["items"]:
        if item["key"] == "fintech":
            for d in item["departments"]:
                created = await client.post(
                    "/api/v1/departments",
                    json={"name": d["name"], "description": d["description"]},
                    headers=ws.headers,
                )
                ids.append(created.json()["id"])
    for ident in ids:
        await client.patch(
            f"/api/v1/departments/{ident}", json={"is_active": False}, headers=ws.headers
        )
    resp = await client.post("/api/v1/starter-templates/fintech/apply", headers=ws.headers)
    assert resp.json()["departments_created"] == 0
    assert resp.json()["state"]["summary"]["departments"] == len(ids)
    assert (await complete(client, ws, "departments")).status_code == 200


async def test_template_assigns_already_imported_tickets(client):
    ws = await signup(client)
    data = b"Body,Created,Team\nCharged twice,2024-01-01,Billing\nCrash,2024-01-02,Mobile\n"
    await import_csv(client, ws, data)
    resp = await client.post("/api/v1/starter-templates/music_streaming/apply", headers=ws.headers)
    assert resp.status_code == 200
    depts = {
        d["name"]: d["ticket_count"]
        for d in (await client.get("/api/v1/departments", headers=ws.headers)).json()["items"]
    }
    assert depts["Billing"] == 1
    assert depts["Mobile & Devices"] == 1  # through the template's "mobile" alias
