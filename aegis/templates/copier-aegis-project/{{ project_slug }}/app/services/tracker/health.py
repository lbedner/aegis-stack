"""Health check for the tracker: what it holds, and any source whose last
sync failed. A failure here is reported by the health walk itself."""

from app.core.db import get_async_session
from app.core.formatting import counted
from app.services.system.models import ComponentStatus, ComponentStatusType
from app.services.tracker.queries import every_source, tracker_counts

TRACKER_COMPONENT_NAME = "tracker"


async def check_tracker_service_health() -> ComponentStatus:
    async with get_async_session(read_only=True) as session:
        sources = await every_source(session)
        counts = await tracker_counts(session, sources)
    failing = [source.location for source in sources if source.error]
    if not sources:
        status = ComponentStatusType.INFO
        message = "Nothing synced yet: tracker add owner/repo, then tracker sync"
    elif failing:
        status = ComponentStatusType.WARNING
        message = f"Last sync failed: {', '.join(failing)}"
    else:
        status = ComponentStatusType.HEALTHY
        message = f"{counted(counts.sources, 'source')}, {counted(counts.open_items, 'open item')}"
    return ComponentStatus(
        name=TRACKER_COMPONENT_NAME,
        status=status,
        message=message,
        metadata=counts.model_dump(mode="json") | {"failing": failing},
    )


HEALTH = check_tracker_service_health
