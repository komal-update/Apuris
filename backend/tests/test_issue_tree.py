"""Issue tree (M4): generation, versions, validation, publishing and node editing."""

import uuid

import pytest
from sqlalchemy import func, select

from app.core.db import get_sessionmaker
from app.core.tenancy import bind_tenant
from app.models import HistoricalTicket, JobRun
from tests.helpers import add_member, signup
from tests.tree_helpers import (
    customer_headers,
    generate,
    import_history,
    leaves,
    publish_generated,
    review_all_steps,
)


@pytest.fixture
async def ws(client):
    return await signup(client)


@pytest.fixture
async def drafted(client, ws):
    await import_history(client, ws)
    return ws, await generate(client, ws)


def children(version, parent_id):
    return sorted(
        (n for n in version["nodes"] if n["parent_id"] == parent_id), key=lambda n: n["sort_order"]
    )


async def get_version(client, ws, version_id):
    resp = await client.get(f"/api/v1/issue-trees/{version_id}", headers=ws.headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


# --- Generation ---------------------------------------------------------------------------


async def test_generation_builds_a_three_level_draft_from_history(client, drafted):
    _ws, version = drafted
    assert version["status"] == "draft"
    assert version["source"] == "generated"
    assert version["coverage_pct"] >= 85
    stats = version["stats"]
    assert {"leaves", "noise_pct", "coverage_pct", "leaf_stats", "timings"} <= stats.keys()
    nodes = version["nodes"]
    assert {n["depth"] for n in nodes} == {1, 2, 3}
    by_id = {n["id"]: n for n in nodes}
    for node in nodes:
        if node["depth"] > 1:
            assert by_id[node["parent_id"]]["depth"] == node["depth"] - 1
    issue_nodes = leaves(version)
    assert 10 <= len(issue_nodes) <= 40
    assert all(n["source"] == "generated" for n in nodes)
    assert all(n["default_department_id"] for n in issue_nodes)
    assert all(0 < n["department_purity"] <= 1 for n in issue_nodes)
    # LLM off: one placeholder step per issue, needing review.
    for leaf in issue_nodes:
        assert [s["instruction_md"] for s in leaf["steps"]] == ["Our team will help with this."]
        assert leaf["needs_review"] is True
    # Parent counts are the sum of their children.
    for node in nodes:
        if node["depth"] < 3:
            assert node["ticket_count"] == sum(
                c["ticket_count"] for c in children(version, node["id"])
            )
    slugs = [n["slug"] for n in nodes]
    assert len(slugs) == len(set(slugs))


async def test_generation_stores_embeddings_and_reuses_them(client, drafted):
    ws, version = drafted
    async with get_sessionmaker()() as db:
        await bind_tenant(db, ws.tenant_id)
        missing = (
            await db.execute(
                select(func.count())
                .select_from(HistoricalTicket)
                .where(HistoricalTicket.embedding.is_(None))
            )
        ).scalar()
    assert missing <= 2  # only near-empty tickets are skipped
    again = await generate(client, ws)
    assert again["stats"]["embedded_new"] == 0
    assert [n["title"] for n in leaves(again)] == [n["title"] for n in leaves(version)]


async def test_generating_again_archives_the_previous_draft(client, drafted):
    ws, first = drafted
    second = await generate(client, ws)
    assert second["version_no"] == first["version_no"] + 1
    versions = (await client.get("/api/v1/issue-trees", headers=ws.headers)).json()["items"]
    statuses = {v["id"]: v["status"] for v in versions}
    assert statuses == {second["id"]: "draft", first["id"]: "archived"}


async def test_generate_returns_the_running_job_instead_of_starting_another(client, ws):
    async with get_sessionmaker()() as db:
        await bind_tenant(db, ws.tenant_id)
        job = JobRun(
            tenant_id=ws.tenant_id,
            kind="issue_tree.generate",
            status="running",
            stage="embedding",
            progress=40,
        )
        db.add(job)
        await db.commit()
        job_id = job.id
    resp = await client.post("/api/v1/issue-trees/generate", headers=ws.headers)
    assert resp.status_code == 202
    body = resp.json()
    assert body["created"] is False
    assert body["job"]["id"] == str(job_id)
    assert body["job"]["progress"] == 40
    active = (await client.get("/api/v1/issue-trees/jobs/active", headers=ws.headers)).json()
    assert active["id"] == str(job_id)
    status = await client.get(f"/api/v1/issue-trees/jobs/{job_id}", headers=ws.headers)
    assert status.json()["stage"] == "embedding"


async def test_job_status_of_unknown_job_is_404(client, ws):
    resp = await client.get(f"/api/v1/issue-trees/jobs/{uuid.uuid4()}", headers=ws.headers)
    assert resp.status_code == 404


async def test_tenant_without_history_gets_its_starter_tree(client):
    ws = await signup(client, industry="ecommerce")
    resp = await client.post("/api/v1/starter-templates/ecommerce/apply", headers=ws.headers)
    assert resp.status_code == 200, resp.text
    version = await generate(client, ws)
    assert version["source"] == "template"
    assert version["stats"]["template"] == "ecommerce"
    assert len([n for n in version["nodes"] if n["depth"] == 1]) == 5
    # Curated steps and template departments: valid as soon as it's copied.
    assert all(n["default_department_id"] and not n["needs_review"] for n in leaves(version))
    resp = await client.post(f"/api/v1/issue-trees/{version['id']}/publish", headers=ws.headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "published"


async def test_unknown_industry_falls_back_to_a_generic_tree(client):
    ws = await signup(client, industry="other")
    version = await generate(client, ws)
    assert version["source"] == "template"
    assert version["stats"]["template"] == "saas"
    # No matching departments: publishing needs a default team per issue.
    validation = (
        await client.get(f"/api/v1/issue-trees/{version['id']}/validation", headers=ws.headers)
    ).json()
    assert not validation["valid"]
    assert {p["code"] for p in validation["problems"]} == {"missing_department"}


# --- Validation and publishing -------------------------------------------------------------


async def test_generated_draft_needs_reviewed_steps_before_publishing(client, drafted):
    ws, version = drafted
    resp = await client.post(f"/api/v1/issue-trees/{version['id']}/publish", headers=ws.headers)
    assert resp.status_code == 422
    error = resp.json()["error"]
    assert error["code"] == "tree_invalid"
    codes = {p["code"] for p in error["details"]["problems"]}
    assert codes == {"steps_not_reviewed"}
    assert len(error["details"]["problems"]) == len(leaves(version))


async def test_validation_reports_empty_groups_and_missing_teams(client, drafted):
    ws, version = drafted
    await review_all_steps(client, ws, version)
    group = next(n for n in version["nodes"] if n["depth"] == 2)
    for leaf in children(version, group["id"]):
        await client.patch(
            f"/api/v1/issue-nodes/{leaf['id']}", json={"is_active": False}, headers=ws.headers
        )
    other_leaf = next(n for n in leaves(version) if n["parent_id"] != group["id"])
    await client.patch(
        f"/api/v1/issue-nodes/{other_leaf['id']}",
        json={"default_department_id": None},
        headers=ws.headers,
    )
    problems = (
        await client.get(f"/api/v1/issue-trees/{version['id']}/validation", headers=ws.headers)
    ).json()["problems"]
    found = {(p["code"], p["node_id"]) for p in problems}
    assert ("empty_group", group["id"]) in found
    assert ("missing_department", other_leaf["id"]) in found


async def test_publish_archives_previous_and_labels_history(client, ws):
    v1 = await publish_generated(client, ws)
    assert v1["status"] == "published"
    async with get_sessionmaker()() as db:
        await bind_tenant(db, ws.tenant_id)
        labelled = (
            await db.execute(
                select(func.count())
                .select_from(HistoricalTicket)
                .where(HistoricalTicket.issue_node_id.is_not(None))
            )
        ).scalar()
    assert labelled == sum(n["ticket_count"] for n in leaves(v1))

    draft = await client.post("/api/v1/issue-trees/draft", headers=ws.headers)
    assert draft.status_code == 201, draft.text
    v2 = draft.json()
    resp = await client.post(f"/api/v1/issue-trees/{v2['id']}/publish", headers=ws.headers)
    assert resp.status_code == 200
    statuses = {
        v["id"]: v["status"]
        for v in (await client.get("/api/v1/issue-trees", headers=ws.headers)).json()["items"]
    }
    assert statuses == {v2["id"]: "published", v1["id"]: "archived"}


async def test_published_and_archived_versions_are_read_only(client, ws):
    v1 = await publish_generated(client, ws)
    leaf = leaves(v1)[0]
    for method, path, body in [
        ("PATCH", f"/api/v1/issue-nodes/{leaf['id']}", {"title": "Nope"}),
        ("PUT", f"/api/v1/issue-nodes/{leaf['id']}/steps", {"steps": [{"instruction_md": "x"}]}),
        ("DELETE", f"/api/v1/issue-nodes/{leaf['id']}", None),
        ("POST", f"/api/v1/issue-trees/{v1['id']}/publish", None),
        ("POST", "/api/v1/issue-nodes", {"version_id": v1["id"], "title": "New"}),
    ]:
        resp = await client.request(method, path, json=body, headers=ws.headers)
        assert resp.status_code == 409, (method, path, resp.text)
        assert resp.json()["error"]["code"] == "version_locked"


async def test_draft_from_published_copies_nodes_steps_and_tickets(client, ws):
    v1 = await publish_generated(client, ws)
    v2 = (await client.post("/api/v1/issue-trees/draft", headers=ws.headers)).json()
    assert v2["based_on_id"] == v1["id"]
    assert [(n["title"], n["depth"], n["ticket_count"]) for n in v2["nodes"]] == [
        (n["title"], n["depth"], n["ticket_count"]) for n in v1["nodes"]
    ]
    assert not {n["id"] for n in v2["nodes"]} & {n["id"] for n in v1["nodes"]}
    leaf = leaves(v2)[0]
    assert leaf["steps"][0]["instruction_md"].startswith("Try this")
    samples = (
        await client.get(f"/api/v1/issue-nodes/{leaf['id']}/sample-tickets", headers=ws.headers)
    ).json()
    assert len(samples["items"]) == 10


async def test_draft_from_published_needs_a_published_tree(client, drafted):
    ws, _ = drafted
    resp = await client.post("/api/v1/issue-trees/draft", headers=ws.headers)
    assert resp.status_code == 404


async def test_restore_archived_version_as_draft(client, drafted):
    ws, first = drafted
    await generate(client, ws)  # archives the first draft
    resp = await client.post(f"/api/v1/issue-trees/{first['id']}/restore", headers=ws.headers)
    assert resp.status_code == 201, resp.text
    restored = resp.json()
    assert restored["status"] == "draft"
    assert [n["title"] for n in leaves(restored)] == [n["title"] for n in leaves(first)]
    resp = await client.post(f"/api/v1/issue-trees/{restored['id']}/restore", headers=ws.headers)
    assert resp.status_code == 409


# --- Node editing --------------------------------------------------------------------------


async def test_rename_marks_node_edited_and_updates_slug(client, drafted):
    ws, version = drafted
    leaf = leaves(version)[0]
    resp = await client.patch(
        f"/api/v1/issue-nodes/{leaf['id']}",
        json={"title": "I was charged twice!", "description": "Two payments."},
        headers=ws.headers,
    )
    assert resp.status_code == 200, resp.text
    node = resp.json()
    assert node["title"] == "I was charged twice!"
    assert node["slug"] == "i-was-charged-twice"
    assert node["source"] == "edited"
    resp = await client.patch(
        f"/api/v1/issue-nodes/{leaf['id']}", json={"title": ""}, headers=ws.headers
    )
    assert resp.status_code == 422
    resp = await client.patch(
        f"/api/v1/issue-nodes/{leaf['id']}", json={"title": None}, headers=ws.headers
    )
    assert resp.status_code == 422
    resp = await client.patch(
        f"/api/v1/issue-nodes/{leaf['id']}", json={"default_priority": "P9"}, headers=ws.headers
    )
    assert resp.status_code == 422


async def test_move_issue_to_another_group(client, drafted):
    ws, version = drafted
    groups = [n for n in version["nodes"] if n["depth"] == 2]
    source_group, target_group = groups[0], groups[1]
    leaf = children(version, source_group["id"])[0]
    resp = await client.post(
        f"/api/v1/issue-nodes/{leaf['id']}/move",
        json={"parent_id": target_group["id"], "position": 0},
        headers=ws.headers,
    )
    assert resp.status_code == 200, resp.text
    after = await get_version(client, ws, version["id"])
    moved_into = children(after, target_group["id"])
    assert moved_into[0]["id"] == leaf["id"]
    by_id = {n["id"]: n for n in after["nodes"]}
    assert (
        by_id[target_group["id"]]["ticket_count"]
        == target_group["ticket_count"] + leaf["ticket_count"]
    )
    assert (
        by_id[source_group["id"]]["ticket_count"]
        == source_group["ticket_count"] - leaf["ticket_count"]
    )
    assert [n["sort_order"] for n in moved_into] == list(range(len(moved_into)))


async def test_move_must_keep_three_levels(client, drafted):
    ws, version = drafted
    category = next(n for n in version["nodes"] if n["depth"] == 1)
    leaf = leaves(version)[0]
    resp = await client.post(
        f"/api/v1/issue-nodes/{leaf['id']}/move",
        json={"parent_id": category["id"]},
        headers=ws.headers,
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "invalid_parent"
    resp = await client.post(
        f"/api/v1/issue-nodes/{leaf['id']}/move", json={"parent_id": None}, headers=ws.headers
    )
    assert resp.status_code == 422


async def test_reorder_children(client, drafted):
    ws, version = drafted
    group = next(
        n for n in version["nodes"] if n["depth"] == 2 and len(children(version, n["id"])) >= 2
    )
    ids = [n["id"] for n in children(version, group["id"])]
    resp = await client.post(
        "/api/v1/issue-nodes/reorder",
        json={
            "version_id": version["id"],
            "parent_id": group["id"],
            "ordered_ids": list(reversed(ids)),
        },
        headers=ws.headers,
    )
    assert resp.status_code == 204, resp.text
    after = await get_version(client, ws, version["id"])
    assert [n["id"] for n in children(after, group["id"])] == list(reversed(ids))
    resp = await client.post(
        "/api/v1/issue-nodes/reorder",
        json={"version_id": version["id"], "parent_id": group["id"], "ordered_ids": ids[:1]},
        headers=ws.headers,
    )
    assert resp.status_code == 422


async def test_merge_siblings_moves_tickets_and_steps(client, drafted):
    ws, version = drafted
    group = next(
        n for n in version["nodes"] if n["depth"] == 2 and len(children(version, n["id"])) >= 2
    )
    target, source = children(version, group["id"])[:2]
    await client.put(
        f"/api/v1/issue-nodes/{target['id']}/steps",
        json={"steps": [{"instruction_md": "Target step."}]},
        headers=ws.headers,
    )
    await client.put(
        f"/api/v1/issue-nodes/{source['id']}/steps",
        json={"steps": [{"instruction_md": "Source step."}]},
        headers=ws.headers,
    )
    resp = await client.post(
        "/api/v1/issue-nodes/merge",
        json={"source_id": source["id"], "target_id": target["id"]},
        headers=ws.headers,
    )
    assert resp.status_code == 200, resp.text
    merged = resp.json()
    assert merged["ticket_count"] == target["ticket_count"] + source["ticket_count"]
    assert [s["instruction_md"] for s in merged["steps"]] == ["Target step.", "Source step."]
    assert merged["source"] == "edited"
    assert (
        await client.get(f"/api/v1/issue-nodes/{source['id']}", headers=ws.headers)
    ).status_code == 404
    after = await get_version(client, ws, version["id"])
    assert {n["id"]: n for n in after["nodes"]}[group["id"]]["ticket_count"] == group[
        "ticket_count"
    ]


async def test_merge_requires_siblings(client, drafted):
    ws, version = drafted
    groups = [n for n in version["nodes"] if n["depth"] == 2]
    a = children(version, groups[0]["id"])[0]
    b = children(version, groups[1]["id"])[0]
    resp = await client.post(
        "/api/v1/issue-nodes/merge",
        json={"source_id": a["id"], "target_id": b["id"]},
        headers=ws.headers,
    )
    assert resp.status_code == 422
    resp = await client.post(
        "/api/v1/issue-nodes/merge",
        json={"source_id": a["id"], "target_id": a["id"]},
        headers=ws.headers,
    )
    assert resp.status_code == 422


async def test_merge_groups_moves_their_issues(client, drafted):
    ws, version = drafted
    category = next(
        n for n in version["nodes"] if n["depth"] == 1 and len(children(version, n["id"])) >= 2
    )
    target, source = children(version, category["id"])[:2]
    moved = {n["id"] for n in children(version, source["id"])}
    resp = await client.post(
        "/api/v1/issue-nodes/merge",
        json={"source_id": source["id"], "target_id": target["id"]},
        headers=ws.headers,
    )
    assert resp.status_code == 200
    after = await get_version(client, ws, version["id"])
    assert moved <= {n["id"] for n in children(after, target["id"])}


async def test_split_moves_chosen_tickets_to_a_new_issue(client, drafted):
    ws, version = drafted
    leaf = max(leaves(version), key=lambda n: n["ticket_count"])
    samples = (
        await client.get(f"/api/v1/issue-nodes/{leaf['id']}/sample-tickets", headers=ws.headers)
    ).json()["items"]
    assert len(samples) == 10
    chosen = [s["id"] for s in samples[:3]]
    resp = await client.post(
        f"/api/v1/issue-nodes/{leaf['id']}/split",
        json={"ticket_ids": chosen, "title": "A new issue"},
        headers=ws.headers,
    )
    assert resp.status_code == 201, resp.text
    new = resp.json()
    assert new["parent_id"] == leaf["parent_id"]
    assert new["ticket_count"] == 3
    assert new["source"] == "manual"
    assert new["needs_review"] is True
    after = await get_version(client, ws, version["id"])
    assert {n["id"]: n for n in after["nodes"]}[leaf["id"]]["ticket_count"] == leaf[
        "ticket_count"
    ] - 3
    other = leaves(version)[0] if leaves(version)[0]["id"] != leaf["id"] else leaves(version)[1]
    resp = await client.post(
        f"/api/v1/issue-nodes/{other['id']}/split",
        json={"ticket_ids": chosen, "title": "x"},
        headers=ws.headers,
    )
    assert resp.status_code == 422


async def test_create_and_delete_nodes(client, drafted):
    ws, version = drafted
    resp = await client.post(
        "/api/v1/issue-nodes",
        json={"version_id": version["id"], "title": "New category"},
        headers=ws.headers,
    )
    assert resp.status_code == 201, resp.text
    category = resp.json()
    assert (category["depth"], category["source"], category["parent_id"]) == (1, "manual", None)
    group = (
        await client.post(
            "/api/v1/issue-nodes",
            json={"version_id": version["id"], "parent_id": category["id"], "title": "Group"},
            headers=ws.headers,
        )
    ).json()
    issue = (
        await client.post(
            "/api/v1/issue-nodes",
            json={
                "version_id": version["id"],
                "parent_id": group["id"],
                "title": "Issue",
                "default_priority": "P2",
            },
            headers=ws.headers,
        )
    ).json()
    assert issue["depth"] == 3
    assert issue["needs_review"] is True
    resp = await client.post(
        "/api/v1/issue-nodes",
        json={"version_id": version["id"], "parent_id": issue["id"], "title": "Too deep"},
        headers=ws.headers,
    )
    assert resp.status_code == 422
    resp = await client.post(
        "/api/v1/issue-nodes",
        json={
            "version_id": version["id"],
            "title": "x",
            "default_department_id": str(uuid.uuid4()),
        },
        headers=ws.headers,
    )
    assert resp.status_code == 404
    assert (
        await client.delete(f"/api/v1/issue-nodes/{category['id']}", headers=ws.headers)
    ).status_code == 204
    assert (
        await client.get(f"/api/v1/issue-nodes/{issue['id']}", headers=ws.headers)
    ).status_code == 404


async def test_steps_editor_limits_and_review(client, drafted):
    ws, version = drafted
    leaf = leaves(version)[0]
    resp = await client.put(
        f"/api/v1/issue-nodes/{leaf['id']}/steps",
        json={"steps": [{"instruction_md": f"Step {i}"} for i in range(4)]},
        headers=ws.headers,
    )
    assert resp.status_code == 422
    resp = await client.put(
        f"/api/v1/issue-nodes/{leaf['id']}/steps",
        json={"steps": [{"instruction_md": "x", "kb_article_id": str(uuid.uuid4())}]},
        headers=ws.headers,
    )
    assert resp.status_code == 404
    article = (
        await client.post(
            "/api/v1/kb-articles",
            json={"title": "Refunds", "body_md": "How refunds work."},
            headers=ws.headers,
        )
    ).json()
    resp = await client.put(
        f"/api/v1/issue-nodes/{leaf['id']}/steps",
        json={
            "steps": [
                {"instruction_md": "Open **Settings**."},
                {"instruction_md": "Read the guide.", "kb_article_id": article["id"]},
            ]
        },
        headers=ws.headers,
    )
    assert resp.status_code == 200, resp.text
    steps = resp.json()["items"]
    assert [s["step_no"] for s in steps] == [1, 2]
    assert not any(s["needs_review"] for s in steps)
    assert steps[1]["kb_article_id"] == article["id"]
    group = next(n for n in version["nodes"] if n["depth"] == 2)
    resp = await client.put(
        f"/api/v1/issue-nodes/{group['id']}/steps", json={"steps": []}, headers=ws.headers
    )
    assert resp.status_code == 422


async def test_sample_tickets_for_parent_nodes(client, drafted):
    ws, version = drafted
    category = next(n for n in version["nodes"] if n["depth"] == 1)
    resp = await client.get(
        f"/api/v1/issue-nodes/{category['id']}/sample-tickets?limit=5", headers=ws.headers
    )
    assert resp.status_code == 200
    assert len(resp.json()["items"]) == 5
    resp = await client.get(
        f"/api/v1/issue-nodes/{category['id']}/sample-tickets?limit=500", headers=ws.headers
    )
    assert resp.status_code == 422


# --- Access control ------------------------------------------------------------------------


async def test_agents_can_read_but_not_edit(client, drafted, outbox):
    ws, version = drafted
    agent = await add_member(client, ws, "agent", outbox)
    leaf = leaves(version)[0]
    assert (await client.get("/api/v1/issue-trees", headers=agent.headers)).status_code == 200
    assert (
        await client.get(f"/api/v1/issue-trees/{version['id']}", headers=agent.headers)
    ).status_code == 200
    assert (
        await client.get(f"/api/v1/issue-nodes/{leaf['id']}/sample-tickets", headers=agent.headers)
    ).status_code == 200
    for method, path, body in [
        ("POST", "/api/v1/issue-trees/generate", None),
        ("POST", "/api/v1/issue-trees/draft", None),
        ("POST", f"/api/v1/issue-trees/{version['id']}/publish", None),
        ("POST", f"/api/v1/issue-trees/{version['id']}/restore", None),
        ("PATCH", f"/api/v1/issue-nodes/{leaf['id']}", {"title": "x"}),
        ("POST", "/api/v1/issue-nodes", {"version_id": version["id"], "title": "x"}),
        ("POST", f"/api/v1/issue-nodes/{leaf['id']}/move", {"parent_id": None}),
        ("POST", "/api/v1/issue-nodes/merge", {"source_id": leaf["id"], "target_id": leaf["id"]}),
        ("PUT", f"/api/v1/issue-nodes/{leaf['id']}/steps", {"steps": []}),
        ("DELETE", f"/api/v1/issue-nodes/{leaf['id']}", None),
    ]:
        resp = await client.request(method, path, json=body, headers=agent.headers)
        assert resp.status_code == 403, (method, path)
        assert resp.json()["error"]["code"] == "permission_denied"


async def test_tree_endpoints_need_staff_sign_in(client, drafted):
    ws, version = drafted
    customer = await customer_headers(client, ws)
    for path in [
        "/api/v1/issue-trees",
        f"/api/v1/issue-trees/{version['id']}",
        "/api/v1/kb-articles",
    ]:
        assert (await client.get(path)).status_code == 401
        resp = await client.get(path, headers=customer)
        assert resp.status_code == 403
        assert resp.json()["error"]["code"] == "staff_only"
    assert (await client.post("/api/v1/issue-trees/generate")).status_code == 401


async def test_another_tenants_tree_is_invisible(client, drafted):
    ws, version = drafted
    other = await signup(client)
    leaf = leaves(version)[0]
    job_id = (await client.get("/api/v1/issue-trees/jobs/active", headers=ws.headers)).json()
    assert job_id is None
    assert (await client.get("/api/v1/issue-trees", headers=other.headers)).json()["items"] == []
    for method, path, body in [
        ("GET", f"/api/v1/issue-trees/{version['id']}", None),
        ("GET", f"/api/v1/issue-trees/{version['id']}/validation", None),
        ("POST", f"/api/v1/issue-trees/{version['id']}/publish", None),
        ("POST", f"/api/v1/issue-trees/{version['id']}/restore", None),
        ("GET", f"/api/v1/issue-nodes/{leaf['id']}", None),
        ("PATCH", f"/api/v1/issue-nodes/{leaf['id']}", {"title": "pwned"}),
        ("DELETE", f"/api/v1/issue-nodes/{leaf['id']}", None),
        ("GET", f"/api/v1/issue-nodes/{leaf['id']}/sample-tickets", None),
        ("PUT", f"/api/v1/issue-nodes/{leaf['id']}/steps", {"steps": []}),
        ("POST", f"/api/v1/issue-nodes/{leaf['id']}/move", {"parent_id": leaf["parent_id"]}),
        (
            "POST",
            f"/api/v1/issue-nodes/{leaf['id']}/split",
            {"ticket_ids": [str(uuid.uuid4())], "title": "x"},
        ),
        ("POST", "/api/v1/issue-nodes", {"version_id": version["id"], "title": "x"}),
        (
            "POST",
            "/api/v1/issue-nodes/reorder",
            {"version_id": version["id"], "ordered_ids": [leaf["id"]]},
        ),
    ]:
        resp = await client.request(method, path, json=body, headers=other.headers)
        assert resp.status_code == 404, (method, path, resp.text)
    unchanged = await get_version(client, ws, version["id"])
    assert unchanged["nodes"] == version["nodes"]
