"""Actions: what can be done with a moment. Each is registered by name with
the kinds of moment it takes and where it runs: in the browser (copied),
in the app, or on a runner on another machine. Asking one makes a run,
claimed once by what runs it and finished with what it came back with."""

import asyncio
from collections.abc import Awaitable
from datetime import datetime
from typing import Any

import pytest
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.components.runner.models import RunnerRun
from app.components.runner.runs import claim, finish, watching
from app.core.config import settings
from app.services.meetings.domains.actions import registry, runs
from app.services.meetings.domains.actions.registry import (
    Action,
    AppAnswer,
    register_action,
)
from app.services.meetings.domains.actions.runs import (
    ActionNotFoundError,
    ask,
)
from app.services.meetings.domains.moments.service import moments_of
from app.services.meetings.models import moment_of
from tests._meetings import (
    a_meeting,
    a_run,
    a_runner_looked_in,
    an_action,
    asked_a_question,
    hold_the_app,
    needs_her,
    said,
    someone_else,
    topic,
)
from tests._runner import answered
from tests._session import opens


@pytest.fixture
def held(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> list[Awaitable[Any]]:
    return hold_the_app(monkeypatch, async_db_session)


@pytest.mark.parametrize("kind", ["question", "addressed"])  # by name or not
@pytest.mark.parametrize(
    ("name", "where"),
    [
        ("copy", "browser"),
        ("agent", "runner"),
        pytest.param("ai", "app", marks=needs_her),
    ],
)
def test_a_question_offers_the_built_in_actions(
    kind: str, name: str, where: str
) -> None:
    offered = {a.name: a.where for a in registry.actions_for(kind)}

    assert offered[name] == where


def test_an_action_is_offered_for_its_kinds_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    an_action(monkeypatch, "ticket", kinds=frozenset({"question"}))

    assert "ticket" in {a.name for a in registry.actions_for("question")}
    assert "ticket" not in {a.name for a in registry.actions_for("addressed")}


async def test_a_meetings_runs_in_flight_say_what_was_asked_of_whom(
    async_db_session: AsyncSession,
) -> None:
    """For the bot's card: each run not yet done, with its action, where it
    is, and the question and who asked it."""
    from app.services.meetings.domains.actions.queries import going_in
    from app.services.meetings.models import Going

    meeting_id, moment_id = await asked_a_question(async_db_session)
    run = await ask(async_db_session, moment_id, "agent", owner_user_id=None)

    going = await going_in(async_db_session, meeting_id)

    assert going == [
        Going(
            id=run.id or 0,
            moment=moment_id,
            action="agent",
            status="asked",
            runner=None,
            speaker="Dana",
            text="Can the CSV export ship this week?",
        )
    ]


async def test_her_answers_to_lines_put_to_her_newest_first(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """For the card's trail: the runs that answered a line put to the bot
    by name (said aloud and posted in the chat), done or failed, newest
    first, each with what it came back with. A question asked of the call
    otherwise is not one of hers."""
    from datetime import timedelta

    from app.core.time import utcnow
    from app.services.meetings.domains.actions.queries import answered_in
    from app.services.meetings.domains.moments import service as moments_service

    monkeypatch.setattr(moments_service, "answerer", lambda: None)  # none asked
    meeting_id = await a_meeting(async_db_session)  # the bot joins as "Notes"
    await said(
        async_db_session,
        meeting_id,
        ("Dana", "Can the CSV export ship this week?"),
        ("Dana", "Hey Notes, who owns billing?"),
        ("Dana", "Hey Notes, is Redis up?"),
    )
    question, billing, redis = await moments_of(async_db_session, meeting_id)
    now = utcnow()
    for n, (moment, status, result) in enumerate(
        [
            (question, "done", "Yes."),
            (billing, "done", "Sam does."),
            (redis, "failed", "x"),
        ]
    ):
        async_db_session.add(
            a_run(
                moment.id or 0,
                action="agent",
                prompt="-",
                status=status,
                result=result,
                finished_at=now + timedelta(seconds=n),
            )
        )
    await async_db_session.commit()

    trail = await answered_in(async_db_session, meeting_id)

    assert [(a.moment, a.status, a.result) for a in trail] == [
        (redis.id, "failed", "x"),
        (billing.id, "done", "Sam does."),
    ]


async def test_the_prompt_is_the_question_and_what_led_to_it(
    async_db_session: AsyncSession,
) -> None:
    _, moment_id = await asked_a_question(async_db_session)

    run = await ask(async_db_session, moment_id, "agent", owner_user_id=None)

    assert "Can the CSV export ship this week?" in run.prompt
    assert "Dana: The usage report is late." in run.prompt
    assert run.prompt.index("usage report") < run.prompt.index("CSV export")


JOINED = datetime(2026, 11, 16, 18)


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        (None, "Meeting 7"),
        ("", "Meeting 7"),
        ("Weekly sync", "Weekly sync"),
    ],
)
def test_meeting_name_falls_back_to_its_number(
    title: str | None, expected: str
) -> None:
    """A meeting is called by its title, else ``Meeting <id>``."""
    from app.services.meetings.models import Meeting

    meeting = Meeting(
        id=7,
        url="https://meet.google.com/abc-defg-hij",
        title=title,
        platform="meet",
        bot_name="Notes",
    )

    assert meeting.name == expected


