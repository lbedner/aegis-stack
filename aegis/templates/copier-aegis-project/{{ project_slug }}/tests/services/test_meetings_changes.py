"""What a meeting announces as it goes (``meetings.domains.changes``): each
page that shows one follows it, in whichever process the bot runs."""

from datetime import timedelta

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.components.runner.runs import RUNS
from app.core.time import utcnow
from app.services.meetings import service
from app.services.meetings.domains import changes
from app.services.meetings.domains.bot.row import (
    end_interrupted,
    keep_steps,
    transition,
)
from app.services.meetings.domains.notes.service import NOTES_WITHIN, keep_failure
from app.services.meetings.models import JOIN, LABEL, NOT_DONE, MeetingStatus
from app.services.meetings.service import MeetingsService
from tests._changes import announced
from tests._meetings import a_meeting, died_in_call, in_call, said


async def test_each_thing_a_page_shows_of_a_call_is_announced(
    async_db_session: AsyncSession,
) -> None:
    db = async_db_session
    meeting_id = await a_meeting(db)
    its = {changes.meeting(meeting_id)}

    lines = said(db, meeting_id, ("Sam", "Let's talk about the beta."))
    assert await announced(lines) == its
    steps = keep_steps(db, meeting_id, [(JOIN, LABEL, None, utcnow())])
    assert await announced(steps) == its
    left = transition(db, meeting_id, MeetingStatus.LEFT, from_=NOT_DONE)
    assert await announced(left) == its | {changes.MEETINGS}
    again = transition(db, meeting_id, MeetingStatus.LEFT, from_=NOT_DONE)
    assert await announced(again) == set()  # it did not move


def test_a_meetings_page_hears_its_own_call_and_the_runs_asked_in_it() -> None:
    assert changes.shown_with(7) == {changes.meeting(7), RUNS}


async def test_work_under_way_is_marked_and_its_end_announced() -> None:
    """Off the list before it is said: a page that reads again at once
    finds it done, a failure included."""
    going: set[int] = set()

    async def fails() -> None:
        with pytest.raises(ValueError):
            async with changes.under_way(going, 7, "guides"):
                assert going == {7}
                raise ValueError("no model")

    assert await announced(fails()) == {"guides"}
    assert going == set()


async def test_a_page_told_the_bot_has_left_stays_for_its_notes(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The bot is on the worker, so nothing here marks its notes as being
    written, and the page reads again the moment it is out: it must not stop
    following there. It does once they are kept, or could not be, or are
    late enough never to come."""

    async def notes(meeting_id: int) -> None:
        return None

    monkeypatch.setattr(service, "notes_writer", lambda: notes)
    db = async_db_session
    svc = MeetingsService(db, None)

    async def left() -> int:
        meeting_id = await a_meeting(db)
        await said(db, meeting_id, ("Sam", "Let's talk about the beta."))
        await transition(db, meeting_id, MeetingStatus.LEFT, from_=NOT_DONE)
        return meeting_id

    meeting_id = await left()
    due = await svc.read(meeting_id)
    assert due.writing and due.following and not due.can_rewrite
    await keep_failure(db, meeting_id, "no model")
    failed = await svc.read(meeting_id)
    assert not failed.following and failed.can_rewrite

    late = await svc.get(await left())
    late.seen_at = utcnow() - NOTES_WITHIN
    await db.commit()
    assert not (await svc.read(late.id or 0)).following


async def test_notes_come_from_when_the_run_ended_not_when_the_call_did(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cut off by a long sleep, its notes are written on waking. A run that
    stopped writes none, so its page offers to at once."""
    db = async_db_session
    monkeypatch.setattr(service, "notes_writer", lambda: "a writer")
    svc = MeetingsService(db, None)

    slept = await in_call(db)
    await said(db, slept, ("Sam", "Let's talk about the beta."))
    before = utcnow() - timedelta(hours=1)
    await transition(db, slept, MeetingStatus.CUT_OFF, from_=NOT_DONE, left_at=before)
    assert (await svc.read(slept)).writing

    died = await died_in_call(db)
    await said(db, died, ("Sam", "Let's talk about the beta."))
    assert await end_interrupted(db) == 1
    db.expire_all()
    over = await svc.read(died)
    assert not over.writing and over.can_rewrite


async def test_a_meeting_whose_bot_died_is_announced_by_the_sweep(
    async_db_session: AsyncSession,
) -> None:
    meeting_id = await a_meeting(async_db_session)
    assert await announced(end_interrupted(async_db_session)) == set()

    await died_in_call(async_db_session, meeting_id=meeting_id)

    swept = await announced(end_interrupted(async_db_session))
    assert swept == {changes.meeting(meeting_id), changes.MEETINGS}
