"""The tracker's job: a sweep over the sources, each synced on its own
(``ServiceJob.each``), so one GitHub refuses holds up none of the rest."""

import logging

from app.core.db import get_async_session
from app.services.tracker.service import SourceNotFoundError, TrackerService

logger = logging.getLogger(__name__)


async def sync_tracker_job() -> list[int]:
    """The sources by id, each synced by ``sync_tracker_for``."""
    async with get_async_session() as session:
        found = await TrackerService(session).sources()
    return [source.id for source in found if source.id is not None]


async def sync_tracker_for(source_id: int) -> None:
    """One source; a failure is on the source, and fails this run."""
    async with get_async_session() as session:
        try:
            source = await TrackerService(session).sync(source_id)
        except SourceNotFoundError:
            logger.info("Tracker: source %s was removed before its sync", source_id)
            return
    logger.info("Tracker: %s is up to date", source.location)
