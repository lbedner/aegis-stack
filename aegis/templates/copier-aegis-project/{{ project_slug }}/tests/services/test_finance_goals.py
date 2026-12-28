"""GL-01: the ``'goal'`` account type and the goal-metadata contract.

A goal is an account wearing goal metadata - no goal tables. Virtual
goals are hidden manual accounts (net worth and listings already exclude
hidden accounts; the exclusion is regression-pinned here because the
whole design leans on it). Targets live in ``metadata_`` behind the
typed accessors in ``app/services/finance/goals.py`` - the service layer
owns the shape, SQL never reads it.
"""

from datetime import date, timedelta
from typing import Any

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.finance.domains.planning.allocation import (
    MonthlyFigures,
    allocate_month,
    goal_shortfall,
    month_figures,
    resolve_target,
    resolved_meta,
)
from app.services.finance.domains.planning.goals import (
    GOAL_ACCOUNT_TYPE,
    GoalMeta,
    clear_goal_metadata,
    goal_eta,
    goal_metadata,
    goal_monthly_need,
    goal_progress,
    set_goal_metadata,
)
from app.services.finance.models import (
    FinanceAccount,
    FinanceBalanceSnapshot,
    FinanceTransfer,
)
from app.services.finance.service import FinanceService
from tests._services import Finds
from tests._session import in_turn
from tests.services._finance_factories import seed_account as _account
from tests.services._finance_factories import seed_budget_line, seed_stream
from tests.services._finance_factories import seed_txn as _txn

TODAY = date(2026, 8, 10)
NEXT_JUNE = date(2027, 6, 1)
# The two rules a goal can carry instead of an amount.
TENTH_OF_INCOME: dict[str, Any] = {
    "contribution_kind": "percent_income",
    "contribution_bps": 1_000,
}
SIX_MONTHS: dict[str, Any] = {"target_rule": "months_of_expenses", "target_factor": 6}
SWEEP: dict[str, Any] = {"contribution_kind": "surplus"}


async def _goal(
    svc: FinanceService, name: str = "Vacation", target: int = 300_000, **kwargs: Any
) -> FinanceAccount:
    return await svc.create_virtual_goal(
        owner_user_id=1, name=name, target_amount=target, **kwargs
    )


async def _linked(svc: FinanceService, monthly: int | None = None) -> FinanceAccount:
    """A real savings account wearing a goal."""
    savings = await _account(svc, "CHASE SAVINGS", "savings", current_balance=65_900)
    await svc.flag_account_as_goal(
        savings.id,
        owner_user_id=1,
        target_amount=1_200_000,
        monthly_contribution=monthly,
    )
    return savings


async def _saved(svc: FinanceService, account: FinanceAccount) -> FinanceAccount:
    """The account as it is stored now."""
    stored = await svc.get_account(account.id, owner_user_id=1)
    assert stored is not None
    return stored


