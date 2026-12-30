"""Runs: asked about a subject of its asker's, claimed by one runner only,
finished by what claimed it, and failed when that goes quiet."""

import asyncio
from datetime import timedelta

import pytest
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.components.runner import hooks, runs
from app.components.runner.models import (
    ASKED,
    CLAIMED,
    DONE,
    FAILED,
    MOST_ACTIVITY,
    MOST_AGENT,
    MOST_LINE,
    MOST_STEPS,
    MOST_TITLE,
    RunnerRun,
    RunnerSpend,
    RunnerStep,
)
from app.components.runner.protocol import CALLED, KEEP, PUSH, RETURNED, SAID, Line
from app.core.time import utcnow
from tests._changes import announced
from tests._runner import ISSUE, a_run, answered, asked, claimed, late, someone_else


@pytest.fixture
def db(async_db_session: AsyncSession) -> AsyncSession:
    return async_db_session


async def test_a_runner_claims_a_run_once_and_finishes_it(db: AsyncSession) -> None:
    run = await asked(db)

    taken = await claimed(db, run)
    assert (taken.status, taken.runner) == ("claimed", "laptop")
    assert await runs.claim(db, None, ["agent"], runner="desk") is None

    done = await runs.finish(
        db, taken.id or 0, None, "Fixed.", ok=True, runner="laptop"
    )

    assert (done.status, done.result) == ("done", "Fixed.")
    assert done.finished_at is not None


# The branch a run's work is on.
BRANCH = "issue-12-export"


async def _spent(db: AsyncSession) -> list[tuple[str, float]]:
    """What was written down as spent, by action, in the order it was."""
    rows = await db.exec(select(RunnerSpend).order_by(col(RunnerSpend.id)))
    return [(row.action, row.cost) for row in rows.all()]


async def test_what_a_run_cost_is_written_down_apart_from_it(db: AsyncSession) -> None:
    """So a run replaced by a later ask, or forgotten with its subject, does
    not take what it cost with it."""
    run = await answered(db, await asked(db), cost=0.4)

    await runs.forget(db, ISSUE, [run.subject_id])
    await db.commit()

    assert await _spent(db) == [("agent", 0.4)]


@pytest.mark.parametrize("how", ["stopped", "overdue"])
async def test_what_a_stopped_or_overdue_run_cost_is_kept_and_it_stays_failed(
    db: AsyncSession, how: str
) -> None:
    """Its agent was working while it was stopped, or past when it was due:
    what its runner says it cost is spent all the same, and the run is not
    answered after all."""
    run = await claimed(db, await asked(db))
    if how == "stopped":
        await runs.stop(db, ISSUE, [run.subject_id])
    else:
        await late(db, run, 24 * 60)
        await runs.fail_abandoned(db)

    with pytest.raises(runs.RunNotFoundError):
        await runs.finish(
            db, run.id or 0, None, "Late.", ok=True, runner="laptop", cost=0.1
        )

    await db.refresh(run)
    assert (run.status, run.cost) == (FAILED, 0.1)
    assert run.result != "Late."
    assert await _spent(db) == [("agent", 0.1)]


async def test_only_the_runner_that_holds_a_run_finishes_it(db: AsyncSession) -> None:
    """Another of the owner's cannot post over it."""
    run = await claimed(db, await asked(db))

    with pytest.raises(runs.RunNotFoundError):
        await runs.finish(
            db, run.id or 0, None, "Mine.", ok=True, runner="desk", cost=0.1
        )

    await db.refresh(run)
    assert (run.status, run.cost) == (CLAIMED, None)
    assert await _spent(db) == []


async def test_a_runner_claims_only_its_owners_runs_and_its_actions(
    db: AsyncSession,
) -> None:
    """A runner holds one owner's token and names the actions it runs; one
    for every owner (no owner) claims anyone's."""
    theirs = await someone_else(db)
    await asked(db, owner_user_id=theirs)
    other = await someone_else(db)

    assert await runs.claim(db, other, ["agent"], runner="a") is None
    assert await runs.claim(db, theirs, ["other"], runner="a") is None
    assert await runs.claim(db, None, ["agent"], runner="a") is not None


