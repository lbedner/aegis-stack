"""``blog import``: what it cannot take in, it says, and exits 1."""

from pathlib import Path

import pytest
import typer

from app.cli import blog_transfer
from app.services.blog.constants import ImportConflictPolicy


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
