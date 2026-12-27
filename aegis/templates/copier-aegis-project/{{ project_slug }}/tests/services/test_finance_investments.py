"""Tests for the manual investments layer (securities, holdings, portfolio value).

Plain ``.py`` (the ``app.services.finance`` import only resolves in
finance-selected stacks). Runs against the in-memory SQLite async session from
conftest (FK enforcement ON), exercising the same ``FinanceService`` the API,
CLI, and dashboard use.
"""

from datetime import date
from functools import partial
from typing import Any

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.finance.domains.investments.securities import market_value_cents
from app.services.finance.models import FinanceHolding
from app.services.finance.service import FinanceService
from tests._services import Finds
from tests.services._finance_factories import seed_account

_account = partial(seed_account, name="Brokerage", account_type="brokerage")
_E8 = 10**8  # quantity scale: shares stored as shares * 1e8


@pytest.mark.parametrize(
    ("quantity_e8", "price", "scale", "cents"),
    [
        (10 * _E8, 15_000, 2, 150_000),  # 10 shares @ $150.00
        (int(2.5 * _E8), 1_000, 2, 2_500),  # 2.5 shares @ $10.00
        (10 * _E8, None, 2, 0),
        # 1,000,000 shares @ $1,234.5678. Float division of the ~1e22
        # numerator would lose integer precision; integer math is exact.
        (1_000_000 * _E8, 12_345_678, 4, 123_456_780_000),
        # Short 3 shares @ $10.005 = $30.015, rounded half away from zero.
        (-3 * _E8, 10_005, 3, -3_002),
    ],
)
def test_market_value_is_exact_cents(
    quantity_e8: int, price: int | None, scale: int, cents: int
) -> None:
    assert market_value_cents(quantity_e8, price, scale) == cents


class TestSecurities:
    async def test_get_or_create_is_idempotent_case_insensitive(
        self, svc: FinanceService
    ) -> None:
        first = await svc.get_or_create_security(ticker="aapl", name="Apple Inc.")
        again = await svc.get_or_create_security(ticker="AAPL")
        assert again.id == first.id  # same catalog row, not a duplicate
        assert first.ticker == "AAPL"  # normalized to upper


class TestProviderSecurityResolution:
    async def test_same_provider_id_updates_in_place(self, svc: FinanceService) -> None:
        first = await svc.upsert_provider_security(
            provider="plaid",
            provider_security_id="plaid-vti",
            ticker="VTI",
            name="Vanguard Total Stock Market ETF",
            figi="BBG000HT88C8",
            close_price=25_000,
        )
        again = await svc.upsert_provider_security(
            provider="plaid",
            provider_security_id="plaid-vti",
            ticker="VTI",
            name="Vanguard Total Stock Market",
            close_price=25_100,
        )
        assert again.id == first.id
        assert again.name == "Vanguard Total Stock Market"
        assert again.close_price == 25_100
        # A sync that omits the FIGI must not null out the merge key.
        assert again.figi == "BBG000HT88C8"

    async def test_partial_payload_does_not_erase_catalog_fields(
        self, svc: FinanceService
    ) -> None:
        """An activities row often carries only the provider security id
        (no pricing, sometimes no descriptives). Re-upserting from such a
        partial payload must not erase what a fuller sync already stored."""
        full = await svc.upsert_provider_security(
            provider="snaptrade",
            provider_security_id="sym-aapl",
            ticker="AAPL",
            name="Apple Inc.",
            security_type="cs",
            close_price=15_000,
        )
        partial = await svc.upsert_provider_security(
            provider="snaptrade",
            provider_security_id="sym-aapl",
        )
        assert partial.id == full.id
        assert partial.ticker == "AAPL"
        assert partial.name == "Apple Inc."
        assert partial.security_type == "cs"
        assert partial.close_price == 15_000

    async def test_figi_merges_across_providers(self, svc: FinanceService) -> None:
        """The FIN-25 contract: the same instrument reported by two
        aggregators resolves to ONE catalog row, keyed by FIGI."""
        plaid_row = await svc.upsert_provider_security(
            provider="plaid",
            provider_security_id="plaid-aapl",
            ticker="AAPL",
            name="Apple Inc.",
            figi="BBG000B9XRY4",
        )
        snaptrade_row = await svc.upsert_provider_security(
            provider="snaptrade",
            provider_security_id="c5f5b1b8-0000-4444-8888-123456789abc",
            ticker="AAPL",
            figi="BBG000B9XRY4",
            cusip="037833100",
        )
        assert snaptrade_row.id == plaid_row.id
        # First cataloger keeps the row identity; the newcomer fills gaps.
        assert snaptrade_row.provider == "plaid"
        assert snaptrade_row.provider_security_id == "plaid-aapl"
        assert snaptrade_row.cusip == "037833100"
        assert snaptrade_row.name == "Apple Inc."  # not clobbered by None

    async def test_cusip_fallback_when_figi_missing(self, svc: FinanceService) -> None:
        first = await svc.upsert_provider_security(
            provider="plaid",
            provider_security_id="plaid-bond",
            name="Some Corporate Bond",
            cusip="12345678X",
        )
        merged = await svc.upsert_provider_security(
            provider="snaptrade",
            provider_security_id="st-bond",
            cusip="12345678X",
        )
        assert merged.id == first.id

    async def test_no_identifiers_stays_provider_scoped(
        self, svc: FinanceService
    ) -> None:
        """Without a standard identifier there is nothing safe to merge on:
        two providers get two rows."""
        plaid_row = await svc.upsert_provider_security(
            provider="plaid", provider_security_id="plaid-mystery"
        )
        snaptrade_row = await svc.upsert_provider_security(
            provider="snaptrade", provider_security_id="st-mystery"
        )
        assert snaptrade_row.id != plaid_row.id


