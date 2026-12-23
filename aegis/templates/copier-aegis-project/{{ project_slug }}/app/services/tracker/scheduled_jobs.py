"""The tracker's scheduled jobs (``app.core.schedule``)."""

from app.core.schedule import LONG_RUNNING, ServiceJob
from app.services.tracker.jobs import sync_tracker_for, sync_tracker_job

JOBS: tuple[ServiceJob, ...] = (
    # Cheap where nothing changed: a call or two a source, most answered 304.
    ServiceJob(
        sync_tracker_job,
        "tracker_sync",
        "Tracker: Sync Sources",
        {"trigger": "interval", "minutes": 15},
        timeout=LONG_RUNNING,
        at_start=True,
        each=sync_tracker_for,
    ),
)
