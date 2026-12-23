"""Reads of what the tracker keeps."""

import json

from sqlalchemy import ColumnElement, String, cast, func, or_
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.tracker.models import (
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
