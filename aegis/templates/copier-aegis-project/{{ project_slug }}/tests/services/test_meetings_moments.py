"""Moments: what is heard in a call that something can be done with. A
detector per kind reads each line as the bot writes it, and again as it
grows; the first kind is a question someone other than the owner asks."""

import pytest
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.meetings.domains.moments import detectors
from app.services.meetings.domains.moments.detectors import register_detector
from app.services.meetings.domains.moments.queries import before_in
from app.services.meetings.domains.moments.service import (
    find_again,
    moments_of,
    state_of,
)
from app.services.meetings.domains.moments.tidy import meeting_ids_of
from app.services.meetings.domains.notes.queries import delete_in
from app.services.meetings.models import Caption, MeetingMoment, TranscriptLine
from app.services.meetings.service import MeetingsService, write_captions
from tests._meetings import (
    MEET,
    OTHER,
    a_meeting,
    a_run,
    hold_the_answers,
    in_call,
    kept_series,
    said,
    someone_else,
    topic,
)
from tests._session import rows_of


@pytest.fixture(autouse=True)
def _her_answer_held(monkeypatch: pytest.MonkeyPatch) -> None:
    hold_the_answers(monkeypatch)


def kept(
    meeting_id: int, line_id: int, text: str, kind: str = "question"
) -> MeetingMoment:
    """A moment as an earlier reading kept it."""
    return MeetingMoment(meeting_id=meeting_id, line_id=line_id, kind=kind, text=text)


async def _kinds(db: AsyncSession, meeting_id: int) -> list[tuple[str, str]]:
    return [(m.kind, m.text) for m in await moments_of(db, meeting_id)]


async def test_a_question_someone_asks_is_a_moment(
    async_db_session: AsyncSession,
) -> None:
    meeting_id = await a_meeting(async_db_session)

    lines = await said(
        async_db_session,
        meeting_id,
        ("Dana", "The report is late."),
        ("Dana", "Can we ship the CSV export this week?"),
    )

    (moment,) = await moments_of(async_db_session, meeting_id)
    assert moment.kind == "question"
    assert moment.line_id == lines[1]
    assert moment.speaker == "Dana"
    assert moment.text == "Can we ship the CSV export this week?"


async def test_the_owners_own_question_is_not(async_db_session: AsyncSession) -> None:
    meeting_id = await a_meeting(async_db_session)
    await said(async_db_session, meeting_id, ("Sam", "Hi."))
    await MeetingsService(async_db_session, None).set_me(meeting_id, "Sam")

    await said(async_db_session, meeting_id, ("Sam", "Is everyone here?"))

    assert await moments_of(async_db_session, meeting_id) == []


async def test_a_line_that_grows_into_a_question_becomes_one_and_follows_it(
    async_db_session: AsyncSession,
) -> None:
    """A caption keeps growing while its speaker talks: the moment appears
    when the line turns into a question, and its text follows the line."""
    meeting_id = await a_meeting(async_db_session)
    rows: dict[str, int] = {}

    async def caption(text: str, at: float) -> None:
        line = Caption("1", "Dana", text)
        await write_captions(async_db_session, meeting_id, [line], rows, at, {"1": 0.0})

    await caption("So the export", 1.0)
    assert await moments_of(async_db_session, meeting_id) == []
    await caption("So the export, can it ship?", 2.0)
    await caption("So the export, can it ship this week?", 3.0)

    (moment,) = await moments_of(async_db_session, meeting_id)
    assert moment.text == "So the export, can it ship this week?"


async def test_a_detector_registered_for_a_kind_finds_its_moments(
    async_db_session: AsyncSession,
) -> None:
    """Moments are not only questions: any kind a detector is registered
    for is found the same way."""
    register_detector(
        "mention",
        lambda heard: heard.text if "GridCo" in heard.text else None,
        replace=True,
    )
    try:
        meeting_id = await a_meeting(async_db_session)
        await said(async_db_session, meeting_id, ("Tom", "GridCo moves to OAuth."))

        found = await _kinds(async_db_session, meeting_id)
        assert found == [("mention", "GridCo moves to OAuth.")]
    finally:
        detectors.unregister_detector("mention")


async def test_questions_asked_close_together_are_one(
    async_db_session: AsyncSession,
) -> None:
    """A burst of questions on one thing (a question, its follow-up, a
    fragment) is one: led by the first, the rest with it, and a prompt
    that has them all; a question asked minutes later is its own."""
    meeting_id = await a_meeting(async_db_session)
    first, _, follow, later = await said(
        async_db_session,
        meeting_id,
        ("Dana", "Can the export ship this week?"),
        ("Tom", "It depends on billing."),
        ("Dana", "Did billing sign off on it?"),
        ("Priya", "How long has delivery taken?"),
        at=[0.0, 20.0, 40.0, 400.0],
    )

    led, alone = await moments_of(async_db_session, meeting_id)

    assert (led.line_id, [m.line_id for m in led.also]) == (first, [follow])
    assert (alone.line_id, alone.also) == (later, [])
    copy = next(a for a in led.actions if a.where == "browser")
    assert "export ship" in (copy.prompt or "") and "billing sign off" in (
        copy.prompt or ""
    )
    assert "It depends on billing." in (copy.prompt or "")