class TestMetadataContract:
    @pytest.mark.parametrize(
        "facts",
        [
            {"target_date": NEXT_JUNE, "monthly_contribution": 25_000},
            {**TENTH_OF_INCOME, "priority": 2},
            {**SIX_MONTHS, "target_scope": [45, 46]},
        ],
    )
    def test_round_trip(self, facts: dict[str, Any]) -> None:
        written = set_goal_metadata(None, target_amount=300_000, **facts)

        assert goal_metadata(written) == GoalMeta(target_amount=300_000, **facts)

    def test_stored_shape_is_json_native(self) -> None:
        """The stored form is the storage contract: plain JSON keys and
        values, no model objects leaking into ``metadata_``."""
        written = set_goal_metadata(
            None,
            target_amount=300_000,
            target_date=NEXT_JUNE,
            monthly_contribution=25_000,
        )
        assert written == {
            "goal_target_amount": 300_000,
            "goal_status": "active",
            "goal_target_date": "2027-06-01",
            "goal_monthly_contribution": 25_000,
            "goal_contribution_kind": "fixed",
            "goal_contribution_bps": None,
            "goal_priority": 100,
            "goal_target_rule": "fixed",
            "goal_target_factor": None,
            "goal_target_scope": [],
        }

    def test_an_old_goal_reads_with_the_defaults(self) -> None:
        meta = goal_metadata({"goal_target_amount": 100_000})

        assert meta is not None
        assert meta.model_dump(exclude={"target_amount"}) == {
            "status": "active",
            "target_date": None,
            "monthly_contribution": None,
            "contribution_kind": "fixed",
            "contribution_bps": None,
            "priority": 100,
            "target_rule": "fixed",
            "target_factor": None,
            "target_scope": [],
        }

    @pytest.mark.parametrize("stored", [None, {}, {"pause_note": "x"}])
    def test_no_goal_metadata_reads_as_none(
        self, stored: dict[str, Any] | None
    ) -> None:
        assert goal_metadata(stored) is None

    @pytest.mark.parametrize(
        ("facts", "refusal"),
        [
            ({"status": "dreaming"}, "goal status"),
            ({"target_amount": 0}, "positive cents"),
            ({"target_amount": -5}, "positive cents"),
            ({"monthly_contribution": -1}, "cannot be negative"),
            ({"contribution_kind": "vibes"}, "contribution kind"),
            ({**TENTH_OF_INCOME, "contribution_bps": 0}, "basis points"),
            ({**TENTH_OF_INCOME, "contribution_bps": 10_001}, "basis points"),
            ({"target_rule": "months_of_expenses"}, "months_of_expenses needs"),
            ({**SIX_MONTHS, "target_factor": 0}, "months_of_expenses needs"),
            ({**SIX_MONTHS, "target_rule": "vibes"}, "target rule"),
            ({"target_factor": 6}, "no factor or scope"),
            ({"target_scope": [45]}, "no factor or scope"),
        ],
    )
    def test_a_bad_fact_is_refused(self, facts: dict[str, Any], refusal: str) -> None:
        with pytest.raises(ValueError, match=refusal):
            set_goal_metadata(None, **{"target_amount": 1_000_000, **facts})

    @pytest.mark.parametrize(
        "corrupt", [{"goal_status": "vibing"}, {"goal_target_rule": "nonsense"}]
    )
    def test_a_corrupt_stored_one_raises_not_swallows(
        self, corrupt: dict[str, str]
    ) -> None:
        with pytest.raises(ValueError):
            goal_metadata({"goal_target_amount": 100_000, **corrupt})

    def test_neighbours_survive_and_clear_strips_only_goal_keys(self) -> None:
        neighbour = {"reconciled_through": "2026-08-01"}

        written = set_goal_metadata(neighbour, target_amount=100_000)

        assert written["reconciled_through"] == "2026-08-01"
        assert goal_metadata(written) is not None
        assert clear_goal_metadata(written) == neighbour


