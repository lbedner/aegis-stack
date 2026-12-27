"""The scheduler clock's job-moving logic (static/js/clock.js), run in node.

The browser only turns angles the server computed; these are the rules it
applies while a job is dragged to a new time.
"""

from pathlib import Path
from typing import Any

import pytest

from tests.web.node import call

CLOCK_JS = Path("app/components/web_frontend/static/js/clock.js")


@pytest.mark.parametrize(
    ("expression", "reads"),
    [
        ("c.overlaps(30, 15, 40, 5)", True),  # 02:00 for an hour overlaps 02:40
        ("c.overlaps(30, 15, 50, 5)", False),  # ...but not 03:20
        ("c.overlaps(30, 0, 30, 0)", True),  # two jobs at the same minute collide
        # 23:40 for 40 minutes runs past midnight into 00:08
        ("c.overlaps(355, 10, 2, 1)", True),
        ("c.overlaps(0, 0, 180, 0)", False),
        # A move snaps to five minutes.
        ("[31, 31.9, 359.9].map(c.snap)", [31.25, 32.5, 0]),
        (
            "[0, 30, 48.75, 359.75].map(c.clockTime)",
            ["00:00", "02:00", "03:15", "23:59"],
        ),
        # The pointer's angle, clockwise from the top.
        (
            "[[0, -1], [1, 0], [0, 1], [-1, 0]].map(([x, y]) => c.pointerAngle(x, y))",
            [0, 90, 180, 270],
        ),
    ],
    ids=[
        "an_hour_over_a_later_start",
        "an_hour_before_a_later_start",
        "the_same_minute",
        "past_midnight",
        "half_a_day_apart",
        "snap",
        "time_on_the_dial",
        "pointer_angle",
    ],
)
def test_the_dial_reads(expression: str, reads: Any) -> None:
    assert call(CLOCK_JS, expression) == reads
