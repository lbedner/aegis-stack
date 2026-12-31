"""The meeting bot's run (``domains.bot.run.run_meeting``): it asks to join, waits to be
admitted, says who it is, stays until there is a reason to leave, and
writes each step on the meeting row, never over a leave request or a
failure written elsewhere. A scripted call stands in for the browser; the
Meet page itself is tested against a fake page (``test_meet_page``)."""

import asyncio
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.components.runner.models import CLAIMED, DONE
from app.core.config import settings
from app.core.time import clock_gap, utcnow
from app.services.meetings.domains.accounts import service as accounts
from app.services.meetings.domains.actions.live import MEETING
from app.services.meetings.domains.bot import after, card, ending, transcript, voice
from app.services.meetings.domains.bot import run as bot
from app.services.meetings.domains.bot.meet import CallState
from app.services.meetings.models import (
    CAPTIONS,
    LEFT,
    MOST_ERROR_CHARS,
    SHORTCUT,
    CalendarEvent,
    Caption,
    Meeting,
    MeetingParticipant,
    MeetingStatus,
)
from app.services.meetings.service import (
    STALE_SECONDS,
    MeetingsService,
    transition,
)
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
    in_call,
    needs_her,
)
from tests._session import opens

# The run beats on every look here (BEAT_SECONDS is 0), by design.
pytestmark = pytest.mark.queryspy(allow_n_plus_one=True)


@pytest.fixture
def meeting(async_db_session: AsyncSession) -> Callable[..., Any]:
    async def make() -> Meeting:
        return await MeetingsService(async_db_session, None).request(MEET, "Notes")

    return make


@pytest.fixture
def run(
    async_db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    meeting: Callable[..., Any],
) -> Callable[..., Any]:
    """Run the bot against ``call`` on a meeting (a new Meet meeting unless
    given), without waiting between looks, beating every ``beat`` seconds;
    ``writers`` write what it comes to (``bot_on``). The meeting after."""

    async def go(
        call: FakeCall,
        joining: Meeting | None = None,
        beat: float = 0,
        **writers: Callable[[int], Any],
    ) -> Meeting:
        joined = joining or await meeting()
        bot_on(monkeypatch, async_db_session, call, **writers)
        monkeypatch.setattr(bot, "BEAT_SECONDS", beat)
        await bot.run_meeting(joined.id)
        await async_db_session.refresh(joined)
        return joined

    return go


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


class Broken(FakeCall):
    """A call whose page gives up as it asks to join."""

    async def ask_to_join(self, bot_name: str) -> None:
        # Playwright's errors carry their whole call log: kept whole, the
        # failure was refused by Postgres and the meeting never said it failed.
        raise TimeoutError("Locator.click: Timeout 5000ms exceeded." + " log" * 300)


@pytest.mark.parametrize(
    ("call", "url", "why", "asked"),
    [
        (Broken([CallState.WAITING]), MEET, "Locator.click", False),
        (FakeCall([CallState.IN_CALL]), "https://zoom.us/j/81234567890", "Zoom", False),
    ],
    ids=["broken", "not Meet"],
)
async def test_a_bot_that_breaks_on_the_way_in_fails_with_why(
    run: Callable[..., Any],
    async_db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    call: FakeCall,
    url: str,
    why: str,
    asked: bool,
) -> None:
    row = await MeetingsService(async_db_session, None).request(url, "Notes")

    meeting: Meeting = await run(call, row)

    assert meeting.status == MeetingStatus.FAILED
    reason = meeting.failure_reason or ""
    assert why in reason and len(reason) <= MOST_ERROR_CHARS
    assert (call.asked_as is not None) is asked


@pytest.fixture
def sleep(monkeypatch: pytest.MonkeyPatch) -> Callable[[float], Any]:
    """The computer asleep for so many seconds, at the moment a call's
    ``during`` runs it: the time of day moves on, the run's clock does not."""
    slept = [0.0]
    monkeypatch.setattr(
        ending, "utcnow", lambda: utcnow() + timedelta(seconds=slept[0])
    )
    monkeypatch.setattr(ending, "clock_gap", lambda: clock_gap() + slept[0])

    def asleep_for(seconds: float) -> Callable[[], Any]:
        async def asleep() -> None:
            slept[0] += seconds

        return asleep

    return asleep_for


