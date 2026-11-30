"""Customer help centre (M5): the published tree, KB articles, hybrid search and events.

Everything here is public (no sign-in). The tenant comes from the portal's subdomain
slug, resolved with the SECURITY DEFINER lookup; the session is then bound to that
tenant so RLS applies exactly as for signed-in requests.

Only the *published* version's nodes are shown, and only when the node and all its
ancestors are active. Only *published* KB articles are shown.
"""

import asyncio
import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import delete, insert, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import AppError, NotFoundError
from app.core.tenancy import bind_tenant
from app.models import (
    HelpEvent,
    HistoricalTicket,
    IssueNode,
    IssueNodeTicket,
    IssueTreeVersion,
    KbArticle,
    ResolutionStep,
    SearchDocument,
)
from app.services import tenants
from app.services.tenants import PublicTenant

SEP = " \u203a "  # single right-pointing angle quote


async def bind_public_tenant(db: AsyncSession, slug: str) -> PublicTenant:
    tenant = await tenants.find_by_slug(db, slug.lower())
    if tenant is None or tenant.status != "active":
        raise NotFoundError("This help centre doesn't exist.")
    await bind_tenant(db, tenant.id)
    return tenant


# --- The published tree -------------------------------------------------------------------


@dataclass
class PublishedTree:
    version: IssueTreeVersion | None
    nodes: list[IssueNode] = field(default_factory=list)  # visible only, in display order

    def __post_init__(self) -> None:
        self.by_id = {n.id: n for n in self.nodes}
        self.by_slug = {n.slug: n for n in self.nodes}

    def children(self, node_id: uuid.UUID | None) -> list[IssueNode]:
        return [n for n in self.nodes if n.parent_id == node_id]

    def ancestors(self, node: IssueNode) -> list[IssueNode]:
        out: list[IssueNode] = []
        current = self.by_id.get(node.parent_id) if node.parent_id else None
        while current is not None:
            out.insert(0, current)
            current = self.by_id.get(current.parent_id) if current.parent_id else None
        return out

    def issues_under(self, node: IssueNode) -> list[IssueNode]:
        if node.depth == 3:
            return [node]
        return [leaf for child in self.children(node.id) for leaf in self.issues_under(child)]

    def path(self, node: IssueNode) -> str:
        return SEP.join(a.title for a in self.ancestors(node))


async def published_tree(db: AsyncSession) -> PublishedTree:
    version = (
        await db.execute(select(IssueTreeVersion).where(IssueTreeVersion.status == "published"))
    ).scalar_one_or_none()
    if version is None:
        return PublishedTree(None)
    rows = (
        await db.execute(
            select(IssueNode)
            .where(IssueNode.version_id == version.id)
            .order_by(IssueNode.depth, IssueNode.sort_order, IssueNode.title)
        )
    ).scalars()
    nodes = list(rows)
    visible: set[uuid.UUID] = set()
    for node in nodes:  # parents come first (ordered by depth)
        if node.is_active and (node.parent_id is None or node.parent_id in visible):
            visible.add(node.id)
    shown = [n for n in nodes if n.id in visible]
    # Hide categories and groups that end up with no visible issue.
    tree = PublishedTree(version, shown)
    keep = {n.id for n in shown if tree.issues_under(n)}
    return PublishedTree(version, [n for n in shown if n.id in keep])


async def steps_for(
    db: AsyncSession, node_id: uuid.UUID
) -> list[tuple[ResolutionStep, KbArticle | None]]:
    rows = (
        await db.execute(
            select(ResolutionStep, KbArticle)
            .outerjoin(
                KbArticle,
                (KbArticle.id == ResolutionStep.kb_article_id) & (KbArticle.status == "published"),
            )
            .where(ResolutionStep.issue_node_id == node_id)
            .order_by(ResolutionStep.step_no)
        )
    ).all()
    return [(step, article) for step, article in rows]


async def get_article(db: AsyncSession, slug: str) -> KbArticle:
    article = (
        await db.execute(
            select(KbArticle).where(KbArticle.slug == slug, KbArticle.status == "published")
        )
    ).scalar_one_or_none()
    if article is None:
        raise NotFoundError("Article not found.")
    return article


async def _similar(
    db: AsyncSession, kind: str, embedding: Any, limit: int, exclude: uuid.UUID | None = None
) -> list[SearchDocument]:
    if embedding is None:
        return []
    q = select(SearchDocument).where(
        SearchDocument.kind == kind, SearchDocument.embedding.is_not(None)
    )
    if exclude is not None:
        q = q.where(SearchDocument.ref_id != exclude)
    q = q.order_by(SearchDocument.embedding.cosine_distance(embedding)).limit(limit)
    return list((await db.execute(q)).scalars())