class TestPureMath:
    """GL-02's derived trio - pure, structured, the analyst's future
    material (it must never do this math itself)."""

    @pytest.mark.parametrize(
        ("balance", "target", "progress"),
        [
            (120_000, 300_000, 0.4),
            (350_000, 300_000, 1.0),
            (-500, 300_000, 0.0),
            # A target worked out from no bills at all.
            (120_000, 0, 0.0),
        ],
    )
    def test_progress_is_a_fraction_clamped_at_one(
        self, balance: int, target: int, progress: float
    ) -> None:
        assert goal_progress(balance=balance, target=target) == progress

    @pytest.mark.parametrize(
        ("facts", "balance", "need"),
        [
            # $3,000 target, $1,200 saved, due in 6 months -> $300/mo.
            ({"target_date": date(2027, 2, 10)}, 120_000, 30_000),
            # Due this month wants the rest now.
            ({"target_date": date(2026, 8, 20)}, 250_000, 50_000),
            ({"target_date": date(2026, 6, 20)}, 250_000, 50_000),
            # Seven months of 42,857 would leave it a cent short.
            ({"target_date": date(2027, 3, 10)}, 0, 42_858),
            # Without a date it is the declared rate.
            ({"monthly_contribution": 25_000}, 0, 25_000),
            ({}, 0, 0),
            ({"status": "reached"}, 0, 0),
            ({"status": "paused", "monthly_contribution": 5_000}, 0, 0),
            ({"target_date": date(2027, 1, 1)}, 350_000, 0),
            ({"target_date": date(2027, 1, 1)}, 299_999, 1),
        ],
    )
    def test_monthly_need(self, facts: dict[str, Any], balance: int, need: int) -> None:
        meta = GoalMeta(target_amount=300_000, **facts)

        assert goal_monthly_need(meta, balance=balance, today=TODAY) == need

    @pytest.mark.parametrize(
        ("balance", "rate", "eta"),
        [
            # $1,800 to go at $300/mo -> six months out.
            (120_000, 30_000, date(2027, 2, 10)),
            # Three months do not get there: the fourth does.
            (0, 90_000, date(2026, 12, 10)),
            (299_999, 90_000, date(2026, 9, 10)),
            (300_000, 0, TODAY),
            (0, 0, None),
            (0, None, None),
        ],
    )
    def test_eta_at_a_rate(
        self, balance: int, rate: int | None, eta: date | None
    ) -> None:
        assert (
            goal_eta(balance=balance, target=300_000, monthly_rate=rate, today=TODAY)
            == eta
        )


@pytest.mark.parametrize(
    ("balances", "facts", "rate"),
    [
        # $280 in two weeks is $600 a month.
        ({14: 100_000, 0: 128_000}, {}, 60_000),
        ({14: 100_000, 7: 900_000, 0: 128_000}, {}, 60_000),
        # What was declared is the rate, whatever the balance did.
        ({14: 100_000, 0: 128_000}, {"monthly_contribution": 25_000}, 25_000),
        # Not enough history to tell.
        ({13: 100_000, 0: 128_000}, {}, None),
        ({0: 128_000}, {}, None),
        ({}, {}, None),
        # A goal that is not growing never lands.
        ({14: 100_000, 0: 100_000}, {}, None),
        ({14: 128_000, 0: 100_000}, {}, None),
        # A balance from long ago is no pace.
        ({200: 0, 30: 100_000, 0: 130_000}, {}, 30_000),
    ],
)
async def test_the_pace_of_a_goal_is_what_was_declared_or_how_it_grew(
    balances: dict[int, int],
    facts: dict[str, Any],
    rate: int | None,
    svc: FinanceService,
) -> None:
    goal = await _goal(svc, **facts)
    svc.db.add_all(
        FinanceBalanceSnapshot(
            account_id=goal.id, balance_date=TODAY - timedelta(days=ago), balance=cents
        )
        for ago, cents in balances.items()
    )
    await svc.db.flush()

    assert await svc.goal_rate(goal, today=TODAY) == rate


class TestMyGoals(Finds):
    async def put(self, db: AsyncSession, place: Any) -> FinanceAccount:
        return await FinanceService(db).create_virtual_goal(
            owner_user_id=place, name="Vacation", target_amount=300_000
        )

    async def find(self, db: AsyncSession, place: Any, row: Any) -> list[Any]:
        goals = await FinanceService(db).list_goals(owner_user_id=place)
        return [goal.id for goal in goals]