@pytest.mark.parametrize(
    ("called", "joined", "source"),
    [
        (None, JOINED, "Meeting {id}"),
        ("Weekly sync", JOINED, "Meeting · Weekly sync · 2026-11-16"),
        # The bot has not joined it yet: the day it was asked to.
        ("Weekly sync", None, "Meeting · Weekly sync · {asked}"),
        # A long name is cut, never its day: that is what tells weeks apart.
        ("W" * 300, JOINED, "Meeting · " + "W" * 232 + " · 2026-11-16"),
    ],
)
async def test_a_run_is_called_by_its_question_and_says_which_meeting_asked(
    async_db_session: AsyncSession, called: str | None, joined: datetime, source: str
) -> None:
    """Where runs are listed, a reader sees the question and its meeting
    (by what its calendar calls it and its day, since a meeting held every
    week is called the same each time; else by its number, as its own page
    heads it), not the moment's id."""
    from app.services.meetings.models import Meeting

    meeting_id, moment_id = await asked_a_question(async_db_session)
    meeting = await async_db_session.get_one(Meeting, meeting_id)
    meeting.title, meeting.joined_at = called, joined
    await async_db_session.flush()

    run = await ask(async_db_session, moment_id, "agent", owner_user_id=None)

    assert run.title == "Can the CSV export ship this week?"
    asked = f"{meeting.created_at:%Y-%m-%d}"
    assert run.source == source.format(id=meeting_id, asked=asked)


async def test_a_run_about_a_card_with_a_topic_is_called_by_it(
    async_db_session: AsyncSession,
) -> None:
    _, moment_id = await asked_a_question(async_db_session)
    await topic(async_db_session, [moment_id], "CSV export")

    run = await ask(async_db_session, moment_id, "agent", owner_user_id=None)

    assert run.title == "CSV export"


@pytest.mark.parametrize(
    ("result", "unanswered", "state", "tone"),
    [
        ("Yes.", False, "Answered on laptop", "ok"),
        ("", False, "No answer on laptop", "warn"),
        ("Nothing in the notes.", True, "No answer on laptop", "warn"),
    ],
)
async def test_an_answer_that_is_back_says_whether_it_had_anything_to_say(
    async_db_session: AsyncSession,
    result: str,
    unanswered: bool,
    state: str,
    tone: str,
) -> None:
    """As Overseer's Runner page says it (``outcome``): a command that
    succeeded and said nothing, or whose agent said it has no answer, is
    not an answer."""
    meeting_id, moment_id = await asked_a_question(async_db_session)
    run = await ask(async_db_session, moment_id, "agent", owner_user_id=None)
    await answered(async_db_session, run, result, unanswered=unanswered)

    (moment,) = await moments_of(async_db_session, meeting_id)

    (back,) = moment.runs
    assert (back.state, back.tone) == (state, tone)


async def test_asking_again_while_it_runs_is_the_same_run(
    async_db_session: AsyncSession,
) -> None:
    """A second click while the first is still going asks nothing new; once
    it is done, asking again does."""
    _, moment_id = await asked_a_question(async_db_session)

    first = await ask(async_db_session, moment_id, "agent", owner_user_id=None)
    again = await ask(async_db_session, moment_id, "agent", owner_user_id=None)
    assert again.id == first.id
    await answered(async_db_session, first)

    later = await ask(async_db_session, moment_id, "agent", owner_user_id=None)
    assert (later.status, later.result) == ("asked", None)


