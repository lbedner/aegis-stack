"""The meeting bot's run (``domains.bot.run.run_meeting``): it asks to join, waits to be
admitted, says who it is, stays until there is a reason to leave, and
writes each step on the meeting row, never over a leave request or a
failure written elsewhere. A scripted call stands in for the browser; the
Meet page itself is tested against a fake page (``test_meet_page``)."""

import asyncio
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.components.runner.models import CLAIMED, DONE
from app.core.config import settings
from app.services.meetings.domains.accounts import service as accounts
from app.services.meetings.domains.actions.live import MEETING
from app.services.meetings.domains.bot import card, transcript, voice
from app.services.meetings.domains.bot import run as bot
from app.services.meetings.domains.bot.meet import CallState
from app.services.meetings.models import (
    CAPTIONS,
    LEFT,
    SHORTCUT,
    Caption,
    Meeting,
    MeetingParticipant,
    MeetingStatus,
)
from app.services.meetings.service import MeetingsService, transition
from tests._meetings import (
    MEET,
    SAID,
    SHOWN,
    FakeCall,
    a_run,
    asked_a_question,
    bot_on,
    her_answer,
    hold_the_answers,
    needs_her,
)
from tests._session import opens

# The run beats on every look here (BEAT_SECONDS is 0), by design.
pytestmark = pytest.mark.queryspy(allow_n_plus_one=True)


