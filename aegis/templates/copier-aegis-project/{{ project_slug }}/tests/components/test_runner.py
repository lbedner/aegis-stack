"""The runner: a process on another machine that claims runs over the
app's API, runs a command for each (a coding agent), and posts back what it
printed: what it is asked and how it answers, its session, its time. Where
its work is kept is ``test_runner_worktrees.py``, what it pushes
``test_runner_push.py``."""

import asyncio
import json
from pathlib import Path
import time
from typing import Any
from uuid import UUID

import pytest

from app.components.runner import client, hooks, protocol
from tests._runner import (
    PROMPT,
    SAYS,
    WORK,
    a_repository,
    a_runner,
    agent,
    handed,
    on_branch,
    posted,
    python,
)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return a_repository(tmp_path / "repo")


# Prints the question's last line and where it ran, then the README there.
ANSWER = python(
    "import os, sys; print(sys.argv[1].splitlines()[-1]); print(os.getcwd());"
    " print(open('README.md').read().strip())",
    "{prompt}",
)


# Prints what it is asked, whole.
ASKED = python("import sys; print(sys.argv[1])", "{prompt}")


async def test_a_run_is_answered_in_a_fresh_worktree_and_posted(repo: Path) -> None:
    asked: list[dict[str, Any]] = []

    (done,) = await posted(a_runner(repo, ANSWER), handed(), asked=asked)

    question, where, readme = done.result.splitlines()
    assert done.ok and done.worktree is None and done.unpushed is None
    assert question == "Can the CSV export ship this week?"
    assert readme == "The export ships on Thursdays."
    assert Path(where) != repo and not Path(where).exists()
    assert asked[0]["actions"] == ["agent", protocol.PUSH]


async def test_nothing_waiting_does_nothing(repo: Path) -> None:
    assert await posted(a_runner(repo, ANSWER)) == []


async def test_a_command_that_fails_posts_why(repo: Path) -> None:
    fails = python("import sys; sys.exit('no answer here')", "{prompt}")

    (done,) = await posted(a_runner(repo, fails), handed())

    assert not done.ok and "no answer here" in done.result


async def test_a_command_without_a_prompt_placeholder_reads_it_on_stdin() -> None:
    """Any headless command works: one that takes the prompt as an argument
    names ``{prompt}``, one that reads it from stdin does not; no repository
    runs it where the runner was started."""
    stdin = python(
        "import sys; said = sys.stdin.read().splitlines(); print(said[0], said[-1])"
    )

    (done,) = await posted(a_runner(None, stdin), handed())

    assert (
        done.result == f"{protocol.NO_ANSWER_ASKED} Can the CSV export ship this week?"
    )


async def test_a_command_that_never_reads_its_prompt_still_answers() -> None:
    """A prompt too big for the pipe, written to a command that does not
    read it, is no failure of the command's."""
    deaf = python("print('ok')")

    (done,) = await posted(a_runner(None, deaf), handed(prompt="x" * 1_000_000))

    assert (done.ok, done.result) == (True, "ok")


async def test_a_prompt_that_names_a_placeholder_reaches_the_command_as_asked() -> None:
    asked_of = "explain the {session} and {prompt} placeholders"

    (done,) = await posted(a_runner(None, ASKED), handed(prompt=asked_of))

    assert done.result == f"{protocol.NO_ANSWER_ASKED}\n\n{asked_of}"


@pytest.mark.parametrize(
    ("branch", "asked"),
    [
        (None, f"{protocol.NO_ANSWER_ASKED}\n\n{PROMPT}"),
        ("issue-12", on_branch(PROMPT)),
    ],
)
async def test_what_an_agent_is_asked_says_how_its_turn_ends(
    branch: str | None, asked: str
) -> None:
    """A question is asked to say when it has no answer. Work on a branch
    is done, not an answer: it is asked to be committed, the push left to
    its owner (a Push sends a branch's commits)."""
    (done,) = await posted(a_runner(None, ASKED), handed(branch=branch))

    assert done.result == asked


