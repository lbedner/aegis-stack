"""The structural contract: one table, two regimes.

THE RECORD  - ``source='user'`` or ``is_user_confirmed``. The user's.
              Detection never reads, writes, revives, or counts them.
PROPOSALS   - everything else. Detection owns them outright: every pass
              REBUILDS them from current evidence and hard-deletes any it
              did not regenerate. A proposal row is never load-bearing.

This replaces the zombie apparatus (soft-delete + watermark + revival +
release + prune) that produced immortal rows: a stream could only die
through a four-link chain, any broken link made it immortal, and revival
had three doors. Under rebuild there is nothing to revive - stale rows
simply are not regenerated.
"""

from datetime import date

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.time import utcnow
from app.services.finance.domains.detection import (
    commitment_rollup,
    declare_recurring,
    detect_recurring,
)
from app.services.finance.models import FinanceRecurringStream, FinanceTransaction
from app.services.finance.service import FinanceService
from tests._services import Reruns
from tests._session import rows_of
from tests.services._finance_factories import seed_account as _account
from tests.services._finance_factories import seed_spend_series as _spend
from tests.services._finance_factories import seed_stream

TODAY = date(2026, 8, 3)


async def _rows(db: AsyncSession) -> list[FinanceRecurringStream]:
    return await rows_of(db, FinanceRecurringStream)


async def _rebuild(db: AsyncSession) -> None:
    await detect_recurring(db, owner_user_id=1, today=TODAY)


async def _rhythm(db: AsyncSession) -> list[FinanceTransaction]:
    """What a proposal is made from."""
    svc = FinanceService(db)
    account = await _account(svc)
    return await _spend(svc, account.id, [date(2026, m, 9) for m in range(1, 8)])


@pytest.fixture
async def rhythm(async_db_session: AsyncSession) -> list[FinanceTransaction]:
    return await _rhythm(async_db_session)


@pytest.fixture
async def proposal(
    async_db_session: AsyncSession, rhythm: list[FinanceTransaction]
) -> FinanceRecurringStream:
    await _rebuild(async_db_session)
    (row,) = await _rows(async_db_session)
    return row


class TestProposalsAreRebuilt(Reruns):
    """Same evidence -> same row updated in place, not a delete+insert
    churning ids (the UI holds ids across a reload)."""

    writes = (FinanceRecurringStream, FinanceTransaction)

    async def given(self, db: AsyncSession) -> None:
        await _rhythm(db)

    async def run(self, db: AsyncSession) -> None:
        await _rebuild(db)

    @pytest.mark.parametrize("dismissed", [False, True])
    async def test_one_whose_evidence_is_gone_is_hard_deleted(
        self,
        dismissed: bool,
        async_db_session: AsyncSession,
        rhythm: list[FinanceTransaction],
        proposal: FinanceRecurringStream,
    ) -> None:
        """No debris. A proposal that stops being justified does not linger
        as a soft-deleted ghost holding a unique key - it is GONE, and so is
        the dismissal of something no longer proposed."""
        proposal.is_muted = dismissed
        for txn in rhythm:
            txn.deleted_at = utcnow()
        await async_db_session.flush()

        await _rebuild(async_db_session)

        assert await _rows(async_db_session) == []


class TestDismissalsSurvive:
    async def test_a_muted_proposal_stays_muted_through_rebuilds(
        self, async_db_session: AsyncSession, proposal: FinanceRecurringStream
    ) -> None:
        proposal.is_muted = True
        await async_db_session.flush()

        await _rebuild(async_db_session)

        assert [row.is_muted for row in await _rows(async_db_session)] == [True]

    async def test_a_deleted_proposal_does_not_come_back_loud(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        proposal: FinanceRecurringStream,
    ) -> None:
        """delete on a proposal = dismissal. The rhythm keeps firing, so
        the row is regenerated - but silent, never loud."""
        await svc.delete_recurring(proposal.id, owner_user_id=1)

        await _rebuild(async_db_session)

        loud = [
            row
            for row in await _rows(async_db_session)
            if row.deleted_at is None and not row.is_muted
        ]
        assert loud == []


class TestTheRecordIsUntouchable:
    async def test_a_confirmed_row_survives_any_rebuild(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """Even orphaned, even dead-quiet since 2020 - protection has no
        expiry, and rebuild only sweeps PROPOSALS."""
        account = await _account(svc)
        stream = await seed_stream(
            svc,
            name="Old Payroll",
            direction="inflow",
            frequency="biweekly",
            expected_amount=13_463,
            next_expected_date=date(2020, 4, 3),
            account_id=account.id,
        )

        await _rebuild(async_db_session)

        assert [
            (row.id, row.name, row.deleted_at) for row in await _rows(async_db_session)
        ] == [(stream.id, "Old Payroll", None)]

    async def test_declared_bills_are_record_not_proposal(
        self, async_db_session: AsyncSession, rhythm: list[FinanceTransaction]
    ) -> None:
        await declare_recurring(
            async_db_session, [t.id for t in rhythm], owner_user_id=1
        )

        await _rebuild(async_db_session)

        assert [
            (row.is_user_confirmed, row.deleted_at)
            for row in await _rows(async_db_session)
        ] == [(True, None)]


async def test_only_a_confirmed_proposal_counts(
    svc: FinanceService,
    async_db_session: AsyncSession,
    proposal: FinanceRecurringStream,
) -> None:
    """Money math reads the record, never proposals.

    ``is_commitment`` used to let an unconfirmed detector guess into the
    forecast, the monthly-cost headline, and the missed-payment nag if it
    looked subscription-ish - which is how "$23,575 fixed this month from
    97 detected bills" described rows the user never touched. Confirm is
    THE door: the row flips regimes in place, keeps its id, and the next
    rebuild neither deletes nor duplicates it.
    """

    async def counted() -> tuple[set[str], float]:
        projected = await svc.project_balances(owner_user_id=1, days=90, today=TODAY)
        rollup = commitment_rollup(await _rows(async_db_session))
        return {point.name for point in projected.points}, rollup["monthly_total"]

    assert await counted() == (set(), 0)

    await svc.confirm_recurring(proposal.id, owner_user_id=1)
    await _rebuild(async_db_session)

    assert await counted() == ({proposal.name}, 2_500)
    assert [row.id for row in await _rows(async_db_session)] == [proposal.id]
