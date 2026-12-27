"""Tests for blog service serialization (export/import format conversion)."""

from datetime import datetime
import io
import json
from typing import Any
import zipfile

import frontmatter
import pytest

from app.services.blog.constants import BlogPostStatus
from app.services.blog.domains.transfer.formats import (
    json_to_posts,
    markdown_to_post,
    post_to_markdown,
    posts_to_json,
    posts_to_zip,
    zip_to_posts,
)
from app.services.blog.schemas import ExportedPost

NOW = datetime.fromisoformat("2024-01-15T10:30:00")
COMPLETE = ExportedPost(
    title="Complete Post",
    slug="complete",
    excerpt="Short intro",
    content="# Hello\n\nFull content\nwith multiple lines",
    status=BlogPostStatus.PUBLISHED,
    author_name="Alice",
    created_at=NOW,
    updated_at=NOW,
    published_at=NOW,
    seo_title="SEO Title",
    seo_description="Meta description",
    hero_image_url="/images/hero.jpg",
    syndicate_targets=["devto", "hashnode"],
    canonical_url="https://pulse.example.com/blog/complete",
    tag_slugs=["news", "release"],
)
BARE = ExportedPost(title="Bare", slug="bare", content="1")


def test_markdown_names_each_field_in_its_frontmatter() -> None:
    """The names other sites' importers read (Dev.to and Hashnode take
    ``canonical_url`` from here)."""
    written = frontmatter.loads(post_to_markdown(COMPLETE))

    assert written.metadata == {
        "title": "Complete Post",
        "slug": "complete",
        "status": "published",
        "author_name": "Alice",
        "tags": ["news", "release"],
        "excerpt": "Short intro",
        "seo_title": "SEO Title",
        "seo_description": "Meta description",
        "hero_image_url": "/images/hero.jpg",
        "syndicate_targets": ["devto", "hashnode"],
        "canonical_url": "https://pulse.example.com/blog/complete",
        "created_at": "2024-01-15T10:30:00",
        "updated_at": "2024-01-15T10:30:00",
        "published_at": "2024-01-15T10:30:00",
    }
    assert written.content == COMPLETE.content


@pytest.mark.parametrize(
    ("front", "fallback_slug", "read"),
    [
        pytest.param(
            "title: Hugo Post\ndate: 2024-01-15\ndescription: Meta desc\n"
            "image: /cover.jpg\ndraft: false",
            None,
            {
                "title": "Hugo Post",
                "slug": "hugo-post",
                "seo_description": "Meta desc",
                "hero_image_url": "/cover.jpg",
                "status": "published",
                "published_at": datetime(2024, 1, 15),
            },
            id="hugo",
        ),
        pytest.param(
            "title: Astro Post\npubDate: 2024-02-20\ncoverImage: /astro-cover.jpg",
            None,
            {
                "title": "Astro Post",
                "published_at": datetime(2024, 2, 20),
                "hero_image_url": "/astro-cover.jpg",
            },
            id="astro",
        ),
        pytest.param(
            "title: Post\ndraft: true", None, {"status": "draft"}, id="jekyll-draft"
        ),
        pytest.param(
            'title: Post\ntags: "News, release, feature"',
            None,
            {"tag_slugs": ["news", "release", "feature"]},
            id="tags-in-a-string",
        ),
        pytest.param(
            "title: Post\ntags:\n  - News\n  - Release",
            None,
            {"tag_slugs": ["news", "release"]},
            id="tags-in-a-list",
        ),
        pytest.param(
            "title: Post",
            "2024-01-15-hello-world",
            {"slug": "hello-world"},
            id="slug-from-a-jekyll-file-name",
        ),
        pytest.param(
            "slug: derived-title",
            None,
            {"title": "Derived Title"},
            id="title-from-the-slug",
        ),
    ],
)
def test_markdown_from_another_site_is_read(
    front: str, fallback_slug: str | None, read: dict[str, Any]
) -> None:
    post = markdown_to_post(f"---\n{front}\n---\nContent", fallback_slug=fallback_slug)

    assert post.content == "Content"
    assert {name: getattr(post, name) for name in read} == read


def test_markdown_that_says_nothing_of_itself_still_has_a_title() -> None:
    post = markdown_to_post("---\n---\nContent")

    assert post.title
    assert post.content == "Content"


@pytest.mark.parametrize("post", [COMPLETE, BARE], ids=["complete", "bare"])
def test_a_post_comes_back_as_it_went_out(post: ExportedPost) -> None:
    """Through each format. ``canonical_url`` too: what an import does with
    it is the import's to say."""
    sent = post.model_dump()

    [from_json] = json_to_posts(posts_to_json([post]))
    [from_zip] = zip_to_posts(posts_to_zip([post]))

    assert markdown_to_post(post_to_markdown(post)).model_dump() == sent
    assert from_json.model_dump() == sent
    assert from_zip.model_dump() == sent


def test_json_is_a_list_of_every_post_in_order() -> None:
    written = json.loads(posts_to_json([COMPLETE, BARE]))

    assert [post["slug"] for post in written] == ["complete", "bare"]


def test_json_that_is_not_a_list_is_refused() -> None:
    with pytest.raises(ValueError, match="Expected a JSON array"):
        json_to_posts('{"title": "Single"}')


def test_two_posts_at_one_slug_are_two_files_in_the_zip() -> None:
    same = [ExportedPost(title=f"{n}", slug="same", content="x") for n in range(3)]

    with zipfile.ZipFile(io.BytesIO(posts_to_zip(same))) as zf:
        assert zf.namelist() == ["same.md", "same-2.md", "same-3.md"]


def test_a_zip_is_read_for_its_markdown_only() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("first.md", "---\ntitle: First\nslug: first\n---\nContent 1")
        # No slug of its own: the file's name is.
        zf.writestr("posts/2024-01-15-my-post.md", "---\ntitle: Second\n---\nContent 2")
        zf.writestr("readme.txt", "Ignore this")

    posts = zip_to_posts(buf.getvalue())

    assert [(p.title, p.slug) for p in posts] == [
        ("First", "first"),
        ("Second", "my-post"),
    ]
