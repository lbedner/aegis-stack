"""Tests for blog API endpoints."""

import io
import json
from typing import Any
import zipfile

from fastapi.testclient import TestClient
import pytest

from tests._audit import has_roles
from tests._crud import Acts, Creates, Deletes, Lists, Thing, Updates

BLOG = "/api/v1/blog"


class Posts(Thing):
    path = f"{BLOG}/posts"
    needs = {"title": "Hello"}
    takes = {
        "slug": "hello-there",
        "excerpt": "Short intro",
        "content": "# Hello",
        "seo_title": "Hello, search",
        "seo_description": "What a search shows",
        "hero_image_url": "https://example.com/hero.png",
    }
    refuses = ({"title": ""},)
    listed_at = f"{BLOG}/admin/posts"
    # Every writer's drafts are in it, and with no roles everyone writes.
    shared = not has_roles()
    kept_from = 403


class TestPosts(Posts, Creates, Lists, Updates, Deletes):
    another = {"title": "Hello again"}
    changes = {"title": "Hello, world", "content": "# Hello, world"}
    changed_by = "PUT"

    def test_two_are_not_at_one_address(self, caller: TestClient) -> None:
        answers = [caller.post(self.path, json=self._all) for _ in range(2)]

        assert [answer.status_code for answer in answers] == [201, 409]


class TestPublish(Posts, Acts):
    action = "publish"
    leaves = {"status": "published"}


class TestArchive(Posts, Acts):
    action = "archive"
    leaves = {"status": "archived"}


def test_anyone_reads_a_post_while_it_is_published(
    authenticated_client: TestClient,
) -> None:
    writer = authenticated_client
    [post] = _write(writer, "hello")

    def shown() -> tuple[int, list[str]]:
        listed = writer.get(f"{BLOG}/posts", headers={"Authorization": ""}).json()
        assert listed["total"] == len(listed["posts"])
        one = writer.get(f"{BLOG}/posts/hello", headers={"Authorization": ""})
        return one.status_code, [post["slug"] for post in listed["posts"]]

    before = shown()
    writer.post(f"{BLOG}/posts/{post['id']}/publish")
    published = shown()
    writer.post(f"{BLOG}/posts/{post['id']}/archive")

    assert [before, published, shown()] == [(404, []), (200, ["hello"]), (404, [])]


class TestTags(Creates, Updates, Deletes):
    path = f"{BLOG}/tags"
    needs = {"name": "Product News"}
    takes = {"slug": "the-product"}
    refuses = ({"name": ""},)
    changes = {"name": "Products"}
    changed_by = "PUT"
    anyone_reads = True
    shared = not has_roles()
    kept_from = 403

    def test_its_slug_is_its_name(self, caller: TestClient) -> None:
        tag = self.send(caller, self.path, self.needs)

        assert tag.json()["slug"] == "product-news"


def _write(writer: TestClient, *slugs: str) -> list[dict[str, Any]]:
    """A draft at each of ``slugs``."""
    posts = [
        writer.post(
            f"{BLOG}/posts", json={"title": "Hello", "slug": slug, "content": "# Hello"}
        )
        for slug in slugs
    ]
    assert [post.status_code for post in posts] == [201] * len(slugs)
    return [post.json() for post in posts]


