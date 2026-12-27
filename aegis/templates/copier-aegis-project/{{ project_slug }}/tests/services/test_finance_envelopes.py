"""Envelopes: virtual sub-accounts (an allowance the kid draws down).

Same account-as-carrier design as goals - hidden manual account, balance
and history on valuations - but balances move BOTH directions and there
is no target/progress framing. The net-worth/listing exclusion is pinned
here too: envelope money physically sits in real cash already.
"""

from datetime import date
from typing import Any

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.finance.domains.planning.envelopes import (
    ENVELOPE_ACCOUNT_TYPE,
    EnvelopeMeta,
    envelope_metadata,
    set_envelope_metadata,
)
from app.services.finance.models import FinanceAccount
from app.services.finance.service import FinanceService
from tests._services import Finds
from tests._session import in_turn
from tests.services._finance_factories import seed_account as _account
from tests.services._finance_factories import seed_stream


async def _balance(svc: FinanceService, account_id: int) -> int:
    account = await svc.get_account(account_id, owner_user_id=1)
    assert account is not None
    return account.current_balance


async def _paid(svc: FinanceService) -> None:
    """A household with $5,000 a month coming in."""
    account = await _account(svc)
    await seed_stream(
        svc,
        name="Paycheck",
        direction="inflow",
        expected_amount=500_000,
        next_expected_date=date(2026, 8, 15),
        account_id=account.id,
    )


class TestMetadataContract:
    def test_round_trip(self) -> None:
        written = set_envelope_metadata(
            {"neighbour": "kept"}, monthly_credit=4_000, auto_credit=True
        )
        meta = envelope_metadata(written)
        assert meta == EnvelopeMeta(monthly_credit=4_000, auto_credit=True)
        assert written["neighbour"] == "kept"

    def test_stored_shape_is_json_native(self) -> None:
        """The stored form is the storage contract: plain JSON keys and
        values, no model objects leaking into ``metadata_``."""
        written = set_envelope_metadata(
            None, monthly_credit=4_000, auto_credit=True, cadence="weekly"
        )
        assert written == {
            "envelope": True,
            "envelope_monthly_credit": 4_000,
            "envelope_auto_credit": True,
            "envelope_credit_cadence": "weekly",
        }

    def test_defaults(self) -> None:
        meta = envelope_metadata(set_envelope_metadata(None))
        assert meta is not None
        assert meta.monthly_credit is None
        assert meta.auto_credit is False

    def test_not_an_envelope_reads_none(self) -> None:
        assert envelope_metadata(None) is None
        assert envelope_metadata({"goal_target_amount": 100}) is None

    def test_negative_credit_rejected(self) -> None:
        with pytest.raises(ValueError):
            set_envelope_metadata(None, monthly_credit=-1)


