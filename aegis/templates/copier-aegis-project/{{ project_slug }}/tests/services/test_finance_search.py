"""Search spans every column you can see, not just the payee.

There were two implementations of "matches the query" - a SQL ``ilike``
on ``FinanceTransaction.name`` (written twice, at both list call sites)
and an ``in`` against a dict's name in the frontend tabs. Both looked at
one column while the tables showed five or six, so searching for a
category or an account name returned nothing and read as "no such data".
"""

from datetime import date

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.finance.service import FinanceService
from tests.services._finance_factories import seed_account, seed_category, seed_txn


@pytest.mark.parametrize(
    ("query", "names"),
    [
        ("shoprite", {"SHOPRITE 123"}),
        ("ShOpRiTe", {"SHOPRITE 123"}),
        # The register shows the assigned payee, not the descriptor - so
        # searching what is on screen has to find it.
        ("stop &", {"SQ *UNRELATED"}),
        ("groceries", {"SQ *UNRELATED"}),
        ("amex", {"SQ *UNRELATED"}),
        # A broken OR that collapses to TRUE returns the whole ledger, which
        # reads as "search is ignored" rather than as a bug.
        ("zzzz", set()),
        # A number finds the money, whichever way it moved, and is not ONLY
        # money. Exact amounts: a substring would find "50" in $1,502.00,
        # which is why amount was once left out of search entirely.
        ("500", {"WIRE OUT", "WIRE BACK", "CLUB 500"}),
        ("50", {"ON THE NOSE", "CLUB 500"}),
        ("1502", {"BIG CHARGE"}),
        ("1502.00", {"BIG CHARGE"}),
        ("$1,502.00", {"BIG CHARGE"}),
    ],
)
async def test_a_search_finds_what_any_column_shows(
    query: str, names: set[str], svc: FinanceService, async_db_session: AsyncSession
) -> None:
    checking = await seed_account(svc, "Total Checking (Chase)")
    amex = await seed_account(svc, "AMEX Platinum", "credit_card", "liability")
    day = date(2026, 7, 13)
    for name, cents in {
        "SHOPRITE 123": -4_235,
        "WIRE OUT": -50_000,
        "WIRE BACK": 50_000,
        "CLUB 500": -999,
        "BIG CHARGE": -150_200,
        "NEAR MISS": -5_012,
        "ON THE NOSE": -5_000,
    }.items():
        await seed_txn(svc, checking.id, cents, day, name=name)
    filed = await seed_txn(svc, amex.id, -1_000, day, name="SQ *UNRELATED")
    payee = await svc.create_merchant("Stop & Shop", owner_user_id=1)
    await svc.assign_merchant([filed.id], payee.id, owner_user_id=1)
    groceries = await seed_category(async_db_session, "Food & Dining:Groceries")
    await svc.categorize_transaction(filed.id, groceries.id, owner_user_id=1)

    found, total = await svc.list_transactions(owner_user_id=1, query=query)

    assert {row.name for row in found} == names
    assert total == len(names)


async def test_the_register_narrows_to_the_accounts_picked(
    svc: FinanceService,
) -> None:
    """It never did: the fetch passed no account scope at all, so "2 of 15
    accounts" changed nothing - the register showed the newest rows of
    EVERY account, and unchecked IRA trades rode in through a trades
    fetch that could not be scoped either."""
    checking, amex, ira = [
        await seed_account(svc, name) for name in ("Checking", "Amex", "IRA")
    ]
    day = date(2026, 7, 17)
    for account in (checking, amex, ira):
        await seed_txn(svc, account.id, -1_000, day)
        await svc.upsert_trade(
            account_id=account.id,
            owner_user_id=1,
            trade_type="buy",
            trade_date=day,
            amount=-8_687,
        )

    for picked, shown in (
        ([checking.id, amex.id], {checking.id, amex.id}),
        (None, {checking.id, amex.id, ira.id}),
    ):
        rows, total = await svc.list_transactions(owner_user_id=1, account_ids=picked)
        trades = await svc.list_trades(owner_user_id=1, account_ids=picked)
        assert {row.account_id for row in rows} == shown
        assert total == len(shown)
        assert {trade.account_id for trade in trades} == shown
