"""Tests for the finance service layer (manual accounts, transactions, net worth).

Plain ``.py`` (the ``app.services.finance`` import only resolves in
finance-selected stacks). Runs against the in-memory SQLite async session from
conftest (FK enforcement ON), exercising the same ``FinanceService`` the API,
CLI, and dashboard card use.
"""

from collections.abc import Awaitable, Callable
from datetime import date, timedelta
import sys
from typing import Any

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.finance import aggregates
from app.services.finance.domains import detection
from app.services.finance.domains.ledger import networth
from app.services.finance.models import (
    FinanceAccount,
    FinanceBalanceSnapshot,
    FinanceNetWorthSnapshot,
)
from app.services.finance.service import FinanceService
from app.services.finance.utils import current_date
from tests._services import Finds, Reruns
from tests._session import in_turn, rows_of, statements
from tests.services._finance_factories import seed_account, seed_txn


def _days_ago(days: int) -> date:
    return current_date() - timedelta(days=days)


async def _card(svc: FinanceService, **fields: Any) -> FinanceAccount:
    return await seed_account(svc, "Card", "credit_card", "liability", **fields)


@pytest.fixture
async def checking(svc: FinanceService) -> FinanceAccount:
    return await seed_account(svc)


@pytest.fixture
async def card(svc: FinanceService) -> FinanceAccount:
    return await _card(svc)


async def _selects(read: Callable[[], Awaitable[Any]]) -> tuple[Any, int]:
    """What ``read`` answers and how many SELECTs it took."""
    with statements("SELECT") as seen:
        return await read(), len(seen)


class TestListedAccounts(Finds):
    async def put(self, db: AsyncSession, place: Any) -> FinanceAccount:
        return await seed_account(FinanceService(db), owner_user_id=place)

    async def find(self, db: AsyncSession, place: Any, row: Any) -> list[int]:
        accounts, _ = await FinanceService(db).list_accounts(owner_user_id=place)
        return [account.id for account in accounts]

    async def delete(self, db: AsyncSession, row: Any) -> None:
        # The row stays, marked: its history and a re-link both need it.
        assert await FinanceService(db).soft_delete_account(
            row.id, owner_user_id=row.owner_user_id
        )
        assert row.deleted_at is not None


class TestOneAccount(TestListedAccounts):
    async def find(self, db: AsyncSession, place: Any, row: Any) -> list[int]:
        account = await FinanceService(db).get_account(row.id, owner_user_id=place)
        return [account.id] if account else []


class TestFinanceAccounts:
    async def test_list_accounts_excludes_hidden(
        self, svc: FinanceService, checking: FinanceAccount
    ) -> None:
        hidden = await seed_account(svc, "Hidden")
        await svc.update_account(hidden.id, owner_user_id=1, is_hidden=True)

        for include, shown in (
            (False, {checking.id}),
            (True, {checking.id, hidden.id}),
        ):
            accounts, total = await svc.list_accounts(
                owner_user_id=1, include_hidden=include
            )
            assert {account.id for account in accounts} == shown
            assert total == len(shown)

    @in_turn
    async def test_net_worth_is_what_one_owner_has_less_what_they_owe(
        self, svc: FinanceService
    ) -> None:
        account = await seed_account(svc, current_balance=842_650)
        await _card(svc, current_balance=310_401)
        await seed_account(svc, owner_user_id=2, current_balance=999)
        assert (account.is_manual, account.provider) == (True, "manual")

        for owner, worth in ((1, (842_650, 310_401, 532_249)), (2, (999, 0, 999))):
            net = await svc.get_net_worth(owner_user_id=owner)
            assert (
                net.total_assets_amount,
                net.total_liabilities_amount,
                net.net_worth_amount,
            ) == worth

    async def test_an_edit_lands_on_the_owners_account(
        self, svc: FinanceService, checking: FinanceAccount
    ) -> None:
        renamed = await svc.update_account(
            checking.id, owner_user_id=1, name="New", is_hidden=True
        )
        assert renamed is not None
        assert (renamed.name, renamed.is_hidden) == ("New", True)

        updated = await svc.update_account_balance(
            checking.id, current_balance=525_000_00, owner_user_id=1
        )
        assert updated is not None
        assert updated.current_balance == 525_000_00
        assert updated.balance_as_of is not None

    async def test_an_edit_of_one_missing_or_someone_elses_is_a_noop(
        self, svc: FinanceService, checking: FinanceAccount
    ) -> None:
        for account_id, owner in ((999_999, 1), (checking.id, 2)):
            assert (
                await svc.update_account(account_id, owner_user_id=owner, name="x")
                is None
            )
            assert (
                await svc.update_account_balance(
                    account_id, current_balance=1, owner_user_id=owner
                )
                is None
            )
            assert (
                await svc.soft_delete_account(account_id, owner_user_id=owner) is False
            )
        assert (checking.name, checking.current_balance) == ("Checking", 0)


