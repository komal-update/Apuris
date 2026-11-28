"""Knowledge-base articles (M4). Owners and admins (`kb:write`) edit; others read."""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.deps import DB, Staff, require_permission
from app.schemas.issue_tree import KbArticleCreate, KbArticleList, KbArticleOut, KbArticleUpdate
from app.services import kb

router = APIRouter(tags=["kb"])

Read = Annotated[Staff, Depends(require_permission("kb:read"))]
Write = Annotated[Staff, Depends(require_permission("kb:write"))]


@router.get("/kb-articles", response_model=KbArticleList, summary="Knowledge-base articles")
async def list_kb_articles(
    db: DB,
    _: Read,
    status_filter: Literal["draft", "published"] | None = Query(default=None, alias="status"),
) -> KbArticleList:
    return KbArticleList(
        items=[KbArticleOut.model_validate(a) for a in await kb.list_articles(db, status_filter)]
    )


@router.post(
    "/kb-articles",
    response_model=KbArticleOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create a draft article",
)
async def create_kb_article(body: KbArticleCreate, db: DB, staff: Write) -> KbArticleOut:
    article = await kb.create(db, staff.tenant.id, body.model_dump(), staff.actor)
    out = KbArticleOut.model_validate(article)
    await db.commit()
    return out


@router.get("/kb-articles/{article_id}", response_model=KbArticleOut, summary="One article")
async def get_kb_article(article_id: uuid.UUID, db: DB, _: Read) -> KbArticleOut:
    return KbArticleOut.model_validate(await kb.get(db, article_id))


@router.patch(
    "/kb-articles/{article_id}",
    response_model=KbArticleOut,
    summary="Edit an article (re-embeds it)",
)
async def update_kb_article(
    article_id: uuid.UUID, body: KbArticleUpdate, db: DB, staff: Write
) -> KbArticleOut:
    article = await kb.update(
        db, staff.tenant.id, article_id, body.model_dump(exclude_unset=True), staff.actor
    )
    out = KbArticleOut.model_validate(article)
    await db.commit()
    return out


@router.post(
    "/kb-articles/{article_id}/publish", response_model=KbArticleOut, summary="Publish an article"
)
async def publish_kb_article(article_id: uuid.UUID, db: DB, staff: Write) -> KbArticleOut:
    article = await kb.set_status(db, staff.tenant.id, article_id, "published", staff.actor)
    out = KbArticleOut.model_validate(article)
    await db.commit()
    return out


@router.post(
    "/kb-articles/{article_id}/unpublish",
    response_model=KbArticleOut,
    summary="Move an article back to draft",
)
async def unpublish_kb_article(article_id: uuid.UUID, db: DB, staff: Write) -> KbArticleOut:
    article = await kb.set_status(db, staff.tenant.id, article_id, "draft", staff.actor)
    out = KbArticleOut.model_validate(article)
    await db.commit()
    return out


@router.delete(
    "/kb-articles/{article_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Delete an article"
)
async def delete_kb_article(article_id: uuid.UUID, db: DB, staff: Write) -> Response:
    await kb.delete(db, staff.tenant.id, article_id, staff.actor)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
