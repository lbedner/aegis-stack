"""The app's one set of time windows (``app.core.ranges``)."""

from datetime import timedelta

from app.core import ranges
from app.core.time import today


def test_since_is_the_cutoff_a_window_means() -> None:
    """The app's one clock (``app.core.time.today``), UTC like the rows."""
    assert ranges.since(7) == today() - timedelta(days=7)
    assert ranges.since(ranges.ALL) is None
    assert ranges.since(None) is None