async def related_articles(
    db: AsyncSession, issue_id: uuid.UUID, limit: int = 3
) -> list[SearchDocument]:
    doc = (
        await db.execute(
            select(SearchDocument).where(
                SearchDocument.kind == "issue", SearchDocument.ref_id == issue_id
            )
        )
    ).scalar_one_or_none()
    return await _similar(db, "article", doc.embedding if doc else None, limit)


async def related_issues(
    db: AsyncSession, article: KbArticle, limit: int = 3
) -> list[SearchDocument]:
    return await _similar(db, "issue", article.embedding, limit)


# --- Search -------------------------------------------------------------------------------


@dataclass
class SearchHit:
    kind: str
    ref_id: uuid.UUID
    slug: str
    title: str
    context: str
    excerpt: str
    score: float


_TOKEN = re.compile(r"[^\W_]+", re.UNICODE)
HYBRID_SQL = text("""
    WITH fts AS (
        SELECT id, ts_rank_cd(tsv, to_tsquery('english', :tsq), 32) AS rank
        FROM search_document
        WHERE tenant_id = :tenant AND :tsq <> '' AND tsv @@ to_tsquery('english', :tsq)
        ORDER BY rank DESC LIMIT 50
    ),
    vec AS (
        SELECT id, 1 - (embedding <=> CAST(:embedding AS vector)) AS sim
        FROM search_document
        WHERE tenant_id = :tenant AND embedding IS NOT NULL AND :use_vec
        ORDER BY embedding <=> CAST(:embedding AS vector) LIMIT 30
    )
    SELECT d.kind, d.ref_id, d.slug, d.title, d.context, left(d.body, 400) AS body,
           coalesce(f.rank, 0) AS rank, coalesce(v.sim, 0) AS sim, f.id IS NOT NULL AS matched
    FROM search_document d
    LEFT JOIN fts f ON f.id = d.id
    LEFT JOIN vec v ON v.id = d.id
    WHERE d.tenant_id = :tenant AND (f.id IS NOT NULL OR v.sim >= :min_sim)
    """)


def ts_query(q: str, operator: str = "&") -> str:
    """Prefix-matching tsquery from free text; tokens are letters/digits only, so safe."""
    tokens = _TOKEN.findall(q.lower())[:8]
    return f" {operator} ".join(f"{t}:*" for t in tokens)


def _excerpt(text_: str, limit: int = 160) -> str:
    plain = re.sub(r"[#*_`>\[\]()]", "", text_)
    plain = re.sub(r"\s+", " ", plain).strip()
    return plain if len(plain) <= limit else plain[: limit - 1].rsplit(" ", 1)[0] + "…"


async def search(
    db: AsyncSession, tenant_id: uuid.UUID, q: str, limit: int = 5
) -> tuple[list[SearchHit], list[SearchHit]]:
    """Hybrid ranking: full-text rank (prefix, stemmed) blended with embedding similarity.

    score = 0.55 * cosine similarity + 0.45 * normalised ts_rank (+0.1 when the words
    match). Items found only by meaning need similarity >= search_min_similarity.
    """
    from app.services.embeddings import embed_one

    settings = get_settings()
    q = q.strip()[:200]
    if not q:
        return [], []
    embedding = await embed_one(q)
    rows: list[Any] = []
    for operator in ("&", "|"):
        params = {
            "tenant": tenant_id,
            "tsq": ts_query(q, operator),
            "embedding": str(embedding) if embedding else "[" + ",".join(["0"] * 384) + "]",
            "use_vec": embedding is not None,
            "min_sim": settings.search_min_similarity,
        }
        rows = list((await db.execute(HYBRID_SQL, params)).all())
        if any(r.matched for r in rows) or operator == "|":
            break
    hits = [
        SearchHit(
            kind=r.kind,
            ref_id=r.ref_id,
            slug=r.slug,
            title=r.title,
            context=r.context,
            excerpt=_excerpt(r.body),
            score=round(
                0.55 * float(r.sim) + 0.45 * float(r.rank) + (0.1 if r.matched else 0.0), 4
            ),
        )
        for r in rows
    ]
    hits.sort(key=lambda h: (-h.score, h.title))
    issues = [h for h in hits if h.kind == "issue"][:limit]
    articles = [h for h in hits if h.kind == "article"][:limit]
    return issues, articles