@pytest.mark.parametrize(
    ("says", "result", "unanswered"),
    [
        ("It ships Thursday.", "It ships Thursday.", False),
        ("Nothing in the notes.\n[no answer]", "Nothing in the notes.", True),
        ("Nothing in the notes.\n\n**`[no answer]`**", "Nothing in the notes.", True),
        ("[no answer]", "", True),
    ],
)
async def test_an_agent_that_says_it_has_no_answer_is_heard(
    says: str, result: str, unanswered: bool
) -> None:
    """Its mark is read off what it said, however it dressed it, and what
    it said is kept."""
    (done,) = await posted(a_runner(None, python(SAYS, says)), handed())

    assert (done.ok, done.result, done.unanswered) == (True, result, unanswered)


async def test_a_long_answer_keeps_its_start_and_a_long_failure_its_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(protocol, "KEEP", 5)
    answers = python("print('abcdefghij')")
    fails = python("import sys; sys.exit('abcdefghij')")

    (said,) = await posted(a_runner(None, answers), handed())
    (failed,) = await posted(a_runner(None, fails), handed())

    assert (said.result, failed.result) == ("abcde", "fghij")


async def test_a_run_with_no_session_is_given_one(repo: Path) -> None:
    """One command serves every run: a run handed over with no session (by
    an app from before it gave every run one) gets one of the runner's."""
    (done,) = await posted(a_runner(repo, WORK), handed(prompt="hello"))

    assert UUID(done.result.removeprefix("Noted "))


@pytest.mark.parametrize(
    ("resume", "command", "resume_command", "said"),
    [
        pytest.param(
            False,
            python("import sys; sys.exit('Session ID is already in use.')"),
            python(SAYS, "resumed {prompt}"),
            f"resumed {on_branch('go on')}",
            id="begun-in-a-run-the-app-never-heard-from",
        ),
        pytest.param(
            True,
            python(SAYS, "started {prompt}"),
            python("import sys; sys.exit('No conversation found')"),
            f"started {on_branch('go on')}",
            id="never-begun-or-kept-on-another-machine",
        ),
        pytest.param(
            True,
            python(SAYS, "started {prompt}"),
            agent({"is_error": True, "total_cost_usd": 0, "errors": ["None"]}, code=1),
            f"started {on_branch('go on')}",
            id="refused-in-the-agents-own-words",
        ),
    ],
)
async def test_a_session_the_agent_refuses_one_way_is_tried_the_other(
    resume: bool, command: list[str], resume_command: list[str], said: str
) -> None:
    """Whether a session is one to start or to continue is the agent's to
    say: what the app expects is tried first, and the other form once if
    the agent refuses it at once, so no session is stuck."""
    run = handed(prompt="go on", session_id="0f0f", resume=resume, branch="issue-12")
    runner = a_runner(None, command, resume_command=resume_command)

    (done,) = await posted(runner, run)

    assert (done.ok, done.result) == (True, said)


async def test_a_session_refused_both_ways_says_why_each_time() -> None:
    """Whatever stopped the first form (a bad login, say) is the reason:
    the second form's refusal goes under it, never in its place."""
    start = python("import sys; sys.exit('Invalid API key')")
    resume = python("import sys; sys.exit('No conversation found')")
    run = handed(session_id="0f0f")

    (done,) = await posted(a_runner(None, start, resume_command=resume), run)

    assert not done.ok
    assert done.result == "Invalid API key\nNo conversation found"