async def test_a_run_whose_runner_went_quiet_fails(db: AsyncSession) -> None:
    """A run is waited for twice what its runner gives a command (half an
    hour, where the runner did not say): past that it is never coming
    back, and fails so nothing waits on it."""
    await asked(db, "acme/app#1")
    await asked(db, "acme/app#2")
    await asked(db, "acme/app#3")
    gone = await runs.claim(db, None, ["agent"], runner="laptop")
    live = await runs.claim(db, None, ["agent"], runner="desk")
    long = await runs.claim(db, None, ["agent"], runner="tower", timeout=3600)
    assert gone is not None and live is not None and long is not None
    await late(db, gone, 31)
    await late(db, long, 31)

    assert await runs.fail_abandoned(db) == 1

    about = await runs.about(db, ISSUE, ["acme/app#1", "acme/app#2", "acme/app#3"])
    assert [(r.runner, r.status) for r in about] == [
        ("laptop", "failed"),
        ("desk", "claimed"),
        ("tower", "claimed"),
    ]


async def test_a_run_claimed_before_runs_said_when_they_are_due_still_fails(
    db: AsyncSession,
) -> None:
    old = await claimed(db, await asked(db))
    old.overdue_at = None
    old.claimed_at -= runs.ABANDONED_AFTER  # type: ignore[operator]
    db.add(old)
    await db.commit()

    assert await runs.fail_abandoned(db) == 1


async def test_each_subjects_latest_run_of_an_action_that_went_is_read_at_once(
    db: AsyncSession,
) -> None:
    """What a list needs of one action for every subject on it, in one
    read: each one's latest run of it that went (done), the owner's. One
    that failed after it, or another owner's, is not it."""
    theirs = await someone_else(db)
    first, went, refused, none, other = [
        a_run(subject_id=f"acme/app#{n}", action=PUSH, status=status, owner_user_id=who)
        for n, status, who in [
            (1, DONE, None),
            (1, DONE, None),
            (1, FAILED, None),
            (2, FAILED, None),
            (3, DONE, theirs),
        ]
    ]
    db.add_all([first, went, refused, none, other])
    await db.commit()
    about = ["acme/app#1", "acme/app#2", "acme/app#3"]

    latest = await runs.went(db, ISSUE, about, PUSH, owner_user_id=None)

    assert latest == {"acme/app#1": went.id}


async def test_a_subjects_runs_are_read_stopped_and_forgotten_by_subject(
    db: AsyncSession,
) -> None:
    mine = await asked(db, "acme/app#1")
    await asked(db, "acme/app#2")
    await asked(db, "1", kind="moment")  # another asker's

    going = await runs.going(db, ISSUE, ["acme/app#1"], "agent")
    assert going is not None and going.id == mine.id

    assert await runs.stop(db, ISSUE, ["acme/app#1"]) == [mine.id]
    over = await runs.answered(db, ISSUE, ["acme/app#1"], "agent")
    assert over == {"acme/app#1": ("failed", runs.STOPPED)}

    await runs.forget(db, ISSUE, ["acme/app#1", "acme/app#2"])
    await db.commit()
    assert await runs.about(db, ISSUE, ["acme/app#1", "acme/app#2"]) == []
    assert len(await runs.about(db, "moment", ["1"])) == 1


async def test_a_run_asked_in_place_of_others_replaces_them(db: AsyncSession) -> None:
    """An asker that keeps one answer per action names the subjects whose
    runs of it the new one replaces; their runs of another action stay."""
    await asked(db, "acme/app#1")
    kept = await asked(db, "acme/app#2", action="review")

    latest = await asked(db, "acme/app#2", replacing=["acme/app#1", "acme/app#2"])

    about = await runs.about(db, ISSUE, ["acme/app#1", "acme/app#2"])
    assert [r.id for r in about] == [kept.id, latest.id]


