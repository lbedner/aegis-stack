"""Attaching tags to a post, creating the ones that are new."""

from sqlmodel import delete
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.blog import queries as blog_queries
from app.services.blog.models import (
    BlogPostTag,
    BlogTag,
)

from .slugs import slugify


def _tag_parts(raw_slug: str) -> tuple[str, str]:
    slug = slugify(raw_slug)
    name = raw_slug.strip() or slug.replace("-", " ").title()
    return slug, name


def _pick_tag(matches: list[BlogTag], slug: str, name: str) -> BlogTag | None:
    by_slug = next((tag for tag in matches if tag.slug == slug), None)
    if by_slug:
        return by_slug
    return next((tag for tag in matches if tag.name == name), None)


async def get_or_create_tag(db: AsyncSession, raw_slug: str) -> BlogTag:
    slug, name = _tag_parts(raw_slug)
    matches = await blog_queries.tags_by_slugs_or_names(db, [slug], [name])
    existing = _pick_tag(matches, slug, name)
    if existing:
        return existing

    tag = BlogTag(name=name, slug=slug)
    db.add(tag)
    await db.flush()
    return tag


async def set_post_tags(db: AsyncSession, post_id: int, tag_slugs: list[str]) -> None:
    await db.exec(delete(BlogPostTag).where(BlogPostTag.post_id == post_id))
    seen: set[str] = set()
    pending: list[tuple[str, str]] = []
    for raw_slug in tag_slugs:
        slug, name = _tag_parts(raw_slug)
        if slug in seen:
            continue
        seen.add(slug)
        pending.append((slug, name))
    if not pending:
        await db.flush()
        return

    matches = await blog_queries.tags_by_slugs_or_names(
        db,
        [slug for slug, _ in pending],
        [name for _, name in pending],
    )
    seen_tag_ids: set[int | None] = set()
    for slug, name in pending:
        tag = _pick_tag(matches, slug, name)
        if tag is None:
            tag = BlogTag(name=name, slug=slug)
            db.add(tag)
            await db.flush()
            matches.append(tag)
        if tag.id in seen_tag_ids:
            continue
        seen_tag_ids.add(tag.id)
        db.add(
            BlogPostTag(
                post_id=post_id,
                tag_id=tag.id,  # type: ignore[arg-type]
            )
        )
    await db.flush()
