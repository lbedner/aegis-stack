"""Listing posts must cost the same whether the page holds one or fifty.

``list_posts`` mapped ``_post_response`` over the page, and that helper
fetches a post's tags by id - so a 20-post page issued 20 tag queries on
top of its own two, and ``page_size`` allows 100. The public ``/blog``
index pays it on every load.

The export path and the health summary had the same shape: a per-post
tag fetch in a loop, and one COUNT per status.
"""

import pytest
from queryspy import assert_max_queries
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.blog.schemas import BlogPostCreate
from app.services.blog.service import BlogService

POST_COUNT = 5


@pytest.fixture
def service(async_db_session: AsyncSession) -> BlogService:
    return BlogService(async_db_session)


async def _seed(service: BlogService) -> dict[str, set[str]]:
    """Posts that each carry tags, so a per-post fetch has work to do; the
    tags of each, by title."""
    tags = {f"Post {n}": {"news", f"topic-{n}"} for n in range(POST_COUNT)}
    for title, slugs in tags.items():
        created = await service.create_post(
            BlogPostCreate(title=title, content="body", tag_slugs=sorted(slugs))
        )
        await service.publish_post(created.id)
    return tags


@pytest.mark.parametrize("tag", [None, "news"])
async def test_a_page_of_posts_costs_a_fixed_number_of_queries(
    service: BlogService, tag: str | None
) -> None:
    """Count, page, tags. Three, regardless of how many posts land, and of
    the tag filter, which joins the tables the batch fetch uses. Each post
    gets its own tags: the part a batched fetch gets wrong."""
    tags = await _seed(service)

    with assert_max_queries(3):
        posts, total = await service.list_posts(page_size=50, tag=tag)

    assert total == POST_COUNT
    assert {post.title: {tag.slug for tag in post.tags} for post in posts} == tags


async def test_a_post_without_tags_still_lists(service: BlogService) -> None:
    """A grouped fetch returns no row for an untagged post, which is where a
    dict lookup raises instead of returning []."""
    await service.create_post(BlogPostCreate(title="Bare", content="b"))

    [post], total = await service.list_posts(page_size=50)

    assert (total, post.tags) == (1, [])


async def test_exporting_does_not_query_per_post(service: BlogService) -> None:
    tags = await _seed(service)

    with assert_max_queries(2):
        exported = await service.export_posts()

    assert {post.title: set(post.tag_slugs) for post in exported} == tags


async def test_the_health_summary_is_one_grouped_count(service: BlogService) -> None:
    """Was one COUNT per status. One grouped count carries all four, leaving
    the tag count and the stale-draft count as the only other queries; each
    row maps to its own field, which a refactor silently swaps."""
    ids = [
        (await service.create_post(BlogPostCreate(title=title, content="x"))).id
        for title in ("Draft", "One", "Two", "Archived", "Old", "Older")
    ]
    for post_id in ids[1:3]:
        await service.publish_post(post_id)
    for post_id in ids[3:]:
        await service.archive_post(post_id)

    with assert_max_queries(4):
        summary = await service.get_health_summary()

    assert summary.total_posts == 6
    assert summary.draft_posts == 1
    assert summary.published_posts == 2
    assert summary.archived_posts == 3
