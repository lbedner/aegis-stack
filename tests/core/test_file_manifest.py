"""What a spec's files are for: removing them when the spec is off."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from aegis.core.file_manifest import (
    FileManifest,
    apply_cleanup_path,
    iter_cleanup_paths,
)
from tests._files import read_tree, write_tree

AI = SimpleNamespace(
    files=FileManifest(
        primary=["app/services/ai", "app/cli/ai.py"],
        # An option's files that render whatever the option (auth's htmx
        # login pages, plain HTML) outlived a spec that was off (#814).
        extras={"ai_rag": ["app/services/rag"]},
    )
)


@pytest.mark.parametrize(
    ("spec", "selected", "removed"),
    [
        (AI, True, []),
        (AI, False, ["app/services/ai", "app/cli/ai.py", "app/services/rag"]),
        (SimpleNamespace(files=FileManifest()), False, []),
        (SimpleNamespace(), False, []),  # a spec with no manifest
    ],
)
def test_a_spec_that_is_off_owns_none_of_its_files(
    spec: SimpleNamespace, selected: bool, removed: list[str]
) -> None:
    assert list(iter_cleanup_paths(spec, selected=selected)) == removed


@pytest.mark.parametrize(
    ("path", "left"),
    [
        ("app/thing.py", {"app/auth/a.py", "app/auth/sub/b.py"}),
        ("app/auth", {"app/thing.py"}),
        ("app/none.py", {"app/thing.py", "app/auth/a.py", "app/auth/sub/b.py"}),
        ("none/", {"app/thing.py", "app/auth/a.py", "app/auth/sub/b.py"}),
    ],
)
def test_a_path_is_removed_whatever_it_is(
    tmp_path: Path, path: str, left: set[str]
) -> None:
    files = ("app/thing.py", "app/auth/a.py", "app/auth/sub/b.py")
    write_tree(tmp_path, dict.fromkeys(files, ""))
    apply_cleanup_path(tmp_path, path)
    assert set(read_tree(tmp_path)) == left
    assert (tmp_path / "app").is_dir()


def test_a_link_is_removed_and_what_it_points_at_is_not(tmp_path: Path) -> None:
    (tmp_path / "real.py").write_text("x")
    (tmp_path / "link.py").symlink_to(tmp_path / "real.py")
    apply_cleanup_path(tmp_path, "link.py")
    assert [path.name for path in tmp_path.iterdir()] == ["real.py"]
