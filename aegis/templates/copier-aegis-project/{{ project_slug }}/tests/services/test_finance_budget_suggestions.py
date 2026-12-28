"""Auto-budget: what your own spending says next month will cost.

Derived backwards from history, which only works where spending is
CONSISTENT. The failure mode is the same one that made a convenience
store a yearly subscription: an average with no dispersion check invents
a pattern. Auto & Transport ran $36 one month and $2,301 another - a mean
of $844 is wrong every single month.

So a candidate has to show up in most months AND stay inside a spread
bound, and the amount is a median so one repair bill cannot set the year.
"""

from collections.abc import Iterable
from datetime import date
from typing import Any

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.components.frontend.dashboard.modals.finance_modal import (
    budget_suggestion_caption,
)
from app.services.finance.domains.detection import declare_recurring
from app.services.finance.models import (
    FinanceAccount,
    FinanceCategory,
    FinanceCategoryAlias,
    FinanceRecurringStream,
)
from app.services.finance.service import FinanceService
from tests.services._finance_factories import seed_account as _account
from tests.services._finance_factories import seed_bill, seed_budget_line
from tests.services._finance_factories import seed_category as _category
from tests.services._finance_factories import seed_txn as _txn

TODAY = date(2026, 8, 2)
# Budget lines are keyed by period, and these tests project as of TODAY,
# so they have to say which month they are budgeting - passing None means
# "whatever month the suite happens to run in", which is a different
# month's envelope than the one being walked.
PERIOD = TODAY.year * 100 + TODAY.month
# Far enough to contain the month end the budget remainder is dated at.
# These tests are about which amount is charged; a window that stops short
# of month end simply has no budget point to look at.
WINDOW_PAST_MONTH_END = 40

GROCERIES = "Food & Dining:Groceries"
RENT = "Home:Mortgage & Rent"
# What was spent in dollars, February to July.
STEADY = (1300, 1400, 1350, 1500, 1380, 1420)
FLAT_RENT = (2553,) * 6


async def _spend(
    svc: FinanceService,
    account_id: int,
    category_id: int,
    dollars: Iterable[int],
    *,
    since: int = 2,
    transfer: bool = False,
) -> None:
    """One sum a month in 2026. A month of nothing has no row."""
    for month, amount in enumerate(dollars, start=since):
        if amount:
            day = date(2026, month, 12)
            txn = await _txn(
                svc, account_id, -amount * 100, day, name="X", category_id=category_id
            )
            txn.is_transfer = transfer


async def _spent(
    svc: FinanceService,
    name: str = GROCERIES,
    dollars: Iterable[int] = STEADY,
    *,
    since: int = 2,
) -> tuple[FinanceAccount, FinanceCategory]:
    """An account, and a category with that much spent in it."""
    account = await _account(svc)
    category = await _category(svc.db, name)
    await _spend(svc, account.id, category.id, dollars, since=since)
    return account, category


async def _picks(svc: FinanceService) -> dict[str, Any]:
    """What is suggested, by category name."""
    picks = await svc.suggest_budget_lines(owner_user_id=1, today=TODAY)
    return {p.category_name: p for p in picks}


async def _bill(
    svc: FinanceService,
    account_id: int,
    name: str,
    cents: int,
    due: date,
    *,
    category_id: int | None = None,
) -> FinanceRecurringStream:
    stream = await seed_bill(svc, account_id, name, cents, due)
    if category_id:
        await svc.update_recurring(stream.id, owner_user_id=1, category_id=category_id)
    return stream


