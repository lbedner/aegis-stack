"""What a runner pushes: how many commits a branch has left to push, the
branch sent to GitHub and its pull request opened, and the branch caught up
where it moved on there. Against a real git remote, at a place named like
GitHub's."""

import json
from pathlib import Path
import subprocess
from typing import Any

import httpx
import pytest

from app.components.runner import branches, protocol
from app.components.runner.client import Runner
from tests._github import answering
from tests._runner import (
    PROMPT,
    PULL,
    WORK,
    a_repository,
    a_runner,
    cloned,
    git,
    handed,
    posted,
    python,
)

# Commits what it was asked as NOTES.md where it runs, and answers as a
# coding agent does.
COMMIT = python(
    "import json, subprocess, sys; open('NOTES.md', 'a').write(sys.argv[1] + chr(10));"
    " git = ['git', '-c', 'user.email=t@t', '-c', 'user.name=t'];"
    " subprocess.run([*git, 'add', '-A'], check=True);"
    " subprocess.run([*git, 'commit', '-qm', 'Ship the export' + chr(10) + chr(10)"
    " + 'It ships on Thursdays.'], check=True);"
    " print(json.dumps({'result': 'Committed'}))",
    "{prompt}",
)


@pytest.fixture
def github(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A repository as the runner's clone has it for its remote, at a place
    named like GitHub's (``acme/app``), which a push over HTTPS reaches."""
    remote = tmp_path / "github.com" / "acme" / "app.git"
    cloned(a_repository(tmp_path / "repo"), remote, "--bare")
    monkeypatch.setattr(branches, "GITHUB_GIT", f"{tmp_path}/github.com/{{slug}}.git")
    return remote


@pytest.fixture
def clone(github: Path, tmp_path: Path) -> Path:
    return cloned(github, tmp_path / "clone")


@pytest.fixture
def pushes(clone: Path, tmp_path: Path) -> Runner:
    """A runner on that clone, whose agent commits (``COMMIT``)."""
    return a_runner(clone, COMMIT, worktrees=tmp_path / "kept")


BRANCH = "issue-12-export"


def _work(prompt: str = PROMPT) -> dict[str, Any]:
    return handed(branch=BRANCH, prompt=prompt)


def _push(branch: str = BRANCH, closes: str = "") -> dict[str, Any]:
    return handed(action=protocol.PUSH, prompt=closes, branch=branch)


@pytest.mark.parametrize(("command", "unpushed"), [(COMMIT, 1), (WORK, 0)])
async def test_a_run_on_a_branch_says_how_many_commits_are_not_on_the_remote(
    clone: Path, tmp_path: Path, command: list[str], unpushed: int
) -> None:
    """Counted by the runner, not the agent: what is left to push."""
    runner = a_runner(clone, command, worktrees=tmp_path / "kept")

    (done,) = await posted(runner, _work())

    assert done.ok and done.unpushed == unpushed


async def test_a_branch_run_out_of_time_still_says_what_is_left_to_push(
    clone: Path, tmp_path: Path
) -> None:
    """Work committed before its time ran out is counted all the same, so
    it can still be pushed."""
    commits_then_works_on = python(
        "import subprocess, sys, time; subprocess.run(sys.argv[1:], check=True);"
        " time.sleep(30)",
        *COMMIT,
    )
    runner = a_runner(
        clone, commits_then_works_on, worktrees=tmp_path / "kept", timeout_seconds=3.0
    )

    (done,) = await posted(runner, _work())

    assert not done.ok and "stopped after 3 seconds" in done.result
    assert done.unpushed == 1


def _on_github(
    monkeypatch: pytest.MonkeyPatch, made: int = 201
) -> list[dict[str, Any]]:
    """The runner on GitHub with a token, its API that of ``acme/app``: its
    default branch, and a pull request opened (``made`` 201), refused, or one
    already open for the branch (422). The pull requests it was sent."""
    sent: list[dict[str, Any]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer ghp_test"
        if request.method == "POST":
            sent.append(json.loads(request.content))
            return httpx.Response(made, json={"html_url": PULL})
        if request.url.path == "/repos/acme/app/pulls":
            assert request.url.params["head"] == f"acme:{BRANCH}"
            return httpx.Response(
                200, json=[{"html_url": "https://github.com/acme/app/pull/4"}]
            )
        return httpx.Response(200, json={"default_branch": "main"})

    answering(monkeypatch, handle)
    monkeypatch.setenv(protocol.GITHUB_TOKEN_ENV, "ghp_test")
    return sent


@pytest.mark.parametrize(
    ("made", "url"),
    [
        (201, PULL),
        (422, "https://github.com/acme/app/pull/4"),
    ],
)
async def test_a_push_pushes_the_branch_and_opens_its_pull_request(
    clone: Path,
    github: Path,
    pushes: Runner,
    monkeypatch: pytest.MonkeyPatch,
    made: int,
    url: str,
) -> None:
    """The runner pushes, never the agent: the branch over HTTPS with the
    token in its environment, then a pull request for it, its commits'
    message the body and what the app asked it to close at the end. A
    branch that has one open already is that one. The repository's hooks,
    which its agent may write, are not run with the token there."""
    hook = clone / ".git" / "hooks" / "pre-push"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    sent = _on_github(monkeypatch, made)

    _, pushed = await posted(pushes, _work(), _push(closes="Closes acme/app#12"))

    assert pushed.ok and pushed.result == url and pushed.unpushed == 0
    assert git(github, "log", "-1", "--format=%s", BRANCH) == "Ship the export"
    assert sent == [
        {
            "title": "Ship the export",
            "head": BRANCH,
            "base": "main",
            "body": "It ships on Thursdays.\n\nCloses acme/app#12",
        }
    ]


def _moved(github: Path, elsewhere: Path, file: str, text: str) -> None:
    """The branch moved on GitHub, by a commit pushed from ``elsewhere``."""
    cloned(github, elsewhere, "-b", BRANCH)
    (elsewhere / file).write_text(text)
    git(elsewhere, "add", "-A")
    git(elsewhere, "commit", "-qm", "Merge main")
    git(elsewhere, "push", "-q", "origin", BRANCH)


async def test_a_branch_moved_on_github_is_caught_up_before_its_next_turn(
    pushes: Runner, github: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pushed, then moved on GitHub (its base merged in there, say): the
    next turn starts from GitHub's branch, so the push after it goes."""
    _on_github(monkeypatch)
    await posted(pushes, _work(), _push())
    _moved(github, tmp_path / "elsewhere", "MAIN.md", "merged")

    done, pushed = await posted(pushes, _work("Again."), _push())

    assert done.ok and pushed.ok, pushed.result
    said = git(github, "log", "--format=%s", BRANCH).splitlines()
    assert said == ["Ship the export", "Merge main", "Ship the export", "first"]


async def test_work_that_conflicts_with_github_is_left_as_it_was(
    pushes: Runner, github: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The branch moved on GitHub over the same lines while the work was
    done: the rebase is undone, not left halfway in the worktree the next
    turn uses, and the push says it was refused."""
    for who in ("AUTHOR", "COMMITTER"):  # a rebase commits as someone
        monkeypatch.setenv(f"GIT_{who}_NAME", "t")
        monkeypatch.setenv(f"GIT_{who}_EMAIL", "t@t")
    _on_github(monkeypatch)
    done, _, _ = await posted(pushes, _work(), _push(), _work("Again."))
    work = Path(done.worktree or "")
    ours = git(work, "rev-parse", "HEAD")
    _moved(github, tmp_path / "elsewhere", "NOTES.md", "theirs")

    (pushed,) = await posted(pushes, _push())

    assert not pushed.ok
    assert git(work, "symbolic-ref", "--short", "HEAD") == BRANCH
    assert git(work, "rev-parse", "HEAD") == ours
    assert git(work, "status", "--short") == ""
    assert git(github, "log", "-1", "--format=%s", BRANCH) == "Merge main"


async def test_a_pull_request_github_refuses_fails_the_push(
    pushes: Runner, github: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The branch is there by then, so the next push only opens it."""
    _on_github(monkeypatch, made=403)

    _, pushed = await posted(pushes, _work(), _push())

    assert not pushed.ok and "403" in pushed.result
    assert git(github, "log", "-1", "--format=%s", BRANCH) == "Ship the export"


async def test_a_remote_that_is_not_on_github_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent = _on_github(monkeypatch)
    origin = a_repository(tmp_path / "app")
    elsewhere = cloned(origin, tmp_path / "clone")
    runner = a_runner(elsewhere, COMMIT, worktrees=tmp_path / "kept")

    _, pushed = await posted(runner, _work(), _push())

    assert not pushed.ok and str(origin) in pushed.result
    assert sent == [] and git(origin, "branch", "--list", BRANCH) == ""


def test_git_is_told_nobody_is_there_to_ask(monkeypatch: pytest.MonkeyPatch) -> None:
    """Its credential prompt reads the terminal, not stdin: a fetch that
    GitHub refuses fails at once instead of waiting out ``GIT_SECONDS``."""
    given: dict[str, Any] = {}

    def ran(argv: list[str], **how: Any) -> subprocess.CompletedProcess[str]:
        given.update(how["env"] or {})
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(branches.subprocess, "run", ran)

    branches.git(Path("."), "status")

    assert given["GIT_TERMINAL_PROMPT"] == "0"


async def test_a_push_without_a_github_token_says_what_is_missing(
    pushes: Runner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(protocol.GITHUB_TOKEN_ENV, raising=False)

    (pushed,) = await posted(pushes, _push())

    assert not pushed.ok and protocol.GITHUB_TOKEN_ENV in pushed.result


@pytest.mark.parametrize(
    ("branch", "broken", "said"),
    [
        ("../clone", None, "WorktreeRefusedError"),
        (
            BRANCH,
            subprocess.TimeoutExpired("git push", 60),
            "TimeoutExpired",
        ),
        (BRANCH, OSError("no git"), "OSError"),
    ],
)
async def test_a_push_that_cannot_go_says_why_and_the_runner_goes_on(
    pushes: Runner,
    monkeypatch: pytest.MonkeyPatch,
    branch: str,
    broken: Exception | None,
    said: str,
) -> None:
    """Pushed only from a worktree this runner keeps; git timing out or
    missing fails the push, never the runner."""
    monkeypatch.setenv(protocol.GITHUB_TOKEN_ENV, "ghp_test")
    if broken is not None:

        def fails(*_: Any, **__: Any) -> None:
            raise broken

        monkeypatch.setattr(branches, "push", fails)

    _, pushed = await posted(pushes, _work(), _push(branch))

    assert not pushed.ok and said in pushed.result
