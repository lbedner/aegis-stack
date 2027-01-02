"""Reads of what the tracker keeps."""

from datetime import datetime, timedelta
import json

from sqlalchemy import ColumnElement, String, cast, func, or_
from sqlalchemy.orm import defer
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


async def titles(
    db: AsyncSession,
    model: type[TrackerItem | TrackerMilestone],
    named: set[tuple[int, str]],
) -> dict[tuple[int, str], str]:
    """The titles of the items or milestones ``named``, each by its source
    and key: a key means nothing without its source."""
    if not named:
        return {}
    sources, keys = zip(*named, strict=True)
    query = select(model.source_id, model.key, model.title).where(
        col(model.source_id).in_(set(sources)), col(model.key).in_(set(keys))
    )
    found = await db.exec(query)
    return {(source, key): title for source, key, title in found}


# What joins a label's words in place of a space: nobody says which it is.
JOINTS = "-_"


def _names(column: ColumnElement, name: str, joints: str = "") -> ColumnElement[bool]:
    """Whether a JSON list of names holds ``name``, whatever its case and with
    each of ``joints`` as good as a space, read as its text so SQLite and
    Postgres ask alike."""
    held = func.lower(cast(column, String))
    said = json.dumps(name).lower()
    for joint in joints:
        held = func.replace(held, joint, " ", type_=String)
        said = said.replace(joint, " ")
    return held.contains(said, autoescape=True)


async def labels(db: AsyncSession, source_id: int | None = None) -> list[str]:
    """The labels that items have, by name; pull requests are left out."""
    held = cast(col(TrackerItem.labels), String)
    query = select(held).where(col(TrackerItem.pull_request).is_(False)).distinct()
    if source_id is not None:
        query = query.where(TrackerItem.source_id == source_id)
    lists = (await db.exec(query)).all()
    return sorted({name for names in lists for name in json.loads(names)}, key=str.lower)


def _item_filters(
    *,
    source_id: int | None = None,
    state: State | None = None,
    milestone: str | None = None,
    number: int | None = None,
    label: str | None = None,
    assignee: str | None = None,
    text: str | None = None,
    pull_requests: bool = False,
) -> list[ColumnElement[bool]]:
    """Shared WHERE clauses for ``items`` and ``count_items``."""
    clauses: list[ColumnElement[bool]] = []
    if not pull_requests:
        clauses.append(col(TrackerItem.pull_request).is_(False))
    if source_id is not None:
        clauses.append(col(TrackerItem.source_id) == source_id)
    if state is not None:
        clauses.append(col(TrackerItem.state) == state)
    if milestone is not None:
        clauses.append(col(TrackerItem.milestone_key) == milestone)
    if number is not None:
        clauses.append(col(TrackerItem.key) == str(number))
    if label is not None:
        clauses.append(_names(col(TrackerItem.labels), label, JOINTS))
    if assignee is not None:
        clauses.append(_names(col(TrackerItem.assignees), assignee))
    if text:
        clauses.append(
            or_(
                col(TrackerItem.title).icontains(text, autoescape=True),
                col(TrackerItem.body).icontains(text, autoescape=True),
            )
        )
    return clauses


async def count_items(
    db: AsyncSession,
    *,
    source_id: int | None = None,
    state: State | None = None,
    milestone: str | None = None,
    number: int | None = None,
    label: str | None = None,
    assignee: str | None = None,
    text: str | None = None,
    pull_requests: bool = False,
) -> int:
    """How many items match the same filters ``items`` accepts."""
    clauses = _item_filters(
        source_id=source_id,
        state=state,
        milestone=milestone,
        number=number,
        label=label,
        assignee=assignee,
        text=text,
        pull_requests=pull_requests,
    )
    query = select(func.count()).select_from(TrackerItem).where(*clauses)
    return int((await db.exec(query)).one())


async def items(
    db: AsyncSession,
    *,
    source_id: int | None = None,
    state: State | None = None,
    milestone: str | None = None,
    number: int | None = None,
    label: str | None = None,
    assignee: str | None = None,
    text: str | None = None,
    pull_requests: bool = False,
    limit: int | None,
    offset: int = 0,
    bodies: bool = True,
) -> list[TrackerItem]:
    """Items, the last changed first, past the first ``offset`` (all of them
    where ``limit`` is None);
    ``milestone`` by its key, ``label`` whole but however its words are joined,
    ``text`` in a title or a body. Without ``bodies`` the long columns are left
    behind."""
    clauses = _item_filters(
        source_id=source_id,
        state=state,
        milestone=milestone,
        number=number,
        label=label,
        assignee=assignee,
        text=text,
        pull_requests=pull_requests,
    )
    query = select(TrackerItem)
    if not bodies:
        long = col(TrackerItem.body), col(TrackerItem.extra)
        query = query.options(*(defer(column) for column in long))
    order = col(TrackerItem.updated_at).desc(), col(TrackerItem.id).desc()
    query = query.where(*clauses).order_by(*order).limit(limit).offset(offset)
    return list((await db.exec(query)).all())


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


async def item_counts(
    db: AsyncSession, since: datetime | None = None
) -> list[tuple[str, str | None, str | None, str, int]]:
    """``(location, milestone key, milestone title, state, count)`` of the
    items opened since ``since``, pull requests left out."""
    at = (
        TrackerSource.location,
        TrackerItem.milestone_key,
        TrackerMilestone.title,
        TrackerItem.state,
    )
    query = (
        select(*at, func.count())
        .join(TrackerSource, col(TrackerSource.id) == TrackerItem.source_id)
        .outerjoin(
            TrackerMilestone,
            (col(TrackerMilestone.source_id) == TrackerItem.source_id)
            & (col(TrackerMilestone.key) == TrackerItem.milestone_key),
        )
        .where(col(TrackerItem.pull_request).is_(False))
        .group_by(*at)
    )
    if since is not None:
        query = query.where(col(TrackerItem.opened_at) >= since)
    return list((await db.exec(query)).all())


# GitHub's own label for one, and how far back ``bug_weeks`` looks.
BUG_LABEL = "bug"
BUG_WEEKS = 8
_WEEK = timedelta(weeks=1)


async def bug_weeks(db: AsyncSession, source_id: int | None = None) -> BugWeeks:
    """``BugWeeks`` over every source, or one. A week is the seven days up
    to now, or before those. Two reads."""
    now = utcnow()
    closed_at = col(TrackerItem.closed_at)
    query = select(TrackerItem.opened_at, TrackerItem.closed_at).where(
        col(TrackerItem.pull_request).is_(False),
        _names(col(TrackerItem.labels), BUG_LABEL),
        or_(closed_at.is_(None), closed_at >= now - _WEEK * BUG_WEEKS),
    )
    read_at = select(func.max(TrackerSource.synced_at))
    if source_id is not None:
        query = query.where(TrackerItem.source_id == source_id)
        read_at = read_at.where(TrackerSource.id == source_id)
    found = (await db.exec(query)).all()
    synced = (await db.exec(read_at)).one()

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
