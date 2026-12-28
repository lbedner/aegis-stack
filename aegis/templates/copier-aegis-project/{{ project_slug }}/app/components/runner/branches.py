"""Where a run's work is kept, and how it reaches GitHub: the worktree of
its branch under the runner's worktrees folder (``kept``) or a fresh one
for a question (``fresh``), the commits it has not pushed (``unpushed``),
brought up to the branch on GitHub (``catch_up``), and its branch pushed
with a token (``push``) and its pull request opened (``pull_request``).
Every git step has ``GIT_SECONDS`` and nobody to ask."""

import base64
from collections.abc import Iterator
import contextlib
from contextlib import contextmanager
import os
from pathlib import Path
import subprocess
import tempfile

from app.core.github import GitHub

# What git is given for one step (a fetch that waits on a prompt or a dead
# network would otherwise hold the runner for good).
GIT_SECONDS = 60.0


# Where a branch is pushed (its pull request is opened through
# ``app.core.github``).
GITHUB_GIT = "https://github.com/{slug}.git"


class WorktreeRefusedError(ValueError):
    """The branch is no branch name, names a place outside the worktrees
    folder, or its worktree is on something else."""


# A branch's commits no remote branch has.
UNPUSHED = ("HEAD", "--not", "--remotes")


def _tracked(branch: str) -> str:
    """Where the runner knows ``branch`` as GitHub has it: what a fetch and
    a push write, and ``UNPUSHED`` counts against."""
    return f"refs/remotes/origin/{branch}"


def unpushed(path: Path) -> int | None:
    """How many of the branch's commits no remote branch has, as the
    remotes were last fetched; None where git cannot say, which never
    costs a run its answer."""
    counted = git(path, "rev-list", "--count", *UNPUSHED, check=False)
    return int(counted.stdout.strip()) if counted.returncode == 0 else None


def _signed(token: str | None) -> dict[str, str] | None:
    """git's environment carrying ``token`` to GitHub over HTTPS, never on
    a command line; none without one (a public repository reads without)."""
    if not token:
        return None
    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    return {
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
        "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {basic}",
    }


def catch_up(path: Path, slug: str, branch: str, token: str | None) -> None:
    """``branch``'s worktree at ``path`` brought up to the branch on GitHub,
    where it is there and moved on (its base merged in there, say): read
    over HTTPS (a checkout's own remote may be one the runner cannot
    reach), and what is not pushed yet rebased onto it. A rebase that
    cannot go is undone, so the push after says why."""
    tracked = _tracked(branch)
    with contextlib.suppress(subprocess.TimeoutExpired):
        read = git(
            path,
            "fetch",
            "--quiet",
            GITHUB_GIT.format(slug=slug),
            f"+refs/heads/{branch}:{tracked}",
            check=False,
            env=_signed(token),
        )
        if read.returncode:  # not on GitHub yet
            return
        if git(
            path, "rebase", "--quiet", "--autostash", tracked, check=False
        ).returncode:
            git(path, "rebase", "--abort", check=False)


def push(path: Path, slug: str, branch: str, token: str) -> None:
    """``branch`` pushed to GitHub over HTTPS with ``token``, and the
    remote's branch known to be there, so nothing is left to push. The
    repository's hooks, which its agent may have written, are not run with
    the token in git's environment."""
    where = GITHUB_GIT.format(slug=slug)
    git(
        path,
        "push",
        "--quiet",
        "--no-verify",
        where,
        f"HEAD:refs/heads/{branch}",
        env=_signed(token),
    )
    git(path, "update-ref", _tracked(branch), "HEAD")


async def pull_request(
    github: GitHub, slug: str, branch: str, title: str, body: str
) -> str:
    """The link of the pull request opened for ``branch`` on ``slug``'s
    default branch, or of the one open for it already."""
    repo = await github.read(f"/repos/{slug}")
    made = await github.post(
        f"/repos/{slug}/pulls",
        json={
            "title": title,
            "head": branch,
            "base": repo.json()["default_branch"],
            "body": body,
        },
    )
    if made.status_code == 422:  # one is open for it already
        owner = slug.split("/")[0]
        found = await github.read(
            f"/repos/{slug}/pulls",
            params={"head": f"{owner}:{branch}", "state": "open"},
        )
        if found.json():
            return str(found.json()[0]["html_url"])
    made.raise_for_status()
    return str(made.json()["html_url"])


def git(
    repo: Path, *args: str, check: bool = True, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    """``git`` in ``repo``, with nobody to ask (no stdin, and no prompt:
    git asks for credentials on the terminal) and ``GIT_SECONDS`` to
    answer, ``env`` added to the runner's; a refusal raises with what git
    said."""
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=check,
        timeout=GIT_SECONDS,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0", **(env or {})},
    )


def _fetch(repo: Path) -> None:
    """What the remote has now, where it can be reached in time."""
    with contextlib.suppress(subprocess.TimeoutExpired):
        git(repo, "fetch", "--quiet", check=False)


def _here(repo: Path) -> None:
    """Refused where ``repo`` is not on this machine, or not in this
    container: git would say it of whatever was asked next."""
    if not repo.is_dir():
        raise WorktreeRefusedError(
            f"{repo} is not here (in the dev stack, make serve mounts it)"
        )


def _has(repo: Path, ref: str) -> bool:
    return (
        git(repo, "rev-parse", "--verify", "--quiet", ref, check=False).returncode == 0
    )


def place(repo: Path, home: Path, branch: str) -> Path:
    """Where ``branch``'s worktree is kept under ``home``: refused unless it
    is a branch name, and a place under ``home``."""
    _here(repo)
    if git(repo, "check-ref-format", "--branch", branch, check=False).returncode:
        raise WorktreeRefusedError(f"{branch!r} is no branch name")
    path = (home / branch).resolve()
    if not path.is_relative_to(home):
        raise WorktreeRefusedError(f"{branch!r} is no place under {home}")
    return path


def kept(repo: Path, ref: str, home: Path, branch: str) -> Path:
    """The worktree kept for ``branch`` under ``home``: found there, still
    on it, or made the first time, on the branch as the repository or its
    remote has it, else on a new one from ``ref``. ``branch`` is the app's
    word: only a branch name is taken (never an option to git), and only
    for a place under ``home`` (``place``)."""
    path = place(repo, home, branch)
    if (path / ".git").exists():
        on = git(path, "symbolic-ref", "--short", "--quiet", "HEAD", check=False)
        if on.stdout.strip() != branch:
            raise WorktreeRefusedError(
                f"{path} is on {on.stdout.strip() or 'no branch'}, not {branch}"
            )
        return path
    _fetch(repo)
    if not path.exists():
        # Deleted by hand, git still has it. Only this one is forgotten:
        # ``prune`` would forget every one out of the container's sight.
        git(repo, "worktree", "remove", "--force", str(path), check=False)
    there = _has(repo, f"refs/heads/{branch}") or _has(repo, _tracked(branch))
    git(
        repo,
        "worktree",
        "add",
        "--quiet",
        *(
            [str(path), branch]
            if there
            else ["--no-track", "-b", branch, str(path), ref]
        ),
    )
    return path


@contextmanager
def fresh(repo: Path, ref: str) -> Iterator[Path]:
    """A fresh worktree of ``repo`` at ``ref``, removed after."""
    _here(repo)
    _fetch(repo)
    with tempfile.TemporaryDirectory(prefix="runner-run-") as parent:
        path = Path(parent) / "worktree"
        git(repo, "worktree", "add", "--quiet", "--detach", str(path), ref)
        try:
            yield path
        finally:
            git(repo, "worktree", "remove", "--force", str(path), check=False)