class TestWhatIsSteadyEnough:
    """The dispersion gate has to answer "is this steady", and
    ``max / min`` answers something else: "how far apart are the two most
    extreme months". A single outlier destroys it.

    Measured on a real ledger: a $300/month portfolio contribution that
    was IDENTICAL in five of six months scored 4.3x and was rejected, as
    were steady clothing, fuel and gifts lines. Nothing at all was being
    suggested. The amount already uses a median precisely so one repair
    bill cannot set the year; the spread test just never got the same
    treatment.

    Median absolute deviation over the median asks how far a TYPICAL
    month sits from the typical month, which is the actual question.
    """

    @pytest.mark.parametrize(
        ("dollars", "amount", "unusual"),
        [
            # Median of the months, not the mean - and in cents.
            (STEADY, 139_000, 0),
            # One big month does not drag it up.
            ((300, 300, 300, 300, 300, 500), 30_000, 1),
            # Half of it either way is still in line.
            ((100, 100, 100, 100, 50, 150), 10_000, 0),
            # The fewest months, and the least, that make a line.
            ((20,) * 4, 2_000, 0),
        ],
    )
    async def test_a_steady_category_is_suggested(
        self, svc: FinanceService, dollars: tuple[int, ...], amount: int, unusual: int
    ) -> None:
        await _spent(svc, GROCERIES, dollars)

        picks = await _picks(svc)

        assert list(picks) == [GROCERIES]
        assert picks[GROCERIES].suggested_amount == amount
        assert picks[GROCERIES].unusual_months == unusual

    @pytest.mark.parametrize(
        "dollars",
        [
            # $36 one month, $2,301 another: the mean predicts nothing. And
            # where a median-of-deviations went wrong: four tightly clustered
            # months make auto repairs look placid, and it would be budgeted
            # at $47 while actually costing $2,301 twice a year.
            (36, 40, 2_301, 50, 45, 1_800),
            # The "stuff I will not spend money on again" that a budget line
            # would be wrong about.
            (20, 700, 50, 900, 30, 600),
            # Once.
            (0, 0, 0, 900),
            # Steady, and too small to manage.
            (19,) * 6,
        ],
    )
    async def test_an_erratic_one_is_not(
        self, svc: FinanceService, dollars: tuple[int, ...]
    ) -> None:
        await _spent(svc, "Auto & Transport:Service", dollars)

        assert await _picks(svc) == {}

    # Three of its four months are in the six before this one.
    @pytest.mark.parametrize("since", [1, 5])
    async def test_only_the_last_six_whole_months_count(
        self, svc: FinanceService, since: int
    ) -> None:
        await _spent(svc, GROCERIES, (100,) * 4, since=since)

        assert await _picks(svc) == {}

    async def test_the_largest_is_first(self, svc: FinanceService) -> None:
        account, _groceries = await _spent(svc)
        rent = await _category(svc.db, RENT)
        await _spend(svc, account.id, rent.id, FLAT_RENT)

        assert list(await _picks(svc)) == [RENT, GROCERIES]


@pytest.mark.parametrize(
    ("name", "classification", "flagged", "dollars"),
    [
        # It is steady on real data - $278/month - and it passes every
        # numeric gate. "Budget your uncategorized spending" is still not a
        # line anyone can act on; the fix is to categorize it.
        ("Uncategorized", "expense", False, (250, 260, 270, 280, 250, 260)),
        ("Misc", "expense", False, (250, 260, 270, 280, 250, 260)),
        # The three biggest rows by value are credit-card payments and
        # transfers - money moving between your own accounts, not spending.
        # Budgeting them would double-count against the forecast.
        ("Card Payment", "expense", True, (3600, 3700, 3650, 3690, 3600, 3700)),
        # Found live, the single largest suggestion at $1,599/month. The
        # flag on the row misses these because pairing never set it, so the
        # category's own classification is the reliable signal.
        ("Transfer Out", "transfer", False, (1600, 1590, 1610, 1600, 1595, 1605)),
    ],
)
async def test_only_spending_someone_can_act_on_is_suggested(
    svc: FinanceService,
    name: str,
    classification: str,
    flagged: bool,
    dollars: tuple[int, ...],
) -> None:
    account, _groceries = await _spent(svc)
    other = await _category(svc.db, name)
    other.classification = classification
    await _spend(svc, account.id, other.id, dollars, transfer=flagged)

    assert list(await _picks(svc)) == [GROCERIES]