@pytest.mark.parametrize(
    ("states", "why"),
    [
        ([CallState.REFUSED], "The host refused the bot's request"),
        ([CallState.WAITING], "Nobody admitted the bot within 0s"),
        ([CallState.ENDED], "The call ended before anyone let the bot in"),
    ],
    ids=["refused", "never admitted", "ended first"],
)
async def test_a_bot_nobody_let_in_missed_the_meeting(
    run: Callable[..., Any],
    monkeypatch: pytest.MonkeyPatch,
    states: list[CallState],
    why: str,
) -> None:
    monkeypatch.setattr(bot, "ADMIT_TIMEOUT_SECONDS", 0)

    meeting: Meeting = await run(FakeCall(states))

    assert meeting.status == MeetingStatus.MISSED
    assert meeting.failure_reason == why
    assert meeting.left_at is None  # never in it


async def test_asleep_in_the_waiting_room_the_reason_says_so(
    run: Callable[..., Any],
    monkeypatch: pytest.MonkeyPatch,
    sleep: Callable[[float], Any],
) -> None:
    """Its five minutes run on a clock that stops with the computer, so
    "nobody admitted it" alone would blame the host."""
    monkeypatch.setattr(bot, "ADMIT_TIMEOUT_SECONDS", 0)
    call = FakeCall([CallState.WAITING], during={"ask_to_join": sleep(2940)})

    meeting: Meeting = await run(call)

    assert meeting.status == MeetingStatus.MISSED
    reason = meeting.failure_reason or ""
    assert reason.startswith("Held up for 49m (") and "Nobody admitted" in reason


async def test_a_run_that_waited_for_its_worker_says_it_was_held_up(
    run: Callable[..., Any],
    async_db_session: AsyncSession,
    meeting: Callable[..., Any],
) -> None:
    row: Meeting = await meeting()
    row.created_at = utcnow() - timedelta(minutes=20)
    await async_db_session.commit()

    done: Meeting = await run(FakeCall([CallState.REFUSED]), row)

    assert (done.failure_reason or "").startswith("Held up for 20m (")


async def _on_the_calendar(db: AsyncSession, row: Meeting, ended: bool) -> None:
    """``row`` sent from its agent's calendar, which has it started 50
    minutes ago and ``ended`` or not."""
    agent = await accounts.pick(db, None)
    assert agent.id is not None
    now = utcnow()
    db.add(
        CalendarEvent(
            account_id=agent.id,
            key="standup",
            starts_at=now - timedelta(minutes=50),
            ends_at=now + timedelta(minutes=-20 if ended else 10),
            meeting_id=row.id,
        )
    )
    await db.commit()


@pytest.mark.parametrize("ended", [True, False], ids=["over", "still on"])
async def test_held_up_past_the_end_on_the_calendar_it_does_not_knock(
    run: Callable[..., Any],
    async_db_session: AsyncSession,
    meeting: Callable[..., Any],
    ended: bool,
) -> None:
    row: Meeting = await meeting()
    row.created_at = utcnow() - timedelta(minutes=50)
    await _on_the_calendar(async_db_session, row, ended)
    call = FakeCall([CallState.IN_CALL, CallState.ENDED])

    done: Meeting = await run(call, row)

    assert (call.asked_as is None) is ended
    assert (call.on_audio is None) is ended  # never opened
    assert done.status == (MeetingStatus.MISSED if ended else MeetingStatus.LEFT)
    assert ("The calendar says it was over" in (done.failure_reason or "")) is ended


def _seconds_in_it(meeting: Meeting) -> float:
    assert meeting.joined_at and meeting.left_at
    return abs((meeting.left_at - meeting.joined_at).total_seconds())


@pytest.mark.parametrize("alone", [False, True], ids=["ended", "everyone gone"])
async def test_asleep_in_the_call_it_was_cut_off(
    run: Callable[..., Any],
    monkeypatch: pytest.MonkeyPatch,
    sleep: Callable[[float], Any],
    alone: bool,
) -> None:
    """It ends when the bot was last in it: its length has no sleep in it."""
    monkeypatch.setattr(bot, "WAIT_FOR_OTHERS_SECONDS", 0)
    states = [CallState.IN_CALL] if alone else [CallState.IN_CALL, CallState.ENDED]
    call = FakeCall(states, people=[1], during={"say": sleep(3600)})

    meeting: Meeting = await run(call)

    assert meeting.status == MeetingStatus.CUT_OFF
    assert meeting.failure_reason == "The computer slept for 1h during the call"
    assert _seconds_in_it(meeting) < 60


