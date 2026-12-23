"""Reads of what the tracker keeps."""

from datetime import datetime, timedelta
import json

from sqlalchemy import ColumnElement, String, cast, func, or_
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.time import utcnow
from app.services.tracker.models import (
    BugWeeks,
    State,
    TrackerCounts,
    TrackerItem,
    TrackerMilestone,
    TrackerSource,
)


async def every_source(db: AsyncSession) -> list[TrackerSource]:
    return list(
        (await db.exec(select(TrackerSource).order_by(TrackerSource.location))).all()
    )


async def source_at(
    db: AsyncSession, provider: str, location: str
) -> TrackerSource | None:
    return (
        await db.exec(
            select(TrackerSource).where(
                TrackerSource.provider == provider, TrackerSource.location == location
            )
        )
    ).first()


async def milestones(
    db: AsyncSession, source_id: int | None = None, state: State | None = None
) -> list[TrackerMilestone]:
    """Milestones, the soonest due first, those with no date last."""
    query = select(TrackerMilestone)
    if source_id is not None:
        query = query.where(TrackerMilestone.source_id == source_id)
    if state is not None:
        query = query.where(TrackerMilestone.state == state)
    due = col(TrackerMilestone.due_on)
    order = due.is_(None), due, col(TrackerMilestone.id)
    return list((await db.exec(query.order_by(*order))).all())


def _names(column: ColumnElement, name: str) -> ColumnElement[bool]:
    """Whether a JSON list of names holds ``name``, read as its text so
    SQLite and Postgres ask alike."""
    return cast(column, String).contains(json.dumps(name), autoescape=True)


async def items(
    db: AsyncSession,
    *,
    source_id: int | None = None,
    state: State | None = None,
    milestone: str | None = None,
    label: str | None = None,
    assignee: str | None = None,
    text: str | None = None,
    pull_requests: bool = False,
    limit: int,
) -> list[TrackerItem]:
    """Items, the last changed first; ``milestone`` by its key, ``text`` in
    a title or a body."""
    query = select(TrackerItem)
    if not pull_requests:
        query = query.where(col(TrackerItem.pull_request).is_(False))
    if source_id is not None:
        query = query.where(TrackerItem.source_id == source_id)
    if state is not None:
        query = query.where(TrackerItem.state == state)
    if milestone is not None:
        query = query.where(TrackerItem.milestone_key == milestone)
    if label is not None:
        query = query.where(_names(col(TrackerItem.labels), label))
    if assignee is not None:
        query = query.where(_names(col(TrackerItem.assignees), assignee))
    if text:
        query = query.where(
            or_(
                col(TrackerItem.title).icontains(text, autoescape=True),
                col(TrackerItem.body).icontains(text, autoescape=True),
            )
        )
    order = col(TrackerItem.updated_at).desc(), col(TrackerItem.id).desc()
    return list((await db.exec(query.order_by(*order).limit(limit))).all())


async def tracker_counts(
    db: AsyncSession, sources: list[TrackerSource]
) -> TrackerCounts:
    """The ``TrackerCounts`` over ``sources``, which are all of them."""
    held = (await db.exec(select(func.count()).select_from(TrackerMilestone))).one()
    by_state = dict(
        (
            await db.exec(
                select(TrackerItem.state, func.count())
                .where(col(TrackerItem.pull_request).is_(False))
                .group_by(TrackerItem.state)
            )
        ).all()
    )
    return TrackerCounts(
        sources=len(sources),
        milestones=held,
        open_items=by_state.get("open", 0),
        closed_items=by_state.get("closed", 0),
        last_sync=max((s.synced_at for s in sources if s.synced_at), default=None),
    )


# GitHub's own label for one, and how far back ``bug_weeks`` looks.
BUG_LABEL = "bug"
BUG_WEEKS = 8
_WEEK = timedelta(weeks=1)


async def bug_weeks(db: AsyncSession) -> BugWeeks:
    """``BugWeeks`` over every source. A week is the seven days up to now,
    or before those. Two reads."""
    now = utcnow()
    closed_at = col(TrackerItem.closed_at)
    found = (
        await db.exec(
            select(TrackerItem.opened_at, TrackerItem.closed_at).where(
                col(TrackerItem.pull_request).is_(False),
                _names(col(TrackerItem.labels), BUG_LABEL),
                or_(closed_at.is_(None), closed_at >= now - _WEEK * BUG_WEEKS),
            )
        )
    ).all()
    synced = (await db.exec(select(func.max(TrackerSource.synced_at)))).one()

    def weekly(moments: list[datetime | None]) -> list[int]:
        ago = [(now - m) // _WEEK for m in moments if m is not None]
        return [ago.count(week) for week in reversed(range(BUG_WEEKS))]

    before = now - _WEEK
    return BugWeeks(
        open=sum(closed is None for _, closed in found),
        open_before=sum(
            (opened is None or opened <= before) and (closed is None or closed > before)
            for opened, closed in found
        ),
        opened=weekly([opened for opened, _ in found]),
        closed=weekly([closed for _, closed in found]),
        synced=synced is not None,
    )
