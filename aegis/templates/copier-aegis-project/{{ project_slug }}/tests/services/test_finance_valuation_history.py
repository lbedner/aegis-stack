"""Valuation history: a dated series per source, and which one drives the balance.

``finance_valuation`` is keyed ``(account_id, as_of_date, source)``, so
Zillow, Redfin and an appraisal can all hold an opinion about the same day.
That makes "what is this house worth" ambiguous, and the account balance has
to answer it deterministically rather than by write order.
"""

from datetime import date
from typing import ClassVar

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.finance.domains.ledger.properties import (
    PROPERTY_ACCOUNT_TYPE,
    property_metadata,
)
from app.services.finance.models import FinanceAccount, FinanceValuation
from app.services.finance.service import FinanceService
from tests._services import Reruns
from tests._session import in_turn
from tests.services._finance_factories import seed_account

JUN, JUL, AUG = (date(2026, month, 1) for month in (6, 7, 8))


async def _house(svc: FinanceService) -> FinanceAccount:
    return await seed_account(svc, "The house", PROPERTY_ACCOUNT_TYPE)


@pytest.fixture
async def house(svc: FinanceService) -> FinanceAccount:
    return await _house(svc)


class TestBulkIngest(Reruns):
    """A re-paste of a longer window must not double the history."""

    writes = (FinanceValuation, FinanceAccount)
    # When the balance was last set moves with each paste.
    touches: ClassVar[set[str]] = {"updated_at", "balance_as_of"}

    async def given(self, db: AsyncSession) -> None:
        self.house = await _house(FinanceService(db))

    async def run(self, db: AsyncSession) -> None:
        self.result = await FinanceService(db).ingest_valuations(
            self.house.id,
            owner_user_id=1,
            rows=[(AUG, 71_120_000), (JUL, 70_850_000), (JUN, 71_150_000)],
            source="zillow",
            is_estimate=True,
        )

    async def test_a_series_lands_as_dated_rows_that_a_later_one_corrects(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        await self.given(async_db_session)
        await self.run(async_db_session)
        assert self.result.added == 3

        again = await svc.ingest_valuations(
            self.house.id, owner_user_id=1, rows=[(AUG, 71_500_000)], source="zillow"
        )

        assert (again.added, again.updated) == (0, 1)
        series = await svc.list_valuations(self.house.id, owner_user_id=1)
        assert [(v.as_of_date, v.value) for v in series] == [
            (JUN, 71_150_000),
            (JUL, 70_850_000),
            (AUG, 71_500_000),
        ]
        assert {v.source for v in series} == {"zillow"}
        assert all(v.is_estimate for v in series[:2])

    @in_turn
    async def test_two_sources_coexist_on_one_date(
        self, svc: FinanceService, house: FinanceAccount
    ) -> None:
        """Your own figure and a Zestimate for the same day are two rows,
        not a fight over one."""
        for source, cents in (("zillow", 71_120_000), ("manual", 69_000_000)):
            await svc.ingest_valuations(
                house.id, owner_user_id=1, rows=[(AUG, cents)], source=source
            )

        series = await svc.list_valuations(house.id, owner_user_id=1)
        assert {v.source: v.value for v in series} == {
            "zillow": 71_120_000,
            "manual": 69_000_000,
        }


@in_turn
@pytest.mark.parametrize(
    ("preferred", "balance"),
    [
        # The newest row wins.
        (None, 69_000_000),
        # A second source landing later must not silently reprice the largest
        # asset on the balance sheet.
        ("zillow", 71_120_000),
        # A preference set before that source has ever posted must not blank
        # the balance.
        ("kbb", 69_000_000),
    ],
)
async def test_the_preferred_source_decides_the_balance_if_it_has_spoken(
    preferred: str | None,
    balance: int,
    svc: FinanceService,
    async_db_session: AsyncSession,
    house: FinanceAccount,
) -> None:
    if preferred is not None:
        await svc.set_property_details(
            house.id, owner_user_id=1, preferred_valuation_source=preferred
        )
        meta = property_metadata(house.metadata_)
        assert meta is not None
        assert meta.preferred_valuation_source == preferred

    for source, day, cents in (
        ("zillow", JUL, 71_120_000),
        ("manual", AUG, 69_000_000),
    ):
        await svc.ingest_valuations(
            house.id, owner_user_id=1, rows=[(day, cents)], source=source
        )

    await async_db_session.refresh(house)
    assert house.current_balance == balance