async def test_a_call_that_went_on_after_the_sleep_was_not_cut_off(
    monkeypatch: pytest.MonkeyPatch, sleep: Callable[[float], Any]
) -> None:
    """Back among people for a while, the call ends as any other. A count
    read just after waking is the page's last, not who is there."""
    clock = ending.Clock(utcnow())
    await sleep(600)()
    clock.seen(others=True)
    assert clock.over().status == MeetingStatus.CUT_OFF

    clock.woke -= STALE_SECONDS
    clock.seen(others=True)

    assert clock.over().status == MeetingStatus.LEFT


async def test_asleep_only_before_it_got_in_it_left_the_call(
    run: Callable[..., Any], sleep: Callable[[float], Any]
) -> None:
    call = FakeCall(
        [CallState.IN_CALL, CallState.IN_CALL, CallState.ENDED],
        during={"ask_to_join": sleep(3600)},
    )

    meeting: Meeting = await run(call)

    assert meeting.status == MeetingStatus.LEFT and meeting.failure_reason is None


async def test_asked_to_leave_after_a_sleep_it_left(
    run: Callable[..., Any],
    meeting: Callable[..., Any],
    async_db_session: AsyncSession,
    sleep: Callable[[float], Any],
) -> None:
    """Still in the call when it woke, and told to go: nothing cut it off,
    and its length still has no sleep in it."""
    row: Meeting = await meeting()

    async def slept_then_told_to_go() -> None:
        await sleep(3600)()
        await MeetingsService(async_db_session, None).ask_to_leave(row.id or 0)

    call = FakeCall([CallState.IN_CALL], during={"say": slept_then_told_to_go})

    done: Meeting = await run(call, row)

    assert call.left and done.status == MeetingStatus.LEFT
    assert done.failure_reason is None
    assert _seconds_in_it(done) < 60


@pytest.mark.parametrize(
    ("moment", "slept", "ends"),
    [
        ("ask_to_join", 3600, MeetingStatus.MISSED),
        ("say", 3600, MeetingStatus.CUT_OFF),
        ("say", 0, MeetingStatus.FAILED),
    ],
)
async def test_what_breaks_as_the_computer_wakes_is_not_a_failure(
    run: Callable[..., Any],
    sleep: Callable[[float], Any],
    moment: str,
    slept: float,
    ends: MeetingStatus,
) -> None:
    """Its page or the network gone while it slept, whatever the step says;
    what broke is still in the reason."""

    async def slept_and_broke() -> None:
        await sleep(slept)()
        raise RuntimeError("Page crashed")

    call = FakeCall([CallState.IN_CALL], during={moment: slept_and_broke})

    meeting: Meeting = await run(call)

    assert meeting.status == ends
    assert "Page crashed" in (meeting.failure_reason or "")


async def test_asleep_as_the_call_opens_it_does_not_knock_once_it_is_over(
    run: Callable[..., Any],
    async_db_session: AsyncSession,
    meeting: Callable[..., Any],
    sleep: Callable[[float], Any],
) -> None:
    """Between two beats, which run on a clock that stops with the computer."""
    row: Meeting = await meeting()
    await _on_the_calendar(async_db_session, row, ended=False)
    states = [CallState.IN_CALL, CallState.ENDED]
    call = FakeCall(states, during={"open": sleep(3600)})

    done: Meeting = await run(call, row, beat=3600)

    assert call.asked_as is None and done.status == MeetingStatus.MISSED


async def test_what_breaks_well_after_a_sleep_is_a_failure(
    run: Callable[..., Any],
    monkeypatch: pytest.MonkeyPatch,
    sleep: Callable[[float], Any],
) -> None:
    """Awake in the waiting room for a while since: not the sleep's doing."""
    monkeypatch.setattr(ending, "STALE_SECONDS", 0.05)
    looks: list[int] = []

    async def looked() -> None:
        looks.append(1)
        await asyncio.sleep(0.1 if len(looks) == 2 else 0)
        if len(looks) == 3:
            raise RuntimeError("Page crashed")

    during = {"ask_to_join": sleep(3600), "state": looked}

    meeting: Meeting = await run(FakeCall([CallState.WAITING], during=during))

    assert meeting.status == MeetingStatus.FAILED
    assert meeting.failure_reason == "Page crashed"


