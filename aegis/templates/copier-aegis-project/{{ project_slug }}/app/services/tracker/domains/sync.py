"""A source read again and what changed kept: rows updated in place, a
milestone gone from the source gone here. What was read is
kept as it comes, so a read that fails partway carries on from there."""

from collections.abc import Sequence
from contextlib import aclosing
from typing import Any

from sqlalchemy import delete
from sqlmodel import col
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.db import release_lock
from app.core.time import utcnow
from app.services.shared.queries import chunks, upsert
from app.services.tracker.adapters.base import Fetched, Sent
from app.services.tracker.adapters.registry import provider_for
from app.services.tracker.models import (
    ItemFields,
    MilestoneFields,
    TrackerItem,
    TrackerMilestone,
    TrackerSource,
)


class SyncFailedError(Exception):
    """A source could not be read this time, with why (its ``error``)."""


async def sync_source(db: AsyncSession, source: TrackerSource) -> TrackerSource:
    """``source`` brought up to date; ``SyncFailedError`` where its provider
    could not be read, which is kept on it."""
    assert source.id is not None
    # No transaction is held open while the provider is asked.
    await release_lock(db)
    try:
        async with aclosing(provider_for(source.provider).fetch(source)) as parts:
            async for part in parts:
                await keep(db, source.id, part)
                source.cursor = part.cursor
                db.add(source)
                await db.commit()
    except Exception as exc:
        await db.rollback()
        await db.refresh(source)
        source.error = str(exc) or type(exc).__name__
        db.add(source)
        await db.commit()
        raise SyncFailedError(f"{source.location}: {source.error}") from exc
    source.synced_at, source.error = utcnow(), None
    db.add(source)
    await db.commit()
    return source


async def keep(db: AsyncSession, source_id: int, part: Fetched | Sent) -> None:
    await _upsert(db, TrackerMilestone, source_id, part.milestones)
    if isinstance(part, Fetched) and part.every_milestone:
        here = [m.key for m in part.milestones]
        await db.execute(
            delete(TrackerMilestone).where(
                col(TrackerMilestone.source_id) == source_id,
                col(TrackerMilestone.key).not_in(here),
            )
        )
    await _upsert(db, TrackerItem, source_id, part.items)


async def _upsert(
    db: AsyncSession,
    model: Any,
    source_id: int,
    found: Sequence[MilestoneFields | ItemFields],
) -> None:
    # Changed while its list was read, one is there twice: the later is it.
    latest = {row.key: row.model_dump() | {"source_id": source_id} for row in found}
    for chunk in chunks(list(latest.values())):
        await db.execute(upsert(db, model, chunk, ["source_id", "key"]))