# --- Index maintenance --------------------------------------------------------------------


def _issue_text(node: IssueNode, steps: list[ResolutionStep]) -> str:
    return " ".join([node.description, *(s.instruction_md for s in steps)])


async def _embed_many(texts: list[str]) -> list[list[float] | None]:
    from app.services.embeddings import embed_sync

    if not texts:
        return []
    try:
        return list(await asyncio.to_thread(embed_sync, texts))
    except Exception:  # the index still works on text alone
        return [None] * len(texts)


PHRASES_PER_ISSUE = 12


async def _phrases(db: AsyncSession, node: IssueNode) -> str:
    """Keywords plus distinct, redacted phrasings from the issue's most typical tickets."""
    from apuris_ml.text import clean_ticket

    q = (
        select(HistoricalTicket.subject, HistoricalTicket.body)
        .join(IssueNodeTicket, IssueNodeTicket.historical_ticket_id == HistoricalTicket.id)
        .where(IssueNodeTicket.issue_node_id == node.id)
    )
    if node.centroid is not None:
        q = q.order_by(HistoricalTicket.embedding.cosine_distance(node.centroid))
    rows = (await db.execute(q.limit(200))).all()
    seen: dict[str, None] = {}
    for subject, body in rows:
        cleaned = clean_ticket(subject, body)
        if cleaned and cleaned.casefold() not in seen:
            seen[cleaned.casefold()] = None
        if len(seen) >= PHRASES_PER_ISSUE:
            break
    return " ".join([*node.keywords, *seen])[:6000]


async def rebuild_issue_index(db: AsyncSession, tenant_id: uuid.UUID) -> int:
    """Replace the issue documents with the published tree's visible issues."""
    await db.flush()
    tree = await published_tree(db)
    await db.execute(delete(SearchDocument).where(SearchDocument.kind == "issue"))
    issues = [n for n in tree.nodes if n.depth == 3]
    if not issues:
        return 0
    steps = {node.id: [s for s, _ in await steps_for(db, node.id)] for node in issues}
    bodies = [_issue_text(n, steps[n.id]) for n in issues]
    phrases = {n.id: await _phrases(db, n) for n in issues}
    vectors = await _embed_many(
        [f"{n.title}. {body}" for n, body in zip(issues, bodies, strict=True)]
    )
    await db.execute(
        insert(SearchDocument),
        [
            {
                "id": uuid.uuid4(),
                "tenant_id": tenant_id,
                "kind": "issue",
                "ref_id": n.id,
                "slug": n.slug,
                "title": n.title,
                "body": body,
                "context": tree.path(n),
                "phrases": phrases[n.id],
                "embedding": vector,
            }
            for n, body, vector in zip(issues, bodies, vectors, strict=True)
        ],
    )
    return len(issues)


async def index_article(
    db: AsyncSession, tenant_id: uuid.UUID, article: KbArticle | None, article_id: uuid.UUID
) -> None:
    """Add, update or remove one article's document (only published articles are indexed)."""
    await db.execute(
        delete(SearchDocument).where(
            SearchDocument.kind == "article", SearchDocument.ref_id == article_id
        )
    )
    if article is None or article.status != "published":
        return
    db.add(
        SearchDocument(
            tenant_id=tenant_id,
            kind="article",
            ref_id=article.id,
            slug=article.slug,
            title=article.title,
            body=article.body_md[:8000],
            context="Article",
            embedding=article.embedding,
        )
    )
    await db.flush()


# --- Events -------------------------------------------------------------------------------


class InvalidEvent(AppError):
    status_code = 422
    code = "invalid_event"


async def record_event(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    *,
    type_: str,
    issue_id: uuid.UUID,
    step_no: int | None,
    session_id: str | None,
    customer_id: uuid.UUID | None,
) -> HelpEvent:
    tree = await published_tree(db)
    node = tree.by_id.get(issue_id)
    if node is None or node.depth != 3:
        raise NotFoundError("Issue not found.")
    if type_ == "issue_view":
        step_no = None
    elif step_no is None:
        raise InvalidEvent("step_no is required for step feedback.")
    else:
        count = len(await steps_for(db, node.id))
        if step_no > count:
            raise InvalidEvent("That step doesn't exist.")
    event = HelpEvent(
        tenant_id=tenant_id,
        type=type_,
        issue_node_id=node.id,
        issue_lineage_id=node.lineage_id,
        step_no=step_no,
        session_id=session_id,
        customer_id=customer_id,
    )
    db.add(event)
    await db.flush()
    return event