def _zipped(**posts: str) -> bytes:
    """A zip of markdown files, each a title at its slug."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for slug, title in posts.items():
            zf.writestr(f"{slug}.md", _markdown(slug, title))
    return buf.getvalue()


def _markdown(slug: str, title: str) -> str:
    return f"---\ntitle: {title}\nslug: {slug}\n---\nContent of {title}"


def _read_in(
    writer: TestClient, name: str, data: bytes, **asked: str
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """What importing the file ``name`` says it did, and every post after."""
    answer = writer.post(f"{BLOG}/import", files={"file": (name, data)}, params=asked)
    assert answer.status_code == 200, answer.text
    listed = writer.get(f"{BLOG}/admin/posts", params={"page_size": 100}).json()
    return answer.json(), {post["slug"]: post for post in listed["posts"]}


NONE = {"created": 0, "updated": 0, "skipped": 0, "failed": 0, "errors": []}


def test_exported_as_markdown_it_is_a_zip_of_a_file_each(
    authenticated_client: TestClient,
) -> None:
    _write(authenticated_client, "one", "two")

    answer = authenticated_client.get(f"{BLOG}/export", params={"format": "markdown"})

    assert answer.status_code == 200
    assert answer.headers["Content-Type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(answer.content)) as zf:
        assert zf.namelist() == ["one.md", "two.md"]
        assert "title: Hello" in zf.read("one.md").decode("utf-8")


@pytest.mark.parametrize(
    ("asked", "exported"),
    [({}, ["one", "two"]), ({"status_filter": "published"}, ["two"])],
)
def test_exported_as_json_they_are_a_list_the_oldest_first(
    authenticated_client: TestClient, asked: dict[str, str], exported: list[str]
) -> None:
    _, two = _write(authenticated_client, "one", "two")
    authenticated_client.post(f"{BLOG}/posts/{two['id']}/publish")

    answer = authenticated_client.get(
        f"{BLOG}/export", params={"format": "json", **asked}
    )

    assert answer.status_code == 200
    assert answer.headers["Content-Type"] == "application/json"
    assert [post["slug"] for post in answer.json()] == exported


@pytest.mark.parametrize(
    ("name", "data", "titles"),
    [
        ("posts.zip", _zipped(one="One", two="Two"), {"one": "One", "two": "Two"}),
        (
            "posts.json",
            b'[{"title": "One", "slug": "one"}, {"title": "Two", "slug": "two"}]',
            {"one": "One", "two": "Two"},
        ),
        ("post.md", _markdown("one", "One").encode(), {"one": "One"}),
    ],
    ids=["zip", "json", "markdown"],
)
def test_an_import_makes_each_post_in_the_file(
    authenticated_client: TestClient, name: str, data: bytes, titles: dict[str, str]
) -> None:
    said, posts = _read_in(authenticated_client, name, data)

    assert said == NONE | {"created": len(titles)}
    assert {slug: post["title"] for slug, post in posts.items()} == titles


def test_an_import_keeps_each_posts_status_and_makes_its_tags(
    authenticated_client: TestClient,
) -> None:
    sent = {
        "title": "One",
        "slug": "one",
        "status": "published",
        "tag_slugs": ["a", "b"],
    }

    _, posts = _read_in(authenticated_client, "p.json", json.dumps([sent]).encode())

    assert posts["one"]["status"] == "published"
    assert [tag["slug"] for tag in posts["one"]["tags"]] == ["a", "b"]
    tags = authenticated_client.get(f"{BLOG}/tags").json()["tags"]
    assert {tag["slug"] for tag in tags} == {"a", "b"}


@pytest.mark.parametrize(
    ("name", "held", "said"),
    [
        ("posts.txt", b"some content", "Unsupported file type"),
        ("posts.json", b"{}", ""),
        ("posts.json", b"not json", ""),
        ("posts.json", b'[{"title": 3}]', ""),
        ("posts.zip", b"not a zip", "Unreadable zip"),
        ("post.md", b"\xff", ""),
        ("post.md", b"---\ntitle: [\n---\nHello", "Unreadable frontmatter"),
    ],
)
def test_an_import_it_can_not_read_is_refused(
    name: str, held: bytes, said: str, authenticated_client: TestClient
) -> None:
    answer = authenticated_client.post(
        f"{BLOG}/import", files={"file": (name, held, "text/plain")}
    )

    assert answer.status_code == 400, answer.text
    assert said in str(answer.json()["detail"])


def test_an_import_told_to_fail_at_a_taken_address_does(
    authenticated_client: TestClient,
) -> None:
    _write(authenticated_client, "taken")

    answer = authenticated_client.post(
        f"{BLOG}/import?on_conflict=fail",
        files={"file": ("taken.md", b"---\ntitle: Taken\n---\nHello", "text/plain")},
    )

    assert answer.status_code == 409, answer.text


@pytest.mark.parametrize(
    ("asked", "said", "left"),
    [
        ({}, "skipped", ("Hello", "# Hello")),
        ({"on_conflict": "skip"}, "skipped", ("Hello", "# Hello")),
        ({"on_conflict": "overwrite"}, "updated", ("New", "Content of New")),
    ],
)
def test_an_import_at_a_taken_address_does_as_it_is_told(
    authenticated_client: TestClient,
    asked: dict[str, str],
    said: str,
    left: tuple[str, str],
) -> None:
    _write(authenticated_client, "taken")

    told, posts = _read_in(
        authenticated_client, "posts.zip", _zipped(taken="New"), **asked
    )

    assert told == NONE | {said: 1}
    assert [(p["title"], p["content"]) for p in posts.values()] == [left]