class TestWhatIsAlreadyCovered:
    async def test_a_line_you_already_set_is_not_re_suggested(
        self, svc: FinanceService
    ) -> None:
        _account_row, groceries = await _spent(svc)
        await seed_budget_line(svc, groceries.id, 140_000, PERIOD)

        assert await _picks(svc) == {}

    # A CONFIRMED bill's category is suppressed by PRESENCE, so the second is
    # a sliver of the real spend, which the magnitude test alone would let by.
    @pytest.mark.parametrize("expected", [255_300, 100])
    async def test_a_category_a_bill_already_covers_is_skipped(
        self, svc: FinanceService, expected: int
    ) -> None:
        """Mortgage is steady as a rock and already a bill. Budgeting it
        too would charge the forecast twice for one payment."""
        account, rent = await _spent(svc, RENT, FLAT_RENT)
        due = date(2026, 9, 1)
        await _bill(svc, account.id, "Mortgage", expected, due, category_id=rent.id)

        assert await _picks(svc) == {}

    @pytest.mark.parametrize(
        "quiet",
        [{"is_muted": True}, {"paused_until": date.max}, {"owner_user_id": 2}],
    )
    async def test_a_bill_muted_paused_or_another_owners_covers_nothing(
        self, svc: FinanceService, quiet: dict[str, Any]
    ) -> None:
        account, rent = await _spent(svc, RENT, FLAT_RENT)
        due = date(2026, 9, 1)
        bill = await _bill(svc, account.id, "Rent", 255_300, due, category_id=rent.id)
        bill.sqlmodel_update(quiet)

        assert list(await _picks(svc)) == [RENT]

    # Entered by hand, or found and then confirmed: either is a bill.
    @pytest.mark.parametrize(
        "bill_is",
        [
            {"source": "user", "is_user_confirmed": False},
            {"source": "derived", "is_user_confirmed": True},
        ],
    )
    async def test_a_bill_with_no_category_is_known_by_its_name(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        bill_is: dict[str, Any],
    ) -> None:
        """No stored category and no members to infer from: the stream's
        own name through the alias table still claims the category."""
        account, rent = await _spent(svc, RENT, FLAT_RENT)
        async_db_session.add(
            FinanceCategoryAlias(
                category_id=rent.id,
                alias_text="Mortgage",
                normalized_alias="MORTGAGE",
            )
        )
        bill = await _bill(svc, account.id, "Mortgage", 100, date(2026, 9, 1))
        bill.sqlmodel_update(bill_is)

        assert await _picks(svc) == {}

    async def test_a_bill_is_known_by_what_its_payments_are_filed_under(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """A bill's category is usually INFERRED, not stored.

        ``finance_recurring_stream.category_id`` is a provider field the
        local detector never fills, so most bills carry none - their
        category comes from their member transactions. Checking only the
        stored column missed nearly every real overlap, and suggested a
        budget line for a category a bill was already paying.
        """
        account = await _account(svc)
        category = await _category(async_db_session, "Bills & Utilities:Productivity")
        paid = [
            await _txn(
                svc,
                account.id,
                -46_000,
                date(2026, month, 11),
                name="ANTHROPIC",
                category_id=category.id,
            )
            for month in range(2, 8)
        ]
        await declare_recurring(async_db_session, [t.id for t in paid], owner_user_id=1)

        assert await _picks(svc) == {}

    async def test_a_shopping_rhythm_does_not_block_its_category(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """Blocking is about double-counting, so only what the FORECAST
        charges can block.

        Groceries had 19 merchant rhythms inferring that category - Shop
        Rite, Adams, Stop & Shop, a dozen Apple Pay variants - totalling
        $2,818/mo on paper. Every one failed the commitment gate and
        projected nothing, yet together they blocked the single most
        important budget line the user has.
        """
        account, groceries = await _spent(svc)
        # A detected merchant rhythm: varying amounts, never confirmed -
        # exactly what is_commitment refuses, so it projects nothing.
        stream = await _bill(svc, account.id, "Shop Rite", 120_000, date(2026, 8, 9))
        stream.frequency = "weekly"
        stream.source = "derived"
        stream.is_user_confirmed = False
        stream.is_subscription = False
        stream.amount_is_variable = True
        stream.category_id = groceries.id
        await async_db_session.flush()

        assert list(await _picks(svc)) == [GROCERIES]


class TestSuggestionDismissals:
    """FIN-35: a declined suggestion stays declined - across reloads and
    month rollovers (the marker lives on the standing budget row) - until
    restored, and its marker never renders as a budget line."""

    async def test_dismissed_suggestion_stays_gone_until_restored(
        self, svc: FinanceService
    ) -> None:
        _account_row, groceries = await _spent(svc)
        ids = [groceries.id]
        assert list(await _picks(svc)) == [GROCERIES]

        gone = await svc.dismiss_budget_suggestions(owner_user_id=1, category_ids=ids)
        assert gone == 1
        assert await _picks(svc) == {}
        dismissed = await svc.list_dismissed_suggestions(owner_user_id=1)
        assert [(d.category_id, d.category_name) for d in dismissed] == [
            (groceries.id, GROCERIES)
        ]

        # Idempotent: declining again records nothing new.
        again = await svc.dismiss_budget_suggestions(owner_user_id=1, category_ids=ids)
        assert again == 0

        back = await svc.restore_budget_suggestions(owner_user_id=1, category_ids=ids)
        assert back == 1
        assert list(await _picks(svc)) == [GROCERIES]
        assert await svc.list_dismissed_suggestions(owner_user_id=1) == []

    async def test_what_was_dismissed_is_listed_by_name(
        self, svc: FinanceService
    ) -> None:
        ids = [(await _category(svc.db, name)).id for name in (RENT, GROCERIES)]
        await svc.dismiss_budget_suggestions(owner_user_id=1, category_ids=ids)

        dismissed = await svc.list_dismissed_suggestions(owner_user_id=1)

        assert [d.category_name for d in dismissed] == [GROCERIES, RENT]

    async def test_dismissal_marker_is_not_a_budget_line(
        self, svc: FinanceService
    ) -> None:
        _account_row, groceries = await _spent(svc)
        await svc.dismiss_budget_suggestions(
            owner_user_id=1, category_ids=[groceries.id]
        )

        summary = await svc.budget_summary(owner_user_id=1)

        lines = [line for bucket in summary.buckets for line in bucket.lines]
        assert groceries.id not in {line.category_id for line in lines}


class TestTheForecastStaysInSyncWithActuals:
    """A budget line is an ENVELOPE, not an event.

    What belongs in a balance walk is the UNSPENT remainder. Money already
    spent has left the account and is in the starting balance already, so
    charging the whole allocation on top counts it twice - and every real
    transaction widens the gap, which means the forecast drifts further
    from reality exactly as more evidence arrives.

    The invariant that fixes it:

        spent_so_far + projected_remainder == allocated

    A transaction landing moves money from the right side to the left, so
    the projected end balance does not move at all. That is the whole
    point, and ``test_the_end_balance_does_not_move`` is the test that
    says so.
    """

    ALLOCATED = 80_000  # $800

    # Going over does not have to be a write-off. The overage carries into
    # the next envelope as a TIGHTER budget, so the forecast shows you making
    # it up without anyone editing the budget: $950 spent + $650 projected ==
    # $800 + $800. A number smaller than the budget with no explanation reads
    # as a bug in the forecast, so its name says why.
    @pytest.mark.parametrize(
        ("spent", "days", "charged"),
        [
            # It has not happened yet, so it must not dent the line today,
            # which is also why every budget line used to pile up at the very
            # start of the projection.
            (0, WINDOW_PAST_MONTH_END, [(date(2026, 8, 31), -80_000, False)]),
            (600, WINDOW_PAST_MONTH_END, [(date(2026, 8, 31), -20_000, False)]),
            # A window that ends on the day reaches it.
            (0, 29, [(date(2026, 8, 31), -80_000, False)]),
            (0, 28, []),
            (800, WINDOW_PAST_MONTH_END, []),
            # You make it up once. The month after is a clean envelope.
            (
                950,
                105,
                [
                    (date(2026, 9, 30), -65_000, True),
                    (date(2026, 10, 31), -80_000, False),
                ],
            ),
            # A negative outflow is income. Blowing two months of grocery
            # budget must not forecast the supermarket paying you.
            (2_000, 75, []),
            # The forecast already assumes this month's envelope gets used,
            # so there is nothing left over to carry.
            (
                200,
                75,
                [
                    (date(2026, 8, 31), -60_000, False),
                    (date(2026, 9, 30), -80_000, False),
                ],
            ),
        ],
    )
    async def test_only_what_is_left_to_spend_is_charged(
        self,
        svc: FinanceService,
        spent: int,
        days: int,
        charged: list[tuple[date, int, bool]],
    ) -> None:
        account, groceries = await _spent(svc, GROCERIES, ())
        await seed_budget_line(svc, groceries.id, self.ALLOCATED, PERIOD)
        await _spend(svc, account.id, groceries.id, [spent], since=8)

        result = await svc.project_balances(owner_user_id=1, days=days, today=TODAY)

        assert [
            (p.date, p.amount, "overspend" in p.name.lower())
            for p in result.points
            if p.name.startswith(GROCERIES)
        ] == charged
        assert all(p.amount <= 0 for p in result.points)

    async def test_a_payees_envelope_is_drawn_like_a_categorys(
        self, svc: FinanceService
    ) -> None:
        account = await _account(svc)
        for name in ("Starbucks", "Dunkin"):
            await _txn(svc, account.id, -500, TODAY, name=name)
        line = {"payee_key": "STARBUCKS", "payee_label": "Coffee"}
        await seed_budget_line(svc, None, 2_000, PERIOD, **line)

        result = await svc.project_balances(owner_user_id=1, days=60, today=TODAY)

        assert [(p.name, p.date, p.amount) for p in result.points] == [
            ("Coffee", date(2026, 8, 31), -1_500),
            ("Coffee", date(2026, 9, 30), -2_000),
        ]

    async def test_the_end_balance_does_not_move_when_a_transaction_lands(
        self, svc: FinanceService
    ) -> None:
        """THE test. Spending against a budgeted category moves money from
        "projected" to "already gone" - two sides of one envelope - so the
        forecast must land in exactly the same place."""
        account, groceries = await _spent(svc, GROCERIES, ())
        await seed_budget_line(svc, groceries.id, self.ALLOCATED, PERIOD)

        async def end() -> int:
            result = await svc.project_balances(
                owner_user_id=1, days=WINDOW_PAST_MONTH_END, today=TODAY
            )
            return result.end_balance

        before = await end()
        await _spend(svc, account.id, groceries.id, [600], since=8)

        assert await end() == before

    async def test_a_category_a_bill_covers_is_not_charged_twice(
        self, svc: FinanceService
    ) -> None:
        """The rule: bills win. A budget line on a category a recurring
        bill already pays would subtract the same money a second time."""
        account, groceries = await _spent(svc, GROCERIES, ())
        name, due = "Grocery delivery", date(2026, 8, 15)
        await _bill(svc, account.id, name, 140_000, due, category_id=groceries.id)
        await seed_budget_line(svc, groceries.id, 140_000, PERIOD)

        result = await svc.project_balances(owner_user_id=1, days=90, today=TODAY)

        assert {p.name for p in result.points} == {name}


@pytest.mark.parametrize(
    ("row", "caption"),
    [
        (
            {"months_seen": 6, "unusual_months": 0},
            "6 of 6 months  ·  every month alike",
        ),
        (
            {"months_seen": 6, "unusual_months": 1},
            "6 of 6 months  ·  1 month stood out",
        ),
        # The failure that shipped: a default that looks like a measurement.
        # An absent count says nothing rather than zero.
        ({"months_seen": 5}, "5 of 6 months"),
    ],
)
def test_the_row_describes_the_gate_that_produced_it(
    row: dict[str, int], caption: str
) -> None:
    """It said "0.0x swing" for every suggestion after the steadiness
    measure changed: the row read a ``spread`` field that no longer existed
    and fell back to its default. A confidence signal that is always 0.0 is
    worse than none - it looks like a measurement."""
    assert budget_suggestion_caption(row) == caption
