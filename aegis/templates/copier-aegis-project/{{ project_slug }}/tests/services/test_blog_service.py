"""Tests for the BlogService business logic layer."""

from datetime import timedelta

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.time import utcnow
from app.services.blog.constants import BlogPostStatus, ImportConflictPolicy
from app.services.blog.domains.posts.tags import get_or_create_tag
from app.services.blog.domains.transfer import payloads
from app.services.blog.models import BlogPost, BlogTag
from app.services.blog.schemas import BlogPostCreate, BlogPostUpdate, ImportedPost
from app.services.blog.service import BlogService
from tests._session import rows_of


@pytest.fixture
def service(async_db_session: AsyncSession) -> BlogService:
    return BlogService(async_db_session)


async def test_create_post_assigns_slug_and_tags(service: BlogService) -> None:
    post = await service.create_post(
        BlogPostCreate(
            title="Hello World",
            content="# Hello",
            tag_slugs=["News", "news", "Release Notes"],
        )
    )

    assert post.slug == "hello-world"
    assert post.status == BlogPostStatus.DRAFT
    assert [tag.slug for tag in post.tags] == ["news", "release-notes"]


async def test_no_syndicate_targets_are_one_value(service: BlogService) -> None:
    """An empty list is stored as none; an update that says nothing of them
    leaves them."""
    empty = await service.create_post(
        BlogPostCreate(title="No Targets", syndicate_targets=[])
    )
    listed = await service.create_post(
        BlogPostCreate(title="Has Targets", syndicate_targets=["devto", "hashnode"])
    )
    renamed = await service.update_post(listed.id, BlogPostUpdate(title="Renamed"))
    cleared = await service.update_post(listed.id, BlogPostUpdate(syndicate_targets=[]))

    assert empty.syndicate_targets is None
    assert renamed is not None and cleared is not None
    assert renamed.syndicate_targets == ["devto", "hashnode"]
    assert cleared.syndicate_targets is None


async def test_slug_uniqueness_and_update(service: BlogService) -> None:
    first = await service.create_post(BlogPostCreate(title="First", slug="same"))
    await service.create_post(BlogPostCreate(title="Second", slug="other"))

    with pytest.raises(ValueError, match="Post slug already exists"):
        await service.update_post(first.id, BlogPostUpdate(slug="other"))

    updated = await service.update_post(
        first.id,
        BlogPostUpdate(title="First Updated", slug="first-updated", tag_slugs=["Docs"]),
    )

    assert updated is not None
    assert updated.title == "First Updated"
    assert updated.slug == "first-updated"
    assert [tag.slug for tag in updated.tags] == ["docs"]


async def test_an_export_names_the_author_and_not_their_account(
    service: BlogService,
) -> None:
    """``author_id`` is a row of this database: it means nothing in another."""
    post = await service.create_post(
        BlogPostCreate(title="Export Test"), author_id=1, author_name="Alice"
    )

    [exported] = await service.export_posts(slugs=[post.slug])

    assert exported.author_name == "Alice"
    assert "author_id" not in exported.model_dump()


async def test_an_import_told_to_fail_at_a_taken_slug_does(
    service: BlogService,
) -> None:
    await service.create_post(BlogPostCreate(title="First", slug="conflict"))

    with pytest.raises(ValueError, match="Post slug already exists"):
        await service.import_posts(
            [ImportedPost(title="Second", slug="conflict")],
            on_conflict=ImportConflictPolicy.FAIL,
        )

    [post], _ = await service.list_posts()
    assert post.title == "First"


async def test_one_post_that_fails_does_not_stop_an_import(
    service: BlogService, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.blog.domains.transfer import payloads

    set_post_tags = payloads.set_post_tags

    async def refusing(db: AsyncSession, post_id: int, slugs: list[str]) -> None:
        if slugs == ["bad"]:
            raise ValueError("no such tag")
        await set_post_tags(db, post_id, slugs)

    monkeypatch.setattr(payloads, "set_post_tags", refusing)

    result = await service.import_posts(
        [
            ImportedPost(title="Bad", slug="bad", tag_slugs=["bad"]),
            ImportedPost(title="No slug", slug=""),
        ]
    )

    assert (result.failed, result.created) == (1, 1)
    assert [(e.slug, e.message) for e in result.errors] == [("bad", "no such tag")]
    posts, _ = await service.list_posts()
    assert "no-slug" in [post.slug for post in posts]


async def test_the_posts_aggregate_counts_each_status_in_the_window(
    service: BlogService,
) -> None:
    """``blog.posts``: posts by status, written in the window; never a post."""
    from app.services.blog import aggregates

    published = await service.create_post(BlogPostCreate(title="One"))
    await service.publish_post(published.id)
    await service.create_post(BlogPostCreate(title="Two"))
    old = await service.create_post(BlogPostCreate(title="Old"))
    row = await service.db.get(BlogPost, old.id)
    assert row is not None
    row.created_at = utcnow() - timedelta(days=60)
    await service.db.commit()

    week = await aggregates.posts(service.db, 7)
    ever = await aggregates.posts(service.db, None)

    assert week.by_status == {"published": 1, "draft": 1}
    assert ever.by_status == {"published": 1, "draft": 2}


async def test_a_post_whose_tags_fail_is_not_half_imported(
    service: BlogService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reported failed, it is not there: neither made nor overwritten."""
    kept = ImportedPost(title="Kept", slug="kept", content="v1")
    await service.import_posts([kept])

    async def fails(*_: object) -> None:
        raise RuntimeError("tags are down")

    monkeypatch.setattr(payloads, "set_post_tags", fails)

    result = await service.import_posts(
        [
            kept.model_copy(update={"content": "v2"}),
            ImportedPost(title="New", slug="new", content="v1"),
        ],
        on_conflict=ImportConflictPolicy.OVERWRITE,
    )

    assert (result.failed, result.created, result.updated) == (2, 0, 0)
    posts = await rows_of(service.db, BlogPost)
    assert [(post.slug, post.content) for post in posts] == [("kept", "v1")]


async def test_get_or_create_tag_matches_existing_tag_by_name(
    service: BlogService,
) -> None:
    existing = BlogTag(name="AI", slug="artificial-intelligence")
    service.db.add(existing)
    await service.db.flush()

    matched = await get_or_create_tag(service.db, "AI")

    assert existing.id is not None
    assert matched.id == existing.id
    assert matched.slug == "artificial-intelligence"
    assert len(await rows_of(service.db, BlogTag)) == 1