async def test_questions_on_one_topic_are_one_card_wherever_said(
    async_db_session: AsyncSession,
) -> None:
    """Once questions carry a topic (the model's clean-up), one topic is one
    card, however far apart in the call they were asked, under its topic."""
    meeting_id = await a_meeting(async_db_session)
    early, late = await said(
        async_db_session,
        meeting_id,
        ("Dana", "How do members return a scale?"),
        ("Tom", "What does the assistant say about returns?"),
        apart=900.0,
    )
    found = await moments_of(async_db_session, meeting_id)
    await topic(async_db_session, [m.id for m in found], "Scale returns")

    (card,) = await moments_of(async_db_session, meeting_id)

    assert card.topic == "Scale returns"
    assert (card.line_id, [m.line_id for m in card.also]) == (early, [late])


async def test_past_meetings_are_looked_over_again(
    async_db_session: AsyncSession,
) -> None:
    """A meeting kept before a detector (or before it changed) is read
    again: a question it now finds is made, and one it no longer finds goes,
    unless something was already asked of it."""
    meeting_id = await a_meeting(async_db_session)
    real, noise, asked = await said(
        async_db_session,
        meeting_id,
        ("Dana", "Can the export ship this week?"),
        ("Tom", "Right?"),
        ("Tom", "Okay?"),
    )
    await delete_in(async_db_session, MeetingMoment.meeting_id, [meeting_id])
    # As a looser detector once kept them: the noise, and one asked of.
    asked_of = kept(meeting_id, asked, "Okay?")
    async_db_session.add_all([kept(meeting_id, noise, "Right?"), asked_of])
    await async_db_session.flush()
    async_db_session.add(a_run(asked_of.id or 0, action="agent", prompt="?"))
    await async_db_session.commit()

    await find_again(async_db_session, [meeting_id])

    found = await moments_of(async_db_session, meeting_id)
    lines = [m.line_id for led in found for m in [led, *led.also]]
    assert sorted(lines) == sorted([real, asked])


async def test_what_the_bot_obeyed_is_not_read_over(
    async_db_session: AsyncSession,
) -> None:
    """A cut-in, a go-on and a stop are the call's, read as it heard them
    (her voice, played): read over from the lines kept, none is dropped."""
    meeting_id = await a_meeting(async_db_session)
    (line,) = await said(async_db_session, meeting_id, ("Dana", "Hold on there."))
    async_db_session.add(kept(meeting_id, line, "Hold on there.", "cut_in"))
    await async_db_session.commit()

    await find_again(async_db_session, [meeting_id])

    kinds = await async_db_session.exec(
        select(MeetingMoment.kind).where(MeetingMoment.line_id == line)
    )
    assert "cut_in" in kinds.all()


async def test_a_call_still_going_is_not_read_over(
    async_db_session: AsyncSession,
) -> None:
    """While the bot is in, its moments are its own to keep: looking the
    call over then would drop what it is still adding."""
    from app.services.meetings.domains.moments.tidy import look_over

    meeting_id = await in_call(async_db_session)
    (noise,) = await said(async_db_session, meeting_id, ("Tom", "Right?"))
    async_db_session.add(kept(meeting_id, noise, "Right?"))
    await async_db_session.commit()

    await look_over(async_db_session, [meeting_id])

    (moment,) = await moments_of(async_db_session, meeting_id)
    assert moment.line_id == noise


async def test_a_series_or_every_meeting_is_read_over(
    async_db_session: AsyncSession,
) -> None:
    """What ``find_again`` is handed for a series: its meetings, every one
    on its link however it was pasted; or every meeting."""
    svc = MeetingsService(async_db_session, None)
    first = await svc.request(MEET, "Notes")
    again = await svc.request(f"{MEET}?authuser=0", "Notes")
    elsewhere = await svc.request(OTHER, "Notes")
    theirs = await MeetingsService(
        async_db_session, await someone_else(async_db_session)
    ).request(MEET, "Notes")
    series_id = await kept_series(async_db_session, None)

    on_it = await meeting_ids_of(async_db_session, series_id)
    every = await meeting_ids_of(async_db_session)

    # A series is its owner's: another owner's meeting on the link is not in it.
    assert sorted(on_it) == sorted([first.id, again.id])
    assert sorted(every) == sorted([first.id, again.id, elsewhere.id, theirs.id])
    with pytest.raises(LookupError):
        await meeting_ids_of(async_db_session, 0)


async def test_a_line_put_to_the_bot_is_its_moment_not_a_question(
    async_db_session: AsyncSession,
) -> None:
    meeting_id = await a_meeting(async_db_session)  # the bot joins as "Notes"

    await said(async_db_session, meeting_id, ("Dana", "Hey Notes, who owns billing?"))

    assert await _kinds(async_db_session, meeting_id) == [
        ("addressed", "who owns billing?")
    ]


