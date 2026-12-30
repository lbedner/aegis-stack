"""A source read again and what changed kept: rows updated in place, a
milestone gone from the source gone here. What was read is
kept as it comes, so a read that fails partway carries on from there."""

from collections.abc import Sequence
from contextlib import aclosing
from datetime import timedelta
from typing import Any

from sqlalchemy import ColumnElement, delete, or_
from sqlmodel import col
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.db import release_lock
from app.core.series_changes import announce
from app.core.time import utcnow
from app.services.shared.queries import chunks, set_where, upsert
from app.services.tracker.adapters.base import Fetched, Sent
from app.services.tracker.adapters.registry import provider_for
from app.services.tracker.models import (
    ItemFields,
    MilestoneFields,
    TrackerItem,
    TrackerMilestone,
    TrackerSource,
)

# Announced once a source has been read, or could not be.
SYNCED = "tracker"
# A sync that died frees its source this long after the last page it read:
# more than the slowest one takes, a rate limit waited out included.
# ponytail: a sync asleep for longer lets go of its follower's hold too; the
# two then read the same rows twice. Hold it by a token if that ever matters.
HELD = timedelta(minutes=5)


class SyncFailedError(Exception):
    """A source could not be read this time, with why (its ``error``)."""


class SyncUnderWayError(Exception):
    """The source is being read already, and will be once more after."""


async def sync_source(db: AsyncSession, source: TrackerSource) -> TrackerSource:
    """``source`` brought up to date; ``SyncFailedError`` where its provider
    could not be read, which is kept on it. One sync of a source at a time,
    whichever process it is asked in: asked during one, that one reads it
    once more, and this is a ``SyncUnderWayError``."""
    source_id = source.id
    assert source_id is not None
    if not await _hold(db, source_id):
        raise SyncUnderWayError(
            f"{source.location} is being read now, and will be once more after"
        )
    again = True
    while again:
        failed = None
        try:
            await _read(db, source)
        except SyncFailedError as exc:
            failed = exc
        except BaseException:
            # Stopped midway (a deploy): free now, for the run that takes over.
            await db.rollback()
            await _set(db, source_id, syncing_until=None)
            raise
        again = await _asked_again(db, source_id)
        await announce(SYNCED)
    if failed:
        raise failed
    return source


async def _set(
    db: AsyncSession, source_id: int, *where: ColumnElement[bool], **to: Any
) -> bool:
    """``set_where`` on the source, kept at once for the other processes."""
    done = await set_where(db, TrackerSource, source_id, *where, **to)
    await db.commit()
    return done


async def _hold(db: AsyncSession, source_id: int) -> bool:
    """Take the source to read it; held already, ask for once more. Asked just
    as the other lets go, it is free: taken after all."""
    until = col(TrackerSource.syncing_until)
    for _ in range(2):
        now = utcnow()
        free = or_(until.is_(None), until < now)
        if await _set(db, source_id, free, syncing_until=now + HELD, sync_again=False):
            return True
        if await _set(db, source_id, until >= now, sync_again=True):
            break
    return False


async def _asked_again(db: AsyncSession, source_id: int) -> bool:
    """Whether the source was asked for meanwhile: then it is still held, to
    be read once more. Else it is free."""
    asked = col(TrackerSource.sync_again)
    if await _set(db, source_id, asked.is_(False), syncing_until=None):
        return False
    return await _set(db, source_id, sync_again=False, syncing_until=utcnow() + HELD)


async def _read(db: AsyncSession, source: TrackerSource) -> None:
    """Read ``source`` once, keeping each part as it comes."""
    assert source.id is not None
    # As it is now: whoever held it, or who follows it, may have changed it.
    await db.refresh(source)
    # No transaction is held open while the provider is asked.
    await release_lock(db)
    try:
        async with aclosing(provider_for(source.provider).fetch(source)) as parts:
            async for part in parts:
                await keep(db, source.id, part)
                source.cursor = part.cursor
                source.syncing_until = utcnow() + HELD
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