async def test_stopped_from_outside_it_was_cut_off_and_writes_nothing(
    async_db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    meeting: Callable[..., Any],
) -> None:
    """The app shutting down cancels the run: the browser closes with it, so
    the meeting is over, never in a call nobody is in. The page can write
    its notes."""
    row: Meeting = await meeting()
    written: list[int] = []
    in_it = asyncio.Event()

    async def write(meeting_id: int) -> None:
        written.append(meeting_id)

    async def talking() -> None:
        in_it.set()
        await asyncio.Event().wait()

    call = FakeCall([CallState.IN_CALL], during={"say": talking})
    bot_on(monkeypatch, async_db_session, call, notes=write)
    running = asyncio.create_task(bot.run_meeting(row.id))  # type: ignore[arg-type]
    await asyncio.wait_for(in_it.wait(), 5)

    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running

    await async_db_session.refresh(row)
    assert row.status == MeetingStatus.CUT_OFF and row.left_at
    assert "stopped" in (row.failure_reason or "")
    assert written == []


@pytest.mark.parametrize(
    ("people", "waits"),
    [
        ([3, 1], "ALONE_SECONDS"),  # the others have gone
        ([1], "WAIT_FOR_OTHERS_SECONDS"),  # nobody came
    ],
)
async def test_left_alone_it_leaves(
    run: Callable[..., Any],
    monkeypatch: pytest.MonkeyPatch,
    people: list[int],
    waits: str,
) -> None:
    monkeypatch.setattr(bot, waits, 0)
    call = FakeCall([CallState.IN_CALL], people=people)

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


async def test_asked_to_leave_in_the_call_it_leaves(
    run: Callable[..., Any], meeting: Callable[..., Any], async_db_session: AsyncSession
) -> None:
    row: Meeting = await meeting()
    svc = MeetingsService(async_db_session, None)
    call = FakeCall(
        [CallState.IN_CALL], during={"say": lambda: svc.ask_to_leave(row.id)}
    )

    left: Meeting = await run(call, row)

    assert call.left and left.status == MeetingStatus.LEFT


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

    done: Meeting = await run(call, row)

    assert "Leaving now, bye." in call.said
    assert call.left and done.status == MeetingStatus.LEFT
    assert set(looks) == {row.id}


async def test_asked_to_leave_before_it_starts_it_never_joins(
    run: Callable[..., Any], meeting: Callable[..., Any], async_db_session: AsyncSession
) -> None:
    """Left at once: no run has it yet, and one that comes for it later
    finds it taken."""
    row: Meeting = await meeting()
    await MeetingsService(async_db_session, None).ask_to_leave(row.id)  # type: ignore[arg-type]
    await async_db_session.refresh(row)
    assert row.status == MeetingStatus.LEFT
    call = FakeCall([CallState.IN_CALL])

    done: Meeting = await run(call, row)

    assert call.asked_as is None
    assert done.status == MeetingStatus.LEFT


async def test_a_meeting_another_run_has_is_left_to_it(
    run: Callable[..., Any], meeting: Callable[..., Any], async_db_session: AsyncSession
) -> None:
    """A run handed the same meeting twice (a worker that died, its job
    delivered again) finds it taken: no second bot, no notes, and the row
    as the first run (or the stale sweep) leaves it."""
    row: Meeting = await meeting()
    await in_call(async_db_session, meeting_id=row.id)
    written: list[int] = []

    async def write(meeting_id: int) -> None:
        written.append(meeting_id)

    call = FakeCall([CallState.IN_CALL])

    done: Meeting = await run(call, row, notes=write)

    assert call.asked_as is None and not written
    assert done.status == MeetingStatus.IN_CALL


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

    done: Meeting = await run(call, row)

    assert not call.said
    assert done.status == MeetingStatus.LEFT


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

    done: Meeting = await run(call, row)

    assert call.left
    assert done.status == MeetingStatus.FAILED
    assert done.failure_reason == "Failed by another process"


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
    pulse = bot._Pulse(1, ending.Clock(utcnow()))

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
    pulse = bot._Pulse(meeting_id, ending.Clock(utcnow()))
    assert await pulse.still_wanted()

    await MeetingsService(async_db_session, None).ask_to_leave(meeting_id)
    assert await pulse.still_wanted()  # nothing woke it, no beat yet
    pulse.soon()

    assert not await pulse.still_wanted()


