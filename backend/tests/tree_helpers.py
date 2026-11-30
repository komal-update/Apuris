"""Helpers for issue-tree tests: import a small known history and generate a tree."""

import csv
import io
from pathlib import Path

from httpx import AsyncClient

from tests.helpers import PASSWORD, Workspace, create_customer, upload_file


def _load_ml_fixtures():  # type: ignore[no-untyped-def]
    """ml/tests/fixtures.py, loaded by path (both repos call their test package `tests`)."""
    import importlib.util

    path = Path(__file__).resolve().parents[2] / "ml" / "tests" / "fixtures.py"
    spec = importlib.util.spec_from_file_location("apuris_ml_test_fixtures", path)
    assert spec
    assert spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


dataset = _load_ml_fixtures().dataset


def history_csv() -> bytes:
    """About 600 tickets about 12 known issues across three departments."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["Subject", "Body", "Team", "Priority", "Created", "Resolved"])
    for i, t in enumerate(dataset()):
        if not t.body.strip():
            continue
        day = 1 + i % 28
        writer.writerow(
            [
                t.subject or "",
                t.body,
                t.department_id or "",
                t.priority or "",
                f"2024-02-{day:02d} 10:00",
                f"2024-02-{day:02d} 18:00" if t.resolved else "",
            ]
        )
    return out.getvalue().encode()


async def import_history(client: AsyncClient, ws: Workspace, data: bytes | None = None) -> dict:  # type: ignore[type-arg]
    upload = await upload_file(client, ws, "history.csv", data or history_csv())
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
    resp = await client.post(
        "/api/v1/departments/prefill", json={"upload_id": upload["id"]}, headers=ws.headers
    )
    assert resp.status_code == 200, resp.text
    return upload


async def generate(client: AsyncClient, ws: Workspace) -> dict:  # type: ignore[type-arg]
    """Run generation (inline in tests) and return the new draft version with nodes."""
    resp = await client.post("/api/v1/issue-trees/generate", headers=ws.headers)
    assert resp.status_code == 202, resp.text
    job = resp.json()["job"]
    assert job["status"] == "succeeded", job
    version_id = job["result"]["version_id"]
    resp = await client.get(f"/api/v1/issue-trees/{version_id}", headers=ws.headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


def leaves(version: dict) -> list[dict]:  # type: ignore[type-arg]
    return [n for n in version["nodes"] if n["depth"] == 3]


async def review_all_steps(client: AsyncClient, ws: Workspace, version: dict) -> None:  # type: ignore[type-arg]
    for leaf in leaves(version):
        resp = await client.put(
            f"/api/v1/issue-nodes/{leaf['id']}/steps",
            json={"steps": [{"instruction_md": f"Try this for {leaf['title']}."}]},
            headers=ws.headers,
        )
        assert resp.status_code == 200, resp.text


async def publish_generated(client: AsyncClient, ws: Workspace) -> dict:  # type: ignore[type-arg]
    await import_history(client, ws)
    version = await generate(client, ws)
    await review_all_steps(client, ws, version)
    resp = await client.post(f"/api/v1/issue-trees/{version['id']}/publish", headers=ws.headers)
    assert resp.status_code == 200, resp.text
    return (await client.get(f"/api/v1/issue-trees/{version['id']}", headers=ws.headers)).json()


async def customer_headers(
    client: AsyncClient, ws: Workspace, email: str = "cust@x.test"
) -> dict[str, str]:
    await create_customer(ws.tenant_id, email)
    resp = await client.post(
        "/api/v1/portal/auth/login",
        json={"workspace": ws.slug, "email": email, "password": PASSWORD},
    )
    assert resp.status_code == 200, resp.text
    client.cookies.clear()
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}
