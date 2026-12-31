"""What happened to a container between two readings (``container_events``):
a restart, an exit, a health check that failed or recovered, each a point
on the Events chart. The readings are rows as the sampler keeps them
(``container_rows.row``)."""

from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest

from app.core.time import utcnow
from app.services.system import container_events, container_rows
from tests._fake_runtime import REDIS

UP = replace(REDIS, health="healthy", started_at=utcnow() - timedelta(hours=1))


def _tables(**changed: Any) -> dict[str, Any]:
    row = container_rows.row(replace(UP, **changed), None)
    return {"redis": {"rows": [row], "note": None}}


RUNNING = _tables()
STOPPED = _tables(state="exited", started_at=None, exit_code=137)
LATER = _tables(started_at=utcnow() - timedelta(hours=2))  # its uptime only grew
SICK = _tables(health="unhealthy")
NONE: dict[str, Any] = {"redis": {"rows": [], "note": None}}


@pytest.mark.parametrize(
    ("before", "after", "event"),
    [
        (RUNNING, RUNNING, None),
        (None, RUNNING, None),  # the first reading: nothing to compare with
        (NONE, RUNNING, None),  # a new container
        (RUNNING, _tables(started_at=utcnow()), "restart"),  # its uptime began over
        (STOPPED, RUNNING, "restart"),
        (RUNNING, STOPPED, "exit"),
        (RUNNING, SICK, "unhealthy"),
        (SICK, LATER, "recovered"),
    ],
)
def test_what_happened_between_two_readings(
    before: dict[str, Any] | None, after: dict[str, Any], event: str | None
) -> None:
    expected = {f"redis:app-redis-1:{event}": 1.0} if event else {}

    assert container_events.changes(before, after) == expected
