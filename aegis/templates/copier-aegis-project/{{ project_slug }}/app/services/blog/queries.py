"""Reads that span a page of posts rather than one. Writes stay in
``service.py``.

Both of these replaced a per-row query: tags were fetched one post at a
time while building a listing, and the health summary issued one COUNT
per status. A 20-post page cost 22 queries and ``page_size`` allows 100.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, or_
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.blog.models import BlogPost, BlogPostTag, BlogTag
from app.services.shared.queries import within


async def tags_for_posts(
    db: AsyncSession, post_ids: list[int | None]
) -> dict[int, list[BlogTag]]:
    """Every listed post's tags in one query, grouped by post id.

    A post with no tags is absent from the mapping rather than present
    with an empty list, so callers use ``.get(post_id, [])``.
    """
    ids = [post_id for post_id in post_ids if post_id is not None]
    if not ids:
        return {}
    result = await db.exec(
        select(BlogPostTag.post_id, BlogTag)
        .join(BlogTag, BlogTag.id == BlogPostTag.tag_id)
        .where(BlogPostTag.post_id.in_(ids))  # type: ignore[attr-defined]
        .order_by(BlogTag.name)
    )
    grouped: dict[int, list[BlogTag]] = {}
    for post_id, tag in result.all():
        grouped.setdefault(post_id, []).append(tag)
    return grouped


async def count_posts_by_status(
    db: AsyncSession, since: datetime | None = None
) -> dict[str, int]:
    """One row per status, rather than one COUNT per status: posts written
    since ``since``, when given."""
    result = await db.exec(
        select(BlogPost.status, func.count())  # type: ignore[arg-type]
        .where(*within(BlogPost.created_at, since, None))
        .group_by(BlogPost.status)  # type: ignore[arg-type]
    )
    return {str(status): int(count) for status, count in result.all()}


async def tags_by_slugs_or_names(
    db: AsyncSession, slugs: list[str], names: list[str]
) -> list[BlogTag]:
    """Every tag matching any of the given slugs or names in one query."""
    if not slugs and not names:
        return []
    result = await db.exec(
        select(BlogTag).where(
            or_(col(BlogTag.slug).in_(slugs), col(BlogTag.name).in_(names))
        )
    )
    return list(result.all())
