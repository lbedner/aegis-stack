"""Overdue occurrences: money still in flight is not money that vanished.

The forecast fast-forwards each stream past occurrences dated before
today. Skipping ALL of them reads a one-day-late paycheck as "you are
$5,000 poorer for the next two weeks" - the walk starts from a balance
the check never reached and never charges the check anywhere. The rule:
the LATEST missed occurrence carries to today (it is in flight - a late
check, a bill due but not yet drafted); everything older is a stale
stream's echo, already in the starting balance or the insight rules'
missed-payment chase, and stays skipped.
"""

from datetime import date

import pytest

from app.services.finance.service import FinanceService
from tests.services._finance_factories import seed_account, seed_stream

TODAY = date(2026, 8, 31)


@pytest.mark.parametrize(
    ("frequency", "expected", "lands"),
    [
        # The 8/15 check was received (it is inside the starting balance),
        # the 8/30 one is in flight. The carry replaces nothing.
        (
            "semi_monthly",
            date(2026, 8, 15),
            [TODAY, date(2026, 9, 14), date(2026, 9, 29)],
        ),
        ("semi_monthly", date(2026, 9, 14), [date(2026, 9, 14), date(2026, 9, 29)]),
        # A bill due 8/19 and not yet drafted still drains today's line.
        ("monthly", date(2026, 8, 19), [TODAY, date(2026, 9, 19)]),
        # Months stale: one carried occurrence, not four.
        ("monthly", date(2026, 5, 10), [TODAY, date(2026, 9, 10)]),
        # It has no next occurrence to step to, and was dropped for it:
        # $1,000 owed since last month appeared nowhere in the forecast while
        # the table beside it read "Overdue".
        ("once", date(2026, 8, 20), [TODAY]),
        # Only the overdue ones move; a scheduled bill is not brought forward.
        ("once", date(2026, 9, 10), [date(2026, 9, 10)]),
    ],
)
async def test_the_latest_miss_lands_on_today_and_the_rest_keep_their_days(
    frequency: str, expected: date, lands: list[date], svc: FinanceService
) -> None:
    account = await seed_account(svc)
    await seed_stream(
        svc,
        name="ATT",
        frequency=frequency,
        expected_amount=24_300,
        next_expected_date=expected,
        account_id=account.id,
    )

    result = await svc.project_balances(owner_user_id=1, days=30, today=TODAY)

    assert [point.date for point in result.points] == lands
    assert {(p.amount, p.direction) for p in result.points} == {(-24_300, "outflow")}


async def test_a_carried_paycheck_is_money_in_and_says_which_day_it_was_owed(
    svc: FinanceService,
) -> None:
    account = await seed_account(svc)
    for name, frequency in (("PAYROLL", "semi_monthly"), ("BONUS", "once")):
        await seed_stream(
            svc,
            name=name,
            direction="inflow",
            frequency=frequency,
            expected_amount=500_000,
            next_expected_date=date(2026, 8, 15),
            account_id=account.id,
        )

    result = await svc.project_balances(owner_user_id=1, days=30, today=TODAY)

    carried = {p.name: p for p in result.points if p.date == TODAY}
    assert set(carried) == {"PAYROLL", "BONUS"}
    for point in carried.values():
        assert (point.amount, point.direction) == (500_000, "inflow")
    assert carried["BONUS"].due_date == date(2026, 8, 15)
    # The two after it are owed on the day they land: nothing to say.
    assert [p.due_date for p in result.points if p.date != TODAY] == [None, None]
