"""What a bill costs is what it costs NOW.

``finance_recurring_stream.average_amount`` is the number every surface
shows for a bill: Bills & Income, the forecast, the budget rollup and
Illiana all read ``expected_amount or average_amount``, and only seven of
this ledger's sixty-three streams have an ``expected_amount``. So for the
other fifty-six, ``average_amount`` IS the bill's amount.

It was wrong in two compounding ways, and neither could be seen from the
UI - a stale number looks exactly like a fresh one.

1. It was the median over the stream's ENTIRE history. Netflix has 87
   payments going back seven years, so the median sat at $21.61 while the
   last charge was $29.18. Optimum showed $119.99 against $146.18. Apple
   showed $2.99 against $4.31. Every bill that has ever been price-hiked
   was quoted low, and the forecast built on those numbers was low with
   it. The same all-history read fed ``amount_is_variable``, so a fixed
   subscription that went up once was marked "variable" forever.

2. It was written only by the nightly detector, and the detector
   deliberately skips user-confirmed streams (``_curated_members``: a
   bill you settled must not be silently regrouped). Forty-nine of the
   fifty-six derived streams here are confirmed, so their amount froze on
   the day they were confirmed and nothing has touched it since.
   ``attach_transaction_to_stream`` is the ONLY thing that changes a
   confirmed bill's membership, and it updated ``last_amount``,
   ``last_date``, ``occurrence_count`` and ``next_expected_date`` - every
   fact except the one the UI actually shows.
"""

from datetime import date, timedelta
from typing import Any

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.finance.domains.detection.recurring.cadence import amount_profile
from app.services.finance.domains.planning.recurring import queries
from app.services.finance.models import (
    FinanceRecurringStream,
    FinanceTransaction,
)
from app.services.finance.service import FinanceService
from app.services.finance.utils import current_date, utcnow
from tests._services import Reruns
from tests.services._finance_factories import declare_bill, seed_stream, seed_txn
from tests.services._finance_factories import seed_account as _account

TODAY = date(2026, 9, 12)


def _paid(day: date, cents: int, **overrides: Any) -> FinanceTransaction:
    """One unsaved member row - ``amount_profile`` is pure, so nothing
    here needs a database."""
    return FinanceTransaction(
        account_id=1, source="manual", date_=day, amount=-cents, **overrides
    )


def _series(*cents: int, ending: date = TODAY) -> list[FinanceTransaction]:
    """A payment every 30 days, the last one on ``ending``."""
    last = len(cents) - 1
    return [
        _paid(ending - timedelta(days=30 * (last - i)), paid)
        for i, paid in enumerate(cents)
    ]


@pytest.mark.parametrize(
    ("history", "profile"),
    [
        # The Netflix shape: four years at one price, one year at another.
        # The all-history median ($9.99) answers a question nobody asked -
        # what this bill USED to cost - and its spread is entirely
        # historical, so "variable" would cost it its subscription flag.
        (
            _series(*[999] * 48, ending=TODAY - timedelta(days=395))
            + _series(*[2918] * 12),
            (2918, False),
        ),
        # The window narrows what is looked at, not what counts as variable:
        # a utility bill must not come out "fixed".
        (_series(7_800, 13_700, 9_100, 15_200, 8_450, 12_000), (10_550, True)),
        # A year's window holds at most one annual charge, and the median of
        # one number is that number - one odd renewal would become the bill.
        # Below three samples it gives way to the last three occurrences.
        (
            [_paid(date(2021 + n, 3, 1), 1_000 + 100 * n) for n in range(6)],
            (1_400, False),
        ),
        # A purged stream must not take the nightly pass down with it.
        ([], (0, False)),
        # Detection pre-filters deleted rows; the attach path and the
        # recompute read a stream's members whole.
        (
            [*_series(*[999] * 6), _paid(TODAY, 50_000, deleted_at=utcnow())],
            (999, False),
        ),
    ],
    ids=["price-rise", "utility", "annual", "no-members", "deleted-member"],
)
def test_the_amount_is_what_it_costs_now(
    history: list[FinanceTransaction], profile: tuple[int, bool]
) -> None:
    assert amount_profile(history, today=TODAY) == profile


