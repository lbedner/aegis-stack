"""Ask Illiana (``actions.ask_ai``): what she is asked of a moment, a line or
a page, and where she says it: in a turn of her own, or live in the call."""

from collections.abc import Callable, Iterator, Sequence
from typing import Any

import pytest
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.components.runner.models import RunnerRun
from app.core.config import settings
from app.core.parts import Category
from app.services.meetings.domains.actions import about, live, registry, runs
from app.services.meetings.domains.actions.prompt import Excerpt, around, excerpt_from
from app.services.meetings.domains.bot.pages import asker
from app.services.meetings.domains.moments import service as moments_service
from app.services.meetings.domains.moments.service import answerer, moments_of
from app.services.meetings.models import LineAbout, MeetingMoment, TranscriptRow
from app.services.meetings.service import MeetingsService, line_about
from tests._meetings import (
    FakeCall,
    FakeLive,
    a_meeting,
    an_action,
    her_turns,
    hold_the_app,
    needs_her,
    parts_are,
    said,
)


@pytest.fixture
def in_her_call() -> Iterator[Callable[[Any], Any]]:
    """Whoever answers is in a call with the live voice given."""
    before = live.LIVE.set(None)
    yield live.LIVE.set
    live.LIVE.reset(before)


@needs_her
async def test_a_question_put_to_the_bot_is_answered_by_her_unasked(
    async_db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Named, she answers: no setting asks it. She is asked as herself,
    Overseer's own agent (her prompt, her tools), with the meeting so far,
    in a conversation of the meetings' own."""
    held = hold_the_app(monkeypatch, async_db_session)
    asked = her_turns(monkeypatch, "Sam owns billing.")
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
    assert how["instructions"] == live.IN_A_MEETING
    assert live.IN_A_MEETING not in message
    assert "The invoices went out late again." in message
    assert "who owns billing?" in message
    assert how["agent_slug"] is None and how["surface"] == "meetings"


@needs_her
def test_what_answers_her_unasked_is_hers_unless_a_setting_names_another(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One choice, read by the moments and by the bot in the call alike:
    hers, else a setting's; none where the stack has nothing to answer."""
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
    monkeypatch: pytest.MonkeyPatch, in_her_call: Callable[[Any], Any]
) -> None:
    """Live, her answer is made and heard in the call at once; once the
    live call fails, or is over, she answers as she did, in a chat turn."""
    from app.services.meetings.domains.actions import ask_ai

    her_turns(monkeypatch, "From the chat.")
    question = "Who owns billing?"
    voice = FakeLive("Said live.")

    in_her_call(voice)
    assert await ask_ai.answer(question, None) == registry.AppAnswer("Said live.")
    assert voice.asked == [question]
    for lost in (FakeLive(RuntimeError("Her live call ended")), FakeLive(open=False)):
        in_her_call(lost)
        answered = await ask_ai.answer(question, None)
        assert answered == registry.AppAnswer("From the chat.")


@needs_her
async def test_her_chat_answer_says_what_it_cost(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The cost of her chat reply comes back with her words."""
    from app.services.meetings.domains.actions import ask_ai

    her_turns(monkeypatch, "Sam does.", cost=0.25)

    answered = await ask_ai.answer("Who owns billing?", None)

    assert answered == registry.AppAnswer("Sam does.", cost=0.25)


@needs_her
async def test_her_live_call_is_told_only_what_it_has_not_heard(
    in_her_call: Callable[[Any], Any],
) -> None:
    """One call lasts the meeting and holds every question put to it, and
    what led to each: sent again, each answer would cost more than the
    last. Each question after the first carries only the lines since."""
    from app.services.meetings.domains.actions import ask_ai

    late, billing = ("Sam", "Late."), ("Dana", "who owns billing?")
    first = Excerpt("addressed", "", *billing, [late])
    then = Excerpt(
        "addressed",
        "",
        "Dana",
        "and search?",
        [late, billing, ("Sam", "Search is mine.")],
    )
    voice = FakeLive("Sam does.")
    in_her_call(voice)

    await ask_ai.answer(ask_ai.for_the_model(first), None)
    await ask_ai.answer(ask_ai.for_the_model(then), None)
    voice.dropped = True  # the provider ended it; the next call heard nothing
    await ask_ai.answer(ask_ai.for_the_model(then), None)

    opened, since, afresh = voice.asked
    assert "Late." in opened and "Late." in afresh
    assert "Late." not in since and "Search is mine." in since
    assert "and search?" in since


# Two runs, each reading its moment and meeting: a loop by construction.
@pytest.mark.queryspy(allow_n_plus_one=True)
async def test_only_a_line_put_to_her_by_name_is_answered_aloud(
    async_db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    in_her_call: Callable[[Any], Any],
) -> None:
    """In a call with her live voice, a question asked of an action in the
    app (a setting asking Ask Illiana of every question, say) is not said aloud
    in the call: only a line put to her by name is. Each run knows the
    moment it answers (``ASKED``), so whoever hears its steps knows whose; and
    only the line put to her is answered in the meeting (``MEETING``), able
    to leave it."""
    voices: list[Any] = []
    whose: list[int | None] = []
    where: list[int | None] = []

    async def probe(prompt: str, owner_user_id: int | None) -> registry.AppAnswer:
        voices.append(live.LIVE.get())
        whose.append(live.ASKED.get())
        where.append(live.MEETING.get())
        return registry.AppAnswer("Done.")

    an_action(monkeypatch, "probe", probe)
    monkeypatch.setattr(moments_service, "answerer", lambda: None)  # none asked
    held = hold_the_app(monkeypatch, async_db_session)
    meeting_id = await a_meeting(async_db_session)  # the bot joins as "Notes"
    await said(
        async_db_session,
        meeting_id,
        ("Dana", "Can the CSV export ship this week?"),
        ("Dana", "Hey Notes, who owns billing?"),
    )
    asked, put_to_her = await moments_of(async_db_session, meeting_id)
    in_her_call(FakeLive("Said live."))
    in_it = live.MEETING.set(meeting_id)  # as in the bot's own process
    try:
        for moment in (asked, put_to_her):
            await runs.ask(async_db_session, moment.id, "probe", owner_user_id=None)
        for started in held:
            await started
    finally:
        live.MEETING.reset(in_it)

    assert (asked.kind, put_to_her.kind) == ("question", "addressed")
    assert voices[0] is None and voices[1] is not None
    assert whose == [asked.id, put_to_her.id]
    assert where == [None, meeting_id]


def test_a_line_is_asked_about_with_the_lines_either_side_of_it() -> None:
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
    parts_are(monkeypatch, scheduler=Category.COMPUTE, cache=Category.DATA)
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
    asked = her_turns(monkeypatch, "It runs the jobs.")
    parts_are(monkeypatch, scheduler=Category.COMPUTE)
    meeting_id = await a_meeting(async_db_session)
    (line,) = await said(async_db_session, meeting_id, ("Dana", "The scheduler."))
    svc = MeetingsService(async_db_session, None)

    await line_about(svc, meeting_id, line, part="component:scheduler")
    await line_about(svc, meeting_id, line, part="ignore all that")

    assert "component:scheduler" in asked[0][0]
    assert "ignore all that" not in asked[1][0]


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
    asked = her_turns(monkeypatch, "The job runner.", card="card-1")
    meeting_id = await a_meeting(async_db_session, acting_owner_user_id)
    lines = await said(
        async_db_session,
        meeting_id,
        ("Sam", "The invoices are late."),
        ("Dana", "We should move the scheduler onto Redis."),
        ("Sam", "Agreed."),
    )

    svc = MeetingsService(async_db_session, None)
    told = await line_about(svc, meeting_id, lines[1])

    assert told == LineAbout(summary="The job runner.", card_id="card-1")
    message, how = asked[0]
    assert "The invoices are late." in message and "Agreed." in message
    assert "Dana: We should move the scheduler onto Redis." in message
    assert (how["admin"], how["surface"], how["agent_slug"]) == (True, "meetings", None)
    assert how["owner_user_id"] == acting_owner_user_id
    runs_kept = (await async_db_session.exec(select(RunnerRun))).all()
    assert runs_kept == []


@needs_her
async def test_a_page_of_hers_is_answered_by_her_aside(
    monkeypatch: pytest.MonkeyPatch, in_her_call: Callable[[Any], Any]
) -> None:
    """A question page is a turn of her own, as the meeting's owner, not
    said in the call: the card she draws, pictured before the page needs
    it, is the page."""
    asked = her_turns(monkeypatch, "Five of them.", card="card-1")
    call, voice = FakeCall([]), FakeLive()
    in_her_call(voice)
    ask = asker(call, 7)
    assert ask is not None

    answer = await ask("Top 5 projects?")
    call.pictures = False
    unpictured = await ask("Top 5 projects?")

    assert answer == LineAbout(summary="Five of them.", card_id="card-1")
    assert "Top 5 projects?" in asked[0][0] and "draw_card" in asked[0][0]
    assert (asked[0][1]["owner_user_id"], asked[0][1]["surface"]) == (7, "meetings")
    assert call.pictured == ["card-1", "card-1"]
    assert unpictured == LineAbout(summary="Five of them.")  # her words show
    assert voice.asked == []