async def test_an_agent_that_answers_only_its_owner_is_woken_only_by_them(
    async_db_session: AsyncSession,
) -> None:
    from app.services.meetings.models import BotAccount

    agent = BotAccount(name="work", display_name="Notes", login_secret="X")
    async_db_session.add(agent)
    await async_db_session.commit()
    meeting = await MeetingsService(async_db_session, None).request(
        MEET, "Notes", account_id=agent.id
    )
    meeting_id = meeting.id or 0
    await said(async_db_session, meeting_id, ("Sam", "Hi."))
    await MeetingsService(async_db_session, None).set_me(meeting_id, "Sam")

    await said(async_db_session, meeting_id, ("Dana", "Hey Notes, who owns billing?"))
    await said(async_db_session, meeting_id, ("Sam", "Hey Notes, who owns search?"))

    kinds = await _kinds(async_db_session, meeting_id)
    assert ("addressed", "who owns search?") in kinds
    assert ("addressed", "who owns billing?") not in kinds


async def test_each_question_put_to_the_bot_is_its_own_card(
    async_db_session: AsyncSession,
) -> None:
    """Questions asked close together are one card; questions put to her by
    name are each answered."""
    from app.services.meetings.domains.moments.service import cards_of

    meeting_id = await a_meeting(async_db_session)
    await said(
        async_db_session,
        meeting_id,
        ("Dana", "Hey Notes, who owns billing?"),
        ("Dana", "Hey Notes, who owns search?"),
    )

    cards = await cards_of(async_db_session, meeting_id)
    assert len({id(card) for card in cards.values()}) == 2


async def test_what_its_asker_says_right_after_the_bot_is_put_to_it(
    async_db_session: AsyncSession,
) -> None:
    """Only from the one it answered: someone else talking just after it
    is not talking to it."""
    meeting_id = await a_meeting(async_db_session)

    await said(
        async_db_session,
        meeting_id,
        ("Dana", "Hey Notes, how does a request get in?"),
        ("You", "Could you finish the question?"),
        ("Dana", "How does a request reach the database?"),
        ("You", "Through the gateway, then the API."),
        ("Sam", "Can we move on to lunch now?"),
        apart=2.0,
    )

    kinds = await _kinds(async_db_session, meeting_id)
    assert ("addressed", "How does a request reach the database?") in kinds
    assert ("addressed", "Can we move on to lunch now?") not in kinds


async def test_after_a_stop_what_its_asker_says_next_is_not_put_to_it(
    async_db_session: AsyncSession,
) -> None:
    """Stopped, she listens again: only her name wakes her, not the window
    after her last words. A stop is no moment of the meeting to list."""
    meeting_id = await a_meeting(async_db_session)

    await said(
        async_db_session,
        meeting_id,
        ("Dana", "Hey Notes, how does a request get in?"),
        ("You", "Through the gateway, then the API."),
        ("Dana", "Stop."),
        ("You", "Then the"),
        ("Dana", "How does a request reach the database?"),
        apart=2.0,
    )

    kinds = [m.kind for m in await moments_of(async_db_session, meeting_id)]
    assert kinds == ["addressed", "question"]  # the room's question, not hers


async def test_a_line_knows_who_spoke_before_it_and_how_long_ago(
    async_db_session: AsyncSession,
) -> None:
    """Below zero is talking over them. Who last put something to the bot
    is kept until somebody stops it."""
    meeting_id = await a_meeting(async_db_session)
    lines = await said(
        async_db_session,
        meeting_id,
        *(("Dana", "One."), ("Sam", "Two."), ("Dana", "Three."), ("Sam", "Four.")),
        at=(0, 10, 14, 20),
    )
    ends = dict(zip(lines, (4, 15, 16, 21), strict=True))
    for row in await rows_of(async_db_session, TranscriptLine):
        row.end_seconds = ends[row.id]
    for line, kind in ((lines[0], "addressed"), (lines[2], "stop")):
        async_db_session.add(kept(meeting_id, line, "-", kind))
    await async_db_session.flush()

    before = await before_in(async_db_session, [meeting_id])

    assert before == {
        lines[1]: ("Dana", 6.0, "Dana", "One."),
        lines[2]: ("Sam", -1.0, "Dana", "Two."),
        lines[3]: ("Dana", 4.0, "", "Three."),
    }


@pytest.mark.parametrize(
    ("status", "where", "runner", "stalled", "says"),
    [
        ("asked", "app", None, False, "Asked"),
        ("asked", "runner", None, False, "Waiting for a runner"),
        ("asked", "runner", None, True, "No runner is running"),
        ("claimed", "runner", "laptop", False, "Answering on laptop"),
        ("claimed", "app", "app", False, "Answering"),
        ("done", "runner", "laptop", False, "Answered on laptop"),
        ("failed", "runner", None, False, "Answered"),
    ],
)
def test_where_a_run_stands_is_said_with_its_runner(
    status: str, where: str, runner: str | None, stalled: bool, says: str
) -> None:
    said = state_of(status, where, runner, stalled, "Answered")

    assert said.removesuffix("\u2026").split(":")[0] == says
