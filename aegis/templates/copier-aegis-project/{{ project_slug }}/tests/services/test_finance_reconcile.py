"""Account reconciliation (FIN-37).

The whole design is one invariant: reconciliation lives in BALANCE-space,
never spend-space. The delta lands as a transfer-flagged adjustment (or a
valuation when there is no register), so charts, detection, insights, and
budget math never see a fake expense - these tests pin each of those
invisibility claims, plus idempotency and the import-pipeline guard.
"""

from datetime import date
from typing import Any

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.finance.adapters.importers.base import ParsedTransaction
from app.services.finance.adapters.importers.imports import plan_transactions
from app.services.finance.domains.detection import detect_transfers
from app.services.finance.domains.ledger.accounts import RECONCILE_MARKER
from app.services.finance.models import (
    FinanceAccount,
    FinanceTransaction,
    FinanceValuation,
)
from app.services.finance.service import FinanceService
from tests._session import in_turn, rows_of
from tests.services._finance_factories import seed_account, seed_txn

STATEMENT_DAY = date(2026, 8, 1)
REGISTER = 70_000


@pytest.fixture
async def account(svc: FinanceService) -> FinanceAccount:
    """A tiny register: +$1,000 pay, -$300 rent."""
    account = await seed_account(svc)
    await seed_txn(svc, account.id, 100_000, date(2026, 7, 20), name="Payroll")
    await seed_txn(svc, account.id, -30_000, date(2026, 7, 25), name="Rent")
    return account


async def _reconcile(svc: FinanceService, account: FinanceAccount, cents: int) -> Any:
    return await svc.reconcile_account(
        account.id,
        owner_user_id=1,
        statement_date=STATEMENT_DAY,
        statement_balance=cents,
    )


async def _adjustments(db: AsyncSession) -> list[FinanceTransaction]:
    return [
        row
        for row in await rows_of(db, FinanceTransaction)
        if row.external_id_source == RECONCILE_MARKER and row.deleted_at is None
    ]


class TestReconcileAdjustment:
    async def test_adjustment_fixes_register_and_stays_out_of_spend(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        account: FinanceAccount,
    ) -> None:
        statement = REGISTER - 12_345  # the bank says we have less
        spent = [await svc.spending_summary(owner_user_id=1, month="2026-08")]

        result = await _reconcile(svc, account, statement)

        assert result is not None and result.applied
        assert result.delta == -12_345
        # The register now agrees with the statement...
        assert await svc.register_balance_as_of(account.id, STATEMENT_DAY) == statement
        (adjustment,) = await _adjustments(async_db_session)
        assert adjustment.id == result.adjustment_transaction_id
        assert adjustment.is_transfer is True
        # ...and spending never saw the correction (transfers excluded).
        spent.append(await svc.spending_summary(owner_user_id=1, month="2026-08"))
        assert spent[1] == spent[0]
        # Headline balance + waterline follow the statement.
        assert account.current_balance == statement
        assert account.metadata_["reconciled_through"] == STATEMENT_DAY.isoformat()

    @in_turn
    async def test_a_date_has_one_adjustment_however_often_it_is_reconciled(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        account: FinanceAccount,
    ) -> None:
        """The same row, re-measured; never stacked. A statement that exactly
        matches removes it outright."""
        first = await _reconcile(svc, account, REGISTER - 5_000)

        for statement, delta in (
            (REGISTER - 5_000, -5_000),
            (REGISTER - 9_000, -9_000),
        ):
            again = await _reconcile(svc, account, statement)
            assert again.delta == delta
            assert again.adjustment_transaction_id == first.adjustment_transaction_id
            (adjustment,) = await _adjustments(async_db_session)
            assert adjustment.amount == delta

        matching = await _reconcile(svc, account, REGISTER)
        assert (matching.delta, matching.adjustment_transaction_id) == (0, None)
        assert await _adjustments(async_db_session) == []

    async def test_import_inserts_beside_adjustment_never_edits_it(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        account: FinanceAccount,
    ) -> None:
        """LANE-3 edit matching must not claim an adjustment: an import row
        landing on its (date, amount) is new money, not a rename of the
        correction."""
        result = await _reconcile(svc, account, REGISTER - 12_345)

        plan = await plan_transactions(
            async_db_session,
            owner_user_id=1,
            parsed=[
                ParsedTransaction(
                    date=STATEMENT_DAY,
                    amount=result.delta,
                    name="Some Real Merchant",
                    source="qif",
                )
            ],
            default_account_id=account.id,
        )

        assert [row.status for row in plan.rows] == ["inserted"]

    async def test_transfer_pairing_never_claims_an_adjustment(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        account: FinanceAccount,
    ) -> None:
        """detect_transfers filters ``is_transfer`` rows out of its
        candidates, so an adjustment can never be paired as a transfer leg
        - pin it in case that filter ever loosens."""
        savings = await seed_account(svc, "Savings", "savings")
        await _reconcile(svc, account, REGISTER - 12_345)
        # A same-day opposite leg that WOULD pair with the adjustment.
        await seed_txn(svc, savings.id, 12_345, STATEMENT_DAY, name="Transfer in")

        await detect_transfers(async_db_session, owner_user_id=1)

        (adjustment,) = await _adjustments(async_db_session)
        assert adjustment.transfer_group_id is None


async def test_no_register_routes_to_valuation(
    svc: FinanceService, async_db_session: AsyncSession
) -> None:
    house = await seed_account(svc, "House", "property")

    result = await _reconcile(svc, house, 565_000_00)

    assert result.route == "valuation"
    assert result.adjustment_transaction_id is None
    (valuation,) = await rows_of(async_db_session, FinanceValuation)
    assert (valuation.account_id, valuation.value) == (house.id, 565_000_00)
    # No transaction was minted - the register stays empty.
    assert await rows_of(async_db_session, FinanceTransaction) == []
    assert house.current_balance == 565_000_00
    assert house.metadata_["reconciled_through"] == STATEMENT_DAY.isoformat()


async def test_preview_writes_nothing(
    svc: FinanceService, async_db_session: AsyncSession, account: FinanceAccount
) -> None:
    preview = await svc.reconcile_preview(
        account.id,
        owner_user_id=1,
        statement_date=STATEMENT_DAY,
        statement_balance=REGISTER - 12_345,
    )

    assert (preview.delta, preview.applied) == (-12_345, False)
    assert await _adjustments(async_db_session) == []
    assert "reconciled_through" not in (account.metadata_ or {})
