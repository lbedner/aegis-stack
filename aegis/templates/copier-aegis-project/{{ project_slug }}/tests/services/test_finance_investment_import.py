"""Tests for the investment-activity ingestion lane (custodian trade ledgers,
as opposed to register CSVs which land in ``imports``).

Plain ``.py`` (finance-only stacks). Uses a small hand-crafted Optum-shaped
TSV fixture covering a conversion-in, ordinary buys, a reinvested dividend, a
recordkeeping fee, and a fund-exchange pair.
"""

from datetime import date
from decimal import Decimal
from functools import partial
from pathlib import Path
from typing import Any, ClassVar

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.finance.domains.investments.activity import replay_positions
from app.services.finance.domains.investments.loader import (
    InvestmentImportResult,
    import_investment_activities,
)
from app.services.finance.domains.investments.optum import (
    UnknownActivityTypeError,
    parse_optum_settled_transactions,
)
from app.services.finance.models import (
    FinanceHolding,
    FinanceSecurity,
    FinanceTrade,
)
from app.services.finance.service import FinanceService
from tests._services import Finds, Reruns
from tests._session import rows_of
from tests.services._finance_factories import seed_account

_FIXTURES = Path(__file__).parent / "finance" / "fixtures"


def _sample_text() -> str:
    return (_FIXTURES / "optum_hsa_sample.tsv").read_text()


_account = partial(seed_account, name="HSA", account_type="brokerage")

TICKERS = {
    "Schwab Small Cap Index": "SWSSX",
    "Vanguard Total Int Stk Idx Adm": "VTIAX",
    "Vanguard Total Intl Stk Idx I": "VTSNX",
}


class TestParseOptumSettledTransactions:
    def test_maps_canonical_types_and_signs(self) -> None:
        activities = parse_optum_settled_transactions(_sample_text())

        assert len(activities) == 7
        read = {
            (a.raw_type, a.trade_type, a.subtype, a.units, a.amount_cents)
            for a in activities
        }
        assert {
            # Positive: value entering. Negative: shares leaving.
            ("CONVERSION BALANCE", "transfer_in", None, Decimal("50.000"), 150_000),
            (
                "SALE OF RECORDKEEPING FEE",
                "fee",
                "recordkeeping_fee",
                Decimal("-0.150"),
                -450,
            ),
            ("REINVESTED DIVIDEND", "reinvest", None, Decimal("3.500"), 13_300),
            (
                "SALE DUE TO FUND EXCHANGE",
                "sell",
                "fund_exchange",
                Decimal("-55.500"),
                -160_950,
            ),
            (
                "PURCHASE DUE TO FUND EXCHANGE",
                "buy",
                "fund_exchange",
                Decimal("14.000"),
                160_950,
            ),
        } <= read

    def test_unknown_activity_type_raises(self) -> None:
        bogus = (
            "Settled Transactions 01/01/2020 to 08/10/2026\n"
            "Transaction Date\tDescription\tType\tUnits\tPrice\tTotal Amount\n"
            "01/01/2024\tSome Fund\tMYSTERY MEAT\t1\t$1.00\t$1.00\n"
        )
        with pytest.raises(UnknownActivityTypeError):
            parse_optum_settled_transactions(bogus)


class TestReplayPositions:
    def test_replays_to_the_stated_ending_shares(self) -> None:
        activities = parse_optum_settled_transactions(_sample_text())
        positions = replay_positions(activities)
        # Schwab: conversion 50.000 + buy 2.500 - fee 0.150 + dividend 3.500
        assert positions["Schwab Small Cap Index"] == Decimal("55.850")
        # Admiral share class fully exchanged away -> zero.
        assert positions["Vanguard Total Int Stk Idx Adm"] == Decimal("0.000")
        # International fund receives the exchange-in.
        assert positions["Vanguard Total Intl Stk Idx I"] == Decimal("14.000")


async def _load(
    db: AsyncSession, account_id: int, tickers: dict[str, str] | None = None
) -> InvestmentImportResult:
    return await import_investment_activities(
        db,
        owner_user_id=1,
        account_id=account_id,
        activities=parse_optum_settled_transactions(_sample_text()),
        security_tickers=tickers,
    )


class TestTheSameActivitiesAgain(Reruns):
    writes = (FinanceTrade, FinanceSecurity, FinanceHolding)
    later: ClassVar[dict[str, str] | None] = TICKERS

    async def given(self, db: AsyncSession) -> None:
        self.account_id = (await _account(FinanceService(db))).id
        self.tickers: dict[str, str] | None = TICKERS

    async def run(self, db: AsyncSession) -> None:
        self.result = await _load(db, self.account_id, self.tickers)
        self.tickers = self.later

    async def test_it_tells_what_it_added_and_what_it_knew(
        self, async_db_session: AsyncSession
    ) -> None:
        db = async_db_session
        await self.given(db)

        await self.run(db)
        assert self.result.trades_inserted == 7
        assert self.result.securities_created == 3
        trades = await rows_of(db, FinanceTrade)
        assert {t.source for t in trades} == {"csv"}
        securities = await rows_of(db, FinanceSecurity)
        assert {s.ticker for s in securities} == set(TICKERS.values())
        assert {t.security_id for t in trades} == {s.id for s in securities}

        await self.run(db)
        assert (self.result.trades_inserted, self.result.trades_updated) == (0, 7)
        assert (self.result.securities_created, self.result.securities_matched) == (
            0,
            3,
        )


class TestTheSameActivitiesWithoutTheirTickers(TestTheSameActivitiesAgain):
    """The CLI's first import supplies real tickers (--ticker flags); the
    endpoint's later re-imports supply none (the UI has no field for them).
    Each fund must resolve back to the SAME security by name, not mint a
    second placeholder-ticker row and repoint every trade at it. Confirmed
    live: doing exactly this doubled a real account's balance by creating
    five parallel holdings rows."""

    later = None


class TestListedTrades(Finds):
    """Import into a scratch account, remove the account, and nothing of it
    shows anywhere, including the unscoped trades feed, which (unlike
    transactions) used to keep serving a removed account's rows."""

    async def put(self, db: AsyncSession, place: Any) -> FinanceTrade:
        account = await _account(FinanceService(db), owner_user_id=place)
        trade = FinanceTrade(
            owner_user_id=place,
            account_id=account.id,
            source="csv",
            type="buy",
            trade_date=date(2026, 7, 1),
        )
        db.add(trade)
        await db.flush()
        return trade

    async def find(self, db: AsyncSession, place: Any, row: Any) -> list[int]:
        trades = await FinanceService(db).list_trades(owner_user_id=place)
        return [trade.id for trade in trades]

    async def delete(self, db: AsyncSession, row: Any) -> None:
        # A trade goes with its account.
        await FinanceService(db).soft_delete_account(
            row.account_id, owner_user_id=row.owner_user_id
        )