async def test_a_command_that_worked_before_it_failed_is_not_run_again(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A refusal comes at once. A command that failed later was working:
    running the other form would be a second run of the same work, and
    its refusal would hide why the first one failed."""
    monkeypatch.setattr(client, "REFUSAL_SECONDS", 0.2)
    slow = python("import sys, time; time.sleep(0.6); sys.exit('ran out of disk')")
    other = python("import sys; open(sys.argv[1], 'w')", str(tmp_path / "ran-again"))
    run = handed(session_id="0f0f")

    (done,) = await posted(a_runner(None, slow, resume_command=other), run)

    assert not done.ok and "ran out of disk" in done.result
    assert not (tmp_path / "ran-again").exists()


@pytest.mark.parametrize(
    ("said", "code", "result"),
    [
        pytest.param(
            {
                "type": "result",
                "subtype": "error_max_turns",
                "is_error": True,
                "total_cost_usd": 0.0043,
                "errors": ["Reached maximum number of turns (1)"],
            },
            1,
            "Reached maximum number of turns (1)",
            id="its-reasons",
        ),
        pytest.param(
            {
                "type": "result",
                "subtype": "error_during_execution",
                "is_error": True,
                "total_cost_usd": 0.0043,
            },
            1,
            "error_during_execution",
            id="the-kind-of-failure",
        ),
        pytest.param(
            {"result": "Out of budget", "is_error": True, "total_cost_usd": 0.0043},
            0,
            "Out of budget",
            id="its-own-words-though-it-exits-well",
        ),
    ],
)
async def test_an_agents_error_answer_is_read_for_why_and_what_it_cost(
    said: dict[str, Any], code: int, result: str
) -> None:
    (done,) = await posted(a_runner(None, agent(said, code=code)), handed())

    assert (done.ok, done.result, done.cost) == (False, result, 0.0043)


@pytest.mark.parametrize(
    "command",
    [
        agent({"result": "fine", "total_cost_usd": 0.1}, "warning: update due"),
        python(SAYS + "; print('a warning, late')", "fine"),
    ],
    ids=["before it", "after it"],
)
async def test_an_answer_beside_a_line_of_warning_is_still_the_agents(
    command: list[str],
) -> None:
    (done,) = await posted(a_runner(None, command), handed())

    assert (done.ok, done.result, done.cost) == (True, "fine", 0.1)


@pytest.mark.parametrize("cost", [False, float("nan"), -1], ids=str)
async def test_a_cost_that_is_no_amount_is_no_cost(cost: Any) -> None:
    odd = agent({"result": "fine", "total_cost_usd": cost})

    (done,) = await posted(a_runner(None, odd), handed())

    assert done.ok and done.cost is None


# Writes to the file it is given until it is killed.
BEATING = (
    "import sys, time\nwhile True:\n"
    "    open(sys.argv[1], 'a').write('.'); time.sleep(0.05)"
)


def _beats(beat: Path, *, deaf: bool = False) -> list[str]:
    """A command that writes to ``beat`` until it is killed; ``deaf`` to an
    interrupt, it writes from another it starts, as deaf."""
    if not deaf:
        return python(BEATING, str(beat))
    return python(
        "import signal, subprocess, sys, time; signal.signal(signal.SIGINT, signal.SIG_IGN);"
        " subprocess.Popen([sys.executable, '-c', *sys.argv[1:]]); time.sleep(30)",
        BEATING,
        str(beat),
    )


async def _stilled(beat: Path) -> None:
    """Nothing writes to ``beat`` any more: all that did was stopped."""
    await asyncio.sleep(0.2)
    written = beat.stat().st_size
    await asyncio.sleep(0.3)
    assert beat.stat().st_size == written


async def test_a_command_out_of_time_is_stopped_with_all_it_started(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A command that outlives its time, and its interrupt, is killed with
    what it started: nothing of it goes on working in a worktree the next
    run will use."""
    monkeypatch.setattr(client, "INTERRUPT_SECONDS", 0.2)
    beat = tmp_path / "beat"
    began = time.monotonic()

    (done,) = await posted(
        a_runner(None, _beats(beat, deaf=True), timeout_seconds=1.0), handed()
    )

    assert not done.ok and "stopped after 1 seconds" in done.result
    assert time.monotonic() - began < 5
    await _stilled(beat)


# A coding agent at work that, interrupted (as Ctrl-C would), says what its
# session cost and goes, as Claude Code does in the middle of a tool.
INTERRUPTED = python(
    "import json, signal, sys, time\n"
    "def said(*_):\n"
    "    print(json.dumps({'type': 'result', 'subtype': 'error_during_execution',"
    " 'is_error': True, 'total_cost_usd': 0.25}), flush=True)\n"
    "    sys.exit(130)\n"
    "signal.signal(signal.SIGINT, said)\n"
    "time.sleep(30)"
)


@pytest.mark.parametrize(
    ("limits", "said"),
    [
        ({"timeout_seconds": 1.0}, "stopped after 1 seconds"),
        (
            {"quiet_seconds": 0.5, "timeout_seconds": 30.0},
            "stopped after saying nothing for 0.5 seconds",
        ),
    ],
    ids=["out of time", "quiet too long"],
)
async def test_an_agent_out_of_time_says_what_it_cost_before_it_is_stopped(
    limits: dict[str, float], said: str
) -> None:
    """Interrupted first, an agent out of time, or quiet past its quiet
    limit (stuck), writes down what its session cost, which is kept; killed
    outright, it never could."""
    (done,) = await posted(a_runner(None, INTERRUPTED, **limits), handed())

    assert not done.ok and said in done.result
    assert done.cost == 0.25


async def test_a_command_at_work_keeps_its_time_as_long_as_it_says_something() -> None:
    """Its quiet limit counts from the last line it printed: one that
    prints as it goes outlives it (up to its runner's timeout)."""
    talks = python(
        "import time\nfor _ in range(6):\n    print('.', flush=True); time.sleep(0.2)\nprint('done')"
    )

    (done,) = await posted(a_runner(None, talks, quiet_seconds=0.5), handed())

    assert done.ok and done.result.endswith("done")


async def test_a_runner_told_to_stop_while_its_command_is_interrupted_kills_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ctrl-C in the grace an interrupted command is given still kills it
    and all it started."""
    monkeypatch.setattr(client, "INTERRUPT_SECONDS", 30.0)
    interrupted, send = asyncio.Event(), client._signal

    def sent(process: Any, number: Any) -> None:
        send(process, number)
        interrupted.set()

    monkeypatch.setattr(client, "_signal", sent)
    beat = tmp_path / "beat"
    runner = a_runner(None, _beats(beat, deaf=True), timeout_seconds=1.0)
    answering = asyncio.create_task(posted(runner, handed()))
    async with asyncio.timeout(10):
        await interrupted.wait()  # out of time, in its grace

    answering.cancel()
    with pytest.raises(asyncio.CancelledError):
        await answering

    await _stilled(beat)


async def test_a_runner_told_to_stop_stops_its_command(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Ctrl-C reaches the runner alone (its command is in a group of its
    own): the runner stops the command, at once, instead of leaving an
    agent at work with nobody to post its answer, and says nothing is
    wrong."""
    beat = tmp_path / "beat"
    answering = asyncio.create_task(posted(a_runner(None, _beats(beat)), handed()))
    async with asyncio.timeout(10):
        while not beat.exists():
            await asyncio.sleep(0.05)

    answering.cancel()
    with pytest.raises(asyncio.CancelledError):
        await answering

    await _stilled(beat)
    assert not [record for record in caplog.records if record.name == "asyncio"]


async def test_an_agent_is_never_given_the_runners_github_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The runner alone pushes and reads GitHub: its token stays out of the
    command's environment, so an agent cannot push its own work."""
    monkeypatch.setenv(protocol.GITHUB_TOKEN_ENV, "ghp_test")
    shows = python(
        "import os, sys; print(os.environ.get(sys.argv[1], 'none'))",
        protocol.GITHUB_TOKEN_ENV,
    )

    (done,) = await posted(a_runner(None, shows), handed())

    assert done.result == "none"


@pytest.mark.parametrize("branch", [None, "issue-12"])
async def test_a_command_is_given_the_hooks_that_say_what_its_run_is_doing(
    branch: str | None,
) -> None:
    """``{hooks}`` in a command is the agent's settings for the app the
    runner answers, whole in one argument; and however the runner was given
    its token, the hooks find it in the command's environment to sign with.
    Asked is not made sure: work on a branch's also hold its agent to
    committing (``commit``)."""
    shows = python(
        "import os, sys; print(sys.argv[1]); print(os.environ[sys.argv[2]])",
        "{hooks}",
        hooks.TOKEN_ENV,
    )

    (done,) = await posted(a_runner(None, shows), handed(branch=branch))

    given, token = done.result.splitlines()
    assert json.loads(given) == hooks.settings("http://app", commit=bool(branch))
    assert token == "rnr_test"


async def test_a_runner_says_which_agent_it_runs() -> None:
    """The program its command starts with, by name: what a list of runs
    marks each run with."""
    asked: list[dict[str, Any]] = []
    claude = ["/usr/local/bin/claude", "-p", "{prompt}"]

    await posted(a_runner(None, claude), asked=asked)

    assert asked[0]["agent"] == "claude"
    assert a_runner(None, []).agent is None  # nothing to name


# A Claude Code session as stream-json prints it, as a real one did: its
# own events, a thought, a tool called and what it gave back, what it said,
# then the result the run reads.
SESSION = [
    {"type": "system", "subtype": "init", "session_id": "0f0f"},
    {
        "type": "assistant",
        "message": {"content": [{"type": "thinking", "thinking": ""}]},
    },
    {
        "type": "assistant",
        "message": {
            "content": [
                {
                    "type": "tool_use",
                    "id": "toolu_1",
                    "name": "Bash",
                    "input": {"command": "echo hello-from-tool"},
                }
            ]
        },
    },
    {"type": "rate_limit_event"},
    {
        "type": "user",
        "message": {
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "toolu_1",
                    "content": "hello-from-tool",
                },
                {
                    "type": "tool_result",
                    "tool_use_id": "toolu_2",
                    "content": [
                        {"type": "text", "text": "line one"},
                        {"type": "text", "text": "line two"},
                    ],
                },
            ]
        },
    },
    {
        "type": "assistant",
        "message": {"content": [{"type": "text", "text": "It printed hello."}]},
    },
    {
        "type": "result",
        "subtype": "success",
        "result": "It printed hello.",
        "total_cost_usd": 0.01,
    },
]