async def test_asking_again_keeps_only_the_latest_answer(
    async_db_session: AsyncSession,
) -> None:
    """One answer per action per moment: asking again once it is back
    replaces it, so a moment never piles up old answers."""
    meeting_id, moment_id = await asked_a_question(async_db_session)
    first = await ask(async_db_session, moment_id, "agent", owner_user_id=None)
    await answered(async_db_session, first, "Old.")

    later = await ask(async_db_session, moment_id, "agent", owner_user_id=None)

    (moment,) = await moments_of(async_db_session, meeting_id)
    assert [r.id for r in moment.runs] == [later.id]


async def test_a_run_waits_on_a_runner_only_while_one_is_listening(
    async_db_session: AsyncSession,
) -> None:
    """Asked of a runner while none is running, a run says so and the page
    does not keep reading itself for it; once a runner has looked in, it
    waits for it. Either way its button is busy."""
    from app.services.meetings.domains.moments.service import answering

    meeting_id, moment_id = await asked_a_question(async_db_session)
    await ask(async_db_session, moment_id, "agent", owner_user_id=None)

    (alone,) = await moments_of(async_db_session, meeting_id)
    (run,) = alone.runs
    assert not run.going and "No runner" in run.state
    assert not answering([alone])
    busy = {a.name: a.busy for a in alone.actions}
    assert [name for name, is_busy in busy.items() if is_busy] == ["agent"]
    assert len(busy) > 1

    await a_runner_looked_in(async_db_session)

    (watched,) = await moments_of(async_db_session, meeting_id)
    assert watched.runs[0].state == "Waiting for a runner"
    assert answering([watched])


async def test_asking_any_question_of_a_burst_asks_them_all(
    async_db_session: AsyncSession,
) -> None:
    """The run is the burst's, kept on its first question, its prompt
    every question in it and what was said between them."""
    from app.services.meetings.domains.moments import service as moments

    meeting_id = await a_meeting(async_db_session)
    lines = await said(
        async_db_session,
        meeting_id,
        ("Dana", "Can the export ship this week?"),
        ("Tom", "It depends on billing."),
        ("Dana", "Did billing sign off on it?"),
    )
    (led,) = await moments_of(async_db_session, meeting_id)
    (follow,) = led.also

    run = await moments.ask(async_db_session, meeting_id, follow.id, "agent", None)

    assert moment_of(run) == led.id and led.line_id == lines[0]
    assert "export ship" in run.prompt and "billing sign off" in run.prompt
    assert "It depends on billing." in run.prompt


