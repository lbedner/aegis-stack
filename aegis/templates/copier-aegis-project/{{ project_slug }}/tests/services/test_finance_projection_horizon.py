"""The projection stops where the horizon does.

Ask for one day and you should see one day. The budget lines are the part
that forgot: a month's remaining envelope is dated at month end, which is
usually outside a short window, and it was appended without asking whether
the horizon reached it. Picking "1d" on September 3rd showed September
30th's grocery budget.
"""

from datetime import date

import pytest

from app.services.finance.service import FinanceService
from tests.services._finance_factories import seed_account, seed_budget_line

TODAY = date(2026, 9, 3)


@pytest.mark.parametrize(
    ("days", "drawn"), [(1, []), (60, [date(2026, 9, 30), date(2026, 10, 31)])]
)
async def test_the_budget_draws_at_month_end_only_if_the_window_reaches_it(
    days: int, drawn: list[date], svc: FinanceService
) -> None:
    await seed_account(svc)
    category = await svc.get_or_create_category_from_hint("Food:Groceries")
    await seed_budget_line(svc, category.id, 100_000, 202609)

    result = await svc.project_balances(owner_user_id=1, days=days, today=TODAY)

    assert [point.date for point in result.points] == drawn