STREAMS = python(
    "import sys; sys.stdout.write(sys.argv[1])",
    "".join(json.dumps(event) + "\n" for event in SESSION),
)


async def test_an_agents_session_is_posted_as_it_goes_and_its_result_is_the_answer() -> (
    None
):
    """What it said, each tool it called with what it was given, and what
    the tool gave back, in order; its own events and thoughts are not."""
    heard: list[dict[str, Any]] = []

    (done,) = await posted(a_runner(None, STREAMS), handed(), heard=heard)

    assert (done.ok, done.result) == (True, "It printed hello.")
    assert heard == [
        {"kind": protocol.CALLED, "text": 'Bash {"command": "echo hello-from-tool"}'},
        {"kind": protocol.RETURNED, "text": "hello-from-tool"},
        {"kind": protocol.RETURNED, "text": "line one\nline two"},
        {"kind": protocol.SAID, "text": "It printed hello."},
    ]


async def test_a_session_that_cannot_be_posted_never_costs_the_run() -> None:
    """Its lines are lost where the app will not take them; its answer still
    comes back."""
    heard: list[dict[str, Any]] = []

    (done,) = await posted(a_runner(None, STREAMS), handed(), heard=heard, hears=500)

    assert heard  # it did try
    assert (done.ok, done.result) == (True, "It printed hello.")


async def test_a_command_that_prints_no_session_posts_none() -> None:
    heard: list[dict[str, Any]] = []

    await posted(a_runner(None, python(SAYS, "Yes.")), handed(), heard=heard)

    assert heard == []


async def test_a_line_too_long_to_read_fails_the_run_not_the_runner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(client, "LONGEST_LINE", 64)
    long = python("print('x' * 1000)")

    first, second = await posted(a_runner(None, long), handed(), handed())

    assert not first.ok and not second.ok and "ValueError" in first.result