async def test_a_burst_asked_by_itself_is_asked_once(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``MEETINGS_AUTO_ACTIONS`` asks a card, not each question in it: a
    follow-up said while the first is being answered is that run."""
    monkeypatch.setattr(settings, "MEETINGS_AUTO_ACTIONS", "question=agent")
    meeting_id = await a_meeting(async_db_session)
    await said(
        async_db_session,
        meeting_id,
        ("Dana", "Can the export ship this week?"),
        ("Dana", "Did billing sign off on it?"),
    )

    (card,) = await moments_of(async_db_session, meeting_id)
    assert len(card.runs) == 1


async def test_a_card_keeps_one_answer_whichever_question_it_was_on(
    async_db_session: AsyncSession,
) -> None:
    """Cards merge by topic once a call is cleaned up, bringing each
    question's earlier answer with them: asking the card again replaces
    them all, and one still going on any of them is that run."""
    from app.services.meetings.domains.moments import service as moments

    meeting_id = await a_meeting(async_db_session)
    await said(
        async_db_session,
        meeting_id,
        ("Dana", "How do members return a scale?"),
        ("Tom", "What does the assistant say on returns?"),
        apart=600.0,
    )
    first, second = await moments_of(async_db_session, meeting_id)
    earlier = a_run(second.id, action="agent", prompt="?", status="done", result="Old.")
    async_db_session.add(earlier)
    await topic(async_db_session, [first.id, second.id], "Scale returns")

    run = await moments.ask(async_db_session, meeting_id, first.id, "agent", None)
    again = await moments.ask(async_db_session, meeting_id, second.id, "agent", None)

    (card,) = await moments_of(async_db_session, meeting_id)
    assert [r.id for r in card.runs] == [run.id] and again.id == run.id


async def test_a_card_asked_across_a_long_call_reads_only_what_it_needs(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A topic card's questions can sit an hour apart: its prompt is them
    and what led to the first, read without the whole call between."""
    from app.services.meetings.domains.actions import prompt
    from app.services.meetings.domains.moments import service as moments

    meeting_id = await a_meeting(async_db_session)
    chatter = [("Tom", f"Status item {n}.") for n in range(3 * prompt.CONTEXT_LINES)]
    await said(
        async_db_session,
        meeting_id,
        ("Dana", "Returns are up this month."),
        ("Dana", "How do members return a scale?"),
        *chatter,
        ("Tom", "What does the assistant say on returns?"),
        apart=60.0,
    )
    first, second = await moments_of(async_db_session, meeting_id)
    await topic(async_db_session, [first.id, second.id], "Scale returns")
    read: list[int] = []
    real = prompt.moments_queries.said

    async def counted(*args: Any, **kwargs: Any) -> list[tuple[str, int, str]]:
        rows = await real(*args, **kwargs)
        read.append(len(rows))
        return rows

    monkeypatch.setattr(prompt.moments_queries, "said", counted)

    run = await moments.ask(async_db_session, meeting_id, first.id, "agent", None)

    assert "Returns are up this month." in run.prompt
    assert "return a scale" in run.prompt and "assistant say" in run.prompt
    assert "Status item 0." not in run.prompt
    assert max(read) <= 2 * prompt.CONTEXT_LINES + 1


async def test_a_run_is_its_meetings_owners_about_the_moment(
    async_db_session: AsyncSession,
) -> None:
    """What a runner claims and finishes is the runner component's run:
    asked here for the meeting's owner, about the moment."""
    owner = await someone_else(async_db_session)
    meeting_id, moment_id = await asked_a_question(async_db_session, owner)

    asked = await ask(async_db_session, moment_id, "agent", owner_user_id=None)

    assert (asked.owner_user_id, asked.subject_kind) == (owner, "moment")
    claimed = await claim(async_db_session, owner, ["agent"], runner="laptop")
    assert claimed is not None and claimed.id == asked.id
    await finish(
        async_db_session, asked.id or 0, owner, "It can.", ok=True, runner="laptop"
    )
    (moment,) = await moments_of(async_db_session, meeting_id)
    assert [(r.status, r.result, r.runner) for r in moment.runs] == [
        ("done", "It can.", "laptop")
    ]


async def test_a_deleted_meetings_runs_go_with_it(
    async_db_session: AsyncSession,
) -> None:
    from app.services.meetings.service import MeetingsService

    meeting_id, moment_id = await asked_a_question(async_db_session)
    await ask(async_db_session, moment_id, "agent", owner_user_id=None)

    await MeetingsService(async_db_session, None).delete(meeting_id)

    assert (await async_db_session.exec(select(RunnerRun))).all() == []


async def test_a_browser_action_is_not_asked(async_db_session: AsyncSession) -> None:
    """Copying happens in the browser: there is no run to make."""
    _, moment_id = await asked_a_question(async_db_session)

    for name in ("copy", "nope"):
        with pytest.raises(ActionNotFoundError):
            await ask(async_db_session, moment_id, name, owner_user_id=None)


@pytest.mark.parametrize(
    ("comes_to", "status", "result"),
    [
        ("Yes, Thursday.", "done", "Yes, Thursday."),
        (RuntimeError("No model is set"), "failed", "No model is set"),
        (TimeoutError(), "failed", "TimeoutError"),  # it says nothing
    ],
    ids=str,
)
async def test_an_action_that_runs_in_the_app_finishes_on_its_own(
    async_db_session: AsyncSession,
    held: list[Awaitable[Any]],
    monkeypatch: pytest.MonkeyPatch,
    comes_to: str | Exception,
    status: str,
    result: str,
) -> None:
    """Asked, it starts in the app at once; what it returns is its result,
    and what it raises is why it failed."""

    async def answer(prompt: str, owner_user_id: int | None) -> AppAnswer:
        assert "CSV export" in prompt
        if isinstance(comes_to, Exception):
            raise comes_to
        return AppAnswer(comes_to)

    an_action(monkeypatch, "echo", answer)
    _, moment_id = await asked_a_question(async_db_session)

    run = await ask(async_db_session, moment_id, "echo", owner_user_id=None)
    for started in held:
        await started

    await async_db_session.refresh(run)
    assert (run.status, run.result, run.runner) == (status, result, "app")
    assert run.cost is None


@pytest.mark.parametrize("cost", [0.25, 0.0, None])  # free is not unknown
async def test_a_run_in_the_app_keeps_what_its_answer_cost(
    async_db_session: AsyncSession,
    held: list[Awaitable[Any]],
    monkeypatch: pytest.MonkeyPatch,
    cost: float | None,
) -> None:
    """The run says what the answer cost, where the action knows."""

    async def answer(prompt: str, owner_user_id: int | None) -> AppAnswer:
        return AppAnswer("Yes, Thursday.", cost=cost)

    an_action(monkeypatch, "echo", answer)
    _, moment_id = await asked_a_question(async_db_session)

    run = await ask(async_db_session, moment_id, "echo", owner_user_id=None)
    for started in held:
        await started

    await async_db_session.refresh(run)
    assert (run.status, run.cost) == ("done", cost)


async def test_a_run_told_to_stop_is_cut_off_and_failed_as_stopped(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Dropped while it works (the bot told to stop): the work in the app is
    cancelled, never finished, and the run says it was stopped."""
    monkeypatch.setattr(runs, "get_async_session", opens(async_db_session))
    started, never = asyncio.Event(), asyncio.Event()

    async def answer(prompt: str, owner_user_id: int | None) -> AppAnswer:
        started.set()
        await never.wait()
        return AppAnswer("too late")

    an_action(monkeypatch, "slow", answer)
    _, moment_id = await asked_a_question(async_db_session)
    run = await ask(async_db_session, moment_id, "slow", owner_user_id=None)
    await asyncio.wait_for(started.wait(), 5)

    await runs.drop(async_db_session, [moment_id])
    await asyncio.sleep(0.05)

    await async_db_session.refresh(run)
    assert (run.status, run.result) == ("failed", runs.STOPPED)


async def test_a_kind_can_ask_an_action_by_itself(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``MEETINGS_AUTO_ACTIONS`` names an action per kind: each new moment
    of that kind asks it, once, not again as its line grows."""
    monkeypatch.setattr(settings, "MEETINGS_AUTO_ACTIONS", "question=agent")
    _, moment_id = await asked_a_question(async_db_session)

    claimed = await claim(async_db_session, None, ["agent"], runner="laptop")

    assert claimed is not None and moment_of(claimed) == moment_id
    assert await claim(async_db_session, None, ["agent"], runner="laptop") is None


def test_another_services_meeting_moments_module_registers_its_own(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A service adds actions (and detectors) in its ``meeting_moments``
    module, found on disk like its ``tools``, loaded before any is read."""
    from app.services.meetings.domains.moments import detectors

    def found(package: object, name: str) -> list[object]:
        assert name == "meeting_moments"
        an_action(monkeypatch, "ticket")
        return []

    monkeypatch.setattr(detectors, "import_modules_named", found)
    detectors.load_extensions.cache_clear()
    try:
        assert registry.action_named("ticket") is not None
    finally:
        detectors.load_extensions.cache_clear()


@pytest.mark.parametrize(
    "action",
    [
        Action("copy", "Copy", registry.QUESTIONS, "browser"),  # a name taken
        Action("idle", "Idle", registry.QUESTIONS, "app"),  # nothing to run
    ],
    ids=lambda action: action.name,
)
def test_an_action_that_cannot_work_is_not_registered(action: Action) -> None:
    before = registry.action_named(action.name)

    with pytest.raises(ValueError, match=action.name):
        register_action(action)

    assert registry.action_named(action.name) is before


# Two runs' worth of reads around one ask: a loop by construction.
@pytest.mark.queryspy(allow_n_plus_one=True)
async def test_whoever_watches_hears_a_run_asked_taken_and_finished_at_once(
    async_db_session: AsyncSession,
    held: list[Awaitable[Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The bot in a call hears each change to a run made in its own process
    as it happens (``watching``), not on its next look."""

    async def probe(prompt: str, owner_user_id: int | None) -> AppAnswer:
        return AppAnswer("Done.")

    an_action(monkeypatch, "probe", probe)
    _, moment_id = await asked_a_question(async_db_session)
    heard: list[str] = []

    with watching(lambda: heard.append("changed")):
        await runs.ask(async_db_session, moment_id, "probe", owner_user_id=None)
        for started in held:
            await started
    await runs.ask(async_db_session, moment_id, "probe", owner_user_id=None)

    assert heard == ["changed"] * 3  # asked, taken, finished; then nobody
