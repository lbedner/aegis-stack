"""The ``blog`` commands: a post or a tag is changed by its slug, and one there
is none of exits 1; what ``import`` cannot take in, it says."""

import contextlib
from pathlib import Path
from typing import Any

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession
import typer

from app.cli import blog, blog_transfer
from app.core import db
from app.services.blog.constants import ImportConflictPolicy
from app.services.blog.models import BlogPost, BlogTag
from app.services.blog.schemas import BlogPostCreate, BlogTagCreate
from app.services.blog.service import BlogService
from tests._session import in_turn, opens, rows_of


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("post.md", b"---\ntitle: [\n---\nHello"),
        ("post.md", b"\xff\xfe"),
        ("posts.json", b"not json"),
        ("posts.zip", b"not a zip"),
    ],
)
@pytest.mark.parametrize("whole_folder", [False, True])
async def test_a_file_it_can_not_read_is_named(
    name: str,
    content: bytes,
    whole_folder: bool,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    if whole_folder and not name.endswith(".md"):
        pytest.skip("a folder is read for its .md files")
    (tmp_path / name).write_bytes(content)

    with pytest.raises(typer.Exit) as left:
        await blog_transfer._import(
            str(tmp_path if whole_folder else tmp_path / name),
            ImportConflictPolicy.SKIP,
        )

    assert left.value.exit_code == 1
    assert name in capsys.readouterr().out.replace("\n", "")


@pytest.fixture
async def written(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> AsyncSession:
    """Two drafts, "first" and "second", and two tags, "news" and "docs"."""
    service = BlogService(async_db_session)
    for title in ("First", "Second"):
        await service.create_post(BlogPostCreate(title=title, content="Hello"))
    for name in ("News", "Docs"):
        await service.create_tag(BlogTagCreate(name=name))
    monkeypatch.setattr(db, "get_async_session", opens(async_db_session))
    return async_db_session


@in_turn
@pytest.mark.parametrize(
    ("command", "args", "left"),
    [
        (blog.publish, {}, [("first", "published"), ("second", "draft")]),
        (blog.archive, {}, [("first", "archived"), ("second", "draft")]),
        (blog.delete, {"yes": True}, [("second", "draft")]),
    ],
)
async def test_a_post_is_changed_by_its_slug(
    written: AsyncSession, command: Any, args: dict[str, Any], left: list[Any]
) -> None:
    with pytest.raises(typer.Exit) as missing:
        await command(slug="nope", **args)
    await command(slug="first", **args)

    assert missing.value.exit_code == 1
    posts = await rows_of(written, BlogPost)
    assert sorted((post.slug, post.status) for post in posts) == left


@in_turn
@pytest.mark.parametrize(
    ("command", "args", "left"),
    [
        (blog.tag_update, {"name": "Notes", "new_slug": "notes"}, ["docs", "notes"]),
        (blog.tag_delete, {"yes": True}, ["docs"]),
    ],
)
async def test_a_tag_is_changed_by_its_slug(
    written: AsyncSession, command: Any, args: dict[str, Any], left: list[str]
) -> None:
    with pytest.raises(typer.Exit) as missing:
        await command(slug="nope", **args)
    await command(slug="news", **args)

    assert missing.value.exit_code == 1
    assert sorted(tag.slug for tag in await rows_of(written, BlogTag)) == left


@in_turn
@pytest.mark.parametrize(("sure", "left"), [(False, (2, 2)), (True, (1, 1))])
async def test_it_is_asked_before_a_post_or_a_tag_goes(
    written: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    sure: bool,
    left: tuple[int, int],
) -> None:
    monkeypatch.setattr(typer, "confirm", lambda question: sure)

    for command, slug in ((blog.delete, "first"), (blog.tag_delete, "news")):
        with contextlib.suppress(typer.Exit):
            await command(slug=slug, yes=False)

    kept = [len(await rows_of(written, of)) for of in (BlogPost, BlogTag)]
    assert tuple(kept) == left


@pytest.mark.parametrize("taken", [{"name": "News"}, {"name": "Other", "slug": "docs"}])
async def test_a_tag_there_already_is_refused(
    written: AsyncSession, taken: dict[str, str]
) -> None:
    with pytest.raises(typer.Exit) as left:
        await blog.tag_create(**{"slug": None} | taken)  # type: ignore[arg-type]

    assert left.value.exit_code == 1


@in_turn
async def test_posts_are_shown_and_go_out_and_back_in(
    written: AsyncSession, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    await blog.publish(slug="first")
    capsys.readouterr()
    await blog.posts(status_filter="draft", tag=None, limit=20)
    drafts = capsys.readouterr().out
    await blog.post_show(slug="first")
    shown = capsys.readouterr().out
    out = tmp_path / "out"
    await blog.export(path=str(out), fmt="markdown", status_filter=None)
    await blog.delete(slug="first", yes=True)
    await blog.import_(path=str(out), on_conflict=ImportConflictPolicy.SKIP)

    assert "second" in drafts and "first" not in drafts
    assert "First" in shown and "published" in shown
    assert sorted(file.name for file in out.iterdir()) == ["first.md", "second.md"]
    posts = await rows_of(written, BlogPost)
    assert sorted(post.slug for post in posts) == ["first", "second"]
