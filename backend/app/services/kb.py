"""Knowledge-base articles (M4): a markdown body, draft or published, with an embedding
computed on every save for search (M5)."""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError
from app.models import KbArticle
from app.services.audit import Actor, record
from app.services.embeddings import embed_one
from app.services.help_centre import index_article


async def list_articles(db: AsyncSession, status: str | None = None) -> list[KbArticle]:
    q = select(KbArticle).order_by(KbArticle.updated_at.desc(), KbArticle.title)
    if status:
        q = q.where(KbArticle.status == status)
    return list((await db.execute(q)).scalars())


async def get(db: AsyncSession, article_id: uuid.UUID) -> KbArticle:
    article = await db.get(KbArticle, article_id)
    if article is None:
        raise NotFoundError("Article not found.")
    return article


async def _slug(db: AsyncSession, title: str, exclude: uuid.UUID | None = None) -> str:
    from apuris_ml.naming import slugify

    rows = await db.execute(select(KbArticle.id, KbArticle.slug))
    taken = {slug for article_id, slug in rows if article_id != exclude}
    return slugify(title, taken, limit=70)


def _embedding_text(article: KbArticle) -> str:
    return f"{article.title}. {article.body_md[:2000]}"


async def create(
    db: AsyncSession, tenant_id: uuid.UUID, data: dict[str, Any], actor: Actor
) -> KbArticle:
    article = KbArticle(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        title=data["title"],
        slug=await _slug(db, data["title"]),
        body_md=data.get("body_md", ""),
        status="draft",
        updated_by=actor.id if actor.type == "user" else None,
    )
    article.embedding = await embed_one(_embedding_text(article))
    db.add(article)
    await db.flush()
    record(
        db,
        tenant_id=tenant_id,
        actor=actor,
        action="kb_article.created",
        entity="kb_article",
        entity_id=article.id,
    )
    return article


async def update(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    article_id: uuid.UUID,
    data: dict[str, Any],
    actor: Actor,
) -> KbArticle:
    article = await get(db, article_id)
    changed = [f for f in ("title", "body_md") if f in data and getattr(article, f) != data[f]]
    for field in changed:
        setattr(article, field, data[field])
    if "title" in changed:
        article.slug = await _slug(db, article.title, exclude=article.id)
    if changed:
        article.embedding = await embed_one(_embedding_text(article))
        article.updated_by = actor.id if actor.type == "user" else None
        record(
            db,
            tenant_id=tenant_id,
            actor=actor,
            action="kb_article.updated",
            entity="kb_article",
            entity_id=article.id,
            diff={"fields": changed},
        )
    await db.flush()
    if changed:
        await index_article(db, tenant_id, article, article.id)
    return article


async def set_status(
    db: AsyncSession, tenant_id: uuid.UUID, article_id: uuid.UUID, status: str, actor: Actor
) -> KbArticle:
    article = await get(db, article_id)
    if article.status != status:
        article.status = status
        article.published_at = datetime.now(UTC) if status == "published" else None
        record(
            db,
            tenant_id=tenant_id,
            actor=actor,
            action=f"kb_article.{'published' if status == 'published' else 'unpublished'}",
            entity="kb_article",
            entity_id=article.id,
        )
    await db.flush()
    await index_article(db, tenant_id, article, article.id)
    return article


async def delete(
    db: AsyncSession, tenant_id: uuid.UUID, article_id: uuid.UUID, actor: Actor
) -> None:
    article = await get(db, article_id)
    await db.delete(article)  # linked fix steps keep their text; the link is cleared
    record(
        db,
        tenant_id=tenant_id,
        actor=actor,
        action="kb_article.deleted",
        entity="kb_article",
        entity_id=article_id,
        diff={"title": article.title},
    )
    await db.flush()
    await index_article(db, tenant_id, None, article_id)
