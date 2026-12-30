"""Which changes a meeting proposed, the lines each came from, and how its
last pass went."""

from collections.abc import Iterable

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services import change_queue
from app.services.change_queue import PendingChange
from app.services.meetings.models import (
    MeetingTracked,
    MeetingTrackedChange,
    MeetingTrackedLine,
    TranscriptLine,
    fitted,
)
from app.services.tracker.service import NEW_ITEM, about, milestone_awaited

# The agent that proposes them: who a card is by, and so who may withdraw it.
TRACKED_AGENT = "meeting-tracked"


# Meetings of its series an item goes unmentioned in before it is asked about.
QUIET_AFTER = 3
QUIET = (
    f"This has not come up in the last {QUIET_AFTER} meetings of the series it "
    "came from. Is it still wanted?"
)


def keep(
    db: AsyncSession,
    meeting_id: int,
    filed: Iterable[tuple[PendingChange, Iterable[int]]],
) -> None:
    """Keep that the changes ``filed`` are ``meeting_id``'s, each with the
    lines it came from."""
    for row, lines in filed:
        change_id = row.id or 0
        asks = row.payload.get("body") == QUIET
        db.add(
            MeetingTrackedChange(change_id=change_id, meeting_id=meeting_id, quiet=asks)
        )
        db.add_all(
            MeetingTrackedLine(change_id=change_id, line_id=line, ord=n)
            for n, line in enumerate(lines)
        )


async def lines_of(db: AsyncSession, change_ids: list[int]) -> dict[int, list[int]]:
    """The lines each of those changes came from, in order."""
    found: dict[int, list[int]] = {}
    query = (
        select(MeetingTrackedLine)
        .where(col(MeetingTrackedLine.change_id).in_(change_ids))
        .order_by(col(MeetingTrackedLine.ord))
    )
    for row in await db.exec(query):
        found.setdefault(row.change_id, []).append(row.line_id)
    return found


async def changes_of(
    db: AsyncSession, meeting_ids: list[int]
) -> list[tuple[MeetingTrackedChange, PendingChange]]:
    """What those meetings proposed, oldest first."""
    query = (
        select(MeetingTrackedChange, PendingChange)
        .join(PendingChange, col(PendingChange.id) == MeetingTrackedChange.change_id)
        .where(col(MeetingTrackedChange.meeting_id).in_(meeting_ids))
        .order_by(col(PendingChange.id))
    )
    return [(link, row) for link, row in (await db.exec(query)).all()]


async def replaceable(db: AsyncSession, meeting_id: int) -> list[PendingChange]:
    """What the meeting proposed that can be taken back: nobody has decided
    it, and no other card waits on it (an item under an epic of its)."""
    own = [row for _, row in await changes_of(db, [meeting_id])]
    ids = {row.id for row in own}
    items = await change_queue.list_changes(
        db, owner_user_id=None, change_type=NEW_ITEM
    )
    awaited = {milestone_awaited(row) for row in items if row.id not in ids}
    return [
        row
        for row in own
        if row.status == "pending" and about(row.change_type, row.payload) not in awaited
    ]


async def take_back(db: AsyncSession, meeting_id: int, reason: str) -> None:
    rows = await replaceable(db, meeting_id)
    await change_queue.withdraw_rows(db, rows, agent_slug=TRACKED_AGENT, reason=reason)


async def anything_said(db: AsyncSession, meeting_id: int) -> bool:
    query = select(TranscriptLine.id).where(TranscriptLine.meeting_id == meeting_id)
    return (await db.exec(query.limit(1))).first() is not None


async def last_pass(db: AsyncSession, meeting_id: int) -> MeetingTracked | None:
    return await db.get(MeetingTracked, meeting_id)


async def keep_pass(
    db: AsyncSession,
    meeting_id: int,
    *,
    model_name: str | None = None,
    error: str | None = None,
) -> None:
    """How the pass over the meeting went: written by ``model_name``, or why
    not (what it proposed before stays)."""
    row = await last_pass(db, meeting_id) or MeetingTracked(meeting_id=meeting_id)
    row.error = fitted(error) if error else None
    row.model_name = model_name or row.model_name
    db.add(row)
    await db.commit()