async def _hold(
    svc: FinanceService,
    account_id: int,
    day: date,
    shares: int,
    price: int,
    owner_user_id: int = 1,
) -> FinanceHolding:
    """Shares of one stock held on a day, at ``price`` cents."""
    aapl = await svc.get_or_create_security(ticker="AAPL")
    return await svc.upsert_holding(
        owner_user_id=owner_user_id,
        account_id=account_id,
        security_id=aapl.id,
        as_of_date=day,
        quantity_e8=shares * _E8,
        price=price,
    )


class TestCurrentHoldings(Finds):
    async def put(self, db: AsyncSession, place: Any) -> FinanceHolding:
        svc = FinanceService(db)
        account = await _account(svc, owner_user_id=place)
        return await _hold(svc, account.id, date(2026, 7, 1), 10, 15_000, place)

    async def find(self, db: AsyncSession, place: Any, row: Any) -> list[int]:
        held = await FinanceService(db).list_current_holdings(owner_user_id=place)
        return [holding.id for holding, _security, _value in held]

    async def delete(self, db: AsyncSession, row: Any) -> None:
        # Disconnecting a provider soft-deletes the account and leaves its
        # holding rows.
        await FinanceService(db).soft_delete_account(
            row.account_id, owner_user_id=row.owner_user_id
        )

    async def test_the_account_balance_follows_them(self, svc: FinanceService) -> None:
        account = await _account(svc)
        await _hold(svc, account.id, date(2026, 7, 1), 10, 15_000)

        refreshed = await svc.get_account(account.id, owner_user_id=1)
        assert refreshed is not None
        assert refreshed.current_balance == 150_000
        assert await svc.get_portfolio_value(owner_user_id=1) == 150_000

        await svc.soft_delete_account(account.id, owner_user_id=1)

        assert await svc.get_portfolio_value(owner_user_id=1) == 0

    @pytest.mark.parametrize("before", [date(2026, 7, 1), date(2026, 6, 1)])
    async def test_the_latest_word_on_a_stock_is_the_one_counted(
        self, before: date, svc: FinanceService
    ) -> None:
        """The same day again is a correction, a later day a newer snapshot;
        either way there is one position."""
        account = await _account(svc)
        await _hold(svc, account.id, before, 10, 14_000)
        await _hold(svc, account.id, date(2026, 7, 1), 12, 15_000)

        held = await svc.list_current_holdings(owner_user_id=1, account_id=account.id)

        assert [(h.quantity_e8, value) for h, _security, value in held] == [
            (12 * _E8, 180_000)  # 12 shares @ $150.00
        ]
