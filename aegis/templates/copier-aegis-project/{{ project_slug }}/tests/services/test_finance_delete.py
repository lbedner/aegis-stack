"""Deleting a transaction: the one ledger object that had no delete verb.

Soft delete (``deleted_at``), matching accounts and bills - every read
path already filters it, so a deleted row vanishes from the register,
budgets, and projections without any recompute step. The rules pinned
here are the linked-row ones: a transfer survivor is unpaired (the money
movement on the other account still happened), and a split parent takes
its split lines with it.
"""

from datetime import date
from typing import Any

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.finance.models import FinanceTransaction, FinanceTransactionSplit
from app.services.finance.service import FinanceService
from tests._services import Finds
from tests._session import rows_of
from tests.services._finance_factories import seed_account as _account
from tests.services._finance_factories import seed_txn as _txn

DAY = date(2026, 8, 1)


class TestTheRegister(Finds):
    """What was deleted leaves it, and only its owner deletes."""

    async def put(self, db: AsyncSession, place: Any) -> FinanceTransaction:
        svc = FinanceService(db)
        account = await _account(svc, owner_user_id=place)
        return await _txn(svc, account.id, -1_000, DAY, owner_user_id=place)

    async def find(self, db: AsyncSession, place: Any, row: Any) -> list[Any]:
        rows, total = await FinanceService(db).list_transactions(owner_user_id=place)
        assert total == len(rows)
        return [r.id for r in rows]

    async def delete(self, db: AsyncSession, row: Any) -> None:
        delete = FinanceService(db).soft_delete_transactions
        owners = (row.owner_user_id + 1, row.owner_user_id, row.owner_user_id)
        gone = [await delete([row.id], owner_user_id=owner) for owner in owners]
        # Someone else's, its owner's, and again: a no-op.
        assert gone == [0, 1, 0]


class TestTheRegisterOfARemovedAccount(TestTheRegister):
    """Its rows are kept (history, and a bank linked again finds them), and
    no longer listed."""

    async def delete(self, db: AsyncSession, row: Any) -> None:
        await FinanceService(db).soft_delete_account(
            row.account_id, owner_user_id=row.owner_user_id
        )
        assert row.deleted_at is None


async def _transfer(
    svc: FinanceService, db: AsyncSession
) -> tuple[FinanceTransaction, FinanceTransaction]:
    """A card payment: both legs, paired."""
    checking, card = await _account(svc), await _account(svc, "Card")
    out_leg = await _txn(svc, checking.id, -50_000, DAY, name="Payment out")
    in_leg = await _txn(svc, card.id, 50_000, DAY, name="Payment in")
    out_leg.is_transfer = in_leg.is_transfer = True
    out_leg.transfer_pair_transaction_id = in_leg.id
    in_leg.transfer_pair_transaction_id = out_leg.id
    await db.flush()
    return out_leg, in_leg


class TestLinkedRows:
    @pytest.mark.asyncio
    async def test_deleting_one_transfer_leg_unpairs_the_survivor(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """The other account's money movement still happened - it comes
        back into view as a normal row instead of staying hidden as half
        of a pair that no longer exists."""
        out_leg, in_leg = await _transfer(svc, async_db_session)

        await svc.soft_delete_transactions([out_leg.id], owner_user_id=1)

        rows, total = await svc.list_transactions(owner_user_id=1)
        assert total == 1
        survivor = rows[0]
        assert survivor.id == in_leg.id
        assert survivor.is_transfer is False
        assert survivor.transfer_pair_transaction_id is None

    @pytest.mark.asyncio
    async def test_deleting_both_legs_together_unpairs_nothing_back(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        out_leg, in_leg = await _transfer(svc, async_db_session)

        deleted = await svc.soft_delete_transactions(
            [out_leg.id, in_leg.id], owner_user_id=1
        )

        assert deleted == 2
        _rows, total = await svc.list_transactions(
            owner_user_id=1, include_transfers=True
        )
        assert total == 0

    @pytest.mark.asyncio
    async def test_a_split_parent_takes_its_lines_with_it(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        account = await _account(svc)
        parent = await svc.create_transaction(
            account_id=account.id,
            amount=-10_000,
            txn_date=DAY,
            owner_user_id=1,
            name="Split parent",
            is_split=True,
        )
        async_db_session.add(
            FinanceTransactionSplit(
                parent_transaction_id=parent.id,
                owner_user_id=1,
                amount=-10_000,
                sort_order=0,
            )
        )
        await async_db_session.flush()

        await svc.soft_delete_transactions([parent.id], owner_user_id=1)

        assert await rows_of(async_db_session, FinanceTransactionSplit) == []
