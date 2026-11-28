"""Public help centre (M5): published tree only, search, articles and events."""

import uuid

import pytest
from sqlalchemy import select

from app.core.db import get_sessionmaker
from app.core.tenancy import bind_tenant
from app.models import HelpEvent
from app.services.help_centre import SEP
from tests.helpers import signup
from tests.tree_helpers import customer_headers, generate, leaves


async def template_tenant(client, industry="ecommerce", publish=True):
    """A tenant with the industry's starter tree, published."""
    ws = await signup(client, industry=industry)
    resp = await client.post(f"/api/v1/starter-templates/{industry}/apply", headers=ws.headers)
    assert resp.status_code == 200, resp.text
    version = await generate(client, ws)
    if publish:
        resp = await client.post(f"/api/v1/issue-trees/{version['id']}/publish", headers=ws.headers)
        assert resp.status_code == 200, resp.text
    return ws, version


def help_url(ws, path=""):
    return f"/api/v1/portal/tenants/{ws.slug}/help{path}"


@pytest.fixture
async def shop(client):
    return await template_tenant(client)


async def test_home_lists_categories_of_the_published_tree(client, shop):
    ws, _version = shop
    resp = await client.get(help_url(ws))  # no sign-in
    assert resp.status_code == 200, resp.text
    home = resp.json()
    assert home["has_tree"] is True
    titles = [c["title"] for c in home["categories"]]
    assert titles == ["Orders", "Delivery", "Returns & refunds", "Payments", "Your account"]
    orders = home["categories"][0]
    assert orders["issue_count"] == 4
    assert orders["top_issues"][0]["title"] == "I want to cancel my order"


async def test_home_without_a_published_tree(client):
    ws = await signup(client)
    home = (await client.get(help_url(ws))).json()
    assert home == {"has_tree": False, "categories": []}


async def test_unknown_tenant_is_404(client):
    for path in ["", "/tree", "/categories/x", "/issues/x", "/articles/x", "/search?q=x"]:
        resp = await client.get(f"/api/v1/portal/tenants/no-such-co/help{path}")
        assert resp.status_code == 404, path


async def test_drafts_and_inactive_nodes_are_never_shown(client, shop):
    ws, _ = shop
    draft = (await client.post("/api/v1/issue-trees/draft", headers=ws.headers)).json()
    by_title = {n["title"]: n for n in draft["nodes"]}
    # Deactivate one issue, and the whole "Your account" category (its issues stay
    # active themselves but are hidden with their parent).
    await client.patch(
        f"/api/v1/issue-nodes/{by_title["My tracking hasn't updated"]['id']}",
        json={"is_active": False},
        headers=ws.headers,
    )
    await client.patch(
        f"/api/v1/issue-nodes/{by_title['Your account']['id']}",
        json={"is_active": False},
        headers=ws.headers,
    )
    await client.patch(
        f"/api/v1/issue-nodes/{by_title['Orders']['id']}",
        json={"title": "Draft-only title"},
        headers=ws.headers,
    )

    # Unpublished edits change nothing for customers.
    titles = [c["title"] for c in (await client.get(help_url(ws))).json()["categories"]]
    assert "Draft-only title" not in titles
    assert (await client.get(help_url(ws, "/issues/my-tracking-hasn-t-updated"))).status_code == 200

    assert (
        await client.post(f"/api/v1/issue-trees/{draft['id']}/publish", headers=ws.headers)
    ).status_code == 200
    home = (await client.get(help_url(ws))).json()
    titles = [c["title"] for c in home["categories"]]
    assert "Draft-only title" in titles
    assert "Your account" not in titles
    assert (await client.get(help_url(ws, "/issues/my-tracking-hasn-t-updated"))).status_code == 404
    tree = (await client.get(help_url(ws, "/tree"))).json()
    all_issues = [i["title"] for c in tree["categories"] for g in c["groups"] for i in g["issues"]]
    assert "My tracking hasn't updated" not in all_issues
    assert "I can't sign in" not in all_issues


async def test_category_page(client, shop):
    ws, _ = shop
    resp = await client.get(help_url(ws, "/categories/delivery"))
    assert resp.status_code == 200, resp.text
    page = resp.json()
    assert page["title"] == "Delivery"
    assert [g["title"] for g in page["groups"]] == ["Tracking", "Delivery problems"]
    assert page["groups"][0]["issues"][0]["title"] == "Where is my order?"
    assert (await client.get(help_url(ws, "/categories/where-is-my-order"))).status_code == 404
    assert (await client.get(help_url(ws, "/categories/nope"))).status_code == 404


