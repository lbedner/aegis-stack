"""The meetings' own reads and statements (each domain keeps its own under
``domains/``): an owner's meetings, one meeting, its transcript, the
health counts, and the moves that keep a run and its row in step. None
commits: the service does."""

from collections.abc import Iterable
from datetime import datetime
from typing import Any

from sqlalchemy import case, func, or_, update
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.meetings.domains.notes import queries as notes_queries
from app.services.meetings.models import (
    IN_PROGRESS,
    CalendarEvent,
    Meeting,
    MeetingBotStep,
    MeetingParticipant,
    MeetingsCounts,
    MeetingStatus,
    TranscriptLine,
)
from app.services.shared.queries import owner_filters, set_where, within


async def meetings_of(
    db: AsyncSession, owner_user_id: int | None, limit: int
) -> list[Meeting]:
    """An owner's meetings, newest first."""
    query = (
        select(Meeting)
        .where(*owner_filters(Meeting.owner_user_id, owner_user_id))
        .order_by(col(Meeting.created_at).desc(), col(Meeting.id).desc())
        .limit(limit)
    )
    return list((await db.exec(query)).all())


async def title_for(db: AsyncSession, url: str) -> str | None:
    """What a calendar last called the meeting on ``url``; None when it is
    on none."""
    query = (
        select(CalendarEvent.title)
        .where(CalendarEvent.url == url, CalendarEvent.title != "")
        .order_by(col(CalendarEvent.starts_at).desc())
        .limit(1)
    )
    return (await db.exec(query)).first()


async def meeting(
    db: AsyncSession, meeting_id: int, owner_user_id: int | None
) -> Meeting | None:
    query = select(Meeting).where(
        Meeting.id == meeting_id,
        *owner_filters(Meeting.owner_user_id, owner_user_id),
    )
    return (await db.exec(query)).first()


async def transcript(
    db: AsyncSession, meeting_id: int | None
) -> list[tuple[str | None, TranscriptLine]]:
    """Each line of a meeting with its speaker's name (None when unknown),
    in the order it was said."""
    query = (
        notes_queries.with_speaker(
            select(MeetingParticipant.display_name, TranscriptLine)
        )
        .where(TranscriptLine.meeting_id == meeting_id)
        # Lines captioned in the same look keep the order Meet showed them.
        .order_by(col(TranscriptLine.start_seconds), col(TranscriptLine.id))
    )
    return list(await db.exec(query))


async def steps(db: AsyncSession, meeting_id: int) -> list[MeetingBotStep]:
    """What the bot did on a meeting's page, in the order it did it."""
    query = (
        select(MeetingBotStep)
        .where(MeetingBotStep.meeting_id == meeting_id)
        .order_by(col(MeetingBotStep.at), col(MeetingBotStep.id))
    )
    return list(await db.exec(query))


async def meetings_counts(db: AsyncSession) -> MeetingsCounts:
    """The ``MeetingsCounts``, in one read."""
    found = await db.exec(
        select(
            func.count(),
            func.count().filter(col(Meeting.status) == MeetingStatus.IN_CALL),
        ).select_from(Meeting)
    )
    meetings, in_call = found.one()
    return MeetingsCounts(meetings=meetings, in_call=in_call)


async def status_platform_counts(
    db: AsyncSession, since: datetime | None = None
) -> list[tuple[str, str, int]]:
    """Every owner's meetings asked for since ``since`` (all, when None), as
    ``(status, platform, count)``: one grouped read."""
    found = await db.exec(
        select(Meeting.status, Meeting.platform, func.count())
        .where(*within(Meeting.created_at, since, None))
        .group_by(Meeting.status, Meeting.platform)
    )
    return [(str(status), platform, int(n)) for status, platform, n in found.all()]


async def move(
    db: AsyncSession,
    meeting_id: int,
    from_: Iterable[MeetingStatus],
    values: dict[str, Any],
) -> bool:
    """Set ``values`` on a meeting only while its status is one of
    ``from_``, in one statement; whether it moved."""
    return await set_where(
        db, Meeting, meeting_id, col(Meeting.status).in_(from_), **values
    )


async def beat(db: AsyncSession, meeting_id: int, at: datetime) -> str | None:
    """Stamp ``seen_at`` and read the status back, in one statement."""
    result = await db.exec(  # type: ignore[call-overload]
        update(Meeting)
        .where(col(Meeting.id) == meeting_id)
        .values(seen_at=at)
        .returning(col(Meeting.status))
    )
    return result.scalar_one_or_none()


async def status_of(db: AsyncSession, meeting_id: int) -> str | None:
    """The meeting's status now, stamping nothing (``beat``)."""
    query = select(Meeting.status).where(col(Meeting.id) == meeting_id)
    return (await db.exec(query)).one_or_none()


def unless_leaving(status: Any, reason: Any) -> dict[str, Any]:
    """A meeting ending as ``status``, for ``reason``; one asked to leave
    left, whatever its run saw."""
    leaving = col(Meeting.status) == MeetingStatus.LEAVING
    return {
        "status": case((leaving, MeetingStatus.LEFT.value), else_=status),
        "failure_reason": case((leaving, None), else_=reason),
    }


async def end_stopped(
    db: AsyncSession,
    seen_before: datetime,
    meeting_id: int | None = None,
    left_at: datetime | None = None,
) -> list[int]:
    """End every meeting in progress (or ``meeting_id`` alone) whose run last
    beat before ``seen_before`` (or never): it stopped. Each ends as how far
    it got (``MeetingStatus``), at ``left_at``, else its last beat. No run
    beats for it now (``seen_at``), so none writes its notes. Their ids."""
    never_in = col(Meeting.joined_at).is_(None)
    seen_at = col(Meeting.seen_at)
    stopped = "The app stopped, or the computer slept,"
    result = await db.exec(  # type: ignore[call-overload]
        update(Meeting)
        .where(
            col(Meeting.status).in_(IN_PROGRESS),
            or_(seen_at.is_(None), seen_at < seen_before),
            *([] if meeting_id is None else [col(Meeting.id) == meeting_id]),
        )
        .values(
            **unless_leaving(
                case(
                    (never_in, MeetingStatus.MISSED.value),
                    else_=MeetingStatus.CUT_OFF.value,
                ),
                case(
                    (never_in, f"{stopped} before the bot was in the call"),
                    else_=f"{stopped} during the call",
                ),
            ),
            left_at=case((never_in, None), else_=left_at or seen_at),
            seen_at=None,
        )
        .returning(col(Meeting.id))
    )
    return [meeting_id for (meeting_id,) in result.all()]


async def update_lines(db: AsyncSession, changed: list[dict[str, Any]]) -> None:
    """Each transcript line in ``changed`` (``id``, ``text``,
    ``end_seconds``) updated, in one statement."""
    await db.exec(update(TranscriptLine), params=changed)