async def test_runs_handed_over_are_the_new_owners_to_claim(db: AsyncSession) -> None:
    theirs = await someone_else(db)
    mine = await someone_else(db)
    run = await asked(db, owner_user_id=theirs)

    await runs.hand_over(db, ISSUE, [run.subject_id], mine)
    await db.commit()

    taken = await runs.claim(db, mine, ["agent"], runner="laptop")
    assert taken is not None and taken.id == run.id


async def test_whoever_watches_hears_a_run_asked_taken_and_finished_at_once(
    db: AsyncSession,
) -> None:
    heard: list[str] = []

    with runs.watching(lambda: heard.append("changed")):
        run = await asked(db)
        await runs.claim(db, None, ["agent"], runner="laptop")
        await runs.finish(db, run.id or 0, None, "Done.", ok=True, runner="laptop")
    await asked(db, "acme/app#13")

    assert heard == ["changed"] * 3  # asked, taken, finished; then nobody


async def test_the_sweep_for_abandoned_runs_outlives_a_failed_check(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A database out of reach for one check (a refused connection is no
    SQLAlchemy error) is said and tried again: the sweep is not over for
    the life of the process."""
    from app.components.backend.startup import runner_recovery
    from tests._session import opens

    checks: list[int] = []

    async def check(db: AsyncSession) -> int:
        checks.append(1)
        if len(checks) == 1:
            raise ConnectionRefusedError("down")
        if len(checks) == 3:
            raise asyncio.CancelledError
        return 0

    monkeypatch.setattr(runner_recovery, "SWEEP_SECONDS", 0)
    monkeypatch.setattr(runner_recovery, "get_async_session", opens(db))
    monkeypatch.setattr(runner_recovery.runs, "fail_abandoned", check)

    with pytest.raises(asyncio.CancelledError):
        await runner_recovery.sweep_forever()

    assert len(checks) == 3


async def test_work_is_asked_on_a_branch_in_a_session_the_app_names(
    db: AsyncSession,
) -> None:
    """The session is chosen when the run is asked, so whoever asked can be
    told how to pick it up before the agent has answered."""
    session = runs.new_session()

    run = await asked(db, branch="issue-12-export", session_id=session)

    assert (run.branch, run.session_id) == ("issue-12-export", session)
    assert not await runs.resumes(db, run)


async def test_a_claimed_run_on_a_branch_says_where_its_work_will_be(
    db: AsyncSession,
) -> None:
    """From the moment a runner takes it, not when it is back: a run that
    is stopped or never returns is the one someone picks up by hand."""
    work = await asked(db, branch="issue-12", session_id="0f0f")
    await asked(db, "acme/app#13")

    taken = await claimed(db, work, worktrees="/code/app-worktrees")
    question = await runs.claim(
        db,
        None,
        ["agent"],
        runner="laptop",
        worktrees="/code/app-worktrees",
    )
    await runs.stop(db, ISSUE, [work.subject_id])

    assert question is not None and question.worktree is None
    await db.refresh(taken)
    assert (taken.status, taken.worktree) == ("failed", "/code/app-worktrees/issue-12")


async def test_a_finished_run_keeps_what_its_runner_found(db: AsyncSession) -> None:
    """What it cost, where its work is, its branch's commits the remote does
    not have, and whether its agent said it had no answer."""
    run = await asked(db, branch="issue-12", session_id="0f0f")
    found = {
        "cost": 0.37,
        "worktree": "/w/issue-12",
        "unpushed": 2,
        "unanswered": True,
    }

    done = await answered(db, run, **found)

    assert done.model_dump(include=set(found)) == found


# Four runs finished one after another: a loop by construction.
@pytest.mark.queryspy(allow_n_plus_one=True)
async def test_a_follow_up_costs_what_it_added_to_its_session(db: AsyncSession) -> None:
    """An agent says what its whole session has cost so far. Each run
    keeps its own share, so a session's cost is the sum of its runs', and
    a session that began again costs nothing twice."""
    first = await asked(db, session_id="0f0f")
    second = await asked(db, session_id="0f0f")
    third = await asked(db, session_id="0f0f")
    other = await asked(db, "acme/app#13", session_id="1a1a")

    costs = [
        (await answered(db, run, cost=total)).cost
        for run, total in ((first, 0.4), (second, 0.5), (third, 0.3), (other, 0.2))
    ]

    assert costs == pytest.approx([0.4, 0.1, 0.0, 0.2])


# Two runs finished one after another: a loop by construction.
@pytest.mark.queryspy(allow_n_plus_one=True)
async def test_runs_of_a_session_answered_out_of_order_still_sum_to_its_cost(
    db: AsyncSession,
) -> None:
    """Two runners may have a session's runs at once: whichever answers
    second keeps only what the other has not."""
    first = await asked(db, session_id="0f0f")
    second = await asked(db, session_id="0f0f")
    await claimed(db, first)

    sooner = await answered(db, second, cost=0.2)
    later = await runs.finish(
        db,
        first.id or 0,
        None,
        "Done.",
        ok=True,
        runner="laptop",
        cost=0.3,
    )

    assert [later.cost, sooner.cost] == pytest.approx([0.1, 0.2])


@pytest.mark.parametrize(
    ("session", "taken", "resumed"),
    [("0f0f", True, True), ("0f0f", False, False), ("1a1a", True, False)],
    ids=["its session was taken", "no runner took it", "another session"],
)
async def test_a_later_run_of_a_session_a_runner_took_tries_to_resume_it(
    db: AsyncSession, session: str, taken: bool, resumed: bool
) -> None:
    """A session cannot be started twice. Once a runner took a run of it
    the agent may have begun it, whether or not that run came back with an
    answer (it may have timed out, or been stopped): the next run resumes,
    and its runner starts the session instead if the agent never had it."""
    first = await asked(db, session_id=session)
    second = await asked(db, session_id="0f0f")
    if taken:
        await claimed(db, first)

    assert await runs.resumes(db, second) is resumed


async def test_a_run_claimed_with_no_session_is_given_one(db: AsyncSession) -> None:
    """Every claimed run has a session the app knows: what its agent's
    hooks say is found by it."""
    run = await asked(db)

    taken = await claimed(db, run)

    assert taken.session_id and len(taken.session_id) == 36


async def _doing(db: AsyncSession, *some: RunnerRun) -> list[str | None]:
    """What each run says it is doing, as the database has it."""
    said = dict((await db.exec(select(RunnerRun.id, RunnerRun.activity))).all())
    return [said[run.id] for run in some]


async def test_what_an_agent_is_doing_goes_on_the_run_going_in_its_session(
    db: AsyncSession,
) -> None:
    """A hook knows its session, not its run: the latest run a runner took
    in it is the one going (or, picked up from a terminal, the one it
    continues). A follow-up still waiting to be claimed is not it yet."""
    first = await asked(db, "acme/app#1", session_id="0f0f")
    await answered(db, first)
    going = await asked(db, "acme/app#2", session_id="0f0f")
    await claimed(db, going)
    waiting = await asked(db, "acme/app#3", session_id="0f0f")
    other = await asked(db, "acme/app#4", session_id="1a1a")

    await runs.note(db, None, "0f0f", "Edit app/core/tokens.py")

    assert await _doing(db, first, going, waiting, other) == [
        None,
        "Edit app/core/tokens.py",
        None,
        None,
    ]
    await db.refresh(going)
    assert going.activity_at is not None


async def _steps(db: AsyncSession, run: RunnerRun) -> list[str]:
    """The steps a run keeps, in the order its agent took them."""
    return [step.step for step in await runs.steps(db, run.id or 0)]


@pytest.mark.parametrize(
    ("said", "kept"),
    [
        ("Edit app/main.py", ["Read app/main.py", "Edit app/main.py"]),
        (hooks.NOTHING, ["Read app/main.py"]),
    ],
)
async def test_a_run_keeps_each_step_its_agent_took(
    db: AsyncSession, said: str, kept: list[str]
) -> None:
    """A step goes after the ones before it, so a run that is over can say
    what its agent did; ending its turn is no step."""
    run = await claimed(db, await asked(db))
    db.add(RunnerStep(run_id=run.id or 0, step="Read app/main.py"))
    await db.commit()

    await runs.note(db, None, run.session_id or "", said)

    assert await _steps(db, run) == kept


async def test_a_run_keeps_so_many_steps_and_still_says_the_latest(
    db: AsyncSession,
) -> None:
    """An agent in a loop cannot fill the table: past ``MOST_STEPS`` a step
    is what the run is doing, and not kept."""
    run = await claimed(db, await asked(db))
    db.add_all(
        RunnerStep(run_id=run.id or 0, step=f"Read {n}") for n in range(MOST_STEPS)
    )
    await db.commit()

    await runs.note(db, None, run.session_id or "", "Edit app/main.py")
    await runs.hear(
        db, run.id or 0, None, "laptop", [Line(kind=SAID, text="Still here.")]
    )

    kept = await _steps(db, run)
    # Its session is kept apart: its hooks' steps leave its lines room.
    assert (len(kept), kept[-2:]) == (
        MOST_STEPS + 1,
        [f"Read {MOST_STEPS - 1}", "Still here."],
    )
    assert await _doing(db, run) == ["Edit app/main.py"]


async def test_a_runs_steps_go_with_it(db: AsyncSession) -> None:
    """Forgetting a run (or asking one in its place) forgets what its agent
    did; another run's steps stay."""
    gone, kept = await asked(db, "acme/app#1"), await asked(db, "acme/app#2")
    db.add_all(RunnerStep(run_id=run.id or 0, step="Read") for run in (gone, kept))
    await db.commit()

    await runs.forget(db, ISSUE, ["acme/app#1"])
    await db.commit()

    left = (await db.exec(select(RunnerStep.run_id))).all()
    assert left == [kept.id]


BEFORE = "Read app/main.py"


@pytest.mark.parametrize(
    ("owners", "session", "said", "doing"),
    [
        (True, "0f0f", hooks.NOTHING, None),  # it does not outlast the turn
        (True, "0f0f", "x" * 1000, "x" * MOST_ACTIVITY),
        (True, "never-asked", "Bash make test", BEFORE),
        (False, "0f0f", "Bash rm -rf /", BEFORE),
    ],
    ids=["turn ended", "cut to what is kept", "unknown session", "another owner"],
)
async def test_what_a_run_is_doing_is_its_owners_sessions_to_say(
    db: AsyncSession, owners: bool, session: str, said: str, doing: str | None
) -> None:
    owner, stranger = await someone_else(db), await someone_else(db)
    run = await claimed(db, await asked(db, owner_user_id=owner, session_id="0f0f"))
    run.activity = BEFORE
    await db.commit()

    await runs.note(db, owner if owners else stranger, session, said)

    assert await _doing(db, run) == [doing]


@pytest.mark.parametrize(
    ("ok", "status", "kept"), [(True, DONE, "a"), (False, FAILED, "b")]
)
async def test_a_run_keeps_only_so_much_of_what_came_back(
    db: AsyncSession, ok: bool, status: str, kept: str
) -> None:
    """Whatever posts a result, the app keeps a page's worth of it: the
    start of an answer, the end of a failure, where the error is."""
    run = await asked(db)

    done = await answered(db, run, "a" * KEEP + "b" * KEEP, ok=ok)

    assert (done.status, done.result) == (status, kept * KEEP)


async def test_a_run_says_in_words_what_was_asked_and_where(db: AsyncSession) -> None:
    """Its subject is an id; whatever asks it says what a reader calls it
    (cut to what a run keeps) and where it was asked."""
    run = await asked(db, title="Can the export ship? " * 40, source="Weekly sync")

    assert run.title == ("Can the export ship? " * 40)[:MOST_TITLE]
    assert run.source == "Weekly sync"
    assert (await asked(db, "acme/app#13")).title is None


async def test_the_newest_runs_can_be_kept_to_one_action(db: AsyncSession) -> None:
    await asked(db)
    theirs = await asked(db, "acme/app#13", action="ai")

    kept = await runs.latest(db, 10, "ai")

    assert [run.id for run, _ in kept] == [theirs.id]


async def test_the_newest_runs_say_whether_anything_came_back(db: AsyncSession) -> None:
    """What came back is not read for a list; whether anything did is."""
    db.add_all([a_run(status=DONE, result="Fixed."), a_run(status=DONE, result="")])
    await db.flush()

    assert [back for _, back in await runs.latest(db, 10)] == [
        False,
        True,
    ]


async def test_a_tally_says_how_each_actions_runs_stand_and_what_they_cost_lately(
    db: AsyncSession,
) -> None:
    """Per action: what waits and what a runner has, whenever asked; what
    failed and what was spent since a time, and nothing from before it.
    What was spent is what was written down, the runs it was spent on kept
    or not: an action whose runs are all gone still says it."""
    now = utcnow()
    since = now - timedelta(days=7)
    db.add_all(
        [
            a_run(status=DONE, finished_at=now),
            a_run(status=FAILED, finished_at=since - timedelta(days=1)),
            a_run(status=FAILED, finished_at=now),
            a_run(status=CLAIMED),
            a_run(),
            a_run(action="ai"),
            RunnerSpend(action="agent", cost=0.25, at=now),
            RunnerSpend(action="agent", cost=0.5, at=now),  # a replaced run's
            RunnerSpend(action="agent", cost=1.0, at=since - timedelta(days=1)),
            RunnerSpend(action="gone", cost=0.1, at=now),
        ]
    )
    await db.flush()

    assert await runs.tally(db, since) == [
        runs.Tally("agent", waiting=1, running=1, failed=1, cost=0.75),
        runs.Tally("ai", waiting=1, running=0, failed=0, cost=0.0),
        runs.Tally("gone", waiting=0, running=0, failed=0, cost=0.1),
    ]


async def test_a_claimed_run_keeps_only_so_much_of_its_agents_name(
    db: AsyncSession,
) -> None:
    """Whatever claims it: a runner cuts the name before it says it, and
    the app cuts what it is told."""
    run = await asked(db)

    taken = await claimed(db, run, agent="c" * 100)

    assert taken.agent == "c" * MOST_AGENT


@pytest.mark.parametrize(
    ("subject", "closes"),
    [("acme/app#12", "Closes acme/app#12"), ("moment 12", "")],
    ids=["a GitHub issue", "anything else"],
)
async def test_pushing_a_run_asks_its_runner_to_push_its_branch(
    db: AsyncSession, subject: str, closes: str
) -> None:
    """A run of its own, the runner's and never its agent's, on the same
    branch, about the same subject, closing it where it is an issue on
    GitHub."""
    run = await answered(db, await asked(db, subject, branch=BRANCH), unpushed=1)

    push = await runs.push(db, run)

    assert push.id != run.id
    assert (push.action, push.branch, push.subject_id) == (PUSH, BRANCH, subject)
    assert push.prompt == closes


@pytest.mark.parametrize(
    ("pushes", "same"),
    [
        ([(BRANCH, ASKED)], True),
        ([("issue-12-retry", ASKED)], False),
        ([(BRANCH, DONE)], False),
        ([(BRANCH, DONE), (BRANCH, ASKED)], True),  # the old one hides nothing
    ],
    ids=["going", "on another branch", "went", "went, then going"],
)
async def test_a_push_asked_while_one_goes_on_its_branch_is_that_one(
    db: AsyncSession, pushes: list[tuple[str, str]], same: bool
) -> None:
    run = await answered(db, await asked(db, branch=BRANCH), unpushed=1)
    before = [
        a_run(action=PUSH, branch=branch, status=status) for branch, status in pushes
    ]
    db.add_all(before)
    await db.commit()

    push = await runs.push(db, run)

    assert (push.id == before[-1].id) is same


async def _lines(db: AsyncSession, run: RunnerRun) -> list[tuple[str | None, str]]:
    return [(step.kind, step.step) for step in await runs.steps(db, run.id or 0)]


async def test_a_run_keeps_its_agents_session_as_its_runner_hears_it(
    db: AsyncSession,
) -> None:
    """In order after its steps, cut to a length, and a line that looks
    like a key masked before it is kept."""
    run = await claimed(db, await asked(db))
    long = "x" * (MOST_LINE + 50)
    said = [
        Line(kind=CALLED, text="Bash env"),
        Line(
            kind=RETURNED,
            text="HOME=/root\nOPENAI_API_KEY=sk-live-abcdefghij1234\nghp_abcdefghijklmnopqrst12",
        ),
        Line(kind=SAID, text=long),
    ]

    await runs.hear(db, run.id or 0, None, "laptop", said)

    assert await _lines(db, run) == [
        (CALLED, "Bash env"),
        (RETURNED, "HOME=/root\nOPENAI_API_KEY=[redacted]\n[redacted]"),
        (SAID, long[:MOST_LINE]),
    ]


@pytest.mark.parametrize("by", ["another", "stopped"])
async def test_a_session_is_kept_only_from_the_runner_holding_its_run(
    db: AsyncSession, by: str
) -> None:
    run = await claimed(db, await asked(db))
    if by == "stopped":
        await runs.stop(db, ISSUE, ["acme/app#12"])

    await runs.hear(
        db,
        run.id or 0,
        None,
        "laptop" if by == "stopped" else "desktop",
        [Line(kind=SAID, text="Hi.")],
    )

    assert await _lines(db, run) == []


async def test_what_an_agent_says_is_kept_with_its_keys_hidden(
    db: AsyncSession,
) -> None:
    """What it is doing and what it came back with, as its session's lines."""
    run = await claimed(db, await asked(db))

    await runs.note(db, None, run.session_id or "", "Bash export GITHUB_TOKEN=ghp_x")
    back = await runs.finish(
        db, run.id or 0, None, "Used api_key=abc123.", ok=True, runner="laptop"
    )

    assert (back.activity, back.result) == (
        "Bash export GITHUB_TOKEN=[redacted]",
        "Used api_key=[redacted]",
    )


async def test_every_process_hears_a_run_change(
    async_db_session: AsyncSession,
) -> None:
    """What stands differently is ``RUNS``; what its agent is doing, which
    only the run's own drawer shows, is ``STEPS``."""
    db = async_db_session
    assert await announced(asked(db)) == {runs.RUNS}
    run = (await db.exec(select(RunnerRun))).one()
    assert await announced(claimed(db, run)) == {runs.RUNS}
    line = Line(kind=SAID, text="Looking.")
    heard = runs.hear(db, run.id or 0, None, "laptop", [line])
    assert await announced(heard) == {runs.STEPS}
    noted = runs.note(db, None, run.session_id or "", "Bash ls")
    assert await announced(noted) == {runs.STEPS}
    back = runs.finish(db, run.id or 0, None, "Fixed.", ok=True, runner="laptop")
    assert await announced(back) == {runs.RUNS}


async def test_a_run_stopped_or_given_up_on_is_announced(
    async_db_session: AsyncSession,
) -> None:
    db = async_db_session
    await asked(db)
    stopped = runs.stop(db, ISSUE, ["acme/app#12"])
    assert await announced(stopped) == {runs.RUNS}
    assert await announced(runs.fail_abandoned(db)) == set()

    long_ago = utcnow() - timedelta(days=2)
    db.add(a_run(status=CLAIMED, runner="laptop", claimed_at=long_ago))
    await db.commit()
    assert await announced(runs.fail_abandoned(db)) == {runs.RUNS}
