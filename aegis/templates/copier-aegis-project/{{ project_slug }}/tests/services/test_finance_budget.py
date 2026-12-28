"""Tests for the Budget tab's service layer.

Covers ``get_or_create_budget`` idempotency, ``upsert_budget_line`` for both
target shapes, ``budget_summary``'s spend math (category and payee level,
plus the Fixed/Non-monthly recurring split), ``parse_budget_goal``'s
deterministic matching, and a concrete N+1 check on ``budget_summary``.
"""

from datetime import date, datetime
from typing import Any

import pytest
from sqlalchemy.exc import IntegrityError
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.finance.constants import PAUSE_INDEFINITE
from app.services.finance.domains.planning.budgets import plan_budget_trims
from app.services.finance.models import FinanceAccount, FinanceRecurringStream
from app.services.finance.schemas import BudgetLineResponse, GoalAsk
from app.services.finance.service import FinanceService
from tests._session import in_turn, statements
from tests.services._finance_factories import seed_account as _account
from tests.services._finance_factories import seed_bill, seed_budget_line
from tests.services._finance_factories import seed_category as _category
from tests.services._finance_factories import seed_txn as _txn

_MONTH = 202607
JULY_END = date(2026, 7, 31)
MID_AUGUST = date(2026, 8, 10)


def _trim_line(
    id: int, label: str, allocated_amount: int, spent_amount: int
) -> BudgetLineResponse:
    """A flexible line as the trim planner sees it (label = category name)."""
    return BudgetLineResponse(
        id=id,
        category_id=None,
        category_name=label,
        payee_key=None,
        payee_label=None,
        allocated_amount=allocated_amount,
        spent_amount=spent_amount,
        status="good",
    )


async def _limit(
    svc: FinanceService,
    category_id: int | None,
    cents: int,
    *,
    period: int | None = _MONTH,
    payee_key: str | None = None,
    payee_label: str | None = None,
) -> BudgetLineResponse:
    return await seed_budget_line(
        svc, category_id, cents, period, payee_key=payee_key, payee_label=payee_label
    )


async def _income(
    svc: FinanceService,
    account_id: int,
    name: str = "Paycheck",
    cents: int = 500_000,
    due: date = date(2026, 8, 15),
) -> FinanceRecurringStream:
    return await seed_bill(svc, account_id, name, cents, due, direction="inflow")


async def _paid(svc: FinanceService) -> int:
    """An account with $5,000 a month coming in."""
    account = await _account(svc)
    await _income(svc, account.id)
    return account.id


async def _goal(
    svc: FinanceService, name: str, target: int, monthly: int
) -> FinanceAccount:
    return await svc.create_virtual_goal(
        owner_user_id=1,
        name=name,
        target_amount=target,
        monthly_contribution=monthly,
    )


def _lines(summary: Any, *buckets: str) -> list[BudgetLineResponse]:
    """The lines of those buckets. Outside ``flexible`` a line's ``id`` IS
    its stream's: these are streams shown for context, not budget rows."""
    return [
        line
        for bucket in summary.buckets
        if bucket.name in buckets
        for line in bucket.lines
    ]


class TestGetOrCreateBudget:
    async def test_idempotent_across_periods(self, svc: FinanceService) -> None:
        first = await svc.get_or_create_budget(owner_user_id=1, period_month=_MONTH)
        second = await svc.get_or_create_budget(
            owner_user_id=1, period_month=_MONTH + 1
        )
        assert first.id == second.id
        assert first.name == "Monthly"
        assert first.period == "monthly"

    async def test_scoped_per_owner(self, svc: FinanceService) -> None:
        mine = await svc.get_or_create_budget(owner_user_id=1, period_month=_MONTH)
        theirs = await svc.get_or_create_budget(owner_user_id=2, period_month=_MONTH)
        assert mine.id != theirs.id


class TestBudgetLine:
    STARBUCKS = {"payee_key": "starbucks", "payee_label": "Starbucks"}

    async def test_category_target_create_and_replace(
        self, svc: FinanceService
    ) -> None:
        groceries = await svc.get_or_create_category_from_hint("Food:Groceries")

        created = await _limit(svc, groceries.id, 50_000)
        assert created.category_id == groceries.id
        assert created.allocated_amount == 50_000
        assert created.spent_amount == 0
        assert created.status == "good"

        replaced = await _limit(svc, groceries.id, 75_000)
        # Same line, not a duplicate.
        assert replaced.id == created.id
        assert replaced.allocated_amount == 75_000

    @in_turn
    async def test_payee_target_until_it_is_deleted(self, svc: FinanceService) -> None:
        line = await _limit(svc, None, 6_000, **self.STARBUCKS)
        assert line.category_id is None
        assert line.payee_key == "starbucks"
        assert line.payee_label == "Starbucks"
        other = await _limit(svc, None, 1_000, payee_key="dunkin")
        again = await _limit(svc, None, 7_000, **self.STARBUCKS)
        assert (again.id, other.id != line.id) == (line.id, True)

        gone = [
            await svc.delete_budget_line(line.id, owner_user_id=1) for _ in range(2)
        ]
        assert gone == [True, False]

    async def test_both_targets_rejected_by_db_check(self, svc: FinanceService) -> None:
        groceries = await svc.get_or_create_category_from_hint("Food:Groceries")
        with pytest.raises(IntegrityError):
            await _limit(svc, groceries.id, 1, **self.STARBUCKS)


