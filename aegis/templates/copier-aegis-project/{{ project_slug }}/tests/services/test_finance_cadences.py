"""One cadence table, and every view derived from it.

A cadence carries six independent facts: what it is called, how to step a
date by it, what gap detection should match, its monthly-equivalent
weight, how late is late, and whether it may be stored. Those lived in
six hand-written maps in five modules, and they drifted:

- the forecast could step ``semi_annually`` and ``bimonthly`` long before
  detection could name them, so a six-month insurance premium measured as
  "irregular" and vanished from the projection;
- the menus were extended to offer both, but the create/update validator
  was not, so the dropdown produced a 422;
- and the API schema still listed six, so the fix at the service layer
  never reached the endpoint.

Each of those was found by a different bug report. The point of the table
is that the next cadence is added once.
"""

from datetime import date
import typing

import pytest

from app.services.finance.constants import (
    BILL_FREQUENCY_OPTIONS,
    CADENCE_KEYS,
    CADENCES,
    ONE_TIME_FREQUENCY,
    ONE_TIME_LABEL,
    frequency_label,
    step_cadence,
)
from app.services.finance.domains.detection.recurring.cadence import _CADENCES
from app.services.finance.schemas import RecurringStreamCreate, RecurringStreamUpdate

# Each cadence's next occurrence after a day chosen to show its step.
STEPS = {
    "weekly": (date(2026, 1, 1), date(2026, 1, 8)),
    "biweekly": (date(2026, 1, 1), date(2026, 1, 15)),
    "semi_monthly": (date(2026, 1, 1), date(2026, 1, 16)),
    # By calendar month: the 31st lands on the month's last day.
    "monthly": (date(2026, 1, 31), date(2026, 2, 28)),
    "bimonthly": (date(2026, 1, 15), date(2026, 3, 15)),
    "quarterly": (date(2026, 1, 15), date(2026, 4, 15)),
    "semi_annually": (date(2026, 2, 25), date(2026, 8, 25)),
    "annually": (date(2026, 3, 1), date(2027, 3, 1)),
}


@pytest.mark.parametrize("key", CADENCE_KEYS)
def test_every_cadence_steps_to_its_next_day(key: str) -> None:
    day, after = STEPS[key]

    assert step_cadence(key, day) == after


def test_the_keys_are_ordered_shortest_first() -> None:
    """``_frequency_for`` returns the FIRST band a median falls in, so
    the order is load-bearing: where two bands touch, the shorter
    cadence takes the overlap."""
    spans = [c.detect_days for c in CADENCES.values()]
    assert spans == sorted(spans) and spans[0] > 0


@pytest.mark.parametrize("key", CADENCE_KEYS)
def test_a_monthly_factor_matches_its_own_step(key: str) -> None:
    """The rollup weight and the step are two descriptions of the same
    interval; letting them disagree is how a bill is counted at the
    wrong size in the monthly headline."""
    cadence = CADENCES[key]

    assert cadence.monthly_factor == pytest.approx(
        30.44 / cadence.detect_days, abs=0.12
    )
    assert cadence.label and cadence.grace_days > 0


def test_detection_matches_a_subset() -> None:
    """Detection may know fewer - a cadence can be user-stated only.
    The reverse is the bug: measuring something nothing can step."""
    assert {label for _days, label in _CADENCES} <= set(CADENCE_KEYS)


@pytest.mark.parametrize("model", [RecurringStreamCreate, RecurringStreamUpdate])
def test_the_api_schema_accepts_exactly_what_the_bill_forms_offer(
    model: type[RecurringStreamCreate | RecurringStreamUpdate],
) -> None:
    """The layer the earlier fixes never reached: a service that
    stores semiannual behind a schema that rejects it is a 422 the
    user reads as "the app will not let me say what this bill is"."""
    allowed = _literals(model.model_fields["frequency"].annotation)

    assert allowed == set(BILL_FREQUENCY_OPTIONS)
    assert allowed == {*CADENCE_KEYS, ONE_TIME_FREQUENCY}


def _literals(node: object) -> set[str]:
    """The Literal options an annotation accepts, optional or not."""
    args = typing.get_args(node)
    if typing.get_origin(node) is typing.Literal:
        return set(args)
    return {option for arg in args for option in _literals(arg)}


@pytest.mark.parametrize(
    ("stored", "shown"),
    [
        ("monthly", "Monthly"),
        ("once", ONE_TIME_LABEL),
        ("irregular", "Irregular"),
        ("whatever", "whatever"),
        (None, ""),
    ],
)
def test_a_stored_frequency_is_shown_by_its_name(
    stored: str | None, shown: str
) -> None:
    assert frequency_label(stored) == shown