class TestGoalService:
    async def test_create_virtual_goal(self, svc: FinanceService) -> None:
        account = await _goal(svc, target_date=NEXT_JUNE)

        assert account.account_type == GOAL_ACCOUNT_TYPE
        assert account.is_hidden is True
        assert account.is_manual is True
        assert goal_metadata(account.metadata_) == GoalMeta(
            target_amount=300_000, target_date=NEXT_JUNE
        )

    async def test_contribute_moves_the_balance(self, svc: FinanceService) -> None:
        account = await _goal(svc)
        for amount, when in ((25_000, date(2026, 8, 1)), (10_000, date(2026, 9, 1))):
            await svc.contribute_to_goal(
                account.id, amount=amount, owner_user_id=1, when=when
            )

        assert (await _saved(svc, account)).current_balance == 35_000

    async def test_contribute_to_a_linked_goal_is_refused(
        self, svc: FinanceService
    ) -> None:
        """A linked goal's contributions are its real transfers - a manual
        top-up would double-count against the account's own register."""
        savings = await _linked(svc)
        with pytest.raises(ValueError, match="Linked goals"):
            await svc.contribute_to_goal(savings.id, amount=10_000, owner_user_id=1)

    async def test_flag_and_unflag_leave_the_account_intact(
        self, svc: FinanceService
    ) -> None:
        savings = await _linked(svc)
        flagged = await _saved(svc, savings)
        assert goal_metadata(flagged.metadata_) is not None
        assert flagged.is_hidden is False  # linked goals stay visible

        await svc.unflag_goal(savings.id, owner_user_id=1)

        unflagged = await _saved(svc, savings)
        assert goal_metadata(unflagged.metadata_) is None
        assert unflagged.current_balance == 65_900  # untouched

    @pytest.mark.parametrize("rule", [{}, TENTH_OF_INCOME, SIX_MONTHS])
    async def test_a_change_of_status_keeps_the_rule(
        self, svc: FinanceService, rule: dict[str, Any]
    ) -> None:
        """set_goal_status rebuilds the metadata; it must not flatten a
        percent rule back to fixed, or a derived target back to the cents
        it last resolved to."""
        account = await _goal(svc, **rule)

        for status in ("paused", "active"):
            await svc.set_goal_status(account.id, status, owner_user_id=1)

            stored = goal_metadata((await _saved(svc, account)).metadata_)
            assert stored == GoalMeta(target_amount=300_000, status=status, **rule)

    async def test_an_unknown_status_is_refused(self, svc: FinanceService) -> None:
        account = await _goal(svc)
        with pytest.raises(ValueError, match="goal status"):
            await svc.set_goal_status(account.id, "vibing", owner_user_id=1)


