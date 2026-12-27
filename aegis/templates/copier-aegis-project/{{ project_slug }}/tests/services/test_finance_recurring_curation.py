"""Tests for recurring-stream curation: manual bills/income + confirm/mute."""

from datetime import date
from typing import Any

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.finance.models import FinanceRecurringStream
from app.services.finance.service import FinanceService
from tests._services import Finds
from tests.services._finance_factories import seed_account, seed_stream, seed_txn


async def _rent(svc: FinanceService, **fields: Any) -> FinanceRecurringStream:
    least: dict[str, Any] = {
        "name": "Rent",
        "expected_amount": 185_000,
        "next_expected_date": date(2026, 8, 1),
    }
    return await seed_stream(svc, **least | fields)


class TestListedStreams(Finds):
    async def put(self, db: AsyncSession, place: Any) -> FinanceRecurringStream:
        return await _rent(FinanceService(db), owner_user_id=place)

    async def find(self, db: AsyncSession, place: Any, row: Any) -> list[int]:
        streams = await FinanceService(db).list_recurring(owner_user_id=place)
        return [stream.id for stream in streams]

    async def test_the_soonest_is_first(self, svc: FinanceService) -> None:
        await _rent(svc, name="Paycheck", next_expected_date=date(2026, 8, 8))
        await _rent(svc)

        streams = await svc.list_recurring(owner_user_id=1)

        assert [s.name for s in streams] == ["Rent", "Paycheck"]


class TestManualStreams:
    async def test_create_a_manual_bill(self, svc: FinanceService) -> None:
        stream = await _rent(svc)

        assert stream.source == "user"
        assert stream.is_user_confirmed is True
        assert stream.status == "mature"
        assert stream.is_active is True
        assert stream.amount_is_variable is False
        assert stream.average_amount == 185_000

    async def test_standalone_owner_stores_under_the_sentinel(
        self, svc: FinanceService
    ) -> None:
        """NULL-owner installs store streams under 0, like insights do."""
        stream = await _rent(svc, owner_user_id=None)
        assert stream.owner_user_id == 0

    async def test_invalid_direction_is_refused(self, svc: FinanceService) -> None:
        with pytest.raises(ValueError, match="direction must be one of"):
            await _rent(svc, direction="sideways")


class TestConfirmAndMute:
    async def test_confirm_marks_a_detected_stream(self, svc: FinanceService) -> None:
        detected = await _rent(svc)
        detected.is_user_confirmed = False

        confirmed = await svc.confirm_recurring(detected.id, owner_user_id=1)

        assert confirmed is not None and confirmed.is_user_confirmed is True

    async def test_unmute_reverses_mute(self, svc: FinanceService) -> None:
        stream = await _rent(svc)

        muted = await svc.mute_recurring(stream.id, owner_user_id=1)
        assert muted is not None and muted.is_muted is True

        unmuted = await svc.unmute_recurring(stream.id, owner_user_id=1)
        assert unmuted is not None and unmuted.is_muted is False


async def test_a_stream_of_transfers_is_told_from_a_bill(
    svc: FinanceService, async_db_session: AsyncSession
) -> None:
    """A monthly card-payment stream is an internal transfer, not a bill:
    it must not appear in Bills & Income nor inflate the monthly cost."""
    account = await seed_account(svc)
    bill = await _rent(svc)
    card_payment = await _rent(svc, name="AUTOPAY PAYMENT THANK YOU")
    for stream, is_transfer in ((bill, False), (card_payment, True)):
        leg = await seed_txn(svc, account.id, -185_000, date(2026, 7, 1))
        leg.is_transfer = is_transfer
        leg.recurring_stream_id = stream.id
    await async_db_session.flush()

    found = await svc.transfer_stream_ids([bill.id, card_payment.id])

    assert set(found) == {card_payment.id}


async def test_category_comes_from_the_dominant_member_transaction(
    svc: FinanceService, async_db_session: AsyncSession
) -> None:
    """A stream's own ``category_id`` is a provider field the local
    detector never fills, so the category is read off its member
    transactions - the most common one wins."""
    account = await seed_account(svc)
    stream = await _rent(svc, name="ComEd")
    utilities = await svc.get_or_create_category_from_hint("Bills & Utilities:Power")
    stray = await svc.get_or_create_category_from_hint("Shopping:Misc")
    for day, category in ((1, utilities), (2, utilities), (3, stray)):
        txn = await seed_txn(
            svc, account.id, -10_000, date(2026, 7, day), category_id=category.id
        )
        txn.recurring_stream_id = stream.id
    await async_db_session.flush()

    assert await svc.stream_category_names([stream.id]) == {stream.id: utilities.name}
    assert await svc.stream_category_names([]) == {}