class TestFinanceTransactions:
    async def test_the_newest_is_listed_first(
        self, svc: FinanceService, checking: FinanceAccount
    ) -> None:
        for day in (1, 3, 2):
            await seed_txn(svc, checking.id, -100, date(2026, 7, day))

        txns, total = await svc.list_transactions(owner_user_id=1)

        assert total == 3
        assert [t.date_.day for t in txns] == [3, 2, 1]

    async def test_account_transaction_totals(
        self, svc: FinanceService, checking: FinanceAccount, card: FinanceAccount
    ) -> None:
        """Per-account register balance = sum of its transactions, for only
        the accounts asked about: a paginated list must not sum them all."""
        for account, cents in ((checking, 10_000), (checking, -2_500), (card, -5_000)):
            await seed_txn(svc, account.id, cents, date(2026, 1, 1))

        for asked, totals in (
            (None, {checking.id: 7_500, card.id: -5_000}),
            ([checking.id], {checking.id: 7_500}),
            ([], {}),
        ):
            assert (
                await svc.account_transaction_totals(owner_user_id=1, account_ids=asked)
                == totals
            )

    @in_turn
    @pytest.mark.parametrize(
        ("source", "lane"), [("plaid", "external_id"), ("csv", "import_hash")]
    )
    async def test_a_row_is_known_by_its_id_or_its_hash(
        self, source: str, lane: str, svc: FinanceService, checking: FinanceAccount
    ) -> None:
        await svc.create_transaction(
            owner_user_id=1,
            account_id=checking.id,
            amount=-100,
            txn_date=date(2026, 7, 1),
            source=source,
            **{lane: "known"},
        )

        assert [
            await svc.transaction_exists(
                account_id=checking.id, source=source, **{lane: key}
            )
            for key in ("known", "new")
        ] == [True, False]


class TestFinanceStatus:
    async def test_nothing_yet_is_ok(self, svc: FinanceService) -> None:
        health = await svc.health(owner_user_id=1)

        assert health.status == "ok"
        assert health.accounts == 0
        assert health.connections == 0
        assert health.connections_needing_action == 0

    async def test_the_card_counts_a_hidden_account_but_not_its_worth(
        self, svc: FinanceService
    ) -> None:
        """And issues one aggregate query per table (account, connection,
        insight rollups; no N+1)."""
        await seed_account(svc, current_balance=500_000)
        await _card(svc, current_balance=50_000)
        hidden = await seed_account(svc, "Hidden", current_balance=999_999)
        await svc.update_account(hidden.id, owner_user_id=1, is_hidden=True)

        summary, status_queries = await _selects(
            lambda: svc.get_status_summary(owner_user_id=1)
        )
        health, health_queries = await _selects(lambda: svc.health(owner_user_id=1))

        assert (status_queries, health_queries) == (3, 2)
        assert (summary.account_count, health.accounts) == (3, 3)
        assert summary.net_worth_amount == 450_000
        assert summary.connection_count == 0
        assert summary.currency == "usd"


