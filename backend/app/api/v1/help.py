"""Public help centre (M5): the published issue tree, KB articles, search and events.

No sign-in is needed; the tenant is the portal's subdomain slug in the path. Unknown or
suspended tenants are 404. Only the published tree's active nodes and published
articles are ever returned.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.api.deps import DB
from app.core.errors import NotFoundError
from app.core.security import decode_access_token
from app.schemas.help import (
    Accepted,
    ArticlePage,
    ArticleRef,
    CategoryCard,
    CategoryPage,
    GroupSection,
    HelpEventIn,
    HelpHome,
    IssueLink,
    IssuePage,
    NodeRef,
    PublicStep,
    PublicTree,
    RelatedIssue,
    SearchResult,
    SearchResults,
    TreeCategory,
    TreeGroup,
    TreeIssue,
)
from app.services import help_centre
from app.services.help_centre import PublishedTree

router = APIRouter(prefix="/portal/tenants/{slug}/help", tags=["help-centre"])
_optional_bearer = HTTPBearer(auto_error=False)


def _link(node: object) -> IssueLink:
    return IssueLink.model_validate(node, from_attributes=True)


async def _tree(db: DB, slug: str) -> tuple[uuid.UUID, PublishedTree]:
    tenant = await help_centre.bind_public_tenant(db, slug)
    return tenant.id, await help_centre.published_tree(db)


@router.get("", response_model=HelpHome, summary="Help centre home: topic cards")
async def get_help_home(slug: str, db: DB) -> HelpHome:
    _, tree = await _tree(db, slug)
    cards = []
    for category in tree.children(None):
        issues = tree.issues_under(category)
        cards.append(
            CategoryCard(
                id=category.id,
                slug=category.slug,
                title=category.title,
                description=category.description,
                icon=category.icon,
                issue_count=len(issues),
                top_issues=[_link(i) for i in issues[:3]],
            )
        )
    return HelpHome(has_tree=tree.version is not None, categories=cards)


@router.get("/tree", response_model=PublicTree, summary="The whole published tree (for pickers)")
async def get_help_tree(slug: str, db: DB) -> PublicTree:
    _, tree = await _tree(db, slug)
    return PublicTree(
        categories=[
            TreeCategory(
                id=c.id,
                slug=c.slug,
                title=c.title,
                groups=[
                    TreeGroup(
                        id=g.id,
                        slug=g.slug,
                        title=g.title,
                        issues=[
                            TreeIssue(id=i.id, slug=i.slug, title=i.title)
                            for i in tree.children(g.id)
                        ],
                    )
                    for g in tree.children(c.id)
                ],
            )
            for c in tree.children(None)
        ]
    )


@router.get(
    "/categories/{category_slug}",
    response_model=CategoryPage,
    summary="A category with its groups and issues",
)
async def get_help_category(slug: str, category_slug: str, db: DB) -> CategoryPage:
    _, tree = await _tree(db, slug)
    category = tree.by_slug.get(category_slug)
    if category is None or category.depth != 1:
        raise NotFoundError("Topic not found.")
    return CategoryPage(
        id=category.id,
        slug=category.slug,
        title=category.title,
        description=category.description,
        groups=[
            GroupSection(
                id=g.id, slug=g.slug, title=g.title, issues=[_link(i) for i in tree.children(g.id)]
            )
            for g in tree.children(category.id)
        ],
    )


@router.get("/issues/{issue_slug}", response_model=IssuePage, summary="An issue with its fix steps")
async def get_help_issue(slug: str, issue_slug: str, db: DB) -> IssuePage:
    _, tree = await _tree(db, slug)
    issue = tree.by_slug.get(issue_slug)
    if issue is None or issue.depth != 3:
        raise NotFoundError("Issue not found.")
    category, group = tree.ancestors(issue)
    steps = await help_centre.steps_for(db, issue.id)
    related = await help_centre.related_articles(db, issue.id)
    return IssuePage(
        id=issue.id,
        slug=issue.slug,
        title=issue.title,
        description=issue.description,
        category=NodeRef(slug=category.slug, title=category.title),
        group=NodeRef(slug=group.slug, title=group.title),
        steps=[
            PublicStep(
                step_no=step.step_no,
                instruction_md=step.instruction_md,
                article=ArticleRef(slug=article.slug, title=article.title) if article else None,
            )
            for step, article in steps
        ],
        related_articles=[ArticleRef(slug=d.slug, title=d.title) for d in related],
    )


@router.get(
    "/articles/{article_slug}", response_model=ArticlePage, summary="A published KB article"
)
async def get_help_article(slug: str, article_slug: str, db: DB) -> ArticlePage:
    await help_centre.bind_public_tenant(db, slug)
    article = await help_centre.get_article(db, article_slug)
    related = await help_centre.related_issues(db, article)
    return ArticlePage(
        slug=article.slug,
        title=article.title,
        body_md=article.body_md,
        updated_at=article.updated_at,
        related_issues=[
            RelatedIssue(slug=d.slug, title=d.title, context=d.context) for d in related
        ],
    )


@router.get(
    "/search", response_model=SearchResults, summary="Hybrid search over issues and articles"
)
async def search_help(
    slug: str,
    db: DB,
    q: str = Query(min_length=1, max_length=200),
    limit: int = Query(default=5, ge=1, le=20),
) -> SearchResults:
    tenant = await help_centre.bind_public_tenant(db, slug)
    issues, articles = await help_centre.search(db, tenant.id, q, limit)

    def out(h: help_centre.SearchHit) -> SearchResult:
        return SearchResult(
            slug=h.slug, title=h.title, context=h.context, excerpt=h.excerpt, score=h.score
        )

    return SearchResults(
        query=q, issues=[out(h) for h in issues], articles=[out(h) for h in articles]
    )


@router.post(
    "/events",
    response_model=Accepted,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Record an issue view or step feedback (anonymous or signed in)",
)
async def record_help_event(
    slug: str,
    body: HelpEventIn,
    db: DB,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_optional_bearer)],
) -> Accepted:
    tenant = await help_centre.bind_public_tenant(db, slug)
    customer_id = None
    claims = decode_access_token(credentials.credentials) if credentials else None
    # Attribution only: a customer token of this tenant tags the event; anything else
    # (no token, expired, staff, another tenant) just makes it anonymous.
    if claims and claims.principal_type == "customer" and claims.tenant_id == tenant.id:
        customer_id = claims.principal_id
    await help_centre.record_event(
        db,
        tenant.id,
        type_=body.type,
        issue_id=body.issue_id,
        step_no=body.step_no,
        session_id=body.session_id,
        customer_id=customer_id,
    )
    await db.commit()
    return Accepted()
