"""What the tracker does when GitHub says something changed: reads that repo
again (``app.core.webhooks``)."""

from app.core import github
from app.core.schedule import LONG_RUNNING
from app.core.webhooks import Listener
from app.services.tracker.jobs import sources_at, sync_tracker_for

LISTENERS = (
    Listener(
        github.EVENTS,
        # A pull request is kept too, as an item.
        frozenset({"issues", "milestone", "pull_request"}),
        sources_at,
        sync_tracker_for,
        timeout=LONG_RUNNING,
    ),
)
