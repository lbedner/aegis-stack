"""``aegis update`` on projects generated from this repository: one from an
old commit, one from HEAD (``conftest.py`` generates each once a session)."""

import subprocess
from pathlib import Path

import pytest

from aegis.core.copier_manager import load_copier_answers
from tests._git import git, repo

# Mark all tests in this module as slow (skip with: pytest -m "not slow")
pytestmark = [pytest.mark.slow, pytest.mark.integration]


def run_update(
    project: Path, template: Path, *args: str
) -> subprocess.CompletedProcess[str]:
    """Update ``project`` from ``template``, with ``args`` as well."""
    cmd = ["aegis", "update", "--template-path", str(template), "--yes", *args]
    return subprocess.run(cmd, cwd=project, capture_output=True, text=True)


def find_rej_files(project: Path) -> list[Path]:
    """Find all .rej conflict files in project."""
    return list(project.rglob("*.rej"))


def test_init_at_an_older_version(tmp_path: Path, old_commit_hash: str) -> None:
    # Python 3.11, which the older templates run on.
    options = ["--python-version", "3.11", "--no-interactive", "--yes"]
    result = subprocess.run(
        ["aegis", "init", "demo", "--to-version", old_commit_hash, *options],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "Template Version:" in result.stdout
    answers = load_copier_answers(tmp_path / "demo")
    assert answers["_commit"] == old_commit_hash


def test_an_update_to_head(
    updatable_project: Path, template_path: Path, head_commit_hash: str
) -> None:
    before = git(updatable_project, "rev-parse", "HEAD")
    result = run_update(
        updatable_project, template_path, "--to-version", head_commit_hash
    )
    assert result.returncode == 0, result.stderr
    for said in (
        "Version Information:",
        "Current Template:",
        "Target Template:",
        "Backup created: aegis-backup-",
        "Running post-generation tasks...",
        "Update completed successfully!",
    ):
        assert said in result.stdout
    # The backup goes once it is not needed; the project's history stays.
    assert git(updatable_project, "tag", "-l", "aegis-backup-*") == ""
    git(updatable_project, "merge-base", "--is-ancestor", before, "HEAD")


def test_an_update_keeps_what_the_user_wrote(
    updatable_project: Path, template_path: Path, head_commit_hash: str
) -> None:
    """A conflict, if HEAD changed the same file, does not fail the update."""
    readme = updatable_project / "README.md"
    readme.write_text("# COMPLETELY CUSTOM README\n\nUser-specific content.\n")
    git(updatable_project, "commit", "-am", "User modification")

    result = run_update(
        updatable_project, template_path, "--to-version", head_commit_hash
    )
    assert result.returncode == 0, result.stderr
    assert "# COMPLETELY CUSTOM README" in readme.read_text()
    rejected = [f.name for f in find_rej_files(updatable_project)]
    assert [name for name in rejected if name not in result.stdout] == []


def test_a_project_at_the_target_is_left_as_it_is(
    head_project: Path, template_path: Path, head_commit_hash: str
) -> None:
    result = run_update(head_project, template_path, "--to-version", head_commit_hash)
    assert result.returncode == 0, result.stderr
    assert "Project is already at the target commit" in result.stdout


def test_a_project_at_the_newest_version_runs_nothing(
    head_project: Path, template_path: Path
) -> None:
    result = run_update(head_project, template_path)
    assert result.returncode == 0, result.stderr
    assert "Running post-generation tasks..." not in result.stdout


@pytest.mark.parametrize("by_tag", [False, True], ids=["commit", "tag"])
def test_a_downgrade_is_refused(
    head_project: Path, template_path: Path, old_commit_hash: str, by_tag: bool
) -> None:
    """Copier does not support one."""
    last_tag = ("describe", "--tags", "--abbrev=0", old_commit_hash)
    target = git(template_path, *last_tag) if by_tag else old_commit_hash
    result = run_update(head_project, template_path, "--to-version", target)
    assert result.returncode == 1
    assert "Downgrade not supported" in result.stderr
    assert f"Target Template:  {target}" in result.stdout


def test_uncommitted_changes_are_refused(
    head_project: Path, template_path: Path
) -> None:
    readme = head_project / "README.md"
    readme.write_text(readme.read_text() + "\nTest change")
    result = run_update(head_project, template_path)
    assert result.returncode == 1
    assert "Git tree has uncommitted changes" in result.stderr


def test_a_version_that_does_not_exist_is_refused(
    head_project: Path, template_path: Path
) -> None:
    result = run_update(head_project, template_path, "--to-version", "no-such-version")
    assert result.returncode == 1
    assert "Cannot resolve no-such-version to a commit" in result.stderr


def test_a_template_that_does_not_exist_is_refused(head_project: Path) -> None:
    result = run_update(head_project, Path("/nonexistent/template"))
    assert result.returncode == 1
    assert "Template path does not exist: /nonexistent/template" in result.stderr


def test_a_project_copier_did_not_generate_is_refused(
    tmp_path: Path, template_path: Path
) -> None:
    repo(tmp_path, {"README.md": "# Fake Project\n"})
    result = run_update(tmp_path, template_path)
    assert result.returncode == 1
    assert "was not generated with Copier" in result.stderr
