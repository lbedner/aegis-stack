"""The pause surface on Bills & Income.

A paused bill must LOOK paused (its own status, with the until-date and
the why in reach), and the quick picks must land on real calendar
months - "3 months" from Aug 9 is Nov 9, not 90 days of drift.

"Indefinitely" is a date that never arrives, NOT a null: a null
``paused_until`` already means "not paused" in every consumer.
"""

from datetime import date
from typing import Any

import pytest

from app.components.frontend.dashboard.modals.finance_recurring_tab import (
    _status_key,
    pause_label,
    pause_options,
    stream_is_paused,
)
from app.services.finance.constants import PAUSE_INDEFINITE

FUTURE, PAST = "2099-01-01", "2020-01-01"


@pytest.mark.parametrize(
    ("today", "ends"),
    [
        (
            date(2026, 8, 9),
            [date(2026, 9, 9), date(2026, 10, 9), date(2026, 11, 9), date(2027, 2, 9)],
        ),
        # A shorter month clamps rather than overflowing into the next.
        (
            date(2026, 8, 31),
            [
                date(2026, 9, 30),
                date(2026, 10, 31),
                date(2026, 11, 30),
                date(2027, 2, 28),
            ],
        ),
    ],
)
def test_the_quick_picks_are_calendar_months(today: date, ends: list[date]) -> None:
    names = ["1 month", "2 months", "3 months", "6 months"]
    assert pause_options(today) == list(zip(names, ends, strict=True))


@pytest.mark.parametrize(
    ("stream", "paused"),
    [
        ({"paused_until": FUTURE}, True),
        ({"paused_until": PAUSE_INDEFINITE.isoformat()}, True),
        ({"paused_until": PAST}, False),
        ({"paused_until": None}, False),
        ({}, False),
    ],
)
def test_a_stream_is_paused_until_its_date(
    stream: dict[str, Any], paused: bool
) -> None:
    assert stream_is_paused(stream) is paused


@pytest.mark.parametrize(
    ("fields", "status"),
    [
        ({"paused_until": FUTURE}, "paused"),
        # Mute is the stronger silence: a row that is both reads as the
        # thing that lasts longer.
        ({"paused_until": FUTURE, "is_muted": True}, "muted"),
        ({"paused_until": PAST}, "good"),
    ],
)
def test_a_paused_row_says_so_above_what_it_was_curated_as(
    fields: dict[str, Any], status: str
) -> None:
    stream = {"direction": "outflow", "is_user_confirmed": True, **fields}
    assert _status_key(stream) == status


@pytest.mark.parametrize(
    ("until", "label"),
    [
        (PAUSE_INDEFINITE.isoformat(), "indefinitely"),
        ("2026-11-09", "until 2026-11-09"),
    ],
)
def test_the_label_never_reads_the_year_9999(until: str, label: str) -> None:
    assert pause_label(until) == label