class TestBudgetSummary:
    async def test_category_and_payee_spend_math(self, svc: FinanceService) -> None:
        checking = await _account(svc)
        groceries = await svc.get_or_create_category_from_hint("Food:Groceries")
        for cents, day in (
            (-6_000, date(2026, 7, 3)),
            (-6_000, date(2026, 7, 10)),
            # Outside the period - must not count.
            (-99_999, date(2026, 6, 15)),
        ):
            await _txn(svc, checking.id, cents, day, category_id=groceries.id)
        await _txn(svc, checking.id, -1_800, date(2026, 7, 5), name="Starbucks")
        await _limit(svc, groceries.id, 10_000)
        # The key must be the SAME normalized key ``budget_summary`` tallies
        # transactions under - a caller-chosen casing would silently miss.
        await _limit(svc, None, 2_000, payee_key="STARBUCKS", payee_label="Starbucks")

        summary = await svc.budget_summary(owner_user_id=1, period_month=_MONTH)

        assert summary.period_month == _MONTH
        spent = {
            line.category_id or line.payee_key: (line.spent_amount, line.status)
            for line in _lines(summary, "flexible")
        }
        assert spent == {
            groceries.id: (12_000, "critical"),  # 120% of 100
            "STARBUCKS": (1_800, "warn"),  # 90% of 20
        }

    async def test_recurring_streams_are_context_not_limits(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """Fixed/Non-monthly show detected commitments for CONTEXT - never
        a spend-vs-allocation "critical" the way Flexible lines do, even
        when this period's actual charge equals (or exceeds) the typical
        amount. A bill isn't over budget on itself."""
        checking = await _account(svc)
        rent = await seed_bill(svc, None, "Rent", 185_000, date(2026, 8, 1))
        txn = await _txn(svc, checking.id, -185_000, date(2026, 7, 1))
        txn.recurring_stream_id = rent.id
        await async_db_session.flush()

        summary = await svc.budget_summary(owner_user_id=1, period_month=_MONTH)

        [line] = _lines(summary, "fixed")
        assert line.allocated_amount == 185_000
        assert line.spent_amount == 185_000
        assert line.status != "critical"

    @pytest.mark.parametrize(
        ("charged", "status", "variance"), [(6_900, "warn", 800), (6_100, "good", 0)]
    )
    async def test_commitment_flags_when_it_moves_vs_last_month(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        charged: int,
        status: str,
        variance: int,
    ) -> None:
        checking = await _account(svc)
        stream = await seed_bill(svc, None, "Streaming Bundle", 6_100, date(2026, 8, 1))
        for cents, day in ((6_100, date(2026, 6, 15)), (charged, date(2026, 7, 15))):
            txn = await _txn(svc, checking.id, -cents, day)
            txn.recurring_stream_id = stream.id
        await async_db_session.flush()

        summary = await svc.budget_summary(owner_user_id=1, period_month=_MONTH)

        [line] = _lines(summary, "fixed")
        assert (line.status, line.variance_amount) == (status, variance)

    async def test_stats_block(self, svc: FinanceService) -> None:
        checking = await _account(svc)
        groceries = await svc.get_or_create_category_from_hint("Food:Groceries")
        await _txn(
            svc, checking.id, -12_000, date(2026, 7, 3), category_id=groceries.id
        )
        await _limit(svc, groceries.id, 10_000)
        await seed_bill(svc, None, "Rent", 185_000, date(2026, 8, 1))

        summary = await svc.budget_summary(owner_user_id=1, period_month=_MONTH)
        stats = summary.stats
        assert stats.flexible_spent == 12_000
        assert stats.flexible_allocated == 10_000
        assert stats.flexible_count == 1
        assert stats.over_budget_count == 1
        assert stats.over_budget_labels == [groceries.name]
        assert stats.on_track_count == 0
        assert stats.fixed_total == 185_000
        assert stats.fixed_count == 1

    async def test_no_n_plus_1_as_line_count_grows(self, svc: FinanceService) -> None:
        """Query count must not grow with the number of budget lines - the
        whole point of tallying spend in one fetch instead of per line."""
        categories = [
            await svc.get_or_create_category_from_hint(f"Test:Cat{i}")
            for i in range(10)
        ]
        # Warm up: create the budget row itself so both counted calls see
        # an already-existing budget (an idempotency INSERT would otherwise
        # only fire on whichever call happens to run first).
        await svc.budget_summary(owner_user_id=1, period_month=_MONTH)

        for cat in categories[:2]:
            await _limit(svc, cat.id, 1_000)
        # Second warm-up, same reason: the first read of a month with no
        # lines of its own seeds it from the last one that had them, and
        # that one-off copy would otherwise land inside the first count.
        await svc.budget_summary(owner_user_id=1, period_month=_MONTH)
        with statements() as count_at_two:
            await svc.budget_summary(owner_user_id=1, period_month=_MONTH)
        queries_at_two = len(count_at_two)

        for cat in categories[2:]:
            await _limit(svc, cat.id, 1_000)
        with statements() as count_at_ten:
            await svc.budget_summary(owner_user_id=1, period_month=_MONTH)
        queries_at_ten = len(count_at_ten)

        assert queries_at_ten == queries_at_two

    @pytest.mark.parametrize(
        ("narrowed", "income", "count", "spent"),
        [(True, 500_000, 1, 20_000), (False, 600_000, 2, 25_000)],
    )
    async def test_the_account_filter_narrows_income_and_spend(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        narrowed: bool,
        income: int,
        count: int,
        spent: int,
    ) -> None:
        """The same scope Overview/Projected/Bills & Income already respect.
        Without it the Budget tab's numbers include money from accounts the
        user explicitly excluded from the filter."""
        checking_id = await _paid(svc)
        savings = await _account(svc, "Savings")
        await _income(svc, savings.id, "Side income", 100_000)
        groceries = await _category(async_db_session, "Groceries")
        for account_id, cents in ((checking_id, -20_000), (savings.id, -5_000)):
            day = date(2026, 7, 5)
            await _txn(svc, account_id, cents, day, category_id=groceries.id)
        await _limit(svc, groceries.id, 100_000)

        summary = await svc.budget_summary(
            owner_user_id=1,
            period_month=_MONTH,
            account_ids=[checking_id] if narrowed else None,
        )

        assert summary.stats.income_total == income
        assert summary.stats.income_count == count
        assert [x.spent_amount for x in _lines(summary, "flexible")] == [spent]


class TestParseBudgetGoal:
    """The 90-day lookback reads an injected day, never the real clock:
    July purchases fell out of the window on the calendar, not the code."""

    async def _weekly(self, svc: FinanceService, cents: int, **kwargs: Any) -> None:
        checking = await _account(svc)
        for day in (1, 8, 15, 22):
            await _txn(svc, checking.id, -cents, date(2026, 7, day), **kwargs)

    async def test_matches_payee_with_default_fifty_percent(
        self, svc: FinanceService
    ) -> None:
        await self._weekly(svc, 600, name="Starbucks Store 123")

        result = await svc.parse_budget_goal(
            owner_user_id=1, today=JULY_END, text="I wanna cut back on Starbucks"
        )
        assert result.matched is True
        assert result.target_type == "payee"
        assert result.payee_label == "Starbucks Store 123"
        assert result.label == "Starbucks Store 123"
        assert result.fraction == 0.5
        # $24 over ~90 days -> ~$8/mo baseline, 50% default -> ~$4 limit.
        assert result.baseline_monthly == 800
        assert result.suggested_limit == 400

    async def test_explicit_percentage_in_text(self, svc: FinanceService) -> None:
        await self._weekly(svc, 1_000, name="Starbucks")

        result = await svc.parse_budget_goal(
            owner_user_id=1, today=JULY_END, text="cut Starbucks to 30%"
        )
        assert result.matched is True
        assert result.fraction == 0.30
        assert result.suggested_limit == round(result.baseline_monthly * 0.30)

    async def test_matches_category_when_no_payee_hits(
        self, svc: FinanceService
    ) -> None:
        groceries = await svc.get_or_create_category_from_hint("Food:Groceries")
        await self._weekly(svc, 4_000, category_id=groceries.id)

        result = await svc.parse_budget_goal(
            owner_user_id=1, today=JULY_END, text="I need to cut back on groceries"
        )
        assert result.matched is True
        assert result.target_type == "category"
        assert result.category_id == groceries.id


class TestTheMonthsVerdict:
    """The header's verdict: income minus bills minus budget minus goals,
    signed, and checkable by hand.

    "Am I going to come in negative this month" was answerable only by
    opening the Projected tab and reading the line. The numbers that decide
    it - confirmed income, confirmed bills, budget allocations, the active
    goals' need, all monthly-equivalent - now ride the summary the Budget
    tab already fetches, so every edit re-answers it on the spot.
    """

    @pytest.mark.parametrize(
        ("income", "bills", "goal", "fixed_total", "net"),
        [
            (500_000, {"monthly": 200_000}, 0, 200_000, 200_000),
            (300_000, {"monthly": 250_000}, 0, 250_000, -50_000),
            (500_000, {"monthly": 200_000}, 25_000, 200_000, 175_000),
            # The Bills cell is captioned "/ month", so a quarterly $300 bill
            # belongs there at $100: its face value is what it costs when it
            # lands. The cell summed face values once while the verdict
            # subtracted these, so the strip failed its own arithmetic.
            (
                500_000,
                {"monthly": 200_000, "quarterly": 30_000, "annually": 120_000},
                0,
                220_000,
                180_000,
            ),
        ],
    )
    async def test_the_cells_subtract_to_the_net(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        income: int,
        bills: dict[str, int],
        goal: int,
        fixed_total: int,
        net: int,
    ) -> None:
        account = await _account(svc)
        await _income(svc, account.id, "Paycheck", income)
        for every, cents in bills.items():
            due = date(2026, 8, 1)
            await seed_bill(svc, account.id, every, cents, due, frequency=every)
        groceries = await _category(async_db_session, "Groceries")
        await _limit(svc, groceries.id, 100_000, period=None)
        if goal:
            await _goal(svc, "Vacation", 300_000, goal)

        stats = (await svc.budget_summary(owner_user_id=1)).stats

        assert (stats.income_total, stats.income_count) == (income, 1)
        assert (stats.fixed_total, stats.fixed_count) == (fixed_total, len(bills))
        assert stats.flexible_allocated == 100_000
        assert stats.goals_total == goal
        assert stats.month_net == net

    async def test_unconfirmed_rhythms_count_for_nothing(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """Same commitment gate as the forecast and the rollup: a
        detector guess is not income you can spend."""
        account = await _account(svc)
        stream = await _income(svc, account.id, "Maybe refunds", 900_000)
        stream.is_user_confirmed = False
        stream.source = "derived"
        await async_db_session.flush()

        stats = (await svc.budget_summary(owner_user_id=1)).stats

        assert stats.income_total == 0
        assert stats.income_count == 0

    async def test_active_goals_subtract_from_the_month(
        self, svc: FinanceService
    ) -> None:
        await _paid(svc)
        await _goal(svc, "Vacation", 300_000, 25_000)
        await _goal(svc, "Roof", 1_200_000, 50_000)

        stats = (await svc.budget_summary(owner_user_id=1)).stats

        assert stats.goals_total == 75_000
        assert stats.goals_count == 2
        assert stats.month_net == 500_000 - 75_000

    async def test_paused_and_reached_goals_ask_nothing(
        self, svc: FinanceService
    ) -> None:
        await _paid(svc)
        paused = await _goal(svc, "Paused", 100_000, 10_000)
        await svc.set_goal_status(paused.id, "paused", owner_user_id=1)
        full = await _goal(svc, "Full", 50_000, 10_000)
        await svc.contribute_to_goal(
            full.id, amount=50_000, owner_user_id=1, when=date(2026, 8, 1)
        )

        stats = (await svc.budget_summary(owner_user_id=1)).stats

        assert stats.goals_total == 0
        assert stats.goals_count == 0
        assert stats.month_net == 500_000


class TestTrimPlan:
    """Deterministic cuts that close a negative month.

    The rules, stated once: a line's FLOOR is what it has already spent
    this period (a budget below money already gone is a lie, not a
    plan); cuts distribute proportionally to each line's slack above its
    floor; whatever slack cannot cover is reported as ``residual`` - the
    part of the gap that belongs to bills or income, not budgets. Pure
    function, so the future decision layer can call the same math.
    """

    @pytest.mark.parametrize(
        ("lines", "deficit", "suggested", "residual"),
        [
            # Slack 60k and 30k -> cuts 30k and 15k.
            (
                [
                    _trim_line(1, "Groceries", 100_000, 40_000),
                    _trim_line(2, "Fun", 40_000, 10_000),
                ],
                45_000,
                {1: 70_000, 2: 25_000},
                0,
            ),
            # Never below what is already spent.
            (
                [_trim_line(1, "Groceries", 100_000, 95_000)],
                50_000,
                {1: 95_000},
                45_000,
            ),
            # An exhausted line is left out.
            (
                [
                    _trim_line(1, "Overrun", 30_000, 30_000),
                    _trim_line(2, "Fun", 40_000, 0),
                ],
                10_000,
                {2: 30_000},
                0,
            ),
            # Spent past its limit, it has nothing to give, not less than that.
            (
                [
                    _trim_line(1, "Overrun", 30_000, 45_000),
                    _trim_line(2, "Fun", 40_000, 30_000),
                ],
                20_000,
                {2: 30_000},
                10_000,
            ),
            # A refund does not make room to cut below nothing.
            ([_trim_line(1, "Returns", 10_000, -5_000)], 20_000, {1: 0}, 10_000),
            ([_trim_line(1, "Spent", 10_000, 10_000)], 5_000, {}, 5_000),
            # To the last cent, of the gap and of the room.
            ([_trim_line(1, "A", 1, 0)], 1, {1: 0}, 0),
            ([_trim_line(i, "A", 1, 0) for i in (1, 2)], 1, {1: 0}, 0),
            # A positive month needs no plan.
            ([_trim_line(1, "A", 10_000, 0)], 0, {}, 0),
            # The odd cent is taken where the share was cut down the most:
            # 2.0, 1.2 and 0.8 are 2, 1 and 1.
            (
                [
                    _trim_line(i, f"L{i}", room, 0)
                    for i, room in ((1, 5), (2, 3), (3, 2))
                ],
                4,
                {1: 3, 2: 2, 3: 1},
                0,
            ),
            # Rounding never overshoots the floor.
            (
                [_trim_line(i, f"L{i}", 10_000, 3_333) for i in (1, 2, 3)],
                20_001,
                {1: 3_333, 2: 3_333, 3: 3_333},
                0,
            ),
        ],
    )
    def test_it_cuts_slack_and_reports_the_rest(
        self,
        lines: list[BudgetLineResponse],
        deficit: int,
        suggested: dict[int, int],
        residual: int,
    ) -> None:
        plan = plan_budget_trims(lines, deficit=deficit)

        assert {c.id: c.suggested_amount for c in plan.cuts} == suggested
        assert plan.residual == residual
        assert sum(c.cut for c in plan.cuts) == deficit - residual

    async def test_a_negative_month_ships_its_trim_plan(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """The package: stats say the month is negative, trims say which
        budgets to lower and to what - one payload, so the tab can offer
        the fix beside the verdict and a later AI layer reads the same
        structure."""
        account = await _account(svc)
        await _income(svc, account.id, "Paycheck", 200_000)
        await seed_bill(svc, account.id, "Rent", 150_000, date(2026, 8, 1))
        groceries = await _category(async_db_session, "Groceries")
        await _limit(svc, groceries.id, 100_000, period=None)

        summary = await svc.budget_summary(owner_user_id=1)

        assert summary.stats.month_net == -50_000
        [trim] = summary.trims
        assert (trim.suggested_amount, trim.cut) == (50_000, 50_000)


class TestGoalPauseTier:
    """GL-06: pause a goal before cutting a budget. Rows carry ``kind``;
    the budget floor/rounding math is untouched; residual stays honest."""

    LINES = [_trim_line(1, "Groceries", 100_000, 40_000)]
    GOALS = [
        GoalAsk(account_id=70, label="Funded", monthly_need=0),
        GoalAsk(account_id=71, label="Vacation", monthly_need=25_000),
        GoalAsk(account_id=72, label="Roof", monthly_need=50_000),
    ]

    @pytest.mark.parametrize("deficit", [40_000, 50_000])
    def test_a_small_gap_pauses_before_it_cuts(self, deficit: int) -> None:
        plan = plan_budget_trims(self.LINES, deficit=deficit, goals=self.GOALS)
        # Largest goal first: pausing Roof (+$500) covers the gap on its
        # own - no budget is touched.
        [pause] = plan.cuts
        assert (pause.kind, pause.label) == ("pause_goal", "Roof")
        assert pause.recovered == 50_000
        assert plan.residual == 0

    def test_goals_a_cent_short_leave_a_cent_to_cut(self) -> None:
        goals = [GoalAsk(account_id=i, label="G", monthly_need=1) for i in (70, 71)]

        plan = plan_budget_trims(self.LINES, deficit=3, goals=goals)

        assert [row.recovered or row.cut for row in plan.cuts] == [1, 1, 1]

    def test_a_large_gap_pauses_everything_then_cuts(self) -> None:
        plan = plan_budget_trims(self.LINES, deficit=100_000, goals=self.GOALS)
        kinds = [row.kind for row in plan.cuts]
        assert kinds == ["pause_goal", "pause_goal", "cut_budget"]
        cut = plan.cuts[-1]
        # 100k - 75k of pauses = 25k left; slack is 60k, floor untouched.
        assert cut.cut == 25_000
        assert cut.suggested_amount == 75_000
        assert plan.residual == 0

    def test_residual_stays_honest_past_all_tiers(self) -> None:
        plan = plan_budget_trims(self.LINES, deficit=200_000, goals=self.GOALS)
        # 75k paused + 60k slack = 135k coverable; the rest is bills/income.
        assert plan.residual == 65_000

    def test_no_goals_is_exactly_the_old_plan(self) -> None:
        with_arg = plan_budget_trims(self.LINES, deficit=45_000, goals=[])
        without = plan_budget_trims(self.LINES, deficit=45_000)
        assert with_arg == without
        assert [row.kind for row in with_arg.cuts] == ["cut_budget"]


class TestMonthOutlook:
    """The header equation computed per FUTURE month, bills at face value
    on their real cadence - so 'fine this month' and 'broke in October'
    can both be seen from the Budget page."""

    async def _base(self, svc: FinanceService) -> int:
        account_id = await _paid(svc)
        await seed_bill(svc, account_id, "Rent", 200_000, date(2026, 8, 1))
        return account_id

    async def _outlook(
        self, svc: FinanceService, months: int = 3, account_ids: list[int] | None = None
    ) -> list[Any]:
        return await svc.budget_month_outlook(
            owner_user_id=1, months=months, today=MID_AUGUST, account_ids=account_ids
        )

    async def test_an_annual_bill_lands_in_its_month_at_face_value(
        self, svc: FinanceService
    ) -> None:
        account_id = await self._base(svc)
        due = date(2026, 10, 12)
        await seed_bill(svc, account_id, "Geico", 250_000, due, frequency="annually")

        outlook = await self._outlook(svc, months=4)

        months = [entry.period_month for entry in outlook]
        assert months == [202608, 202609, 202610, 202611]
        september, october = outlook[1], outlook[2]
        assert september.bills_due == 200_000  # just rent
        assert october.bills_due == 450_000  # rent + the whole Geico
        assert september.month_net == 300_000
        assert october.month_net == 50_000

    async def test_muted_and_paused_stay_out(self, svc: FinanceService) -> None:
        account_id = await self._base(svc)
        eleanor = await seed_bill(svc, account_id, "Eleanor", 220_000, date(2026, 9, 1))
        await svc.pause_recurring(eleanor.id, until=PAUSE_INDEFINITE, owner_user_id=1)

        outlook = await self._outlook(svc)

        assert [entry.bills_due for entry in outlook[1:]] == [200_000] * 2

    async def test_goals_and_budgets_ask_every_month(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        await self._base(svc)
        groceries = await _category(async_db_session, "Groceries")
        # The month the outlook is asked about, not whichever month
        # the suite runs in: allocations are keyed by period.
        await _limit(svc, groceries.id, 100_000, period=202608)
        await _goal(svc, "Vacation", 300_000, 25_000)

        outlook = await self._outlook(svc)

        net = 500_000 - 200_000 - 100_000 - 25_000
        assert [(e.budgets, e.goals, e.month_net) for e in outlook[1:]] == [
            (100_000, 25_000, net)
        ] * 2

    async def test_the_outlook_honours_the_account_filter(
        self, svc: FinanceService
    ) -> None:
        """Same scoping rule as the header it pages: narrowed to one
        account, only that account's streams count.

        A bill typed in by hand belongs to no account, so narrowing to
        an account says nothing about it - the rule the forecast and
        AccountFilter.allows both follow. The outlook dropped them, which
        is why the same bill showed on the projection and vanished from
        the month strip."""
        checking_id = await self._base(svc)
        savings = await _account(svc, name="Savings")
        await _income(svc, savings.id, "Side income", 100_000, date(2026, 9, 10))
        await seed_bill(svc, None, "Property tax", 45_000, date(2026, 9, 5))

        everything = await self._outlook(svc)
        just_checking = await self._outlook(svc, account_ids=[checking_id])

        assert everything[1].income_due == 600_000
        assert just_checking[1].income_due == 500_000
        assert just_checking[1].bills_due == 200_000 + 45_000

    async def test_the_outlook_carries_the_running_balance(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """Rate without level lies: +$3,000/mo of net means nothing if the
        account holds $500 and a big bill lands first. Each month carries
        where cash STARTS and ENDS, compounding from today's real balance
        of the selected accounts."""
        account_id = await self._base(svc)
        account = await svc.get_account(account_id, owner_user_id=1)
        account.current_balance = 50_000  # $500 in the bank today
        account.balance_as_of = datetime(2026, 8, 10)
        await async_db_session.flush()

        first, second, _third = await self._outlook(svc)

        assert first.start_balance == 50_000
        assert first.end_balance == 50_000 + first.month_net
        assert second.start_balance == first.end_balance
        assert second.end_balance == second.start_balance + second.month_net

    async def test_an_overdue_bill_still_counts_this_month(
        self, svc: FinanceService
    ) -> None:
        """Money late is money owed. The outlook used to step straight
        past every missed occurrence, so a month reading $2,000 of bills
        quietly excluded the $1,000 sitting overdue in the bills table -
        the two pages disagreed about the same month."""
        account_id = await self._base(svc)
        july = date(2026, 7, 20)
        await seed_bill(svc, account_id, "Water", 9_000, july, frequency="once")
        await seed_bill(svc, account_id, "Internet", 8_000, date(2026, 8, 4))

        outlook = await self._outlook(svc)

        # Rent (Aug 1, missed) + Internet (Aug 4, missed) + the one-time
        # Water bill from July: all still owed, all in this month.
        assert outlook[0].bills_due == 200_000 + 8_000 + 9_000


async def _habit(
    svc: FinanceService, account_id: int, cents: int, day: int = 12, **kwargs: Any
) -> list[Any]:
    """The same charge in each of the three full months before August."""
    return [
        await _txn(svc, account_id, -cents, date(2026, month, day), **kwargs)
        for month in (5, 6, 7)
    ]


async def _rate(svc: FinanceService) -> int:
    return await svc.uncovered_spending_rate(owner_user_id=1, today=MID_AUGUST)


class TestStatDetails:
    """Per-row backup for the header cells: what the popup shows when a
    cell is clicked. Income and Bills mirror the cells' own math
    (commitment gate, monthly-equivalent factors) row for row; the
    everything-else rows are the run-rate bucket grouped by category, so
    the user can see WHICH spending no plan covers."""

    async def test_income_and_bills_rows_mirror_the_cells(
        self, svc: FinanceService
    ) -> None:
        account_id = await _paid(svc)
        september, january = date(2026, 9, 1), date(2027, 1, 1)
        await seed_bill(svc, account_id, "Mortgage", 220_000, september)
        await seed_bill(
            svc, account_id, "Car insurance", 120_000, january, frequency="annually"
        )
        muted = await seed_bill(svc, account_id, "Old gym", 5_000, september)
        await svc.mute_recurring(muted.id, owner_user_id=1)

        details = await svc.budget_stat_details(owner_user_id=1, today=MID_AUGUST)

        assert [(r.label, r.value) for r in details.income] == [("Paycheck", 500_000)]
        # Monthly-equivalent, biggest first; the annual bill names its
        # real cadence so $100/mo is not mistaken for the face value.
        bills = details.bills
        assert [(r.label, r.value) for r in bills] == [
            ("Mortgage", 220_000),
            ("Car insurance", 10_000),
        ]
        assert bills[1].frequency == "annually"
        assert bills[1].per_period_amount == 120_000
        # The popup's sum IS the cell's figure.
        summary = await svc.budget_summary(owner_user_id=1)
        assert sum(r.value for r in bills) == summary.stats.fixed_total

    async def test_everything_else_rows_group_the_bucket(
        self, svc: FinanceService
    ) -> None:
        account = await _account(svc)
        await _habit(svc, account.id, 30_000, name="Dentist")
        await _txn(svc, account.id, -9_000, date(2026, 7, 2), name="Cash")

        details = await svc.budget_stat_details(owner_user_id=1, today=MID_AUGUST)

        rows = details.everything_else
        assert [(r.label, r.value) for r in rows] == [("Uncategorized", 33_000)]
        assert rows[0].transaction_count == 4
        # The rows sum to the cell's rate, always.
        assert await _rate(svc) == 33_000
        assert details.window_start == date(2026, 5, 1)
        assert details.window_end == date(2026, 8, 1)


class TestEverythingElse:
    """The sixth term: observed spending no bill and no limit covers.

    The equation used to assume you only spend what's planned - ~40% of
    real spending was invisible, so every future month read '+' while
    the bank bled. The run-rate is the trailing 3 full months' average
    of uncovered spend, from the same register everything else reads.
    """

    async def test_reconcile_adjustments_are_not_spending(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """A reconciliation adjustment is bookkeeping (making the ledger
        agree with a statement), not money the user chose to spend - it
        must not inflate the observed run rate."""
        account = await _account(svc)
        await _habit(svc, account.id, 30_000, name="Real spending")
        adjustment = await _txn(
            svc, account.id, -53_115, date(2026, 7, 20), name="Adjustment"
        )
        adjustment.external_id_source = "reconcile"
        await async_db_session.flush()

        assert await _rate(svc) == 30_000

    async def test_billed_and_budgeted_spend_is_covered(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        account = await _account(svc)
        groceries = await _category(async_db_session, "Groceries")
        # The month the rate is asked about; None would budget
        # whichever month the suite happens to run in.
        await _limit(svc, groceries.id, 100_000, period=202608)
        rent = await seed_bill(svc, account.id, "Rent", 200_000, date(2026, 9, 1))
        await _habit(svc, account.id, 90_000, name="Wegmans", category_id=groceries.id)
        for billed in await _habit(svc, account.id, 200_000, day=1, name="Rent"):
            billed.recurring_stream_id = rent.id
        await _habit(svc, account.id, 30_000, name="Mystery")
        await async_db_session.flush()

        assert await _rate(svc) == 30_000

    async def test_the_equation_and_outlook_subtract_it(
        self, svc: FinanceService
    ) -> None:
        account_id = await _paid(svc)
        await _habit(svc, account_id, 60_000, name="Random")
        # Current-month spending must NOT ride the trailing window.
        await _txn(svc, account_id, -99_900, date(2026, 8, 5), name="This month")

        assert await _rate(svc) == 60_000
        summary = await svc.budget_summary(owner_user_id=1, today=MID_AUGUST)
        _august, september = await svc.budget_month_outlook(
            owner_user_id=1, months=2, today=MID_AUGUST
        )
        for month in (summary.stats, september):
            assert month.everything_else == 60_000
            assert month.month_net == 500_000 - 60_000


class TestCommitmentLines:
    async def test_each_carries_its_monthly_slice(self, svc: FinanceService) -> None:
        """The Fixed/Non-monthly lines are rendered under a "/mo" heading, so
        the number on each line has to BE a monthly number.

        The aggregate always did this (``commitment_rollup`` multiplies by the
        cadence factor) but the per-line field was the raw face value, so a
        six-month insurance premium read as if it were charged every month -
        and the card's total, being the sum of those lines, inherited it.
        """
        account = await _account(svc)
        due = date(2026, 9, 1)
        geico, garbage, rent = [
            await seed_bill(svc, account.id, every, cents, due, frequency=every)
            for every, cents in (
                ("semi_annually", 177_945),
                ("bimonthly", 12_622),
                ("monthly", 200_000),
            )
        ]

        summary = await svc.budget_summary(owner_user_id=1)

        slices = {
            line.id: line.allocated_amount
            for line in _lines(summary, "fixed", "non_monthly")
        }
        assert slices == {geico.id: 29_658, garbage.id: 6_311, rent.id: 200_000}
        # The card's header is the sum of its lines, and the header strip
        # uses the rollup. Two footings for one figure is what made the
        # Budget tab disagree with itself.
        assert sum(slices.values()) == summary.stats.fixed_total

    async def test_one_time_plans_get_their_own_group(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """A one-off stream is a deliberate entry - a dentist visit, a gift -
        not detector noise. It has no monthly slice: its factor is zero, so
        among the commitments it would render as "$0.00 /mo". Dropping it
        from the card entirely hid plans the user typed in on purpose. So:
        face value and a date, soonest first, and none of it leaks into the
        monthly commitment math."""
        account = await _account(svc)
        for name, amount, due in (
            ("Dentist", 230_000, date(2026, 9, 10)),
            ("Mimi", 100_000, date(2026, 9, 20)),
            ("School Clothes", 24_000, date(2026, 8, 30)),
        ):
            await seed_bill(svc, account.id, name, amount, due, frequency="once")
        due = date(2026, 9, 10)
        muted = await seed_bill(svc, account.id, "Muted", 1_000, due, frequency="once")
        muted.is_muted = True
        await async_db_session.flush()

        summary = await svc.budget_summary(owner_user_id=1)

        assert [
            (line.payee_label, line.allocated_amount, line.due_date)
            for line in _lines(summary, "one_time")
        ] == [
            ("School Clothes", 24_000, date(2026, 8, 30)),
            ("Dentist", 230_000, date(2026, 9, 10)),
            ("Mimi", 100_000, date(2026, 9, 20)),
        ]
        one_time = next(b for b in summary.buckets if b.name == "one_time")
        assert one_time.total_allocated == 354_000
        assert _lines(summary, "fixed", "non_monthly") == []
        assert summary.stats.fixed_total == 0


async def test_a_pause_boundary_reads_the_injected_clock(svc: FinanceService) -> None:
    """budget_summary was the one read API stuck on the real clock - which
    is exactly where the suite's time bombs lived: a pause that expires
    against the real date flips assertions on a calendar day, and tests
    could only dodge it with relative dates. The clock is a parameter
    now; this pins both sides of a pause boundary on fixed days."""
    account = await _account(svc)
    stream = await seed_bill(svc, account.id, "Rent", 200_000, date(2026, 8, 15))
    await svc.pause_recurring(stream.id, until=date(2026, 11, 1), owner_user_id=1)

    paused = await svc.budget_summary(owner_user_id=1, today=date(2026, 10, 31))
    resumed = await svc.budget_summary(owner_user_id=1, today=date(2026, 11, 1))

    assert paused.stats.fixed_total == 0
    assert resumed.stats.fixed_total == 200_000


# Asked in September, so the window the rate measures is June to August.
SEPTEMBER = date(2026, 9, 29)
REPAIR = (date(2026, 7, 25), 173_467)
STEADY = [(date(2026, 8, 4), 30_000), (date(2026, 7, 4), 30_000)]


class TestOneOffsDoNotBecomeARate:
    """Averaging the whole 3-month window asserts that all of it recurs:
    a single car repair then reads as a monthly habit for three months.

    A rate must be earned twice. History decides whether a habit exists
    at all (active in at least half the months of the category's record,
    12-month lookback); the window then sizes the rate, with each month
    capped at 3x the median month and the excess split off. Whatever
    fails either bar is still real money - it reports at face value as
    a one-off instead of being amortized.
    """

    async def _uncovered(
        self, svc: FinanceService, category: str, rows: list[tuple[date, int]]
    ) -> None:
        account = await _account(svc)
        cat = await _category(svc.db, category)
        for when, cents in rows:
            await _txn(svc, account.id, -cents, when, category_id=cat.id)

    @pytest.mark.parametrize(
        ("rows", "rate", "one_off"),
        [
            # Two steady months of a two-month-old category: the habit bar
            # judges a category against its OWN record, so a young category
            # amortizes without needing a year of history first.
            (STEADY, 20_000, 0),
            # One active month means a median of zero, so nothing survives
            # the cap into the rate - but dropping it from the rate must not
            # hide it: the whole amount moves to the one-off side intact.
            ([REPAIR], 0, 173_467),
            # The unit of evidence is the MONTH, not the transaction: three
            # charges on consecutive days are one active month.
            ([(date(2026, 7, day), 10_000) for day in (3, 4, 5)], 0, 30_000),
            # A checkup 11 months ago, then the root-canal saga inside the
            # window: 3 active months out of 11 is not a habit. Only the
            # window's spending is the card's population - the old checkup
            # is history, evidence but not a bill.
            (
                [
                    (date(2025, 10, 4), 15_000),
                    (date(2026, 6, 4), 21_000),
                    (date(2026, 7, 4), 187_000),
                    (date(2026, 8, 4), 11_626),
                ],
                0,
                219_626,
            ),
            # The span is the category's RECORD, not its recent filtered
            # activity: with a quiet year and two buys in the window it is
            # still sparse, even though the last twelve months' uncovered
            # rows all fall inside the window.
            ([(date(2025, 1, 15), 15_000), *STEADY], 0, 60_000),
            # Two months of evidence, so both got averaged into $590/mo. The
            # median month is $36.05, and the spike contributes at most 3x
            # that; the repair is a one-off.
            ([REPAIR, (date(2026, 8, 20), 3_605)], 4_807, 162_652),
            # The cap must only bite on outliers: three ordinary months stay
            # a plain average.
            (
                [
                    (date(2026, 8, 4), 30_000),
                    (date(2026, 7, 4), 33_000),
                    (date(2026, 6, 4), 27_000),
                ],
                30_000,
                0,
            ),
        ],
    )
    async def test_a_rate_is_earned(
        self,
        svc: FinanceService,
        rows: list[tuple[date, int]],
        rate: int,
        one_off: int,
    ) -> None:
        await self._uncovered(svc, "Home:Lawn & Garden", rows)

        stats = (await svc.budget_summary(owner_user_id=1, today=SEPTEMBER)).stats

        assert (stats.everything_else, stats.one_off_total) == (rate, one_off)

    async def test_another_owners_record_does_not_judge_yours(
        self, svc: FinanceService
    ) -> None:
        """Categories are shared: years of theirs would make a new habit of
        yours look sparse."""
        ours, theirs = await _account(svc), await _account(svc, owner_user_id=2)
        shared = await _category(svc.db, "Home:Lawn & Garden")
        shared.owner_user_id = None
        for when, cents in STEADY:
            await _txn(svc, ours.id, -cents, when, category_id=shared.id)
        years_ago = date(2020, 1, 15)
        await _txn(
            svc, theirs.id, -9_000, years_ago, category_id=shared.id, owner_user_id=2
        )

        stats = (await svc.budget_summary(owner_user_id=1, today=SEPTEMBER)).stats

        assert (stats.everything_else, stats.one_off_total) == (20_000, 0)

    async def test_the_breakdown_lists_one_offs_separately(
        self, svc: FinanceService
    ) -> None:
        """The popup renders only the rate rows, so those must sum to
        the cell they explain - and the one-offs must stay classified
        separately in the payload, because that split is exactly what
        keeps the rate honest."""
        await self._uncovered(svc, "Home:Lawn & Garden", STEADY)
        await self._uncovered(svc, "Auto & Transport:Service", [REPAIR])

        details = await svc.budget_stat_details(owner_user_id=1, today=SEPTEMBER)
        stats = (await svc.budget_summary(owner_user_id=1, today=SEPTEMBER)).stats

        assert sum(r.value for r in details.everything_else) == stats.everything_else
        assert {r.label: r.value for r in details.one_offs} == {
            "Auto & Transport:Service": 173_467
        }