class TestNetWorthSnapshots(Reruns):
    writes = (FinanceBalanceSnapshot, FinanceNetWorthSnapshot)

    async def given(self, db: AsyncSession) -> None:
        svc = FinanceService(db)
        self.house = await seed_account(svc, "House", "property")
        for days, value in ((5, 50_000_000), (2, 50_500_000)):
            await svc.upsert_valuation(
                account_id=self.house.id,
                owner_user_id=1,
                as_of_date=_days_ago(days),
                value=value,
            )
        await seed_account(
            svc, "Mortgage", "loan", "liability", current_balance=30_000_000
        )

    async def run(self, db: AsyncSession) -> None:
        await networth.recompute_snapshots(db, owner_user_id=1)

    async def test_a_day_with_no_value_carries_the_nearest_known_one(
        self, async_db_session: AsyncSession
    ) -> None:
        """Before the first one too: treating the account as $0 until then
        drew a cliff that read as a sudden windfall."""
        await self.given(async_db_session)

        await self.run(async_db_session)

        snaps = {
            snap.balance_date: (snap.balance, snap.source, snap.is_estimated)
            for snap in await rows_of(async_db_session, FinanceBalanceSnapshot)
            if snap.account_id == self.house.id
        }
        carried = ("carried_forward", True)
        assert [snaps[_days_ago(n)] for n in range(6, -1, -1)] == [
            (50_000_000, *carried),
            (50_000_000, "manual", False),
            (50_000_000, *carried),
            (50_000_000, *carried),
            (50_500_000, "manual", False),
            (50_500_000, *carried),
            (50_500_000, *carried),
        ]

    async def test_imported_accounts_count_and_debt_subtracts(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        checking: FinanceAccount,
        card: FinanceAccount,
    ) -> None:
        """The chart and the accounts page must agree.

        Neither account has an authoritative balance: this is exactly a CSV
        import, where ``current_balance`` stays 0 and the register is the only
        source of truth. Such accounts were once counted at zero, and debt
        ADDED instead of subtracted, so the series was simultaneously missing
        most accounts and too high by twice the debt."""
        for account, cents in (
            (checking, 500_000),
            (checking, -100_000),
            (card, -30_000),
        ):
            await seed_txn(svc, account.id, cents, _days_ago(1))

        written = await networth.recompute_snapshots(
            async_db_session, owner_user_id=1, start_date=_days_ago(2)
        )

        assert written > 0
        latest = (await svc.get_net_worth_series(owner_user_id=1, days=5))[-1]
        assert latest.total_assets_amount == 400_000
        assert latest.total_liabilities_amount == 30_000  # a POSITIVE magnitude
        assert latest.net_worth_amount == 370_000

    @in_turn
    async def test_recompute_query_count_is_constant_in_accounts(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """recompute preloads in bulk, so SELECT count does not scale with the
        number of accounts (guards against the old O(accounts x days) N+1)."""
        counts = []
        for owner, accounts in ((7, 2), (8, 8)):
            for n in range(accounts):
                await seed_account(
                    svc,
                    f"Acct {n}",
                    "cash",
                    owner_user_id=owner,
                    current_balance=100_000 + n,
                )

            async def recompute(owner: int = owner) -> int:
                return await networth.recompute_snapshots(
                    async_db_session, owner_user_id=owner
                )

            counts.append((await _selects(recompute))[1])

        assert counts[0] == counts[1], f"query count scaled with accounts: {counts}"
        # One per bulk preload: accounts, valuations, balance snapshots,
        # net-worth snapshots, transaction activity, holdings, trades.
        assert 0 < counts[1] <= 8


class TestCategorization:
    async def test_pfc_category_idempotent_and_classified(
        self, svc: FinanceService
    ) -> None:
        food = await svc.get_or_create_pfc_category("FOOD_AND_DRINK")
        again = await svc.get_or_create_pfc_category("food_and_drink")  # same slug
        assert again.id == food.id
        assert food.name == "Food And Drink"
        assert food.classification == "expense"
        for code, classification in (("INCOME", "income"), ("TRANSFER_IN", "transfer")):
            category = await svc.get_or_create_pfc_category(code)
            assert category.classification == classification

    async def test_spending_rolls_up_to_the_parent_and_drills_down_to_its_rows(
        self, svc: FinanceService, checking: FinanceAccount
    ) -> None:
        """Two "Food & Dining:*" leaves combine into one "Food & Dining"
        total instead of each competing separately for a top-N pie slice -
        the fix for the Overview pie's "Other" slice fragmenting real
        spending across every sub-category (confirmed on live data: 30.7%
        "Other" leaf-grouped vs 16.3% parent-rolled-up, same window). And a
        slice drills down to exactly what summed to its total."""
        groceries, eating_out = [
            await svc.get_or_create_category_from_hint(f"Food & Dining:{leaf}")
            for leaf in ("Groceries:Whole Foods", "Eating Out:Chipotle")
        ]
        shopping = await svc.get_or_create_pfc_category("GENERAL_MERCHANDISE")
        for cents, category, name in (
            (-1_000, groceries, "Whole Foods"),
            (-1_500, eating_out, "Chipotle"),
            (-5_000, shopping, "Best Buy"),
            (3_000, shopping, "Refund"),  # inflow: must be ignored
        ):
            await seed_txn(
                svc,
                checking.id,
                cents,
                current_date(),
                name=name,
                category_id=category.id,
            )

        # Largest first.
        assert await svc.spending_by_category(owner_user_id=1, days=30) == [
            ("General Merchandise", 5_000),
            ("Food & Dining", 2_500),
        ]
        food = {"Whole Foods", "Chipotle"}
        # A list of names is the "Other" slice.
        for categories, names in (
            (["Food & Dining"], food),
            (["Food & Dining", "General Merchandise"], food | {"Best Buy"}),
        ):
            rows = await svc.spending_transactions(
                owner_user_id=1, days=30, categories=categories
            )
            assert {t.name for t in rows} == names

    async def test_the_spend_aggregate_rolls_every_owners_spend_up(
        self, svc: FinanceService
    ) -> None:
        """``finance.spend``: every owner's outflows in the window, by parent
        category, as the Overview pie has them; never a payee or account."""
        food = await svc.get_or_create_pfc_category("FOOD_AND_DRINK")
        for owner, cents, ago in ((1, -1200, 0), (2, -800, 1), (2, -5000, 60)):
            account = await seed_account(svc, f"Private {owner}", owner_user_id=owner)
            await seed_txn(
                svc,
                account.id,
                cents,
                _days_ago(ago),
                name="Private payee",
                category_id=food.id,
                owner_user_id=owner,
            )

        week = await aggregates.spend(svc.db, 7)
        ever = await aggregates.spend(svc.db, None)

        assert week.cents_by_category == {"Food And Drink": 2000}
        assert ever.cents_by_category == {"Food And Drink": 7000}
        assert "Private" not in ever.model_dump_json()


def test_availability_is_answerable_without_the_analyst_module(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The dashboard card asks this on every render, and the analyst module
    is pruned entirely from a project generated without the AI service. A
    missing module has to read as "no", not raise ImportError and take the
    card, the health surface, and the CLI down with it."""
    # Loaded already, it would be found on its package.
    monkeypatch.delattr(detection, "analyst", raising=False)
    monkeypatch.setitem(sys.modules, f"{detection.__name__}.analyst", None)

    assert networth.analyst_available() is False


@pytest.mark.parametrize(
    ("holdings", "trades", "points"),
    [
        # Holds 100 units today. After the Feb buy it held all of them, at
        # $15; before it 90, at the Jan price of $12.
        (
            [(7, 100 * 10**8)],
            [
                (date(2026, 1, 10), 7, 10 * 10**8, 1200, 2),
                (date(2026, 2, 10), 7, 10 * 10**8, 1500, 2),
            ],
            {
                (date(2026, 1, 10), 108_000, "computed"),
                (date(2026, 2, 10), 150_000, "computed"),
            },
        ),
        # Two securities means a day's value needs BOTH prices, and a trade
        # only prices the one it touched. Guessing the other would look
        # precise and be fiction.
        (
            [(7, 100 * 10**8), (8, 50 * 10**8)],
            [(date(2026, 1, 10), 7, 10 * 10**8, 1200, 2)],
            set(),
        ),
        # Fee rows carry a quantity but no price - they cannot value a day.
        ([(7, 100 * 10**8)], [(date(2026, 1, 10), 7, -1 * 10**8, 0, 2)], set()),
    ],
    ids=["one-security", "two-securities", "unpriced"],
)
def test_a_brokerages_past_is_valued_from_its_trades(
    holdings: list[tuple[int, int]],
    trades: list[tuple[date, int, int, int, int]],
    points: set[tuple[date, int, str]],
) -> None:
    """A synced brokerage balance is ONE point in time. Without history the
    chart shows nothing, then a cliff on sync day that reads as a windfall.
    Trades carry unit prices, and quantity is recoverable by undoing them,
    so the days before the sync can be valued rather than left empty."""
    account = FinanceAccount(
        owner_user_id=1,
        name="401k",
        account_type="brokerage",
        classification="asset",
        provider="snaptrade",
    )

    assert set(networth._investment_points(account, holdings, trades)) == points


class TestAccountScopedViews:
    """``account_ids`` narrows the Overview aggregates to the accounts in view."""

    async def test_spending_and_cashflow_scope_to_the_accounts(
        self, svc: FinanceService, checking: FinanceAccount, card: FinanceAccount
    ) -> None:
        food = await svc.get_or_create_pfc_category("FOOD_AND_DRINK")
        today = current_date()
        for account, cents in ((checking, 50_000), (checking, -1_000), (card, -7_000)):
            await seed_txn(svc, account.id, cents, today, category_id=food.id)

        for account_ids, spent in ((None, 8_000), ([checking.id], 1_000)):
            assert await svc.spending_by_category(
                owner_user_id=1, days=30, account_ids=account_ids
            ) == [("Food And Drink", spent)]
            month = (
                await svc.monthly_cashflow(
                    owner_user_id=1, months=1, today=today, account_ids=account_ids
                )
            )[-1]
            assert (month.income, month.expense) == (50_000, spent)

    @in_turn
    async def test_net_worth_series_scopes_and_signs_by_classification(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        checking: FinanceAccount,
        card: FinanceAccount,
    ) -> None:
        """The join back to the owner's accounts is the tenancy guard: passing
        someone else's account id must not leak their series."""
        foreign = await seed_account(svc, owner_user_id=2)
        for account, balance in (
            (checking, 100_000),
            (card, -40_000),
            (foreign, 999_999),
        ):
            async_db_session.add(
                FinanceBalanceSnapshot(
                    account_id=account.id,
                    owner_user_id=account.owner_user_id,
                    balance_date=current_date(),
                    balance=balance,
                    currency="usd",
                    source="manual",
                )
            )
        await async_db_session.flush()

        for account_ids, worth in (
            ([checking.id, card.id], [(100_000, 40_000, 60_000)]),
            ([checking.id], [(100_000, 0, 100_000)]),
            ([foreign.id], []),
        ):
            series = await svc.get_net_worth_series(
                owner_user_id=1, days=7, account_ids=account_ids
            )
            assert [
                (
                    day.total_assets_amount,
                    day.total_liabilities_amount,
                    day.net_worth_amount,
                )
                for day in series
            ] == worth
