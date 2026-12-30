"""The tracker's job: a sweep over the sources, each synced on its own
(``ServiceJob.each``), so one GitHub refuses holds up none of the rest."""

import logging

from app.core.db import get_async_session
from app.core.webhooks import Event
from app.services.tracker.service import (
    SourceNotFoundError,
    SyncUnderWayError,
    TrackerService,
)

logger = logging.getLogger(__name__)


async def sync_tracker_job() -> list[int]:
    """The sources by id, each synced by ``sync_tracker_for``."""
    async with get_async_session() as session:
        found = await TrackerService(session).sources()
    return [source.id for source in found if source.id is not None]


async def sources_at(event: Event) -> list[int]:
    """The source an outside event is about, if one is kept from there."""
    async with get_async_session() as session:
        found = await TrackerService(session).sources()
    at = (event.source, event.place)
    return [x.id for x in found if x.id and (x.provider, x.location) == at]


async def sync_tracker_for(source_id: int) -> None:
    """One source; a failure is on the source, and fails this run."""
    async with get_async_session() as session:
        try:
            source = await TrackerService(session).sync(source_id)
        except SourceNotFoundError:
            logger.info("Tracker: source %s was removed before its sync", source_id)
            return
        except SyncUnderWayError as exc:
            logger.info("Tracker: %s", exc)
            return
    logger.info("Tracker: %s is up to date", source.location)
