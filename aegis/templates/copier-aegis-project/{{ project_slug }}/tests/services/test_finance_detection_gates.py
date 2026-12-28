"""What detection is allowed to call a recurring stream.

The old rule was: 3+ transactions whose MEDIAN gap lands within +/-20% of
a canonical cadence. Both halves are too weak on real data.

Stewart's Shops - a convenience store - was detected as a yearly
subscription at 90% confidence from four visits with gaps of 2044, 430
and 17 days and amounts from $2.69 to $85.32. The median gap (430) fell
inside +/-20% of a year, because 20% of 365 is a 73-day window. Across
325 streams, 55% had a biggest gap at least 5x their smallest: no rhythm
at all.
"""

from datetime import date, timedelta
from typing import Any

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.time import utcnow
from app.services.finance.domains.detection import (
    detect_recurring,
    detect_transfers,
)
from app.services.finance.domains.detection.recurring.cadence import (
    _frequency_for,
    _rhythm_ratio,
)
from app.services.finance.domains.planning.recurring import queries
from app.services.finance.models import FinanceRecurringStream, FinanceTransaction
from app.services.finance.service import FinanceService
from tests._session import rows_of
from tests.services._finance_factories import live_streams as _live_streams
from tests.services._finance_factories import seed_account as _account
from tests.services._finance_factories import seed_spend_series as _spend
from tests.services._finance_factories import seed_txn as _txn

# The fixtures below spend on fixed 2026 dates, and detection asks how long a
# stream has been quiet relative to today - so "today" is pinned too, or the
# suite starts failing the day the calendar drifts past the silence window.
_TODAY = date(2026, 9, 6)
_AUGUST = date(2026, 8, 2)


async def _detect(db: AsyncSession, today: date = _TODAY) -> int:
    """How many streams a pass finds."""
    return (await detect_recurring(db, owner_user_id=1, today=today)).detected


def _monthly(day: int, months: range = range(1, 7), year: int = 2026) -> list[date]:
    return [date(year, month, day) for month in months]


@pytest.mark.parametrize(
    ("gap", "cadence"),
    [
        (7, "weekly"),
        # The cap only binds where 20% is a large absolute number: a weekly
        # bill that drifts a day is still weekly.
        (8, "weekly"),
        (14, "biweekly"),
        # Surprising, and older than bimonthly: biweekly spans 11.2-16.8 and
        # is checked first, so it swallows semi-monthly's own 15, and only a
        # 17-18 day median ever lands there. Fixing it means re-keying
        # existing biweekly streams.
        (15, "biweekly"),
        (18, "semi_monthly"),
        (30, "monthly"),
        (31, "monthly"),
        (60, "bimonthly"),
        # Where bimonthly's upper edge meets quarterly's lower one, the
        # closer cadence takes it: 12 days from 60, 18 from 90.
        (72, "bimonthly"),
        (73, "quarterly"),
        (88, "quarterly"),
        (90, "quarterly"),
        (120, None),
        (180, "semi_annually"),
        (181, "semi_annually"),
        (250, None),
        (365, "annually"),
        (380, "annually"),  # still generous
        # +/-20% of 365 was +/-73 days, which is what caught Stewart's.
        (430, None),
    ],
)
def test_a_gap_is_named_by_the_cadence_it_is_close_to(
    gap: int, cadence: str | None
) -> None:
    assert _frequency_for(gap) == cadence


class TestRhythmRatio:
    def test_a_steady_cadence_scores_one(self) -> None:
        assert _rhythm_ratio([30, 31, 29], 30) == 1.0

    def test_noise_scores_low(self) -> None:
        """Stewart's actual gaps."""
        assert _rhythm_ratio([2044, 430, 17], 365) < 0.5

    def test_one_skipped_month_still_counts(self) -> None:
        """A real bill that missed a month must not be thrown away."""
        assert _rhythm_ratio([30, 60, 30], 30) >= 0.6

    def test_no_gaps_scores_zero(self) -> None:
        assert _rhythm_ratio([], 30) == 0.0