async def test_issue_page_with_steps_breadcrumbs_and_article_links(client, shop):
    ws, version = shop
    issue = next(n for n in leaves(version) if n["title"] == "Where is my refund?")
    published = (
        await client.post(
            "/api/v1/kb-articles",
            json={"title": "Refund timelines", "body_md": "Refunds take 5-7 days."},
            headers=ws.headers,
        )
    ).json()
    await client.post(f"/api/v1/kb-articles/{published['id']}/publish", headers=ws.headers)
    draft_article = (
        await client.post("/api/v1/kb-articles", json={"title": "Secret draft"}, headers=ws.headers)
    ).json()
    # Link both articles from a new draft's steps, then publish.
    draft = (await client.post("/api/v1/issue-trees/draft", headers=ws.headers)).json()
    leaf = next(n for n in leaves(draft) if n["title"] == issue["title"])
    await client.put(
        f"/api/v1/issue-nodes/{leaf['id']}/steps",
        json={
            "steps": [
                {"instruction_md": "Check **My orders**.", "kb_article_id": published["id"]},
                {"instruction_md": "Wait for your bank.", "kb_article_id": draft_article["id"]},
            ]
        },
        headers=ws.headers,
    )
    await client.post(f"/api/v1/issue-trees/{draft['id']}/publish", headers=ws.headers)

    page = (await client.get(help_url(ws, "/issues/where-is-my-refund"))).json()
    assert page["title"] == "Where is my refund?"
    assert page["category"] == {"slug": "returns-refunds", "title": "Returns & refunds"}
    assert page["group"]["title"] == "Refunds"
    assert [s["step_no"] for s in page["steps"]] == [1, 2]
    assert page["steps"][0]["article"] == {"slug": "refund-timelines", "title": "Refund timelines"}
    assert page["steps"][1]["article"] is None  # drafts are never linked publicly
    assert {"slug": "refund-timelines", "title": "Refund timelines"} in page["related_articles"]
    assert (await client.get(help_url(ws, "/issues/delivery"))).status_code == 404


async def test_article_page_only_for_published_articles(client, shop):
    ws, _ = shop
    article = (
        await client.post(
            "/api/v1/kb-articles",
            json={"title": "Return policy", "body_md": "# Returns\n\nWithin 30 days."},
            headers=ws.headers,
        )
    ).json()
    assert (await client.get(help_url(ws, "/articles/return-policy"))).status_code == 404
    await client.post(f"/api/v1/kb-articles/{article['id']}/publish", headers=ws.headers)
    resp = await client.get(help_url(ws, "/articles/return-policy"))
    assert resp.status_code == 200
    page = resp.json()
    assert page["body_md"].startswith("# Returns")
    assert len(page["related_issues"]) == 3
    await client.post(f"/api/v1/kb-articles/{article['id']}/unpublish", headers=ws.headers)
    assert (await client.get(help_url(ws, "/articles/return-policy"))).status_code == 404


async def test_search_finds_issues_and_articles(client, shop):
    ws, _ = shop
    article = (
        await client.post(
            "/api/v1/kb-articles",
            json={
                "title": "Cancelling an order",
                "body_md": "You can cancel until the order is packed.",
            },
            headers=ws.headers,
        )
    ).json()
    await client.post(f"/api/v1/kb-articles/{article['id']}/publish", headers=ws.headers)
    resp = await client.get(help_url(ws, "/search"), params={"q": "cancel my order"})
    assert resp.status_code == 200, resp.text
    results = resp.json()
    assert results["issues"][0]["title"] == "I want to cancel my order"
    assert results["issues"][0]["context"] == f"Orders{SEP}Changing an order"
    assert results["articles"][0]["title"] == "Cancelling an order"
    # Prefixes match while typing.
    typed = (await client.get(help_url(ws, "/search"), params={"q": "refun"})).json()
    assert "Where is my refund?" in [i["title"] for i in typed["issues"]]
    # Words in different fields still match (OR fallback when AND finds nothing).
    loose = (await client.get(help_url(ws, "/search"), params={"q": "coupon spaceship"})).json()
    assert loose["issues"][0]["title"] == "My coupon code doesn't work"


