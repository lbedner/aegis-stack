"""A header cell and its popup are the same number, filtered the same way.

The Budget tab's cells honour the account filter. Their click-through
detail fetched every stream the owner has, so narrowing to one account
showed "1 confirmed source / month, $10,000" above a popup listing four
sources adding to $14,050 - the cell and its own explanation disagreeing
on screen.
"""

from datetime import date

from app.services.finance.service import FinanceService
from tests.services._finance_factories import seed_account, seed_stream

TODAY = date(2026, 9, 3)


async def test_a_popup_lists_what_its_cell_counts(svc: FinanceService) -> None:
    mine = await seed_account(svc)
    theirs = await seed_account(svc, name="Other")
    for account, name, direction, cents in (
        (mine, "PAYROLL", "inflow", 1_000_000),
        (theirs, "SOMEWHERE ELSE", "inflow", 207_500),
        (mine, "RENT", "outflow", 120_000),
        (theirs, "THEIR CAR", "outflow", 90_000),
    ):
        await seed_stream(
            svc,
            name=name,
            direction=direction,
            expected_amount=cents,
            next_expected_date=date(2026, 9, 15),
            account_id=account.id,
        )

    summary = await svc.budget_summary(
        owner_user_id=1, today=TODAY, account_ids=[mine.id]
    )
    details = await svc.budget_stat_details(
        owner_user_id=1, today=TODAY, account_ids=[mine.id]
    )

    stats = summary.stats
    assert (stats.income_total, stats.income_count) == (1_000_000, 1)
    assert [(row.label, row.value) for row in details.income] == [
        ("PAYROLL", 1_000_000)
    ]
    assert (stats.fixed_total, stats.fixed_count) == (120_000, 1)
    assert [(row.label, abs(row.value)) for row in details.bills] == [("RENT", 120_000)]
