"""Actions: what can be done with a moment. Each is registered by name with
the kinds of moment it takes and where it runs: in the browser (copied),
in the app, or on a runner on another machine. Asking one makes a run,
claimed once by what runs it and finished with what it came back with."""

import asyncio
from collections.abc import Awaitable, Sequence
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
    register_action,
)
from app.services.meetings.domains.actions.runs import (
    ActionNotFoundError,
    ask,
)
from app.services.meetings.domains.moments.service import moments_of
from app.services.meetings.models import (
    moment_of,
)
from tests._meetings import (
    FakeLive,
    a_meeting,
    a_run,
    a_runner_looked_in,
    asked_a_question,
    needs_her,
    said,
    someone_else,
    topic,
)


@pytest.fixture
def held(monkeypatch: pytest.MonkeyPatch) -> list[Awaitable[Any]]:
    """In-app runs, kept to await instead of started in the background."""
    started: list[Awaitable[Any]] = []
    monkeypatch.setattr(runs, "background", started.append)
    return started


def test_a_question_offers_the_built_in_actions() -> None:
    offered = {a.name: a for a in registry.actions_for("question")}

    assert offered["copy"].where == "browser"
    assert offered["agent"].where == "runner"
    assert offered["agent"].label == "Ask agent"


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

    answered = await answered_in(async_db_session, meeting_id)

    assert [(a.moment, a.status, a.result) for a in answered] == [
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
    await claim(async_db_session, None, ["agent"], runner="laptop")
    await finish(
        async_db_session,
        run.id or 0,
        None,
        result,
        ok=True,
        runner="laptop",
        unanswered=unanswered,
    )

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
    claimed = await claim(async_db_session, None, ["agent"], runner="laptop")
    await finish(
        async_db_session, claimed.id or 0, None, "Done.", ok=True, runner="laptop"
    )  # type: ignore[union-attr]

    later = await ask(async_db_session, moment_id, "agent", owner_user_id=None)
    assert (later.status, later.result) == ("asked", None)


async def test_asking_again_keeps_only_the_latest_answer(
    async_db_session: AsyncSession,
) -> None:
    """One answer per action per moment: asking again once it is back
    replaces it, so a moment never piles up old answers."""
    meeting_id, moment_id = await asked_a_question(async_db_session)
    first = await ask(async_db_session, moment_id, "agent", owner_user_id=None)
    await claim(async_db_session, None, ["agent"], runner="laptop")
    await finish(
        async_db_session, first.id or 0, None, "Old.", ok=True, runner="laptop"
    )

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

    with pytest.raises(ActionNotFoundError):
        await ask(async_db_session, moment_id, "copy", owner_user_id=None)
    with pytest.raises(ActionNotFoundError):
        await ask(async_db_session, moment_id, "nope", owner_user_id=None)


async def test_an_action_that_runs_in_the_app_finishes_on_its_own(
    async_db_session: AsyncSession,
    held: list[Awaitable[Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Asked, it starts in the app at once; what it returns is its result,
    and what it raises is why it failed."""
    from tests._session import opens

    monkeypatch.setattr(runs, "get_async_session", opens(async_db_session))

    async def answer(prompt: str, owner_user_id: int | None) -> str:
        return "Yes, Thursday." if "CSV" in prompt else "?"

    _register(
        monkeypatch, Action("echo", "Echo", frozenset({"question"}), "app", run=answer)
    )
    _, moment_id = await asked_a_question(async_db_session)

    run = await ask(async_db_session, moment_id, "echo", owner_user_id=None)
    for started in held:
        await started

    await async_db_session.refresh(run)
    assert (run.status, run.result, run.runner) == ("done", "Yes, Thursday.", "app")


async def test_a_run_told_to_stop_is_cut_off_and_failed_as_stopped(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Dropped while it works (the bot told to stop): the work in the app is
    cancelled, never finished, and the run says it was stopped."""
    from tests._session import opens

    monkeypatch.setattr(runs, "get_async_session", opens(async_db_session))
    started, never = asyncio.Event(), asyncio.Event()

    async def answer(prompt: str, owner_user_id: int | None) -> str:
        started.set()
        await never.wait()
        return "too late"

    _register(
        monkeypatch, Action("slow", "Slow", frozenset({"question"}), "app", run=answer)
    )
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


async def test_an_action_registered_for_a_kind_is_offered_for_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _register(
        monkeypatch,
        Action("ticket", "File a ticket", frozenset({"question"}), "runner"),
    )

    assert "ticket" in {a.name for a in registry.actions_for("question")}
    assert "ticket" not in {a.name for a in registry.actions_for("mention")}


def test_another_services_meeting_moments_module_registers_its_own(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A service adds actions (and detectors) in its ``meeting_moments``
    module, found on disk like its ``tools``, loaded before any is read."""
    from app.services.meetings.domains.moments import detectors

    def found(package: object, name: str) -> list[object]:
        assert name == "meeting_moments"
        _register(
            monkeypatch,
            Action("ticket", "File a ticket", frozenset({"question"}), "runner"),
        )
        return []

    monkeypatch.setattr(detectors, "import_modules_named", found)
    detectors.load_extensions.cache_clear()
    try:
        assert registry.action_named("ticket") is not None
    finally:
        detectors.load_extensions.cache_clear()


def _register(monkeypatch: pytest.MonkeyPatch, action: Action) -> None:
    """``action`` registered for the test only."""
    monkeypatch.setitem(registry._actions, action.name, action)


def test_an_action_is_registered_once() -> None:
    copy = registry.action_named("copy")

    with pytest.raises(ValueError):
        register_action(copy)  # type: ignore[arg-type]


@needs_her
async def test_a_question_put_to_the_bot_is_answered_by_her_unasked(
    async_db_session: AsyncSession,
    held: list[Awaitable[Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Named, she answers: no setting asks it. She is asked as herself,
    Overseer's own agent (her prompt, her tools), with the meeting so far,
    in a conversation of the meetings' own."""
    from types import SimpleNamespace

    from app.services.meetings.domains.actions import ask_ai
    from tests._session import opens

    monkeypatch.setattr(runs, "get_async_session", opens(async_db_session))
    asked: list[tuple[str, dict[str, Any]]] = []

    class Her:
        async def chat(self, message: str, **kwargs: Any) -> Any:
            asked.append((message, kwargs))
            return SimpleNamespace(content="Sam owns billing.")

    monkeypatch.setattr(ask_ai, "her", Her)
    meeting_id = await a_meeting(async_db_session)  # the bot joins as "Notes"
    await said(
        async_db_session,
        meeting_id,
        ("Dana", "The invoices went out late again."),
        ("Dana", "Hey Notes, who owns billing?"),
    )
    for started in held:
        await started

    (run,) = (await async_db_session.exec(select(RunnerRun))).all()
    assert (run.action, run.status, run.result) == ("ai", "done", "Sam owns billing.")
    message, how = asked[0]
    # Told she is in the meeting over her own prompt (``IN_A_MEETING``),
    # not in what she is asked: what was said.
    assert how["instructions"] == ask_ai.IN_A_MEETING
    assert ask_ai.IN_A_MEETING not in message
    assert "The invoices went out late again." in message
    assert "who owns billing?" in message
    assert how["agent_slug"] is None and how["surface"] == "meetings"


@needs_her
def test_ask_ai_answers_a_question_and_a_question_put_to_her() -> None:
    assert "ai" in {a.name for a in registry.actions_for("question")}
    assert "ai" in {a.name for a in registry.actions_for("addressed")}


def test_a_line_put_to_the_bot_offers_what_a_question_does() -> None:
    """Put to her by name, it is still a question a coding agent can take."""
    names = {action.name for action in registry.actions_for("addressed")}

    assert {"copy", "agent"} <= names


@needs_her
def test_what_answers_her_unasked_is_hers_unless_a_setting_names_another(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One choice, read by the moments and by the bot in the call alike:
    hers, else a setting's; none where the stack has nothing to answer."""
    from app.services.meetings.domains.moments.service import answerer

    assert answerer() == registry.ANSWERS
    monkeypatch.setattr(settings, "MEETINGS_AUTO_ACTIONS", "addressed=agent")
    assert answerer() == "agent"
    monkeypatch.setattr(settings, "MEETINGS_AUTO_ACTIONS", "addressed=copy")
    assert answerer() is None  # copied by a person, never answered
    monkeypatch.setattr(settings, "MEETINGS_AUTO_ACTIONS", "")
    monkeypatch.delitem(registry._actions, registry.ANSWERS)  # no AI here
    assert answerer() is None


@needs_her
async def test_in_a_call_with_her_live_voice_she_answers_through_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Live, her answer is made and heard in the call at once; once the
    live call fails, or is over, she answers as she did, in a chat turn."""
    from types import SimpleNamespace

    from app.services.meetings.domains.actions import ask_ai
    from app.services.meetings.domains.actions.live import LIVE

    class Her:
        async def chat(self, message: str, **kwargs: Any) -> Any:
            return SimpleNamespace(content="From the chat.")

    monkeypatch.setattr(ask_ai, "her", Her)
    live = FakeLive("Said live.")
    token = LIVE.set(live)
    try:
        assert await ask_ai.answer("Who owns billing?", None) == "Said live."
        assert live.asked == ["Who owns billing?"]
        LIVE.set(FakeLive(RuntimeError("Her live call ended")))
        assert await ask_ai.answer("Who owns billing?", None) == "From the chat."
        LIVE.set(FakeLive("Said live.", open=False))
        assert await ask_ai.answer("Who owns billing?", None) == "From the chat."
    finally:
        LIVE.reset(token)


@needs_her
async def test_her_live_call_is_told_only_what_it_has_not_heard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One call lasts the meeting and holds every question put to it, and
    what led to each: sent again, each answer would cost more than the
    last. Each question after the first carries only the lines since."""
    from app.services.meetings.domains.actions import ask_ai
    from app.services.meetings.domains.actions.live import LIVE
    from app.services.meetings.domains.actions.prompt import Excerpt

    first = Excerpt("addressed", "", "Dana", "who owns billing?", [("Sam", "Late.")])
    then = Excerpt(
        "addressed",
        "",
        "Dana",
        "and search?",
        [("Sam", "Late."), ("Dana", "who owns billing?"), ("Sam", "Search is mine.")],
    )
    live = FakeLive("Sam does.")
    token = LIVE.set(live)
    try:
        await ask_ai.answer(ask_ai.for_the_model(first), None)
        await ask_ai.answer(ask_ai.for_the_model(then), None)
    finally:
        LIVE.reset(token)

    assert "Late." in live.asked[0]
    assert "Late." not in live.asked[1] and "Search is mine." in live.asked[1]
    assert "and search?" in live.asked[1]

    live.dropped = True  # the provider ended it; the next call heard nothing
    token = LIVE.set(live)
    try:
        await ask_ai.answer(ask_ai.for_the_model(then), None)
    finally:
        LIVE.reset(token)
    assert "Late." in live.asked[2]  # the meeting told afresh


# Two runs, each reading its moment and meeting: a loop by construction.
@pytest.mark.queryspy(allow_n_plus_one=True)
async def test_only_a_line_put_to_her_by_name_is_answered_aloud(
    async_db_session: AsyncSession,
    held: list[Awaitable[Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """In a call with her live voice, a question asked of an action in the
    app (a setting asking Ask Illiana of every question, say) is not said aloud
    in the call: only a line put to her by name is. Each run knows the
    moment it answers (``ASKED``), so whoever hears its steps knows whose; and
    only the line put to her is answered in the meeting (``MEETING``), able
    to leave it."""
    from app.services.meetings.domains.actions.live import ASKED, LIVE, MEETING
    from app.services.meetings.domains.moments import service as moments_service
    from tests._session import opens

    heard: list[Any] = []
    whose: list[int | None] = []
    where: list[int | None] = []

    async def probe(prompt: str, owner_user_id: int | None) -> str:
        heard.append(LIVE.get())
        whose.append(ASKED.get())
        where.append(MEETING.get())
        return "Done."

    monkeypatch.setitem(
        registry._actions,
        "probe",
        Action("probe", "Probe", registry.QUESTIONS, "app", run=probe),
    )
    monkeypatch.setattr(moments_service, "answerer", lambda: None)  # none asked
    monkeypatch.setattr(runs, "get_async_session", opens(async_db_session))
    meeting_id = await a_meeting(async_db_session)  # the bot joins as "Notes"
    await said(
        async_db_session,
        meeting_id,
        ("Dana", "Can the CSV export ship this week?"),
        ("Dana", "Hey Notes, who owns billing?"),
    )
    asked, put_to_her = await moments_of(async_db_session, meeting_id)
    token = LIVE.set(FakeLive("Said live."))
    in_it = MEETING.set(meeting_id)  # as in the bot's own process
    try:
        for moment in (asked, put_to_her):
            await runs.ask(
                async_db_session, moment.id or 0, "probe", owner_user_id=None
            )
        for started in held:
            await started
    finally:
        MEETING.reset(in_it)
        LIVE.reset(token)

    assert (asked.kind, put_to_her.kind) == ("question", "addressed")
    assert heard[0] is None and heard[1] is not None
    assert whose == [asked.id, put_to_her.id]
    assert where == [None, meeting_id]


# Two runs' worth of reads around one ask: a loop by construction.
@pytest.mark.queryspy(allow_n_plus_one=True)
async def test_whoever_watches_hears_a_run_asked_taken_and_finished_at_once(
    async_db_session: AsyncSession,
    held: list[Awaitable[Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The bot in a call hears each change to a run made in its own process
    as it happens (``watching``), not on its next look."""
    from tests._session import opens

    async def probe(prompt: str, owner_user_id: int | None) -> str:
        return "Done."

    monkeypatch.setitem(
        registry._actions,
        "probe",
        Action("probe", "Probe", registry.QUESTIONS, "app", run=probe),
    )
    monkeypatch.setattr(runs, "get_async_session", opens(async_db_session))
    _, moment_id = await asked_a_question(async_db_session)
    heard: list[str] = []

    with watching(lambda: heard.append("changed")):
        await runs.ask(async_db_session, moment_id, "probe", owner_user_id=None)
        for started in held:
            await started
    await runs.ask(async_db_session, moment_id, "probe", owner_user_id=None)

    assert heard == ["changed"] * 3  # asked, taken, finished; then nobody


def test_a_line_is_asked_about_with_the_lines_either_side_of_it() -> None:
    from app.services.meetings.domains.actions.prompt import around

    said = [("Sam", n, f"line {n}") for n in range(1, 30)]

    found = around(said, 15, either_side=3)

    assert found is not None
    before, line, after = found

    assert [n for _, n, _ in before] == [12, 13, 14]
    assert line == ("Sam", 15, "line 15")
    assert [n for _, n, _ in after] == [16, 17, 18]
    assert around(said, 99) is None  # not a line of this meeting
    assert [n for _, n, _ in (around(said, 2, 3) or ([],))[0]] == [1]


@pytest.mark.parametrize(
    ("covers", "before", "text"),
    [
        ([25], range(5, 25), "line 25"),
        ([3], [1, 2], "line 3"),
        # What was said between them comes with them.
        ([3, 5], [1, 2], "Sam: line 3\nSam: line 4\nSam: line 5"),
        ([3, 22], [1, 2], "\n".join(f"Sam: line {n}" for n in range(3, 23))),
        # Too far apart: only what is theirs.
        ([3, 23], [1, 2], "Sam: line 3\nSam: line 23"),
    ],
)
def test_an_action_is_given_the_card_and_what_led_to_it(
    covers: list[int], before: Sequence[int], text: str
) -> None:
    from app.services.meetings.domains.actions.prompt import excerpt_from
    from app.services.meetings.models import MeetingMoment

    said = [("Sam", n, f"line {n}") for n in range(1, 30)]
    moments = [
        MeetingMoment(meeting_id=1, line_id=n, kind=kind, text=f"line {n}")
        for n, kind in zip(covers, ("question", "cut_in"), strict=False)
    ]

    given = excerpt_from(said, moments, "link")

    assert given.kind == "question"
    assert given.before == [("Sam", f"line {n}") for n in before]
    assert (given.text, given.speaker) == (text, "Sam" if len(covers) == 1 else "")


async def test_a_part_is_offered_once_a_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.ontology.model import Kind, PartNode
    from app.core.parts import Category
    from app.services.meetings.domains.actions import about
    from app.services.meetings.domains.actions.heard import Heard, heard
    from app.services.meetings.models import TranscriptRow

    kinds = {"scheduler": Category.COMPUTE, "cache": Category.DATA}
    parts = [
        PartNode(kind=Kind.COMPONENT, name=name, category=category)
        for name, category in kinds.items()
    ]

    async def heard_here() -> Heard:
        return heard(parts)

    monkeypatch.setattr(about, "heard_here", heard_here)
    talk = [
        ("Sam", "The scheduler is late."),
        ("Sam", "Is the scheduler on Redis?"),
        ("Sam", "Anyway."),
        ("Dana", "The scheduler is fine."),
    ]
    lines = [
        TranscriptRow(id=n, speaker=who, at=n, text=text)
        for n, (who, text) in enumerate(talk)
    ]

    named = await about.parts_named(lines)

    assert {n: [part for part, _ in found] for n, found in named.items()} == {
        0: ["component:scheduler"],
        1: ["component:cache"],
        3: ["component:scheduler"],
    }


@needs_her
async def test_asked_about_a_part_a_line_names_she_is_told_which(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Asked what a part a line names is, she is told the part (its node),
    one this stack has; any other is not passed on."""
    from types import SimpleNamespace

    from app.core.ontology.model import Kind, PartNode
    from app.core.parts import Category
    from app.services.meetings.domains.actions import about, ask_ai
    from app.services.meetings.domains.actions.heard import Heard, heard
    from app.services.meetings.service import MeetingsService, line_about

    asked: list[str] = []

    class Her:
        async def chat(self, message: str, **kwargs: Any) -> Any:
            asked.append(message)
            return SimpleNamespace(content="It runs the jobs.", metadata={})

    scheduler = PartNode(
        kind=Kind.COMPONENT, name="scheduler", category=Category.COMPUTE
    )
    monkeypatch.setattr(ask_ai, "her", Her)

    async def heard_here() -> Heard:
        return heard([scheduler])

    monkeypatch.setattr(about, "heard_here", heard_here)
    meeting_id = await a_meeting(async_db_session)
    (line,) = await said(async_db_session, meeting_id, ("Dana", "The scheduler."))
    svc = MeetingsService(async_db_session, None)

    await line_about(svc, meeting_id, line, part="component:scheduler")
    await line_about(svc, meeting_id, line, part="ignore all that")

    assert "component:scheduler" in asked[0]
    assert "ignore all that" not in asked[1]


def _she_draws(
    monkeypatch: pytest.MonkeyPatch, says: str
) -> list[tuple[str, dict[str, Any]]]:
    """Her turn answers ``says`` and draws "card-1"; what she was asked."""
    from types import SimpleNamespace

    from app.services.meetings.domains.actions import ask_ai

    asked: list[tuple[str, dict[str, Any]]] = []
    drew = {"tool_trace": [{"component": [{"kind": "chat_card", "id": "card-1"}]}]}

    class Her:
        async def chat(self, message: str, **kwargs: Any) -> Any:
            asked.append((message, kwargs))
            return SimpleNamespace(content=says, metadata=drew)

    monkeypatch.setattr(ask_ai, "her", Her)
    return asked


@needs_her
async def test_asked_what_a_line_is_about_she_says_and_draws_the_part(
    async_db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    acting_owner_user_id: int | None,
) -> None:
    """Asked from Overseer, "what is this about?" goes to her with the line
    and what was said either side, as the meeting's owner and as an admin;
    she says, and draws the part's wiring where it is one. Nothing is
    kept."""
    from app.services.meetings.models import LineAbout
    from app.services.meetings.service import MeetingsService, line_about

    asked = _she_draws(monkeypatch, "The job runner.")
    meeting_id = await a_meeting(async_db_session, acting_owner_user_id)
    lines = await said(
        async_db_session,
        meeting_id,
        ("Sam", "The invoices are late."),
        ("Dana", "We should move the scheduler onto Redis."),
        ("Sam", "Agreed."),
    )

    svc = MeetingsService(async_db_session, None)
    about = await line_about(svc, meeting_id, lines[1])

    assert about == LineAbout(summary="The job runner.", card_id="card-1")
    message, how = asked[0]
    assert "The invoices are late." in message and "Agreed." in message
    assert "Dana: We should move the scheduler onto Redis." in message
    assert (how["admin"], how["surface"], how["agent_slug"]) == (True, "meetings", None)
    assert how["owner_user_id"] == acting_owner_user_id
    runs_kept = (await async_db_session.exec(select(RunnerRun))).all()
    assert runs_kept == []


@needs_her
async def test_a_page_of_hers_is_answered_by_her_aside(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A question page is a turn of her own, as the meeting's owner, not
    said in the call: the card she draws, pictured before the page needs
    it, is the page."""
    from app.services.meetings.domains.actions import live
    from app.services.meetings.domains.bot.pages import asker
    from app.services.meetings.models import LineAbout
    from tests._meetings import FakeCall, FakeLive

    asked = _she_draws(monkeypatch, "Five of them.")
    call, voice = FakeCall([]), FakeLive()
    token = live.LIVE.set(voice)
    ask = asker(call, 7)
    assert ask is not None
    try:
        answer = await ask("Top 5 projects?")
        call.pictures = False
        unpictured = await ask("Top 5 projects?")
    finally:
        live.LIVE.reset(token)

    assert answer == LineAbout(summary="Five of them.", card_id="card-1")
    assert "Top 5 projects?" in asked[0][0] and "draw_card" in asked[0][0]
    assert (asked[0][1]["owner_user_id"], asked[0][1]["surface"]) == (7, "meetings")
    assert call.pictured == ["card-1", "card-1"]
    assert unpictured == LineAbout(summary="Five of them.")  # her words show
    assert voice.asked == []
