"""What the runner component's tests share, and the tests of what asks
runs of it."""

from datetime import timedelta
from importlib.util import find_spec
from itertools import count
import json
from pathlib import Path
import subprocess
import sys
from typing import Any
from uuid import uuid4

import httpx
from sqlmodel.ext.asyncio.session import AsyncSession

from app.components.runner import hooks, protocol, runs, tokens
from app.components.runner.client import Runner, run_once
from app.components.runner.models import RunnerRun
from app.components.runner.protocol import CLAIM, Answer, ClaimedRun

# What a test's runs are about: an issue, by where it is filed.
ISSUE = "issue"
# Where a test's agent works.
WHERE = "/code/app-worktrees/issue-12"
# The pull request a push of ``acme/app``'s branch opens.
PULL = "https://github.com/acme/app/pull/5"


async def signed(db: AsyncSession, owner_user_id: int | None) -> dict[str, str]:
    """The headers of a runner holding a new token of the owner's."""
    _, value = await tokens.create(db, owner_user_id, "laptop")
    return {"Authorization": f"Bearer {value}"}


async def a_runner_looked_in(
    session: AsyncSession, owner_user_id: int | None = None
) -> None:
    """A runner has just asked for runs, so one is running: the owner's,
    or one for every owner."""
    _, value = await tokens.create(session, owner_user_id, "laptop")
    await tokens.resolve(session, value)


def step(tool: str, session: str = "0f0f", **on: Any) -> dict[str, Any]:
    """An agent's event as its hook posts it: ``tool`` about to run on
    ``on``, in ``session``, where a test's agent works."""
    return {
        "hook_event_name": hooks.TOOL,
        "session_id": session,
        "cwd": WHERE,
        "tool_name": tool,
        "tool_input": on,
    }


async def asked(
    db: AsyncSession, subject: str = "acme/app#12", **fields: Any
) -> RunnerRun:
    """A run asked of an agent about ``subject`` (an issue, nobody's), but
    for what ``fields`` say."""
    asking = {
        "owner_user_id": None,
        "kind": ISSUE,
        "action": "agent",
        "prompt": "Fix it.",
    }
    return await runs.ask(db, subject_id=subject, **{**asking, **fields})


def a_run(**fields: Any) -> RunnerRun:
    """A run as ``fields`` say it stands, put there rather than asked,
    claimed and finished: an agent's, about an issue, unless they say."""
    about = {"subject_kind": ISSUE, "subject_id": "acme/app#12"}
    return RunnerRun(**{**about, "action": "agent", "prompt": "Fix it."} | fields)


async def claimed(db: AsyncSession, run: RunnerRun, **runner: Any) -> RunnerRun:
    """``run`` (the oldest waiting, as a runner takes them), claimed."""
    taken = await runs.claim(db, None, ["agent"], runner="laptop", **runner)
    assert taken is not None and taken.id == run.id
    return taken


async def late(db: AsyncSession, run: RunnerRun, minutes: int) -> None:
    """``run`` as if it had been claimed ``minutes`` earlier than it was."""
    by = timedelta(minutes=minutes)
    run.claimed_at -= by  # type: ignore[operator]
    run.overdue_at -= by  # type: ignore[operator]
    db.add(run)
    await db.commit()


async def answered(
    db: AsyncSession,
    run: RunnerRun,
    result: str = "Done.",
    *,
    ok: bool = True,
    **said: Any,
) -> RunnerRun:
    """``run`` claimed and finished as ``result``, with what its agent said."""
    await claimed(db, run)
    return await runs.finish(
        db, run.id or 0, None, result, ok=ok, runner="laptop", **said
    )


# Owners where the stack has no users to make: any other number, each new.
_numbers = count(4242)