@pytest.fixture
def run(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> Callable[..., Any]:
    """Run the bot against ``call`` on a meeting (a new Meet meeting unless
    given), without waiting between looks; returns the meeting after."""

    async def go(
        call: FakeCall,
        meeting: Meeting | None = None,
        notes: Callable[[int], Any] | None = None,
    ) -> Meeting:
        if meeting is None:
            meeting = await MeetingsService(async_db_session, None).request(
                MEET, "Notes"
            )
        bot_on(monkeypatch, async_db_session, call, notes=notes)
        await bot.run_meeting(meeting.id)  # type: ignore[arg-type]
        await async_db_session.refresh(meeting)
        return meeting

    return go


@pytest.fixture
def meeting(async_db_session: AsyncSession) -> Callable[..., Any]:
    async def make() -> Meeting:
        return await MeetingsService(async_db_session, None).request(MEET, "Notes")

    return make


async def test_it_joins_announces_itself_and_leaves_when_the_call_ends(
    run: Callable[..., Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    moved: list[MeetingStatus] = []

    async def recorded(*args: Any, **kwargs: Any) -> bool:
        applied = await transition(*args, **kwargs)
        if applied:
            moved.append(args[2])
        return applied

    monkeypatch.setattr(bot, "transition", recorded)
    call = FakeCall([CallState.WAITING, CallState.IN_CALL, CallState.ENDED])

    meeting: Meeting = await run(call)

    assert call.asked_as == "Notes"
    assert moved == [
        MeetingStatus.JOINING,
        MeetingStatus.WAITING,
        MeetingStatus.IN_CALL,
        MeetingStatus.LEFT,
    ]
    assert call.said and call.said[0].startswith("Notes is taking notes")
    assert meeting.joined_at and meeting.left_at and meeting.seen_at
    assert meeting.failure_reason is None
    assert not call.left  # the call was already over


async def test_it_announces_itself_as_set_and_always_says_it_transcribes(
    run: Callable[..., Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Who it says it is comes from ``MEETINGS_ANNOUNCEMENT`` (``{name}`` the
    name it joins as); that the call is transcribed is said whatever it is
    set to."""
    monkeypatch.setattr(
        settings, "MEETINGS_ANNOUNCEMENT", "{name}, envoy of His Grace, is here"
    )
    call = FakeCall([CallState.IN_CALL, CallState.ENDED])

    await run(call)

    assert call.said[0] == (
        "Notes, envoy of His Grace, is here. What is said here is transcribed."
    )


async def test_a_refused_join_fails_with_the_reason(run: Callable[..., Any]) -> None:
    meeting: Meeting = await run(FakeCall([CallState.WAITING, CallState.REFUSED]))

    assert meeting.status == MeetingStatus.FAILED
    assert "refused" in (meeting.failure_reason or "")


async def test_nobody_admitting_it_fails_after_the_wait(
    run: Callable[..., Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bot, "ADMIT_TIMEOUT_SECONDS", 0)

    meeting: Meeting = await run(FakeCall([CallState.WAITING]))

    assert meeting.status == MeetingStatus.FAILED
    assert "admitted" in (meeting.failure_reason or "")


async def test_left_alone_it_leaves(
    run: Callable[..., Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bot, "ALONE_SECONDS", 0)
    call = FakeCall([CallState.IN_CALL], people=[3, 1])

    meeting: Meeting = await run(call)

    assert call.left and meeting.status == MeetingStatus.LEFT


async def test_in_early_it_waits_for_the_others_to_come(
    run: Callable[..., Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The calendar sends the bot a minute early and people come late:
    alone before anyone came is not left alone. It leaves once they have
    come and gone."""
    monkeypatch.setattr(bot, "ALONE_SECONDS", 0)
    call = FakeCall([CallState.IN_CALL], people=[1, 1, 1, 3, 1])

    meeting: Meeting = await run(call)

    assert call.counts == [1], "left before anyone came"
    assert call.left and meeting.status == MeetingStatus.LEFT


async def test_people_talking_are_there_whatever_meet_counts(
    run: Callable[..., Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Meet's People count can read 1 in a call with others in it: while
    their captions move, the bot is not alone."""
    monkeypatch.setattr(bot, "ALONE_SECONDS", 0)
    monkeypatch.setattr(bot, "WAIT_FOR_OTHERS_SECONDS", 0)
    talk = [
        [Caption("1", "William", "Good")],
        [Caption("1", "William", "Good morning")],
        [Caption("1", "William", "Good morning, all.")],
        [],
    ]
    call = FakeCall([CallState.IN_CALL], people=[1], captions=talk)

    meeting: Meeting = await run(call)

    assert call.shown == [[]], "left while they were talking"
    assert call.left and meeting.status == MeetingStatus.LEFT


async def test_a_moment_the_page_does_not_look_like_the_call_is_not_its_end(
    run: Callable[..., Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Something put over the call (someone joining, a prompt) can hide
    Leave for a look: the bot stays unless it stays that way."""
    monkeypatch.setattr(bot, "GONE_SECONDS", 3600)
    monkeypatch.setattr(bot, "ALONE_SECONDS", 0)
    call = FakeCall(
        [CallState.IN_CALL, CallState.WAITING, CallState.IN_CALL], people=[3, 3, 1]
    )

    meeting: Meeting = await run(call)

    assert call.states == [CallState.IN_CALL], "left on a moment's look"
    assert call.left and meeting.status == MeetingStatus.LEFT


async def test_a_call_nobody_comes_to_it_leaves_in_the_end(
    run: Callable[..., Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bot, "WAIT_FOR_OTHERS_SECONDS", 0)

    call = FakeCall([CallState.IN_CALL], people=[1])
    meeting: Meeting = await run(call)

    assert call.left and meeting.status == MeetingStatus.LEFT


async def test_asked_to_leave_in_the_call_it_leaves(
    run: Callable[..., Any], meeting: Callable[..., Any], async_db_session: AsyncSession
) -> None:
    row: Meeting = await meeting()
    svc = MeetingsService(async_db_session, None)
    call = FakeCall(
        [CallState.IN_CALL], during={"say": lambda: svc.ask_to_leave(row.id)}
    )

    after: Meeting = await run(call, row)

    assert call.left and after.status == MeetingStatus.LEFT


@pytest.fixture
async def answering(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A line put to her is asked as soon as it is heard, whoever said it
    (Dana is not the meeting's owner), her answer held."""
    hold_the_answers(monkeypatch)
    monkeypatch.setattr(transcript, "SETTLE_SECONDS", 0.0)
    await accounts.set_switch(
        async_db_session, accounts.DEFAULT_AGENT, "answers_anyone", True
    )


@needs_her
async def test_asked_aloud_to_leave_it_says_goodbye_and_leaves(
    run: Callable[..., Any],
    meeting: Callable[..., Any],
    async_db_session: AsyncSession,
    answering: None,
) -> None:
    """The row says leaving while her goodbye is still being made: it is
    said before she goes, and what she does in the call knows which it is."""
    row: Meeting = await meeting()
    looks: list[int | None] = []

    class Asked(FakeCall):
        async def look(self) -> Any:
            looks.append(MEETING.get())
            if len(looks) == 2:  # her turn: the tool, then her goodbye
                await MeetingsService(async_db_session, None).ask_to_leave(row.id)
            if len(looks) == 4:
                await her_answer(async_db_session, DONE, "Leaving now, bye.")
            return await super().look()

    call = Asked(
        [CallState.IN_CALL],
        captions=[[Caption("1", "Dana", f"{row.bot_name}, please leave the call.")]],
    )

    after: Meeting = await run(call, row)

    assert "Leaving now, bye." in call.said
    assert call.left and after.status == MeetingStatus.LEFT
    assert set(looks) == {row.id}


async def test_asked_to_leave_before_it_starts_it_never_joins(
    run: Callable[..., Any], meeting: Callable[..., Any], async_db_session: AsyncSession
) -> None:
    """Left at once: no run has it yet, and one that comes for it later
    finds it taken."""
    row: Meeting = await meeting()
    await MeetingsService(async_db_session, None).ask_to_leave(row.id)  # type: ignore[arg-type]
    assert (await _status(async_db_session, row)) == MeetingStatus.LEFT
    call = FakeCall([CallState.IN_CALL])

    after: Meeting = await run(call, row)

    assert call.asked_as is None
    assert after.status == MeetingStatus.LEFT


async def test_a_meeting_another_run_has_is_left_to_it(
    run: Callable[..., Any], meeting: Callable[..., Any], async_db_session: AsyncSession
) -> None:
    """A run handed the same meeting twice (a worker that died, its job
    delivered again) finds it taken: no second bot, no notes, and the row
    as the first run (or the stale sweep) leaves it."""
    row: Meeting = await meeting()
    await transition(
        async_db_session,
        row.id,  # type: ignore[arg-type]
        MeetingStatus.IN_CALL,
        from_=(MeetingStatus.REQUESTED,),
    )
    written: list[int] = []

    async def write(meeting_id: int) -> None:
        written.append(meeting_id)

    call = FakeCall([CallState.IN_CALL])

    after: Meeting = await run(call, row, notes=write)

    assert call.asked_as is None and not written
    assert after.status == MeetingStatus.IN_CALL


async def test_a_long_failure_is_kept_cut_to_fit(
    run: Callable[..., Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Playwright's errors carry their whole call log: kept whole, the
    failure was refused by Postgres and the meeting never said it failed."""
    from app.services.meetings.models import MOST_ERROR_CHARS

    async def stuck(*args: Any, **kwargs: Any) -> None:
        raise TimeoutError("Locator.click: Timeout 5000ms exceeded." + " log" * 300)

    monkeypatch.setattr(bot, "_join", stuck)
    meeting = await run(FakeCall([CallState.IN_CALL]))

    assert meeting.status == MeetingStatus.FAILED
    reason = meeting.failure_reason or ""
    assert reason.startswith("Locator.click") and len(reason) <= MOST_ERROR_CHARS


async def test_a_bot_that_cannot_be_started_fails_the_meeting_with_why(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing will ever run it, so it says so instead of waiting."""

    async def no_broker(meeting_id: int) -> None:
        raise ConnectionError("no broker")

    monkeypatch.setattr(bot, "start_meeting", no_broker)

    sent = await bot.send_bot(MeetingsService(async_db_session, None), MEET, "")
    sent_id: int = sent.id  # type: ignore[assignment]

    async_db_session.expire_all()
    failed = await MeetingsService(async_db_session, None).get(sent_id)
    assert failed.status == MeetingStatus.FAILED
    assert "no broker" in (failed.failure_reason or "")


async def test_a_leave_asked_while_joining_is_not_overwritten(
    run: Callable[..., Any], meeting: Callable[..., Any], async_db_session: AsyncSession
) -> None:
    row: Meeting = await meeting()
    svc = MeetingsService(async_db_session, None)
    call = FakeCall(
        [CallState.IN_CALL], during={"ask_to_join": lambda: svc.ask_to_leave(row.id)}
    )

    after: Meeting = await run(call, row)

    assert not call.said
    assert after.status == MeetingStatus.LEFT


async def test_a_failure_written_elsewhere_stops_the_run_and_stands(
    run: Callable[..., Any], meeting: Callable[..., Any], async_db_session: AsyncSession
) -> None:
    row: Meeting = await meeting()

    async def failed_elsewhere() -> None:
        await transition(
            async_db_session,
            row.id,  # type: ignore[arg-type]
            MeetingStatus.FAILED,
            from_=(MeetingStatus.IN_CALL,),
            reason="Failed by another process",
        )

    call = FakeCall([CallState.IN_CALL], during={"say": failed_elsewhere})

    after: Meeting = await run(call, row)

    assert call.left
    assert after.status == MeetingStatus.FAILED
    assert after.failure_reason == "Failed by another process"


async def test_a_run_beats_while_it_is_alive_however_long_a_step_takes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Opening her live voice under load outlasted the stale window with no
    look to beat on, and the sweep failed a run that was still in the call:
    it beats for as long as it is alive, and stops with it."""
    beats: list[int] = []

    class Pulse:
        meeting_id = 7

        async def still_wanted(self) -> bool:
            beats.append(self.meeting_id)
            return True

    monkeypatch.setattr(bot, "ALIVE_SECONDS", 0.01)
    async with bot.alive(Pulse()):  # type: ignore[arg-type]
        await asyncio.sleep(0.1)  # one slow step, scaled down
    beaten = len(beats)
    await asyncio.sleep(0.05)

    assert beaten >= 3 and set(beats) == {7}
    assert len(beats) == beaten  # none once the run is over


async def test_a_leave_read_on_any_beat_is_kept_until_the_run_looks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The heartbeat (``alive``) and the run's own look share one beat: a
    leave it read and dropped left the look a fresh beat saying stay, and
    she never left. Once read, the answer holds until the next beat."""

    async def leaving(_db: Any, _meeting_id: int) -> MeetingStatus:
        return MeetingStatus.LEAVING

    monkeypatch.setattr(bot, "heartbeat", leaving)
    monkeypatch.setattr(bot, "get_async_session", opens(None))  # type: ignore[arg-type]
    monkeypatch.setattr(bot, "going_in", _none)
    monkeypatch.setattr(bot, "answered_in", _none)
    monkeypatch.setattr(bot, "pages_shown", _no_pages)
    pulse = bot._Pulse(meeting_id=1)

    assert await pulse.still_wanted() is False  # the heartbeat's beat
    assert await pulse.still_wanted() is False  # the run's look, between beats


async def test_a_leave_she_was_asked_for_is_seen_as_soon_as_she_steps(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Asked aloud to leave, she writes it on the row herself: read when her
    step wakes the bot, not up to a beat later."""
    monkeypatch.setattr(bot, "get_async_session", opens(async_db_session))
    meeting_id, _ = await asked_a_question(
        async_db_session, status=MeetingStatus.IN_CALL
    )
    pulse = bot._Pulse(meeting_id)
    assert await pulse.still_wanted()

    await MeetingsService(async_db_session, None).ask_to_leave(meeting_id)
    assert await pulse.still_wanted()  # nothing woke it, no beat yet
    pulse.soon()

    assert not await pulse.still_wanted()


async def _none(*_args: Any) -> list[Any]:
    return []


async def _no_pages(*_args: Any) -> None:
    return None


async def test_a_broken_call_fails_with_the_error(run: Callable[..., Any]) -> None:
    class Broken(FakeCall):
        async def ask_to_join(self, bot_name: str) -> None:
            raise RuntimeError("the page never loaded")

    meeting: Meeting = await run(Broken([CallState.WAITING]))

    assert meeting.status == MeetingStatus.FAILED
    assert "the page never loaded" in (meeting.failure_reason or "")


async def test_only_meet_is_joined_for_now(
    run: Callable[..., Any], async_db_session: AsyncSession
) -> None:
    zoom = await MeetingsService(async_db_session, None).request(
        "https://zoom.us/j/81234567890"
    )
    call = FakeCall([CallState.IN_CALL])

    meeting: Meeting = await run(call, zoom)

    assert meeting.status == MeetingStatus.FAILED
    assert "Zoom" in (meeting.failure_reason or "")
    assert call.asked_as is None


async def test_a_long_turn_keeps_its_start_and_lines_keep_when_they_were_said(
    run: Callable[..., Any],
    async_db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Meet trims the start of a long turn as it grows; the line keeps it.
    Every line is written once, at the end, and still has the time it was
    first captioned, in the order they came."""
    call = FakeCall(
        [CallState.IN_CALL] * 4 + [CallState.ENDED],
        captions=[
            [Caption("1", "William", SAID)],
            [Caption("1", "William", SHOWN), Caption("2", "Lisa", "Steve.")],
        ],
    )
    bot_on(monkeypatch, async_db_session, call)
    monkeypatch.setattr(bot, "BEAT_SECONDS", 3600)

    meeting = await MeetingsService(async_db_session, None).request(MEET, "Notes")
    await bot.run_meeting(meeting.id)  # type: ignore[arg-type]

    lines = await MeetingsService(async_db_session, None).transcript(meeting)
    assert [(speaker, line.text) for speaker, line in lines] == [
        ("William", SAID + " Let me just"),
        ("Lisa", "Steve."),
    ]
    assert lines[0][1].start_seconds < lines[1][1].start_seconds


async def test_what_is_said_is_kept_line_by_line(
    run: Callable[..., Any], async_db_session: AsyncSession
) -> None:
    """A caption block Meet is still writing updates its line; each speaker
    is a participant once."""
    talking = [Caption("1", "Leonard", "Okay.")]
    more = [Caption("1", "Leonard", "Okay. Testing."), Caption("2", "Ada", "Hi.")]
    again = [*more, Caption("3", "Leonard", "Bye.")]
    call = FakeCall(
        [CallState.IN_CALL] * 4 + [CallState.ENDED], captions=[talking, more, again]
    )

    meeting: Meeting = await run(call)

    lines = await MeetingsService(async_db_session, None).transcript(meeting)
    assert call.captions_on
    assert [(speaker, line.text) for speaker, line in lines] == [
        ("Leonard", "Okay. Testing."),
        ("Ada", "Hi."),
        ("Leonard", "Bye."),
    ]
    people = await async_db_session.exec(
        select(MeetingParticipant.display_name).where(
            MeetingParticipant.meeting_id == meeting.id
        )
    )
    assert sorted(people.all()) == ["Ada", "Leonard"]


async def test_once_it_has_left_the_notes_are_written(
    run: Callable[..., Any],
) -> None:
    written: list[int] = []

    async def write(meeting_id: int) -> None:
        written.append(meeting_id)

    meeting: Meeting = await run(
        FakeCall([CallState.IN_CALL, CallState.ENDED]), notes=write
    )

    assert written == [meeting.id]


async def test_after_the_notes_each_guide_and_the_series_are_written(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """How to work with each person and what the series keeps coming back
    to both read the meeting's notes, so they come after them; what goes to
    the tracker comes last."""
    order: list[str] = []

    def writes(what: str) -> Callable[[int], Any]:
        async def write(meeting_id: int) -> None:
            order.append(what)

        return write

    bot_on(
        monkeypatch,
        async_db_session,
        FakeCall([CallState.IN_CALL, CallState.ENDED]),
        notes=writes("notes"),
        guides=writes("guides"),
        themes=writes("themes"),
        tracked=writes("tracked"),
    )
    meeting = await MeetingsService(async_db_session, None).request(MEET, "Notes")

    await bot.run_meeting(meeting.id)  # type: ignore[arg-type]

    assert order == ["notes", "guides", "themes", "tracked"]


async def test_what_it_hears_goes_to_whoever_was_talking(
    run: Callable[..., Any], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Kept, as each speaker's audio, when a folder is named for it."""
    monkeypatch.setattr(settings, "MEETINGS_KEEP_AUDIO_DIR", str(tmp_path))
    talking = [Caption("1", "Ada", "Hello.")]
    more = [Caption("1", "Ada", "Hello there.")]
    call = FakeCall(
        [CallState.IN_CALL] * 3 + [CallState.ENDED],
        captions=[talking, more],
        sound=True,
    )

    meeting: Meeting = await run(call)

    assert [p.name for p in (tmp_path / str(meeting.id)).iterdir()] == ["Ada.wav"]


async def test_how_long_each_speaker_was_heard_is_kept(
    run: Callable[..., Any], async_db_session: AsyncSession
) -> None:
    call = FakeCall(
        [CallState.IN_CALL] * 3 + [CallState.ENDED],
        captions=[
            [Caption("1", "Ada", "Hello.")],
            [Caption("1", "Ada", "Hello there.")],
        ],
        sound=True,
    )

    meeting: Meeting = await run(call)

    heard = (
        await MeetingsService(async_db_session, None).read(meeting.id)
    ).heard_seconds  # type: ignore[arg-type]
    assert list(heard) == ["Ada"]
    assert heard["Ada"] > 0


async def _status(session: AsyncSession, row: Meeting) -> MeetingStatus:
    return (
        await session.exec(select(Meeting.status).where(Meeting.id == row.id))
    ).one()


async def test_it_joins_as_its_card_and_announces_itself_in_the_chat_only(
    run: Callable[..., Any],
) -> None:
    """Said aloud, its announcement cut into the call as it joined: it is
    written in the chat (the notice that what is said is transcribed)."""
    call = FakeCall([CallState.IN_CALL, CallState.ENDED])

    await run(call)

    assert call.start.name == "Notes" and call.start.camera
    assert call.start.image is None
    assert call.spoken == []
    assert call.said[0].startswith("Notes")


async def test_its_card_says_it_cannot_see_captions_and_that_it_leaves(
    run: Callable[..., Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bot, "ALONE_SECONDS", 0)
    call = FakeCall([CallState.IN_CALL], people=[3, 1])
    call.captions_offered = False

    await run(call)

    statuses = [c["status"] for c in call.cards if "status" in c]
    assert statuses[0] == card.NO_CAPTIONS
    # Leaving, it is its own card again: no question left on it.
    assert call.cards[-1] == {
        "status": card.LEAVING,
        "focus": None,
        "pills": [],
        "page": None,
    }


async def test_what_it_did_on_the_page_is_kept_with_why_it_left(
    run: Callable[..., Any], async_db_session: AsyncSession
) -> None:
    call = FakeCall([CallState.IN_CALL, CallState.ENDED])
    call.took(CAPTIONS, SHORTCUT, "Leave call")

    meeting = await run(call)

    record = await MeetingsService(async_db_session, None).read(meeting.id)  # type: ignore[arg-type]
    assert [(s.step, s.how) for s in record.steps] == [
        (CAPTIONS, SHORTCUT),
        (LEFT, CallState.ENDED),
    ]
    assert record.steps[0].seen == "Leave call"


async def test_it_hears_the_call_before_it_says_it_is_in(
    run: Callable[..., Any],
) -> None:
    """Posting in the chat can take seconds: what is said meanwhile is
    heard."""
    call = FakeCall([CallState.IN_CALL, CallState.ENDED])
    heard_first: list[bool] = []

    async def said() -> None:
        heard_first.append(call.captions_on)

    call.during["say"] = said

    await run(call)

    assert heard_first == [True]


async def test_captions_meet_had_not_offered_yet_are_turned_on_later(
    run: Callable[..., Any],
) -> None:
    """Meet can draw the captions button after the bot is in: it keeps
    trying, and its card stops saying it cannot see them."""
    call = FakeCall([CallState.IN_CALL] * 3 + [CallState.ENDED])
    offered = iter([False, True])

    async def turn_on_captions(wait_ms: int = 0) -> bool:
        call.captions_on = next(offered, True)
        return call.captions_on

    call.turn_on_captions = turn_on_captions  # type: ignore[method-assign]

    await run(call)

    statuses = [c["status"] for c in call.cards if "status" in c]
    assert call.captions_on
    assert statuses[0] == card.NO_CAPTIONS
    assert card.LISTENING in statuses


def test_awaiting_her_answer_is_its_usual_pace() -> None:
    """Her answer wakes the bot as it lands (``changes``), so awaiting it
    needs no quick look (the page read and the database asked twice a
    second); a line for her settling, or her answer playing, still does."""
    assert bot.between(held=False, saying=False) == bot.POLL_SECONDS
    assert bot.between(held=True, saying=False) == bot.QUICK_POLL_SECONDS
    assert bot.between(held=False, saying=True) == bot.QUICK_POLL_SECONDS


async def test_a_change_wakes_the_bot_from_its_wait_at_once() -> None:
    """Between looks the bot waits, but a run changing (or a step of hers)
    wakes it: her answer is read, said and shown as it lands."""
    import asyncio

    pulse = bot._Pulse(meeting_id=1)
    loop = asyncio.get_running_loop()
    loop.call_later(0.05, pulse.soon)
    began = loop.time()

    await pulse.nap(10.0)

    assert loop.time() - began < 1.0 and pulse.wanted


@needs_her
async def test_a_question_heard_is_on_its_card_at_the_next_look(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, answering: None
) -> None:
    """The card reads the runs in flight on a beat, or sooner once she
    takes a step: a quick answer with no step came and went between beats
    and never showed. A question heard is read at the next look."""
    asked = Caption("1", "Dana", "Hey Notes, who owns billing?")
    call = FakeCall([CallState.IN_CALL] * 4 + [CallState.ENDED], captions=[[], [asked]])
    bot_on(monkeypatch, async_db_session, call)
    monkeypatch.setattr(bot, "BEAT_SECONDS", 3600)  # one beat, as it joins

    meeting = await MeetingsService(async_db_session, None).request(MEET, "Notes")
    await bot.run_meeting(meeting.id)  # type: ignore[arg-type]

    assert card.QUESTION_HEARD in [c["status"] for c in call.cards if "status" in c]


async def test_its_card_says_when_a_runner_is_answering(
    run: Callable[..., Any], async_db_session: AsyncSession
) -> None:
    meeting_id, moment_id = await asked_a_question(async_db_session)

    async def answering() -> None:
        async_db_session.add(a_run(moment_id, action="ask", prompt="-", status=CLAIMED))
        await async_db_session.commit()

    call = FakeCall(
        [CallState.IN_CALL, CallState.IN_CALL, CallState.ENDED],
        during={"say": answering},
    )

    await run(call, meeting=await async_db_session.get(Meeting, meeting_id))

    assert card.ANSWERING in [shown["status"] for shown in call.cards]


async def test_an_agents_picture_and_camera_setting_come_with_it(
    run: Callable[..., Any], async_db_session: AsyncSession
) -> None:
    await accounts.set_image(
        async_db_session, accounts.DEFAULT_AGENT, b"png", "image/png"
    )
    await accounts.set_switch(async_db_session, accounts.DEFAULT_AGENT, "camera", False)
    call = FakeCall([CallState.IN_CALL, CallState.ENDED])

    await run(call)

    assert call.start.image == "data:image/png;base64,cG5n"
    assert not call.start.camera


@pytest.mark.parametrize("sound", ["typing", "papers", "desk", "none"])
async def test_it_sounds_busy_while_it_works_as_its_voice_is_set(
    run: Callable[..., Any], monkeypatch: pytest.MonkeyPatch, sound: str
) -> None:
    """Its voice's working sound, as the chat's: key taps, papers, the two
    mixed (a desk), or nothing."""
    voiced = SimpleNamespace(VOICE_WORKING_SOUND=sound)
    call = FakeCall([CallState.IN_CALL, CallState.ENDED])

    async def voice_of(_: AsyncSession) -> SimpleNamespace:
        return voiced

    async def no_engine(*_: Any) -> None:
        return None

    monkeypatch.setattr(bot, "voice_of", voice_of)
    monkeypatch.setattr(bot, "live_engine_of", no_engine)
    await run(call)

    assert call.start.sound == sound


async def test_it_speaks_in_the_stacks_active_voice(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The voice profile Overseer speaks in, read where the bot runs: a
    worker never loads it at startup as the webserver does."""
    tts = pytest.importorskip("app.services.ai.domains.voice.tts")
    ai = pytest.importorskip("app.services.ai.service")
    async_db_session.add(
        ai.VoiceProfile(
            name="Hers", is_active=True, tts_provider="openai", voice="nova"
        )
    )
    await async_db_session.commit()
    asked: list[tuple[str, str]] = []

    async def synthesize(self: Any, request: Any) -> Any:
        asked.append((self.voice, request.text))
        return SimpleNamespace(audio=b"mp3")

    monkeypatch.setattr(tts.TTSService, "synthesize", synthesize)

    speaking = await voice.voice_of(async_db_session)

    assert await voice.spoken("I'm here", speaking) == b"mp3"
    assert asked == [("nova", "I'm here")]