class TestEnvelopeAccounts:
    @pytest.mark.asyncio
    async def test_create_and_exclusion_pins(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        await _account(svc, current_balance=100_000)
        envelope = await svc.create_envelope(
            owner_user_id=1, name="Allowance", monthly_credit=4_000
        )
        await async_db_session.commit()
        assert envelope.account_type == ENVELOPE_ACCOUNT_TYPE
        assert envelope.is_hidden is True

        net_worth = await svc.get_net_worth(owner_user_id=1)
        assert net_worth.total_assets_amount == 100_000
        accounts, total = await svc.list_accounts(owner_user_id=1)
        assert total == 1

    @pytest.mark.asyncio
    async def test_list_envelopes_finds_only_envelopes(
        self, svc: FinanceService
    ) -> None:
        await svc.create_envelope(owner_user_id=1, name="Allowance")
        await svc.create_virtual_goal(
            owner_user_id=1, name="Vacation", target_amount=300_000
        )
        envelopes = await svc.list_envelopes(owner_user_id=1)
        assert [e.name for e in envelopes] == ["Allowance"]


class TestMyEnvelopes(Finds):
    async def put(self, db: AsyncSession, place: Any) -> FinanceAccount:
        return await FinanceService(db).create_envelope(owner_user_id=place, name="E")

    async def find(self, db: AsyncSession, place: Any, row: Any) -> list[Any]:
        return [
            e.id for e in await FinanceService(db).list_envelopes(owner_user_id=place)
        ]


class TestAutoCredit:
    @in_turn
    @pytest.mark.parametrize(
        ("cadence", "days"),
        [
            ("monthly", [date(2026, 9, 1), date(2026, 9, 20), date(2026, 10, 1)]),
            # A Monday, the Wednesday of its week, the next Monday.
            ("weekly", [date(2026, 8, 10), date(2026, 8, 12), date(2026, 8, 17)]),
        ],
    )
    async def test_it_books_once_a_period(
        self, svc: FinanceService, cadence: str, days: list[date]
    ) -> None:
        envelope = await svc.create_envelope(
            owner_user_id=1, name="Allowance", monthly_credit=4_000, cadence=cadence
        )
        await svc.set_envelope_auto_credit(envelope.id, True, owner_user_id=1)

        booked = [
            await svc.auto_credit_envelopes(owner_user_id=1, today=day) for day in days
        ]

        assert booked == [1, 0, 1]
        assert await _balance(svc, envelope.id) == 8_000

    @pytest.mark.asyncio
    async def test_auto_off_or_no_credit_skipped(self, svc: FinanceService) -> None:
        await svc.create_envelope(
            owner_user_id=1, name="Quiet", monthly_credit=4_000
        )  # auto off (default)
        no_amount = await svc.create_envelope(owner_user_id=1, name="Empty")
        await svc.set_envelope_auto_credit(no_amount.id, True, owner_user_id=1)
        booked = await svc.auto_credit_envelopes(
            owner_user_id=1, today=date(2026, 9, 1)
        )
        assert booked == 0


class TestEnvelopesJoinTheEquation:
    """Auto-credit envelopes are spoken-for money: the allowance leaves
    the spendable month whether or not anyone clicks."""

    @pytest.mark.asyncio
    async def test_auto_envelopes_subtract_from_the_month(
        self, svc: FinanceService
    ) -> None:
        await _paid(svc)
        auto = await svc.create_envelope(
            owner_user_id=1, name="Allowance", monthly_credit=4_000
        )
        await svc.set_envelope_auto_credit(auto.id, True, owner_user_id=1)
        # A manual envelope asks nothing of the equation.
        await svc.create_envelope(
            owner_user_id=1, name="Repairs", monthly_credit=10_000
        )

        stats = (await svc.budget_summary(owner_user_id=1)).stats

        assert stats.envelopes_total == 4_000
        assert stats.month_net == 500_000 - 4_000
        assert (
            stats.income_total
            - stats.fixed_total
            - stats.flexible_allocated
            - stats.goals_total
            - stats.envelopes_total
            == stats.month_net
        )


class TestWeeklyCadence:
    """The allowance is weekly in this house: envelopes carry a credit
    cadence, the job books per period (idempotent within it), and the
    equation counts the monthly equivalent."""

    def test_metadata_round_trips_cadence(self) -> None:
        meta = envelope_metadata(
            set_envelope_metadata(None, monthly_credit=1_000, cadence="weekly")
        )
        assert meta is not None and meta.cadence == "weekly"
        # Old envelopes with no cadence read monthly.
        legacy = envelope_metadata(set_envelope_metadata(None, monthly_credit=1_000))
        assert legacy is not None and legacy.cadence == "monthly"
        with pytest.raises(ValueError):
            set_envelope_metadata(None, cadence="fortnightly-ish")

    @pytest.mark.asyncio
    async def test_the_equation_counts_the_monthly_equivalent(
        self, svc: FinanceService
    ) -> None:
        await _paid(svc)
        envelope = await svc.create_envelope(
            owner_user_id=1, name="Allowance", monthly_credit=1_000, cadence="weekly"
        )
        await svc.set_envelope_auto_credit(envelope.id, True, owner_user_id=1)

        stats = (await svc.budget_summary(owner_user_id=1)).stats
        # $10/week at the same weekly->monthly factor bills use.
        assert stats.envelopes_total == int(1_000 * 52 / 12)


class TestSeedMoney:
    @pytest.mark.asyncio
    async def test_an_envelope_can_be_born_with_money(
        self, svc: FinanceService
    ) -> None:
        envelope = await svc.create_envelope(
            owner_user_id=1,
            name="Vacation spending",
            starting_balance=300_000,
        )
        assert await _balance(svc, envelope.id) == 300_000