async def _none(*_args: Any) -> list[Any]:
    return []


async def _no_pages(*_args: Any) -> None:
    return None


async def test_a_long_turn_keeps_its_start_and_lines_keep_when_they_were_said(
    run: Callable[..., Any], async_db_session: AsyncSession
) -> None:
    """Meet trims the start of a long turn as it grows; the line keeps it.
    Every line is written once, at the end, and still has the time it was
    first captioned, in the order they came."""
    call = FakeCall(
        [CallState.IN_CALL] * 3 + [CallState.ENDED],
        captions=[
            [Caption("1", "William", SAID)],
            [Caption("1", "William", SHOWN), Caption("2", "Lisa", "Steve.")],
        ],
    )

    meeting: Meeting = await run(call, beat=3600)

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


async def test_after_the_notes_each_guide_and_the_series_are_written(
    run: Callable[..., Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """How to work with each person and what the series keeps coming back
    to both read the meeting's notes, so they come after them; what goes to
    the tracker comes last."""
    order: list[tuple[str, int]] = []

    def writes(what: str) -> Callable[[int], Any]:
        async def write(meeting_id: int) -> None:
            order.append((what, meeting_id))

        return write

    monkeypatch.setattr(after, "cleaner", lambda: writes("questions"))
    writers = {what: writes(what) for what in ("notes", "guides", "themes", "tracked")}

    meeting: Meeting = await run(
        FakeCall([CallState.IN_CALL, CallState.ENDED]), **writers
    )

    written = ["notes", "questions", "guides", "themes", "tracked"]
    assert order == [(what, meeting.id) for what in written]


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


def _statuses(call: FakeCall) -> list[str]:
    """What its card said it was doing, each change."""
    return [shown["status"] for shown in call.cards if "status" in shown]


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

    statuses = _statuses(call)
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

    statuses = _statuses(call)
    assert call.captions_on
    assert statuses[0] == card.NO_CAPTIONS
    assert card.LISTENING in statuses


@pytest.mark.parametrize(
    ("held", "saying", "quick"),
    [
        (False, False, False),
        (True, False, True),  # a line for her is settling
        (False, True, True),  # her answer is playing: a stop is heard at once
    ],
)
def test_the_bot_looks_quickly_only_while_it_must(
    held: bool, saying: bool, quick: bool
) -> None:
    """Each look reads the page and asks the database: awaiting her answer
    is no reason for a quick one, for the answer wakes the bot as it lands."""
    pace = bot.QUICK_POLL_SECONDS if quick else bot.POLL_SECONDS
    assert bot.between(held=held, saying=saying) == pace


async def test_a_change_wakes_the_bot_from_its_wait_at_once() -> None:
    """Between looks the bot waits, but a run changing (or a step of hers)
    wakes it: her answer is read, said and shown as it lands."""
    pulse = bot._Pulse(1, ending.Clock(utcnow()))
    loop = asyncio.get_running_loop()
    loop.call_later(0.05, pulse.soon)
    began = loop.time()

    await pulse.nap(10.0)

    assert loop.time() - began < 1.0 and pulse.wanted


@needs_her
async def test_a_question_heard_is_on_its_card_at_the_next_look(
    run: Callable[..., Any], answering: None
) -> None:
    """The card reads the runs in flight on a beat, or sooner once she
    takes a step: a quick answer with no step came and went between beats
    and never showed. A question heard is read at the next look."""
    asked = Caption("1", "Dana", "Hey Notes, who owns billing?")
    call = FakeCall([CallState.IN_CALL] * 4 + [CallState.ENDED], captions=[[], [asked]])

    await run(call, beat=3600)  # one beat, as it joins

    assert card.QUESTION_HEARD in _statuses(call)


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

    await run(call, joining=await async_db_session.get(Meeting, meeting_id))

    assert card.ANSWERING in _statuses(call)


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