async def _bill(
    db: AsyncSession, *days_ago: int, cents: int = -999
) -> FinanceRecurringStream:
    """A confirmed bill, which the detector will never look at again."""
    svc = FinanceService(db)
    account = await _account(svc)
    days = [current_date() - timedelta(days=d) for d in days_ago]
    stream, _ = await declare_bill(
        svc, db, account.id, "STREAMING CO", days, cents=cents
    )
    assert stream.average_amount == -cents
    return stream


async def _payments(
    db: AsyncSession, stream: FinanceRecurringStream, *days_ago: int, cents: int
) -> list[FinanceTransaction]:
    """More of them, that no stream has claimed yet."""
    return [
        await seed_txn(
            FinanceService(db),
            stream.account_id,
            cents,
            current_date() - timedelta(days=d),
            name="STREAMING CO",
        )
        for d in days_ago
    ]


async def test_attaching_payments_refreshes_what_the_bill_costs(
    svc: FinanceService, async_db_session: AsyncSession
) -> None:
    """If the attach does not recompute, the bill quotes its 2024 price for
    the rest of its life."""
    stream = await _bill(async_db_session, 900, 870, 840, 810)

    for txn in await _payments(async_db_session, stream, 70, 40, 10, cents=-2918):
        await svc.attach_transaction_to_stream(txn.id, stream.id, owner_user_id=1)

    await async_db_session.refresh(stream)
    assert stream.average_amount == 2918


class TestTheRecompute(Reruns):
    """The attach fix only helps a bill from its next payment onward. The
    ones already frozen need to be re-read once, and the same verb is
    right again after a restore or a bulk re-match - so a recompute,
    answering to the member transactions, not a one-off backfill."""

    writes = (FinanceRecurringStream, FinanceTransaction)

    async def given(self, db: AsyncSession) -> None:
        """The frozen state: members arrived without anything re-reading the
        amount, which is exactly what the detector's skip produces."""
        self.stream = await _bill(db, 900, 870, 840, 810)
        for txn in await _payments(db, self.stream, 70, 40, 10, cents=-2918):
            txn.recurring_stream_id = self.stream.id
        await db.flush()

    async def run(self, db: AsyncSession) -> None:
        self.counts = await FinanceService(db).recompute_stream_amounts(owner_user_id=1)

    async def test_it_re_reads_a_frozen_bill_from_its_members(
        self, async_db_session: AsyncSession
    ) -> None:
        await self.given(async_db_session)

        await self.run(async_db_session)

        await async_db_session.refresh(self.stream)
        assert self.stream.average_amount == 2918
        assert (self.counts["changed"], self.counts["released"]) == (1, 0)

    async def test_a_settled_bill_is_counted_as_left_alone(
        self, async_db_session: AsyncSession
    ) -> None:
        await _bill(async_db_session, 90, 60, 30)

        await self.run(async_db_session)

        assert (self.counts["changed"], self.counts["released"]) == (0, 0)

    async def test_a_bill_with_no_payments_keeps_what_it_was_told(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """A hand-entered bill that has never been matched has no
        evidence - and no evidence must not read as "it costs nothing"."""
        stream = await seed_stream(
            svc,
            name="RENT",
            expected_amount=250_000,
            next_expected_date=current_date() + timedelta(days=10),
        )

        await self.run(async_db_session)

        await async_db_session.refresh(stream)
        assert stream.average_amount == 250_000

    async def test_it_releases_the_rows_that_were_never_payments(
        self, async_db_session: AsyncSession
    ) -> None:
        """The amount is read off the membership, so a stream holding rows
        that were never payments cannot be fixed by re-reading alone. The
        repair drops the amount band that the live attach path uses: it is
        re-reading streams whose amount is KNOWN to be wrong, so banding on
        that figure would throw away real payments to protect a number
        nobody trusts (American Express lost 67 of its 83 payments that
        way). One-per-period holds regardless - a monthly bill is paid once
        a month whatever it costs.

        The Citi shape: more than one line a statement, so the median
        describes none of them."""
        stream = await _bill(async_db_session, 90, 60, 30, cents=-11_790)
        extras = await _payments(async_db_session, stream, 90, 60, 30, cents=-2_924)
        for row in extras:
            row.recurring_stream_id = stream.id
        await async_db_session.flush()

        await self.run(async_db_session)

        assert self.counts["released"] == 3
        members = await queries.stream_members(async_db_session, stream.id)
        assert {t.amount for t in members} == {-11_790}
        await async_db_session.refresh(stream)
        assert stream.average_amount == 11_790
