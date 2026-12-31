"""The bot's run as kept on its meeting row: every status change, the
heartbeat that tells a live run from a stopped one, ending the runs that
stopped, the captions as transcript lines, and what it did on the page.
Each commits (a run holds no session across a slow browser step), then
announces the meeting (``domains.changes``) where a page shows it."""

from datetime import datetime, timedelta
from typing import Any

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.series_changes import announce
from app.core.time import utcnow
from app.services.meetings import queries
from app.services.meetings.domains import changes
from app.services.meetings.domains.moments import service as moments
from app.services.meetings.domains.moments.detectors import Before
from app.services.meetings.domains.people import participants
from app.services.meetings.models import (
    Caption,
    Meeting,
    MeetingBotStep,
    MeetingStatus,
    Took,
    TranscriptLine,
    fitted,
)

# A run whose heartbeat is older than this is gone (the process stopped).
STALE_SECONDS = 60


async def transition(
    db: AsyncSession,
    meeting_id: int,
    to: MeetingStatus,
    *,
    from_: tuple[MeetingStatus, ...],
    reason: str | None = None,
    left_at: datetime | None = None,
) -> bool:
    """Move a meeting to ``to`` only from one of ``from_``, in one statement,
    and say whether it moved. Every status change goes through here, so a
    leave request or a failure written by one process is never overwritten
    by a run in another. A move is a heartbeat too (``seen_at``): a run's
    slow browser steps each sit between two moves or beats. ``left_at`` is
    when it was last in the call, where that is not now. One asked to leave
    ends as left, never missed or cut off; a failure stays one."""
    now = utcnow()
    values: dict[str, Any] = {"status": to, "seen_at": now}
    if to == MeetingStatus.IN_CALL:
        values["joined_at"] = now
    if to in (MeetingStatus.LEFT, MeetingStatus.CUT_OFF):
        values["left_at"] = left_at or now
    if reason is not None:
        values["failure_reason"] = fitted(reason)
    if to in (MeetingStatus.MISSED, MeetingStatus.CUT_OFF):
        values |= queries.unless_leaving(to.value, values.get("failure_reason"))
    moved = await queries.move(db, meeting_id, from_, values)
    await db.commit()
    if moved:
        await changes.moved(meeting_id)
    return moved


async def heartbeat(db: AsyncSession, meeting_id: int) -> str | None:
    """A run's pulse: stamp ``seen_at`` and read the status back, in one
    statement. The status is how a leave request reaches the run."""
    status = await queries.beat(db, meeting_id, utcnow())
    await db.commit()
    return status


async def end_interrupted(db: AsyncSession) -> int:
    """A meeting whose run stopped beating (its process stopped) is over,
    and says why. A run another process is still in keeps beating, so it is
    left alone. Returns how many there were."""
    stale = utcnow() - timedelta(seconds=STALE_SECONDS)
    return await _announce(db, await queries.end_stopped(db, stale))


async def stopped(db: AsyncSession, meeting_id: int, left_at: datetime | None) -> None:
    """This run was stopped from outside: its meeting is over, at
    ``left_at`` where that is not its last beat."""
    ended = await queries.end_stopped(db, utcnow(), meeting_id, left_at)
    await _announce(db, ended)


async def _announce(db: AsyncSession, ended: list[int]) -> int:
    await db.commit()
    if ended:
        await changes.moved(*ended)
    return len(ended)


async def write_captions(
    db: AsyncSession,
    meeting_id: int,
    captions: list[Caption],
    rows: dict[str, int],
    at_seconds: float,
    starts: dict[str, float],
    before: dict[str, Before] | None = None,
    early: frozenset[str] = frozenset(),
) -> list[tuple[int, str]]:
    """Each caption as its transcript line: a caption already in ``rows``
    (caption line -> row id) updates its row, a new one adds a row (and
    its id to ``rows``), its speaker becoming a participant the first time
    they speak. A new line starts when it was first captioned (``starts``,
    by caption line); ``at_seconds`` is when it last changed. The line
    before each (``before``, by caption line), where the writer kept it,
    goes to the detectors as is. A line written ``early``, still being said,
    is read only for what the bot obeys (``moments.seen``)."""
    new = [c for c in captions if c.line not in rows]
    speakers = (
        await participants.participants(
            db, await db.get_one(Meeting, meeting_id), {c.speaker for c in new}
        )
        if new
        else {}
    )
    added = {
        c.line: TranscriptLine(
            meeting_id=meeting_id,
            participant_id=speakers[c.speaker],
            start_seconds=starts[c.line],
            end_seconds=at_seconds,
            text=c.text,
        )
        for c in new
    }
    db.add_all(added.values())
    changed = [
        {"id": rows[c.line], "text": c.text, "end_seconds": at_seconds}
        for c in captions
        if c.line in rows
    ]
    if changed:
        await queries.update_lines(db, changed)
    await db.flush()
    rows |= {line: row.id for line, row in added.items()}
    kept = (
        None if before is None else {rows[k]: b for k, b in before.items() if k in rows}
    )
    made = await moments.seen(
        db,
        meeting_id,
        {rows[c.line]: c.text for c in captions},
        kept,
        partial={rows[line] for line in early if line in rows},
    )
    await moments.ask_for_new(db, made)
    found = [(m.id or 0, m.kind) for m in made]  # read before the commit expires them
    await db.commit()
    await announce(changes.meeting(meeting_id))
    return found


async def keep_steps(db: AsyncSession, meeting_id: int, steps: list[Took]) -> None:
    """What the bot did on the meeting's page (``meet.Steps``), kept on it."""
    db.add_all(
        MeetingBotStep(meeting_id=meeting_id, step=step, how=how, seen=seen, at=at)
        for step, how, seen, at in steps
    )
    await db.commit()
    await announce(changes.meeting(meeting_id))