async def test_search_excludes_drafts_and_validates_input(client, shop):
    ws, _ = shop
    draft_article = (
        await client.post(
            "/api/v1/kb-articles", json={"title": "Unicorn policy"}, headers=ws.headers
        )
    ).json()
    results = (await client.get(help_url(ws, "/search"), params={"q": "unicorn"})).json()
    assert results["articles"] == []
    assert draft_article["status"] == "draft"
    assert (await client.get(help_url(ws, "/search"), params={"q": ""})).status_code == 422
    assert (await client.get(help_url(ws, "/search"), params={"q": "x" * 201})).status_code == 422
    assert (await client.get(help_url(ws, "/search"))).status_code == 422
    weird = await client.get(help_url(ws, "/search"), params={"q": "') OR 1=1 -- & | !"})
    assert weird.status_code == 200


async def test_other_tenants_content_is_not_reachable_by_slug(client, shop):
    a, _ = shop
    b, _ = await template_tenant(client, industry="fintech")
    article = (
        await client.post("/api/v1/kb-articles", json={"title": "Card limits"}, headers=b.headers)
    ).json()
    await client.post(f"/api/v1/kb-articles/{article['id']}/publish", headers=b.headers)
    assert (await client.get(help_url(b, "/issues/i-lost-my-card"))).status_code == 200
    assert (await client.get(help_url(a, "/issues/i-lost-my-card"))).status_code == 404
    assert (await client.get(help_url(a, "/categories/cards"))).status_code == 404
    assert (await client.get(help_url(a, "/articles/card-limits"))).status_code == 404
    results = (await client.get(help_url(a, "/search"), params={"q": "card limits lost"})).json()
    assert all("card" not in r["slug"] or r["slug"] != "i-lost-my-card" for r in results["issues"])
    assert results["articles"] == []


async def test_events_are_recorded_anonymously_or_for_a_customer(client, shop):
    ws, _version = shop
    issue = (await client.get(help_url(ws, "/issues/where-is-my-order"))).json()
    url = help_url(ws, "/events")
    resp = await client.post(
        url, json={"type": "issue_view", "issue_id": issue["id"], "session_id": "abcdefgh12"}
    )
    assert resp.status_code == 202, resp.text
    customer = await customer_headers(client, ws)
    resp = await client.post(
        url,
        json={"type": "step_not_helped", "issue_id": issue["id"], "step_no": 2},
        headers=customer,
    )
    assert resp.status_code == 202
    resp = await client.post(
        url, json={"type": "step_helped", "issue_id": issue["id"], "step_no": 1}, headers=ws.headers
    )
    assert resp.status_code == 202  # a staff token is ignored, not an error
    async with get_sessionmaker()() as db:
        await bind_tenant(db, ws.tenant_id)
        events = (
            (await db.execute(select(HelpEvent).order_by(HelpEvent.created_at))).scalars().all()
        )
    assert [(e.type, e.step_no) for e in events] == [
        ("issue_view", None),
        ("step_not_helped", 2),
        ("step_helped", 1),
    ]
    assert events[0].customer_id is None
    assert events[0].session_id == "abcdefgh12"
    assert events[1].customer_id is not None
    assert events[2].customer_id is None
    assert all(e.issue_lineage_id for e in events)


async def test_event_validation(client, shop):
    ws, version = shop
    issue = (await client.get(help_url(ws, "/issues/where-is-my-order"))).json()
    url = help_url(ws, "/events")
    for body, code in [
        ({"type": "step_helped", "issue_id": issue["id"]}, 422),  # step_no needed
        ({"type": "step_helped", "issue_id": issue["id"], "step_no": 3}, 422),  # only 2 steps
        ({"type": "step_helped", "issue_id": issue["id"], "step_no": 9}, 422),
        ({"type": "clicked", "issue_id": issue["id"]}, 422),
        ({"type": "issue_view", "issue_id": issue["id"], "session_id": "bad id!"}, 422),
        ({"type": "issue_view", "issue_id": str(uuid.uuid4())}, 404),
    ]:
        resp = await client.post(url, json=body)
        assert resp.status_code == code, (body, resp.text)
    category = next(n for n in version["nodes"] if n["depth"] == 1)
    assert (
        await client.post(url, json={"type": "issue_view", "issue_id": category["id"]})
    ).status_code == 404
    # Another tenant's issue ID is unknown here.
    other, _ = await template_tenant(client, industry="saas")
    resp = await client.post(
        help_url(other, "/events"), json={"type": "issue_view", "issue_id": issue["id"]}
    )
    assert resp.status_code == 404