class TestWhatIsAStream:
    @pytest.mark.parametrize(
        ("today", "name", "cents", "days", "found"),
        [
            (_TODAY, "ACME", -2_500, _monthly(9, range(1, 6)), 1),
            # The Stewart's shape, rebuilt: four visits, no rhythm.
            (
                _TODAY,
                "STEWART'S SHOPS",
                -2_500,
                [date(2019, 8, 26) + timedelta(n) for n in (0, 2044, 2474, 2491)],
                0,
            ),
            (
                _TODAY,
                "ANNUAL DUES",
                -2_500,
                [date(2023, 3, 1), date(2024, 3, 2), date(2025, 3, 1)],
                1,
            ),
            # A bill that stopped is not a bill. These pass every shape test
            # - CAPITAL ONE AUTO CARPAY really was monthly - and nothing
            # about their cadence says so, only their silence since.
            (
                _AUGUST,
                "CAPITAL ONE AUTO CARPAY",
                -2_500,
                _monthly(2, range(7, 12), 2019),
                0,
            ),
            (_AUGUST, "ACME", -2_500, _monthly(9, range(3, 8)), 1),
            # The window scales with the cadence: 11 months since the last
            # charge is NORMAL for a yearly bill.
            (
                _AUGUST,
                "ANNUAL DUES",
                -2_500,
                [date(year, 9, 1) for year in (2023, 2024, 2025)],
                1,
            ),
            # A perfect rhythm on trivial money is still noise: a savings
            # account paid a $0.31 dividend 54 months running.
            (_AUGUST, "Deposit Dividend 0.020%", -31, _monthly(28), 0),
            # The floor sits below a real cheap subscription, a bill
            # somebody chose to pay.
            (_AUGUST, "CVS EXTRACAREPLUS", -541, _monthly(9), 1),
            (_AUGUST, "SSA TREAS 310 SOC SEC", 203_100, _monthly(8), 1),
        ],
    )
    async def test_a_rhythm_that_is_still_running_is(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        today: date,
        name: str,
        cents: int,
        days: list[date],
        found: int,
    ) -> None:
        account = await _account(svc)
        await _spend(svc, account.id, days, cents=cents, name=name)

        assert await _detect(async_db_session, today) == found

    @pytest.mark.parametrize(
        ("name", "cents", "found"),
        [
            # Money arriving on a credit card is a PAYMENT, not income: it
            # came from another account of yours, whether or not the matching
            # outflow was ever imported.
            ("AUTOPAY PAYMENT - THANK YOU", 157_527, 0),
            # Only the INFLOW direction is structural: a subscription charged
            # to the card is a normal bill.
            ("NETFLIX.COM", -1_599, 1),
        ],
    )
    async def test_on_a_card_only_what_is_spent(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        name: str,
        cents: int,
        found: int,
    ) -> None:
        card = await _account(svc, "AMEX", "credit_card", "liability")
        await _spend(svc, card.id, _monthly(9), cents=cents, name=name)

        assert await _detect(async_db_session, _AUGUST) == found

    @pytest.mark.parametrize(("excluded", "found"), [(True, 0), (False, 1)])
    async def test_a_row_out_of_reports_is_bookkeeping(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        excluded: bool,
        found: int,
    ) -> None:
        """Nine issuer-adjustment legs recur near-monthly with a steady
        descriptor - exactly the shape detection hunts for - and once they
        carry an assigned payee they group WITH that payee's real rows."""
        account = await _account(svc)
        rows = await _spend(svc, account.id, _monthly(16), cents=-3_080, name="ADJ")
        for row in rows:
            row.excluded_from_reports = excluded
        await async_db_session.flush()

        await _detect(async_db_session)

        assert len(await _live_streams(async_db_session)) == found

    async def test_confidence_reflects_fit_not_just_count(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """Stewart's scored 90 because confidence was 50 + 10 x occurrences
        - more random visits raised it."""
        account = await _account(svc)
        await _spend(svc, account.id, _monthly(9, range(1, 6)))
        await _detect(async_db_session)
        [steady] = await rows_of(async_db_session, FinanceRecurringStream)

        assert steady.confidence is not None and steady.confidence >= 85


class TestStreamsThatNoLongerQualify:
    """Tightening the gates has to remove what they now reject.

    A group that fails a gate is skipped - and skipping leaves its
    members' ``recurring_stream_id`` pointing at the old stream, so the
    stream still has members, never orphans, and ``_prune_orphans`` never
    touches it. The junk survives every future scan with its stale
    cadence and its old confidence.
    """

    @pytest.mark.asyncio
    async def test_a_stream_that_fails_the_new_gates_is_retired(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        account = await _account(svc)
        # A clean monthly run, detected the normal way.
        days = _monthly(9, range(1, 6))
        txns = await _spend(svc, account.id, days, name="ACME")
        assert await _detect(async_db_session) == 1

        # Now the rhythm breaks: the remaining history is noise.
        for txn in txns[1:]:
            txn.deleted_at = None
            txn.date_ = date(2026, 1, 9) + timedelta(days=900 * txns.index(txn))
        await async_db_session.flush()

        await _detect(async_db_session)

        live = await _live_streams(async_db_session)
        assert live == [], "a stream that no longer qualifies must not survive"
        linked = [
            t.recurring_stream_id
            for t in await rows_of(async_db_session, FinanceTransaction)
        ]
        assert linked == [None] * 5, "unlinked, so the stream can orphan"


class TestChurnSelfHeals:
    """Under rebuild there is nothing to revive - and nothing to protect.

    The old regime needed a watermark so a pass running different rules
    could not resurrect a retired row from its own stale evidence. Rebuild
    makes the whole question moot: even if some pass DOES regenerate a
    stale proposal (a backfill run with an old ``today``, an old code
    version), the very next current-dated pass purges it again, because a
    proposal only exists while a pass justifies it. Convergence is a
    property of the regime, not of per-row bookkeeping.
    """

    @pytest.mark.asyncio
    async def test_a_stale_proposal_resurrected_by_a_backdated_pass_dies_again(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        account = await _account(svc)
        days = _monthly(2, range(7, 12), 2019)
        await _spend(svc, account.id, days, name="CAPITAL ONE AUTO CARPAY")
        # A pass reading the old rows as if current (old code, a backfill)
        # legitimately proposes the stream.
        assert await _detect(async_db_session, date(2019, 12, 1)) == 1
        # The next real-dated pass removes it - no watermark required.
        await _detect(async_db_session, date(2026, 8, 3))

        assert await rows_of(async_db_session, FinanceRecurringStream) == []


class TestTwoMonthAndSixMonthRhythms:
    """Cadences the forecast could always step but detection could not name.

    ``FREQUENCY_STEPS`` has handled bimonthly and semiannual from the
    start, and the projection walks a stream by stepping its frequency.
    ``_CADENCES`` did not list either, so a six-month insurance premium
    measured as "irregular" - and an irregular stream cannot be stepped,
    so it never reached the forecast at all. A real bill, correctly
    detected as recurring, simply absent from the balance line.

    Measured against the live ledger before making the change: 67 of the
    68 affected day-gaps move from "no cadence" to a real one, ZERO
    existing streams reclassify, and six real bills start being found.
    """

    # February and August, every year.
    GEICO = (
        date(2024, 2, 25),
        date(2024, 8, 25),
        date(2025, 2, 25),
        date(2025, 8, 25),
        date(2026, 2, 25),
    )

    @pytest.mark.parametrize(
        ("name", "days", "cadence"),
        [
            # Ending near ``today``: a rhythm that stopped two years ago is
            # correctly retired by the gone-quiet gate.
            (
                "Royal Carting",
                [date(2026, 7, 15) - timedelta(days=60 * i) for i in range(6)][::-1],
                "bimonthly",
            ),
            ("Geico", list(GEICO), "semi_annually"),
        ],
    )
    async def test_it_is_detected(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        name: str,
        days: list[date],
        cadence: str,
    ) -> None:
        account = await _account(svc)
        await _spend(svc, account.id, days, name=name)

        await _detect(async_db_session, date(2026, 8, 8))

        streams = await _live_streams(async_db_session)
        assert [s.frequency for s in streams] == [cadence]

    @pytest.mark.asyncio
    async def test_a_detected_six_month_bill_reaches_the_forecast(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """The point of naming the cadence at all."""
        account = await _account(svc)
        await _spend(svc, account.id, list(self.GEICO), cents=-200_000, name="Geico")
        await _detect(async_db_session, date(2026, 8, 8))
        stream = (await _live_streams(async_db_session))[0]
        stream.is_user_confirmed = True
        async_db_session.add(stream)
        await async_db_session.flush()

        result = await svc.project_balances(
            owner_user_id=1, days=250, today=date(2026, 8, 8)
        )

        assert any(p.name == "Geico" for p in result.points)


async def _card_payments(svc: FinanceService, db: AsyncSession) -> tuple[Any, Any]:
    """Six months of a card's autopay, its legs paired, and what a pass
    made of them. The account it left, and the card."""
    checking = await _account(svc)
    card = await _account(svc, "Amex", "credit_card", "liability")
    for day in _monthly(13):
        await _txn(svc, checking.id, -180_111, day, name="AMERICAN EXPRESS ACH PMT")
        await _txn(svc, card.id, 180_111, day, name="AUTOPAY PAYMENT - THANK YOU")
    await detect_transfers(db, owner_user_id=1, today=date(2026, 7, 1), lookback_days=0)
    await _detect(db)
    return checking, card


class TestPaymentLegsAreDetectable:
    """A credit-card payment is a transfer, but it is a PAYMENT first.

    Transfer legs are excluded from detection, so the biggest single cash
    outflow of the month - the card autopay - could never form a stream:
    nothing to confirm, nothing for the cash forecast to walk, and a
    projected runway optimistic by ~$1,800 every month (confirmed live,
    Amex autopay). The outflow leg of a transfer INTO a liability is
    admitted now; ordinary transfer noise stays out.
    """

    @pytest.mark.asyncio
    async def test_a_card_autopay_forms_a_stream_on_the_cash_side(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        checking, _card = await _card_payments(svc, async_db_session)

        # The card-side inflow leg must not form its own mirror stream.
        [payment] = await _live_streams(async_db_session)
        assert payment.account_id == checking.id
        assert payment.direction == "outflow"

    @pytest.mark.asyncio
    async def test_an_asset_to_asset_transfer_still_forms_no_stream(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """Moving money to savings every month is not a payment; letting
        it through re-creates the five-figure fiction the transfer
        exclusion exists to prevent."""
        checking = await _account(svc)
        savings = await _account(svc, "Savings", "savings")
        for day in _monthly(1):
            await _txn(svc, checking.id, -50_000, day, name="TRANSFER TO SAVINGS")
            await _txn(svc, savings.id, 50_000, day, name="TRANSFER FROM CHECKING")
        await detect_transfers(
            async_db_session, owner_user_id=1, today=date(2026, 7, 1), lookback_days=0
        )

        await _detect(async_db_session)

        assert await _live_streams(async_db_session) == []


class TestPaymentStreamsReachTheForecast:
    """The whole point of admitting payment legs: the cash walk charges
    the autopay. Confirm stays the one door in - the detector's average
    is poisoned by one-off paydowns (a real $21,250 sat among $1,800s),
    and pinning the expected amount at confirm time is what makes the
    projection honest rather than merely populated.
    """

    async def _payment_stream(
        self, svc: FinanceService, db: AsyncSession, *, confirmed: bool = True
    ) -> FinanceRecurringStream:
        await _card_payments(svc, db)
        [stream] = await _live_streams(db)
        if confirmed:
            await svc.confirm_recurring(stream.id, owner_user_id=1)
            stream.expected_amount = 180_111
        stream.next_expected_date = date(2026, 7, 13)
        await db.flush()
        return stream

    async def test_the_classifier_knows_a_payment_stream(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        stream = await self._payment_stream(svc, async_db_session)

        assert await svc.payment_stream_ids([stream.id]) == {stream.id}

    @pytest.mark.queryspy(allow_n_plus_one=True)  # read before and after
    async def test_a_payment_since_deleted_says_nothing_of_it(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        db = async_db_session
        stream = await self._payment_stream(svc, db)
        reads = (
            queries.transfer_flagged_stream_ids,
            queries.payment_flagged_stream_ids,
            queries.card_payment_stream_ids,
            queries.settled_account_ids,
        )
        before = [len(await read(db, [stream.id])) for read in reads]

        for payment in await queries.stream_members(db, stream.id):
            payment.deleted_at = utcnow()
        await db.flush()

        assert before == [1, 1, 1, 1]
        assert [await read(db, [stream.id]) for read in reads] == [set()] * 4

    async def test_a_card_is_still_paid_once_its_side_of_the_payment_posts(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """A pending charge is deleted when it posts, and the transfer keeps
        pointing at it: the payment itself is there as before."""
        _, card = await _card_payments(svc, async_db_session)
        [stream] = await _live_streams(async_db_session)
        for leg in await rows_of(async_db_session, FinanceTransaction):
            if leg.account_id == card.id:
                leg.deleted_at = utcnow()
        await async_db_session.flush()

        paid = await queries.settled_account_ids(async_db_session, [stream.id])

        assert paid == {card.id}

    @pytest.mark.parametrize(
        ("confirmed", "charged"),
        [
            (True, ["AMERICAN EXPRESS ACH PMT"]),
            # The $21,250 problem: an unpinned detector average must not
            # walk the forecast just because the stream now exists.
            (False, []),
        ],
    )
    async def test_only_a_confirmed_payment_walks_the_cash_projection(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        confirmed: bool,
        charged: list[str],
    ) -> None:
        await self._payment_stream(svc, async_db_session, confirmed=confirmed)

        projection = await svc.project_balances(
            owner_user_id=1, today=date(2026, 7, 1), days=30
        )

        assert [point.name for point in projection.points] == charged

    async def test_a_confirmed_payment_never_inflates_the_bills_total(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """The other half of "payment first, transfer second": the cash
        walk charges it, but the Bills cell and month verdict must not -
        every dollar of it was already counted at the card swipes, and
        adding the payment double-counts the whole statement."""
        await self._payment_stream(svc, async_db_session)

        stats = (await svc.budget_summary(owner_user_id=1)).stats

        assert stats.fixed_total == 0
        assert stats.fixed_count == 0
