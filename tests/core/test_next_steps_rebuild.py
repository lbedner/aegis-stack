"""What to do next, said after a project is made or changed.

What an add brought is not importable until the image is rebuilt, so the steps
say to rebuild first (#1523: the app crashed on a missing ``fastmcp`` after
``aegis add mcp``). Whether to is read from the project's dependencies before
and after (``project_deps``), not from each spec.
"""

from pathlib import Path

import pytest

from aegis.commands import update
from aegis.constants import Messages
from aegis.core import project_deps
from aegis.core.post_gen_tasks import next_steps
from tests._git import repo


@pytest.mark.parametrize(("ran_in", "cd"), [(".", "my-app"), ("here", "{root}/my-app")])
def test_the_cd_line_is_what_one_types_from_where_init_ran(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ran_in: str, cd: str
) -> None:
    (tmp_path / ran_in).mkdir(exist_ok=True)
    monkeypatch.chdir(tmp_path / ran_in)
    first = next_steps(tmp_path / "my-app")[0]
    assert first.strip() == f"cd {cd.format(root=tmp_path)}"


def test_a_rebuild_comes_first_and_only_where_one_is_needed(
    capsys: pytest.CaptureFixture[str],
) -> None:
    Messages.print_next_steps(rebuild=True)
    out = capsys.readouterr().out
    assert 0 < out.index("make rebuild") < out.index("make check")

    Messages.print_next_steps()
    assert "make rebuild" not in capsys.readouterr().out


def _project(path: Path, deps: list[str]) -> Path:
    listed = ", ".join(f'"{d}"' for d in deps)
    (path / "pyproject.toml").write_text(
        f'[project]\nname = "demo"\ndependencies = [{listed}]\n'
        '[dependency-groups]\ndev = ["pytest"]\n'
    )
    return path


def test_the_dependencies_are_what_the_image_installs(tmp_path: Path) -> None:
    """``[project].dependencies``; a dev group never reaches the image."""
    project = _project(tmp_path, ["fastapi>=0.1", "cryptography>=42"])

    assert project_deps.dependencies(project) == frozenset(
        {"fastapi>=0.1", "cryptography>=42"}
    )


def test_a_project_without_a_readable_pyproject_has_none(tmp_path: Path) -> None:
    assert project_deps.dependencies(tmp_path) == frozenset()
    (tmp_path / "pyproject.toml").write_text("not = [toml")
    assert project_deps.dependencies(tmp_path) == frozenset()


def test_a_conflicted_update_remembers_what_it_started_with(tmp_path: Path) -> None:
    """``aegis update --finish`` compares against the dependencies from
    before the update, not from before the finish."""
    repo(tmp_path, {"app.py": ""})  # the record lives in its git directory
    update._record_pending_update(
        tmp_path,
        target_ref="v1",
        template_root=tmp_path,
        backup_tag=None,
        target_commit="abc",
        installed=frozenset({"fastapi>=0.1"}),
    )

    pending = update.load_pending(tmp_path)

    assert pending is not None
    assert update.installed_before(pending) == frozenset({"fastapi>=0.1"})