async def someone_else(session: AsyncSession) -> int:
    """An owner other than the one signed in, and than any made before: a
    user of their own where the stack has auth (a run's owner is one), any
    other number where it has not."""
    if find_spec("app.models.user") is None:
        return next(_numbers)
    from app.models.user import User

    user = User(email=f"someone.{uuid4().hex[:8]}@example.com", hashed_password="-")
    session.add(user)
    await session.flush()
    return user.id  # type: ignore[return-value]


# What drives the runner's own process: a fake API, real git repositories
# and stand-in commands.
PROMPT = "Then Dana asked:\n\nCan the CSV export ship this week?"


def on_branch(prompt: str) -> str:
    """What an agent is asked for work on a branch: the prompt, then to
    commit it (``COMMIT_ASKED``)."""
    return f"{prompt}\n\n{protocol.COMMIT_ASKED}"


def python(code: str, *args: str) -> list[str]:
    """A command that runs ``code`` with ``args``."""
    return [sys.executable, "-c", code, *args]


def agent(said: dict[str, Any], *before: str, code: int = 0) -> list[str]:
    """A command that answers as a coding agent does: the lines ``before``
    it, then ``said`` as one JSON object, exiting ``code``."""
    lines = [*before, json.dumps(said)]
    return python(f"import sys; print({chr(10).join(lines)!r}); sys.exit({code})")


def handed(**fields: Any) -> dict[str, Any]:
    """A run as the app hands it to a runner, but for ``fields``."""
    asked = {"id": 7, "action": "agent", "prompt": PROMPT, **fields}
    return ClaimedRun(**asked).model_dump()


def git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t", *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.strip()


def a_repository(path: Path) -> Path:
    """A repository with one commit, for the runner's worktrees."""
    path.mkdir()
    git(path, "init", "-q")
    (path / "README.md").write_text("The export ships on Thursdays.\n")
    git(path, "add", ".")
    git(path, "commit", "-qm", "first")
    return path


def cloned(origin: Path, path: Path, *how: str) -> Path:
    subprocess.run(["git", "clone", "-q", *how, str(origin), str(path)], check=True)
    return path


def a_runner(repo: Path | None, command: list[str], **more: Any) -> Runner:
    return Runner(
        url="http://app",
        token="rnr_test",
        actions=["agent"],
        command=command,
        repo=repo,
        ref="HEAD",
        **more,
    )


async def posted(
    runner: Runner,
    *runs: dict[str, Any],
    asked: list[dict[str, Any]] | None = None,
    heard: list[dict[str, Any]] | None = None,
    hears: int = 204,
) -> list[Answer]:
    """What ``runner`` posts back for ``runs``, claimed one at a time until
    none waits; what it sent to claim each goes in ``asked``, the lines of
    its agent's session it posted as they came in ``heard``, each answered
    ``hears``."""
    waiting, back = list(runs), []

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer rnr_test"
        body = json.loads(request.content)
        if request.url.path.endswith("/lines"):
            assert request.url.path == protocol.LINES.format(run_id=7)
            if heard is not None:
                heard.extend(body["lines"])
            return httpx.Response(hears)
        if request.url.path == CLAIM:
            if asked is not None:
                asked.append(body)
            return (
                httpx.Response(200, json=waiting.pop(0))
                if waiting
                else httpx.Response(204)
            )
        back.append(Answer(**body))
        return httpx.Response(200, json={"id": 7, "action": "agent", "status": "done"})

    while await run_once(runner, transport=httpx.MockTransport(handle)):
        pass
    return back


# Writes its first argument into NOTES.md where it runs, and answers as a
# coding agent does, saying its session.
WORK = python(
    "import json, sys; open('NOTES.md', 'a').write(sys.argv[1] + chr(10));"
    " print(json.dumps({'result': 'Noted ' + sys.argv[2], 'total_cost_usd': 0.25}))",
    "{prompt}",
    "{session}",
)


# Answers with its first argument, as a coding agent does.
SAYS = "import json, sys; print(json.dumps({'result': sys.argv[1], 'total_cost_usd': 0.1}))"
