"""Where the work a runner is asked for is kept: a worktree per branch,
found again by the branch's next run, and never one that is somebody
else's."""

import os
from pathlib import Path
import shutil
from typing import Any

import pytest

from app.components.runner.client import Runner
from tests._runner import (
    WORK,
    a_repository,
    a_runner,
    cloned,
    git,
    handed,
    on_branch,
    posted,
)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return a_repository(tmp_path / "repo")


@pytest.fixture
def kept(tmp_path: Path) -> Path:
    """The folder worktrees are kept in."""
    return tmp_path / "kept"


@pytest.fixture
def keeps(repo: Path, kept: Path) -> Runner:
    """A runner whose agent writes down what it is asked (``WORK``)."""
    return a_runner(repo, WORK, worktrees=kept)


async def test_a_run_with_a_branch_leaves_its_worktree_on_it(
    keeps: Runner, kept: Path
) -> None:
    """Work, not one answer: the worktree stays, on the run's branch, with
    what the agent changed, and the run says where it is and what the
    agent says its session has cost. The app is told where the runner
    keeps worktrees when it claims, to say where before the run is back."""
    asked: list[dict[str, Any]] = []
    run = handed(prompt="first", branch="issue-12-export", session_id="0f0f")

    (done,) = await posted(keeps, run, asked=asked)

    where = kept / "issue-12-export"
    assert done.ok and done.result == "Noted 0f0f"
    assert done.cost == 0.25 and done.worktree == str(where)
    assert (where / "NOTES.md").read_text() == f"{on_branch('first')}\n"
    assert git(where, "branch", "--show-current") == "issue-12-export"
    # Where the app says the work will be (``queries.take``) is where it is.
    assert f"{asked[0]['worktrees']}/{run['branch']}" == done.worktree


async def test_a_follow_up_resumes_the_session_in_the_same_worktree(
    repo: Path, kept: Path
) -> None:
    """A later run of the same session runs the resume form where the first
    left off: the agent remembers what it read and did."""
    first = handed(prompt="first", branch="issue-12", session_id="0f0f")
    second = {**first, "prompt": "second", "resume": True}
    resume = [*WORK[:3], "resumed {prompt}", "{session}"]
    runner = a_runner(repo, WORK, worktrees=kept, resume_command=resume)

    done = await posted(runner, first, second)

    notes = (kept / "issue-12" / "NOTES.md").read_text()
    assert notes == f"{on_branch('first')}\nresumed {on_branch('second')}\n"
    assert [answer.ok for answer in done] == [True, True]


async def test_a_branch_the_remote_has_is_worked_on_as_it_is_there(
    repo: Path, tmp_path: Path, kept: Path
) -> None:
    """Follow-up work on a branch someone pushed starts from that branch,
    not from the ref a new branch is cut from."""
    git(repo, "checkout", "-q", "-b", "work-7")
    (repo / "PUSHED.md").write_text("already there\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "pushed work")
    git(repo, "checkout", "-q", "-")
    clone = cloned(repo, tmp_path / "clone")
    runner = a_runner(clone, WORK, worktrees=kept)

    (done,) = await posted(runner, handed(branch="work-7"))

    assert done.ok and (kept / "work-7" / "PUSHED.md").exists()


@pytest.mark.parametrize("branch", ["-m", "a b", "x..y", "../../elsewhere"])
async def test_a_branch_git_would_read_as_something_else_is_refused(
    repo: Path, tmp_path: Path, keeps: Runner, branch: str
) -> None:
    """A branch is a name, never an option: ``-m`` would rename the branch
    the repository has checked out."""
    before = git(repo, "branch", "--show-current")

    (done,) = await posted(keeps, handed(branch=branch))

    assert not done.ok and "is no branch name" in done.result
    assert git(repo, "branch", "--show-current") == before
    assert not (tmp_path / "elsewhere").exists()


async def test_a_branch_whose_place_is_outside_the_worktrees_folder_is_refused(
    tmp_path: Path, keeps: Runner, kept: Path
) -> None:
    """A good name can still lead out: here a link in the folder does."""
    outside = tmp_path / "outside"
    kept.mkdir()
    outside.mkdir()
    os.symlink(outside, kept / "out")

    (done,) = await posted(keeps, handed(branch="out/x"))

    assert not done.ok and "is no place under" in done.result
    assert list(outside.iterdir()) == []


async def test_a_worktree_git_will_not_make_says_why(repo: Path, keeps: Runner) -> None:
    """Git's own words, not that a command failed: here the branch is the
    one the repository itself has checked out."""
    run = handed(branch=git(repo, "branch", "--show-current"))

    (done,) = await posted(keeps, run)

    assert not done.ok and "already" in done.result and "worktree" in done.result


@pytest.mark.parametrize("branch", [None, "issue-9"])
async def test_a_worktree_the_runner_cannot_see_is_left_registered(
    repo: Path, tmp_path: Path, keeps: Runner, branch: str | None
) -> None:
    """Someone's own, out of its container's sight, looks deleted to git
    there: forgetting it would take its index and what it is on."""
    mine, away = tmp_path / "mine", tmp_path / "away"
    git(repo, "worktree", "add", "-q", "--detach", str(mine))
    mine.rename(away)

    await posted(keeps, handed(branch=branch))

    away.rename(mine)
    assert git(mine, "status", "--short") == ""


async def test_a_kept_worktree_deleted_by_hand_is_made_again(
    keeps: Runner, kept: Path
) -> None:
    await posted(keeps, handed(branch="issue-9"))
    shutil.rmtree(kept / "issue-9")

    (done,) = await posted(keeps, handed(branch="issue-9"))

    assert done.ok and (kept / "issue-9" / "NOTES.md").exists()


@pytest.mark.parametrize("branch", [None, "issue-9"])
async def test_a_repository_that_is_not_there_is_said(
    tmp_path: Path, branch: str | None
) -> None:
    """Not mounted in its container, say: never that the branch is wrong."""
    gone = tmp_path / "gone"

    (done,) = await posted(a_runner(gone, WORK), handed(branch=branch))

    assert not done.ok and f"{gone} is not here" in done.result


async def test_a_folder_that_is_no_worktree_is_not_taken_for_one(
    keeps: Runner, kept: Path
) -> None:
    """Something else is where the branch's worktree would go (a folder
    left behind, or the parent of another branch's): the run fails saying
    so rather than working in a folder git does not know."""
    stray = kept / "issue-9"
    stray.mkdir(parents=True)
    (stray / "leftover.txt").write_text("not a worktree\n")

    (done,) = await posted(keeps, handed(branch="issue-9"))

    assert not done.ok and not (stray / "NOTES.md").exists()


async def test_a_kept_worktree_moved_off_its_branch_is_not_worked_in(
    keeps: Runner, kept: Path
) -> None:
    """Someone took the worktree elsewhere: a follow-up asked on the branch
    would commit off it, so it says where the worktree is instead."""
    await posted(keeps, handed(branch="issue-12"))
    git(kept / "issue-12", "checkout", "-q", "--detach")

    (done,) = await posted(keeps, handed(prompt="again", branch="issue-12"))

    assert not done.ok and "not issue-12" in done.result
    assert (kept / "issue-12" / "NOTES.md").read_text().count("again") == 0
