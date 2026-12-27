"""One answer to "when does this stream move money", for every caller.

The forecast, the month-ahead outlook, and anything else that walks a
stream forward each had their own loop. They drifted, and the drift was
always the same shape: a rule the recurring branch followed and the
one-time branch did not, or the other way round. Overdue money was
dropped from the outlook and from one-time bills in the forecast, and
a short window still charged a month-end budget.

The rules, stated once:

- a stream with no expected date has no occurrences
- an occurrence dated before today is money still owed, so it lands on
  today and remembers the day it was due
- only the LATEST miss carries: older ones are already in the balance
- everything from today to the horizon lands on its own date
"""

from datetime import date
from types import SimpleNamespace

import pytest

from app.services.finance.domains.planning.recurring.schedule import occurrences

TODAY = date(2026, 9, 3)
HORIZON = date(2026, 10, 3)


@pytest.mark.parametrize(
    ("frequency", "expected", "landed"),
    [
        ("monthly", None, []),
        ("fortnightly-ish", TODAY, []),
        ("once", date(2026, 9, 20), [(date(2026, 9, 20), date(2026, 9, 20))]),
        ("once", date(2026, 8, 31), [(TODAY, date(2026, 8, 31))]),
        ("once", date(2026, 12, 1), []),
        # Sep 10 is inside a one-month window; Oct 10 is not.
        ("monthly", date(2026, 9, 10), [(date(2026, 9, 10), date(2026, 9, 10))]),
        # The miss carries, and the real one still follows.
        (
            "monthly",
            date(2026, 8, 15),
            [(TODAY, date(2026, 8, 15)), (date(2026, 9, 15), date(2026, 9, 15))],
        ),
        # Two months late carries once, the most recent miss: the earlier
        # ones are already inside today's balance.
        (
            "monthly",
            date(2026, 6, 15),
            [(TODAY, date(2026, 8, 15)), (date(2026, 9, 15), date(2026, 9, 15))],
        ),
        # The boundary the carry rule is easiest to lose. Missed last
        # Thursday, due again exactly today: both are owed, and a walk that
        # only carries a miss when the NEXT occurrence is strictly in the
        # future swallows the row that says "due Aug 27".
        (
            "weekly",
            date(2026, 8, 27),
            [
                (TODAY, date(2026, 8, 27)),
                (TODAY, TODAY),
                (date(2026, 9, 10), date(2026, 9, 10)),
                (date(2026, 9, 17), date(2026, 9, 17)),
                (date(2026, 9, 24), date(2026, 9, 24)),
                (date(2026, 10, 1), date(2026, 10, 1)),
            ],
        ),
    ],
)
def test_each_occurrence_lands_on_its_day_and_says_when_it_was_due(
    frequency: str, expected: date | None, landed: list[tuple[date, date]]
) -> None:
    stream = SimpleNamespace(frequency=frequency, next_expected_date=expected)

    found = occurrences(stream, today=TODAY, through=HORIZON)

    assert [(o.lands_on, o.due_on) for o in found] == landed


def test_a_year_of_a_weekly_bill_is_not_cut_short() -> None:
    """A guard exists so a bad cadence cannot spin; it must not fire on an
    ordinary year."""
    weekly = SimpleNamespace(frequency="weekly", next_expected_date=date(2026, 9, 4))

    landed = occurrences(weekly, today=TODAY, through=date(2027, 9, 3))

    assert len(list(landed)) == 53