class TestGoalsInTheProjection:
    """GL-05: active goals emit monthly outflows in project_balances -
    committing to a dream visibly costs the chart. Paused emits nothing,
    and a linked goal's synthetic outflow yields for any month a real
    transfer already booked (or commit+transfer double-drops the line)."""

    async def _projected(self, svc: FinanceService) -> Any:
        return await svc.project_balances(owner_user_id=1, days=90, today=TODAY)

    async def test_a_virtual_goal_drains_the_walk_monthly(
        self, svc: FinanceService
    ) -> None:
        await _account(svc, current_balance=1_000_000)
        await _goal(svc, monthly_contribution=25_000)

        projection = await self._projected(svc)

        drained = [p.amount for p in projection.points if p.name == "Vacation"]
        assert drained == [-25_000] * 3  # Sep 1, Oct 1, Nov 1
        assert projection.points[-1].balance <= 1_000_000 - 3 * 25_000

    async def test_a_paused_goal_emits_nothing(self, svc: FinanceService) -> None:
        await _account(svc, current_balance=1_000_000)
        goal = await _goal(svc, monthly_contribution=25_000)
        await svc.set_goal_status(goal.id, "paused", owner_user_id=1)

        projection = await self._projected(svc)

        assert "Vacation" not in {p.name for p in projection.points}

    async def test_a_linked_goals_month_yields_to_a_real_transfer(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        cash = await _account(svc, current_balance=1_000_000)
        savings = await _linked(svc, monthly=30_000)
        # A real transfer into the goal account, booked in September.
        for account, cents in ((cash, -30_000), (savings, 30_000)):
            leg = await _txn(svc, account.id, cents, date(2026, 9, 3), name="Savings")
            leg.is_transfer = True
        await async_db_session.flush()

        projection = await self._projected(svc)

        months = {p.date.month for p in projection.points if p.name == "CHASE SAVINGS"}
        assert 9 not in months  # September yielded to the real transfer
        assert {10, 11} <= months


class TestAutoContribute:
    """GL-10: the monthly auto-contribute job books each toggled-on
    virtual goal's declared amount as a 'goal_auto' valuation on the 1st.
    The plan books it; you must actively pause to not save. Idempotent
    per month; paused/linked/toggle-off goals are skipped."""

    @in_turn
    async def test_books_once_a_month(self, svc: FinanceService) -> None:
        goal = await _goal(svc, monthly_contribution=25_000)
        await svc.set_goal_auto_contribute(goal.id, True, owner_user_id=1)

        booked = [
            await svc.auto_contribute_goals(owner_user_id=1, today=day)
            # The second is a rerun mid-month.
            for day in (date(2026, 9, 1), date(2026, 9, 15), date(2026, 10, 1))
        ]

        assert booked == [1, 0, 1]
        assert (await _saved(svc, goal)).current_balance == 50_000

    async def test_paused_toggle_off_and_linked_are_skipped(
        self, svc: FinanceService
    ) -> None:
        # Toggle off (the default): never booked.
        await _goal(svc, "Quiet", 100_000, monthly_contribution=10_000)
        # Toggled on but paused: skipped.
        paused = await _goal(svc, "Paused", 100_000, monthly_contribution=10_000)
        await svc.set_goal_auto_contribute(paused.id, True, owner_user_id=1)
        await svc.set_goal_status(paused.id, "paused", owner_user_id=1)
        # Linked: reality books it, never the job.
        await _linked(svc, monthly=30_000)

        booked = await svc.auto_contribute_goals(
            owner_user_id=1, today=date(2026, 9, 1)
        )
        assert booked == 0


ROOMY = MonthlyFigures(income_total=820_000, committed=0)
TIGHT = MonthlyFigures(income_total=820_000, committed=700_000)
UNDERWATER = MonthlyFigures(income_total=1_405_028, committed=1_837_056)


def _spending(run_rate: int) -> MonthlyFigures:
    """A book whose whole run rate sits on one account."""
    return MonthlyFigures(
        income_total=820_000,
        committed=run_rate,
        expense_base_by_account={1: run_rate},
    )


class TestAllocationEngine:
    """The pure allocation engine: contribution rules evaluated in
    priority order against the month's code-owned figures. Modes are
    goal-set templates on top of exactly this."""

    @pytest.mark.parametrize(
        ("figures", "goals", "asks"),
        [
            # 10% of $8,200, and of nothing.
            (ROOMY, {"Retire": (TENTH_OF_INCOME, 0)}, {"Retire": 82_000}),
            (
                MonthlyFigures(income_total=0, committed=0),
                {"Retire": (TENTH_OF_INCOME, 0)},
                {"Retire": 0},
            ),
            # One $500 fixed goal above the sweep, so the sweep gets the
            # remaining $700, not $1,200.
            (
                TIGHT,
                {
                    "Starter": ({"monthly_contribution": 50_000, "priority": 1}, 0),
                    "Snowball": ({**SWEEP, "priority": 2}, 0),
                },
                {"Starter": 50_000, "Snowball": 70_000},
            ),
            # Committed already exceeds income, so it asks nothing.
            (UNDERWATER, {"Snowball": (SWEEP, 0)}, {"Snowball": 0}),
            # Priority 1 takes up to its remaining target ($600), priority 2
            # gets the rest ($400): order comes from priority, not the list.
            (
                MonthlyFigures(income_total=500_000, committed=400_000),
                {
                    "Fund": ({**SWEEP, "priority": 2}, 0),
                    "Debt": ({**SWEEP, "priority": 1, "target_amount": 60_000}, 0),
                },
                {"Debt": 60_000, "Fund": 40_000},
            ),
            # Every ask caps at what remains to the target.
            (
                ROOMY,
                {"Nearly": ({"monthly_contribution": 50_000}, 980_000)},
                {"Nearly": 20_000},
            ),
            (
                ROOMY,
                {
                    "Paused": ({**SWEEP, "status": "paused"}, 0),
                    "Full": ({"monthly_contribution": 50_000}, 1_000_000),
                },
                {"Paused": 0, "Full": 0},
            ),
            # The RESOLVED target: a fund whose stored cents say it is full
            # still asks when expenses have grown.
            (
                _spending(300_000),
                {"Fund": ({**SIX_MONTHS, "monthly_contribution": 50_000}, 1_000_000)},
                {"Fund": 50_000},
            ),
            # A shortfall must not become a clamp: a goal that says $1,405
            # books $1,405, and the deficit is the thing worth seeing.
            (
                UNDERWATER,
                {"Fund": ({"monthly_contribution": 140_500}, 0)},
                {"Fund": 140_500},
            ),
            # Due in five months, as of the day asked about.
            (
                ROOMY,
                {"Trip": ({"target_date": date(2027, 1, 10)}, 0)},
                {"Trip": 200_000},
            ),
        ],
    )
    def test_what_each_goal_asks_of_the_month(
        self,
        figures: MonthlyFigures,
        goals: dict[str, tuple[dict[str, Any], int]],
        asks: dict[str, int],
    ) -> None:
        entries = [
            (name, GoalMeta(**{"target_amount": 1_000_000, **facts}), balance)
            for name, (facts, balance) in goals.items()
        ]

        assert allocate_month(figures, entries, today=TODAY) == asks

    @pytest.mark.parametrize(
        ("figures", "asks", "short"),
        [
            (TIGHT, {"Fund": 100_000}, 0),
            # $1,200 of room, $2,605 of asks -> $1,405 short.
            (TIGHT, {"Emergency": 60_500, "Retire": 200_000}, 140_500),
            # No room at all: every cent a goal asks is borrowed.
            (UNDERWATER, {"Emergency": 140_500}, 140_500),
            # A sweep takes all the room there is, and can never be short.
            (
                TIGHT,
                allocate_month(
                    TIGHT, [("Sweep", GoalMeta(target_amount=10_000_000, **SWEEP), 0)]
                ),
                0,
            ),
        ],
    )
    def test_the_shortfall_is_what_the_month_cannot_cover(
        self, figures: MonthlyFigures, asks: dict[str, int], short: int
    ) -> None:
        """#961: fixed and percent goals ask whether or not the month has
        room, so a plan can go red silently. The engine keeps its arithmetic;
        the shortfall is a fact ABOUT the result, surfaced, never clamped."""
        assert goal_shortfall(figures, asks) == short


class TestConsumersReadTheEngine:
    """GL-14: month_net, the projection, and auto-contribute all charge
    the EVALUATED allocation, not the raw declared amount."""

    async def _retire(self, svc: FinanceService) -> FinanceAccount:
        """$8,200 a month coming in, and a goal that asks a tenth of it."""
        account = await _account(svc, current_balance=1_000_000)
        await seed_stream(
            svc,
            name="Paycheck",
            direction="inflow",
            expected_amount=820_000,
            next_expected_date=date(2026, 8, 15),
            account_id=account.id,
        )
        return await _goal(svc, "Retire", 10_000_000, **TENTH_OF_INCOME)

    async def test_a_percent_goal_moves_the_month_by_its_evaluation(
        self, svc: FinanceService
    ) -> None:
        goal = await self._retire(svc)
        stats = (await svc.budget_summary(owner_user_id=1)).stats
        assert stats.goals_total == 82_000
        assert stats.month_net == 820_000 - 82_000

        allocations = await svc.goal_allocations(owner_user_id=1, today=TODAY)
        assert allocations[goal.id] == 82_000

    async def test_the_projection_charges_the_evaluation(
        self, svc: FinanceService
    ) -> None:
        await self._retire(svc)
        projection = await svc.project_balances(owner_user_id=1, days=60, today=TODAY)
        charged = {p.amount for p in projection.points if p.name == "Retire"}
        assert charged == {-82_000}

    async def test_auto_contribute_books_the_evaluation(
        self, svc: FinanceService
    ) -> None:
        goal = await self._retire(svc)
        await svc.set_goal_auto_contribute(goal.id, True, owner_user_id=1)
        booked = await svc.auto_contribute_goals(
            owner_user_id=1, today=date(2026, 9, 1)
        )
        assert booked == 1
        assert (await _saved(svc, goal)).current_balance == 82_000


class TestDerivedTargets:
    """GL-16: a target expressed as N months of expenses, resolved from
    the month's committed figure every time it is read. The stored cents
    are a last-resolved fallback, never the authority.

    And which accounts it is measured on: a second checking account's bills
    are not this household's run rate, and a card payment is not an expense
    - the swipes it settles already are."""

    HOUSEHOLD = MonthlyFigures(
        income_total=1_000_000,
        committed=1_780_862,
        expense_base_by_account={45: 1_095_700, 46: 0, 44: 49_301},
        budget_allocated=289_439,
    )

    @pytest.mark.parametrize(
        ("facts", "figures", "target"),
        [
            # $3,000/month of bills, six months of it. It moves when they do.
            (SIX_MONTHS, _spending(300_000), 1_800_000),
            (SIX_MONTHS, _spending(420_000), 2_520_000),
            ({}, _spending(999_999), 1_000_000),
            # A brand-new book with no bills and no budgets must not render a
            # $0 target: the last resolved value stands until a figure exists.
            (SIX_MONTHS, MonthlyFigures(income_total=0, committed=0), 1_000_000),
            # The run rate excludes payment streams upstream, so a book whose
            # only outflow is a card autopay has nothing to size against.
            (SIX_MONTHS, TIGHT, 1_000_000),
            # Narrowing the scope lowers the target.
            ({**SIX_MONTHS, "target_factor": 3}, HOUSEHOLD, 4_303_320),
            (
                {**SIX_MONTHS, "target_factor": 3, "target_scope": [45]},
                HOUSEHOLD,
                4_155_417,
            ),
        ],
    )
    def test_the_target_resolves_against_the_figures(
        self, facts: dict[str, Any], figures: MonthlyFigures, target: int
    ) -> None:
        meta = GoalMeta(target_amount=1_000_000, **facts)

        assert resolve_target(meta, figures) == target

    def test_resolved_meta_swaps_the_target_and_keeps_the_rest(self) -> None:
        facts = {**SIX_MONTHS, **SWEEP, "priority": 3}
        fund = GoalMeta(target_amount=1_000_000, **facts)

        resolved = resolved_meta(fund, _spending(300_000))

        assert resolved == GoalMeta(target_amount=1_800_000, **facts)
        assert fund.target_amount == 1_000_000  # the input is frozen, not mutated

    @pytest.mark.parametrize(
        ("scope", "unattached", "expenses"),
        [
            # 10,957.00 + 0 + 493.01 of bills, plus the budget lines.
            ((), 0, 1_434_440),
            # Chase alone, still carrying the household's budget lines.
            ((45,), 0, 1_385_139),
            # A scope naming nothing known is budget lines only.
            ((999,), 0, 289_439),
            # Bills with no account cannot answer a question about one, but
            # leaving them out of the unscoped figure would understate it.
            ((), 100_000, 1_534_440),
            ((45,), 100_000, 1_385_139),
        ],
    )
    def test_expenses_for_a_scope(
        self, scope: tuple[int, ...], unattached: int, expenses: int
    ) -> None:
        figures = self.HOUSEHOLD.model_copy(
            update={"expense_base_unattached": unattached}
        )

        assert figures.expenses_for(scope) == expenses


class TestTheMeasuredRunRate:
    """The denominator measured instead of declared: what actually left
    the account, transfers and card payments excluded by construction."""

    async def _figures(self, db: AsyncSession) -> MonthlyFigures:
        await db.commit()
        return await month_figures(db, owner_user_id=1, today=date(2026, 8, 20))

    async def _pays(
        self,
        svc: FinanceService,
        cash: FinanceAccount,
        liability: FinanceAccount,
        cents: int,
        *,
        months: tuple[int, ...] = (8,),
    ) -> None:
        """A payment from cash into a liability each month, wearing a
        recurring stream - the shape ``payment_stream_ids`` recognises. Only
        the FIRST month was matched into a confirmed transfer."""
        stream = await seed_stream(
            svc,
            name=liability.name,
            expected_amount=cents,
            next_expected_date=date(2026, 8, 5),
            account_id=cash.id,
        )
        for month in months:
            day = date(2026, month, 5)
            left = await _txn(svc, cash.id, -cents, day, name=liability.name)
            left.recurring_stream_id = stream.id
            arrived = await _txn(svc, liability.id, cents, day, name="Payment received")
            if month == months[0]:
                svc.db.add(
                    FinanceTransfer(
                        owner_user_id=1,
                        from_account_id=cash.id,
                        to_account_id=liability.id,
                        from_transaction_id=left.id,
                        to_transaction_id=arrived.id,
                        amount=cents,
                        currency="usd",
                        transfer_date=day,
                        match_method="auto_amount_date",
                        confidence=90,
                        status="confirmed",
                    )
                )
                # The cash leg wears the flag, the way matching leaves it.
                left.is_transfer = True
        await svc.db.flush()

    @pytest.mark.parametrize(
        ("cents", "is_transfer", "observed"),
        [
            # Real transactions rather than declared bills must still
            # produce a run rate.
            ((-60_000, -60_000, -60_000), False, 60_000),
            ((-90_000, -90_000, -90_000), True, None),
            # Money coming in is not spending: $600 over three months.
            ((500_000, -60_000, 500_000), False, 20_000),
        ],
    )
    async def test_only_spending_is_observed(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        cents: tuple[int, ...],
        is_transfer: bool,
        observed: int | None,
    ) -> None:
        checking = await _account(svc)
        for month, amount in enumerate(cents, start=6):
            txn = await _txn(svc, checking.id, amount, date(2026, month, 10))
            txn.is_transfer = is_transfer

        figures = await self._figures(async_db_session)

        assert figures.observed_by_account.get(checking.id) == observed
        assert figures.expenses_for() == (observed or 0)
        assert figures.expenses_for((checking.id,)) == (observed or 0)

    async def test_a_card_payment_drops_out_and_a_loan_payment_stays(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """A card payment settles swipes the run rate already counts, so
        counting it doubles them. A loan payment is the only record its
        expense has - drop that one and a mortgage costs nothing.

        And a matched mortgage IS a transfer, so once an account has any
        other spending, observed wins and the mortgage silently stopped
        counting."""
        checking = await _account(svc)
        card = await _account(svc, "AMEX", "credit_card", "liability")
        mortgage = await _account(svc, "Mortgage", "loan", "liability")
        await self._pays(svc, checking, card, 98_300)
        await self._pays(svc, checking, mortgage, 250_000)
        food = await svc.get_or_create_category_from_hint("Food")
        await seed_budget_line(svc, food.id, 40_000, 202608)
        # Ordinary spending, so the measured path has something and wins.
        await _txn(svc, checking.id, -30_000, date(2026, 7, 12), name="Groceries")

        figures = await self._figures(async_db_session)

        assert figures.committed == 98_300 + 250_000 + 40_000
        assert figures.expense_base_by_account == {checking.id: 250_000}
        # $2,500 mortgage + $300 groceries over three months = $933.33/mo,
        # and not one cent of the card payment.
        assert figures.observed_by_account == {checking.id: 93_333}

    async def test_an_unmatched_card_payment_is_still_not_spending(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """#962: ``is_transfer`` is set by MATCHING, so a payment nobody
        matched reads as ordinary spending and lands on top of the swipes it
        settles. The stream knows what it is even when one transaction does
        not."""
        checking = await _account(svc)
        card = await _account(svc, "AMEX", "credit_card", "liability")
        await self._pays(svc, checking, card, 100_000, months=(6, 7, 8))
        # Real grocery spending on the same account, for contrast.
        await _txn(svc, checking.id, -30_000, date(2026, 7, 12), name="Groceries")

        figures = await self._figures(async_db_session)

        # $300 of groceries over three months, and not one cent of the
        # $3,000 of payments - matched or not.
        assert figures.observed_by_account == {checking.id: 10_000}
