"""Pausing a bill: a stated, self-expiring silence.

"I know I need to pause some investments for a few months." A pause is
``paused_until`` on the stream - lazy by design, nothing ever un-sets
it; the day the date passes, every consumer's comparison flips on its
own. One predicate feeds every surface, because the money math
disagreeing with itself is exactly what mute taught us: a muted bill
vanished from the forecast but kept counting in the Bills total, so the
header and the Projected tab told different stories. The pause work
fixes that inconsistency for mute in the same pass.
"""

from datetime import date
from typing import Any

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.finance.domains.detection import generate_insights
from app.services.finance.domains.detection.insights import commitment_rollup, is_paused
from app.services.finance.models import FinanceInsight, FinanceRecurringStream
from app.services.finance.service import FinanceService
from tests._session import rows_of
from tests.services._finance_factories import seed_account as _account
from tests.services._finance_factories import seed_stream

TODAY = date(2026, 8, 9)
NOVEMBER = date(2026, 11, 1)


async def _bill(
    svc: FinanceService, *, until: date | None = None, **fields: Any
) -> FinanceRecurringStream:
    """A bill due on the 15th, paused when ``until`` says so."""
    account = await _account(svc)
    least: dict[str, Any] = {
        "name": "M1 Finance",
        "expected_amount": 30_000,
        "next_expected_date": date(2026, 8, 15),
        "account_id": account.id,
    }
    stream = await seed_stream(svc, **least | fields)
    if until is not None:
        await svc.pause_recurring(stream.id, until=until, owner_user_id=1)
    return stream


@pytest.mark.parametrize(
    ("until", "paused"),
    [
        (NOVEMBER, True),
        # "Until Nov 1" means active again ON Nov 1 - the lazy expiry that
        # makes a scheduler job unnecessary.
        (TODAY, False),
        (None, False),
    ],
)
def test_a_pause_lasts_up_to_its_day(until: date | None, paused: bool) -> None:
    stream = FinanceRecurringStream(
        owner_user_id=1,
        name="x",
        direction="outflow",
        frequency="monthly",
        source="user",
        paused_until=until,
    )
    assert is_paused(stream, TODAY) is paused


class TestTheMoneyMathAgrees:
    """One pause, every surface: rollup, verdict, forecast, income."""

    async def test_a_paused_bill_leaves_the_rollup_and_the_verdict(
        self, svc: FinanceService
    ) -> None:
        await _bill(svc, until=NOVEMBER)

        stats = (await svc.budget_summary(owner_user_id=1, today=TODAY)).stats

        assert (stats.fixed_total, stats.fixed_count) == (0, 0)

    async def test_a_muted_bill_leaves_the_rollup_too(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """Muting dropped a bill from the forecast but kept charging it in
        the Bills cell, so the header and Projected disagreed by the whole
        bill."""
        stream = await _bill(svc)
        assert commitment_rollup([stream])["monthly_total"] == 30_000
        await svc.mute_recurring(stream.id, owner_user_id=1)
        await async_db_session.refresh(stream)

        assert commitment_rollup([stream])["monthly_total"] == 0

    async def test_a_one_time_bill_is_no_monthly_cost(
        self, svc: FinanceService
    ) -> None:
        """ "About $X/month in recurring bills" answers what life costs per
        month: a debt paid back once is wrong in it at any weight."""
        stream = await _bill(svc, frequency="once")

        assert commitment_rollup([stream])["monthly_total"] == 0

    @pytest.mark.parametrize(
        ("today", "names"),
        [
            (TODAY, set()),
            # The whole point of a dated pause over mute: November arrives and
            # the bill walks back in without anyone touching anything.
            (date(2026, 11, 2), {"M1 Finance"}),
        ],
    )
    async def test_a_paused_bill_leaves_the_forecast_until_its_day(
        self, today: date, names: set[str], svc: FinanceService
    ) -> None:
        await _bill(svc, until=NOVEMBER)

        projection = await svc.project_balances(owner_user_id=1, today=today, days=30)

        assert {point.name for point in projection.points} == names

    async def test_paused_income_stops_counting(self, svc: FinanceService) -> None:
        await _bill(svc, until=NOVEMBER, expected_amount=500_000, direction="inflow")

        stats = (await svc.budget_summary(owner_user_id=1, today=TODAY)).stats

        assert stats.income_total == 0

    async def test_a_paused_bill_is_never_nagged_as_missed(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """A pause is "I know, stop telling me" - the missed-payment rule
        firing about it would be the nag the pause exists to silence."""
        overdue = date(2026, 7, 1)
        stream = await _bill(svc, until=NOVEMBER, next_expected_date=overdue)
        stream.status = "mature"
        async_db_session.add(stream)
        await async_db_session.flush()

        await generate_insights(
            async_db_session, owner_user_id=1, today=TODAY, lookback_days=0
        )

        assert await rows_of(async_db_session, FinanceInsight) == []


class TestPauseAndResume:
    async def test_wrong_owner_touches_nothing(self, svc: FinanceService) -> None:
        stream = await _bill(svc)

        refused = await svc.pause_recurring(stream.id, until=NOVEMBER, owner_user_id=99)

        assert refused is None
        assert stream.paused_until is None
