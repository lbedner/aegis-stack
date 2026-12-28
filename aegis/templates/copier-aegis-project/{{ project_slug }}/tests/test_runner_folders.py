"""The dev runner's container sees the folders its work needs, at the paths
they have on the host, and no more: mounting the whole home had Docker
follow every file change in it."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess

import pytest

from app.components.runner.client import Runner
from scripts import runner_folders


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A home of its own, and serve run from a project with no runner set
    up."""
    home, project = tmp_path / "home", tmp_path / "app"
    home.mkdir()
    project.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(project)
    return home


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return _repository(tmp_path / "service")


def _git(repo: Path, *args: str) -> None:
    who = ["-c", "user.name=a", "-c", "user.email=a@example.com"]
    subprocess.run(["git", "-C", str(repo), *who, *args], check=True)


def _repository(folder: Path) -> Path:
    folder.mkdir()
    _git(folder, "init", "-q")
    _git(folder, "commit", "-q", "--allow-empty", "-m", "first")
    return folder


def _set_up(**env: object) -> None:
    lines = [f"{key}={value}" for key, value in env.items()]
    Path(".env.runner").write_text("\n".join(lines))


def _mounted() -> dict[str, bool]:
    """What the runner is given, read back from the file compose is handed,
    each at its own path; whether it may write there."""
    flag, file = runner_folders.compose_args()
    assert flag == "-f"
    volumes = json.loads(Path(file).read_text())["services"]["runner"]["volumes"]
    assert all(v["type"] == "bind" and v["source"] == v["target"] for v in volumes)
    return {v["source"]: not v.get("read_only", False) for v in volumes}


def test_a_runner_nobody_set_up_is_given_nothing(home: Path) -> None:
    assert runner_folders.compose_args() == []
    assert list(home.iterdir()) == []


def test_it_is_given_its_repository_its_worktrees_and_the_agents_folder(
    home: Path, repo: Path
) -> None:
    """The worktrees where the runner keeps them, made here: Docker would
    make a missing folder root's."""
    _set_up(RUNNER_REPO=repo)

    kept = Runner(url="", token="", actions=[], command=[], repo=repo).home
    assert list(_mounted()) == [str(repo), str(kept), str(home / ".claude")]
    assert kept is not None and kept.is_dir()


def test_worktrees_kept_elsewhere_and_other_folders_are_given_by_name(
    repo: Path, tmp_path: Path
) -> None:
    kept, one, two = (tmp_path / name for name in ("kept", "one", "two"))
    one.mkdir()
    two.mkdir()
    _set_up(RUNNER_REPO=repo, RUNNER_WORKTREES=kept, RUNNER_FOLDERS=f"{one}, {two}")

    assert list(_mounted())[:4] == [str(repo), str(kept), str(one), str(two)]


@pytest.mark.parametrize("name", ["RUNNER_REPO", "RUNNER_FOLDERS"])
def test_a_folder_that_is_a_worktree_brings_the_history_it_is_of(
    name: str, repo: Path, tmp_path: Path
) -> None:
    linked = tmp_path / "linked"
    _git(repo, "worktree", "add", "-q", str(linked))
    _set_up(**{name: linked})

    assert {str(linked), str(repo / ".git")} <= set(_mounted())


def test_git_is_given_who_commits_and_cannot_change_it(home: Path, repo: Path) -> None:
    (home / ".gitconfig").write_text("[user]\n\tname = a\n")
    _set_up(RUNNER_REPO=repo)

    assert _mounted()[str(home / ".gitconfig")] is False


def test_what_cannot_be_mounted_is_said_and_left_out(
    home: Path, repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Handed to compose, one would stop the whole stack from starting."""
    (tmp_path / "file").write_text("")
    gone, under_a_file = tmp_path / "gone", tmp_path / "file" / "kept"
    _set_up(
        RUNNER_REPO=repo, RUNNER_WORKTREES=under_a_file, RUNNER_FOLDERS=f"{gone},here"
    )

    assert list(_mounted()) == [str(repo), str(home / ".claude")]
    said = capsys.readouterr().out
    assert all(f"not given {name}" in said for name in (under_a_file, gone, "here"))


def test_the_older_file_still_names_the_repository(repo: Path) -> None:
    Path(".env.meetings-runner").write_text(f"MEETINGS_RUNNER_REPO={repo}\n")

    assert str(repo) in _mounted()
