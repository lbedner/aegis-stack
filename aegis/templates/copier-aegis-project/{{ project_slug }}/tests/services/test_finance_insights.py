"""Tests for recurring-stream detection and the insight rules that read it:
what each rule tells, what it stays silent about, and that a day later it says
nothing twice.
"""

from datetime import date, timedelta
from typing import Any

import pytest
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.finance.domains.detection import (
    detect_recurring,
    generate_insights,
    stream_staleness,
)
from app.services.finance.domains.detection.insights.formatting import (
    card_apr_bps,
    days_in_month,
    pace_day,
)
from app.services.finance.models import (
    FinanceAccount,
    FinanceInsight,
    FinanceLiabilityDetail,
    FinanceRecurringStream,
    FinanceTransaction,
)
from app.services.finance.seeds import demo_seed
from app.services.finance.service import FinanceService
from tests._services import Reruns
from tests._session import rows_of
from tests.services._finance_factories import (
    live_streams,
    seed_category,
    seed_spend_series,
    seed_stream,
    seed_txn,
)
from tests.services._finance_factories import seed_account as _account

_MONTH_STARTS = [date(2026, m, 15) for m in range(1, 8)]  # Jan..Jul 15th
_TODAY = date(2026, 7, 20)


def _bill(**fields: Any) -> FinanceRecurringStream:
    """A mature monthly bill of a REAL household, so confirmed: under the
    record/proposal split an unconfirmed outflow counts for nothing. Built
    directly so cadence is under test control (detection's own date math is
    covered by its own tests)."""
    amount = fields.pop("amount", 5_000)
    name = fields.setdefault("name", "ACME UTILITIES")
    least = {
        "owner_user_id": 1,
        "direction": "outflow",
        "normalized_payee": name.lower(),
        "frequency": "monthly",
        "average_amount": amount,
        "last_amount": amount,
        "expected_amount": amount,
        "last_date": date(2026, 6, 1),
        "next_expected_date": date(2026, 7, 1),
        "occurrence_count": 6,
        "status": "mature",
        "source": "derived",
        "is_user_confirmed": True,
    }
    return FinanceRecurringStream(**least | fields)


async def _stream(session: AsyncSession, **fields: Any) -> FinanceRecurringStream:
    session.add(stream := _bill(**fields))
    await session.flush()
    return stream


async def _insights_of(
    session: AsyncSession, insight_type: str
) -> list[FinanceInsight]:
    of_type = FinanceInsight.insight_type == insight_type
    return list((await session.exec(select(FinanceInsight).where(of_type))).all())


async def _told(
    session: AsyncSession, insight_type: str, today: date = _TODAY, **how: int
) -> list[FinanceInsight]:
    """What stands of one kind once the rules have run."""
    await generate_insights(session, owner_user_id=1, today=today, **how)
    return await _insights_of(session, insight_type)


async def _detect(session: AsyncSession) -> Any:
    return await detect_recurring(session, owner_user_id=1, today=_TODAY)


@pytest.fixture
async def usd(svc: FinanceService) -> None:
    """The currency a stream is in, for a test that has no account."""
    await svc.get_or_create_currency("usd")


@pytest.fixture
async def account(svc: FinanceService) -> FinanceAccount:
    return await _account(svc)


class TestRecurringDetectionByPayee:
    """An assigned payee (FinanceMerchant) is the grouping key, so a bank
    descriptor that drifts no longer splits one bill into several."""

    @staticmethod
    async def _name_payee(
        svc: FinanceService,
        session: AsyncSession,
        txns: list[FinanceTransaction],
        name: str,
    ) -> int:
        """Exactly what the register's picker does."""
        merchant = await svc.create_merchant(name, owner_user_id=1)
        for txn in txns:
            txn.merchant_id = merchant.id
            session.add(txn)
        await session.flush()
        return merchant.id

    async def test_drifting_descriptors_with_one_payee_are_one_stream(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        account: FinanceAccount,
    ) -> None:
        # The real shapes this failed on: a moved space, a changed card
        # ref, and an embedded statement date that made every month unique.
        descriptors = [
            "YOUTUBEPREMIG.CO/HELPPAY# CA XXXX--X3007",
            "YOUTUBEPREMI G.CO/HELPPAY# CA XXXX3007",
            "YouTubePremi g.co/helppay# CA 05/19",
            "YouTubePremi g.co/helppay# CA 06/19",
        ]
        txns = [
            await seed_txn(svc, account.id, -2299, day, name=desc)
            for day, desc in zip(_MONTH_STARTS, descriptors, strict=False)
        ]
        google = await self._name_payee(svc, async_db_session, txns, "Google")

        detected = await _detect(async_db_session)

        assert detected.detected == 1
        (stream,) = await rows_of(async_db_session, FinanceRecurringStream)
        assert stream.merchant_id == google
        # Named for the payee, not whichever descriptor happened to be last.
        assert stream.name == "Google"
        assert stream.occurrence_count == 4
        assert stream.frequency == "monthly"

    async def test_rekeying_retires_the_stream_it_left_behind(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        account: FinanceAccount,
    ) -> None:
        """The old descriptor-keyed row must not linger: it would show as a
        permanent duplicate in Bills & Income and double-count in the
        monthly rollup."""
        txns = await seed_spend_series(svc, account.id, _MONTH_STARTS[:4], name="ACME")
        await _detect(async_db_session)
        (original,) = await live_streams(async_db_session)

        await self._name_payee(svc, async_db_session, txns, "Acme Inc")
        result = await _detect(async_db_session)

        assert result.pruned == 1
        # HARD-deleted, not soft: a proposal row is never load-bearing,
        # and a soft-deleted ghost keeps unique keys occupied and enables
        # resurrection.
        kept = await rows_of(async_db_session, FinanceRecurringStream)
        assert [s.name for s in kept] == ["Acme Inc"]
        assert kept[0].id != original.id

    async def test_rekeying_leaves_a_confirmed_bill_alone(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        account: FinanceAccount,
    ) -> None:
        """A CONFIRMED bill is off limits to detection entirely: a re-scan
        must not be able to touch a bill the user settled, because "it only
        ever improves things" is not a promise worth betting a forecast on.
        Renaming a real bill is an explicit act (the bill's own edit dialog).
        """
        txns = await seed_spend_series(svc, account.id, _MONTH_STARTS[:4], name="ACME")
        await _detect(async_db_session)
        (original,) = await live_streams(async_db_session)
        original.is_user_confirmed = True
        original.is_muted = True
        async_db_session.add(original)
        await async_db_session.flush()

        await self._name_payee(svc, async_db_session, txns, "Acme Inc")
        await _detect(async_db_session)

        (live,) = await live_streams(async_db_session)
        assert live.id == original.id  # the same row, untouched
        assert live.name == "ACME"  # not renamed to "Acme Inc"
        assert live.is_user_confirmed is True
        assert live.is_muted is True

    async def test_pruning_spares_a_hand_entered_bill(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        account: FinanceAccount,
    ) -> None:
        """A bill the user typed in has no matched transactions yet by
        design - retiring it would throw away something only they could
        recreate."""
        manual = await seed_stream(
            svc,
            name="Rent",
            expected_amount=185000,
            next_expected_date=date(2026, 8, 1),
            account_id=account.id,
        )

        result = await _detect(async_db_session)

        assert result.pruned == 0
        assert [s.id for s in await live_streams(async_db_session)] == [manual.id]

    async def test_churned_descriptors_without_a_payee_now_group(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        account: FinanceAccount,
    ) -> None:
        """The descriptor fallback strips embedded dates and reference
        numbers before keying, so the exact case payee assignment was
        built for - a statement date making every month a unique string -
        detects on its own now. Assigning a payee is still the stronger
        identity; it is just no longer the only way this bill exists."""
        for day in _MONTH_STARTS[:4]:
            name = f"YouTubePremi CA {day:%m/%d}"
            await seed_txn(svc, account.id, -2299, day, name=name)

        assert (await _detect(async_db_session)).detected == 1


class TestRecurringDetection:
    async def test_a_subscription_is_detected_with_its_price_hike(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        account: FinanceAccount,
    ) -> None:
        *before, latest = _MONTH_STARTS
        await seed_spend_series(svc, account.id, before, -1549, "NETFLIX")
        await seed_spend_series(svc, account.id, [latest], -1799, "NETFLIX")

        assert (await _detect(async_db_session)).detected == 1

        (stream,) = await rows_of(async_db_session, FinanceRecurringStream)
        assert stream.frequency == "monthly"
        assert stream.is_subscription is True
        assert stream.average_amount == 1549
        assert stream.last_amount == 1799
        (hike,) = await _told(async_db_session, "price_hike")
        assert hike.detected_amount == 1799

    async def test_muting_suppresses_price_hike(
        self, svc: FinanceService, async_db_session: AsyncSession, usd: None
    ) -> None:
        stream = await _stream(async_db_session, average_amount=1549, last_amount=1799)
        await svc.mute_recurring(stream.id, owner_user_id=1)

        assert await _told(async_db_session, "price_hike") == []

    async def test_irregular_payee_not_a_stream(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        account: FinanceAccount,
    ) -> None:
        # Three charges, but wildly irregular gaps -> no stable cadence.
        days = [date(2026, 1, 1), date(2026, 1, 3), date(2026, 5, 20)]
        await seed_spend_series(svc, account.id, days, -500, "RANDOM SHOP")

        assert (await _detect(async_db_session)).detected == 0


@pytest.mark.parametrize(
    ("today", "days", "pace"),
    [
        (date(2026, 2, 27), 28, 27),
        # A month that is over is measured against whole months.
        (date(2026, 2, 28), 28, None),
        (date(2028, 2, 28), 29, 28),
        (date(2026, 12, 1), 31, 1),
        (date(2026, 12, 31), 31, None),
    ],
)
def test_a_month_is_paced_until_its_last_day(
    today: date, days: int, pace: int | None
) -> None:
    assert (days_in_month(today), pace_day(today)) == (days, pace)


@pytest.mark.parametrize(
    ("aprs", "flat", "bps"),
    [
        # What a carried balance pays, whatever else the card charges.
        ({"cash_apr": 2_999, "purchase_apr": 1_999, "penalty": 3_500}, 900, 1_999),
        ({"cash_apr": 2_999, "penalty": 3_500, "promo": 0}, 900, 3_500),
        ({"purchase_apr": None}, 900, 900),
        ({}, 900, 900),
        ({}, None, None),
    ],
)
def test_the_rate_quoted_is_the_one_a_balance_pays(
    aprs: dict[str, int | None], flat: int | None, bps: int | None
) -> None:
    detail = FinanceLiabilityDetail(
        account_id=1,
        aprs=[{"apr_type": k, "apr_percentage_bps": v} for k, v in aprs.items()],
        interest_rate_bps=flat,
    )

    assert card_apr_bps(detail) == bps


class TestFees:
    async def test_a_fee_is_told_until_it_is_dismissed(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        account: FinanceAccount,
    ) -> None:
        day = date(2026, 7, 3)
        await seed_txn(svc, account.id, -3500, day, name="MONTHLY SERVICE FEE")
        (fee,) = await _told(async_db_session, "fee_charged")
        assert fee.detected_amount == -3500

        dismissed = await svc.dismiss_insight(fee.id, owner_user_id=1)

        assert dismissed is not None and dismissed.status == "dismissed"
        # Running again must not resurrect it.
        (left,) = await _told(async_db_session, "fee_charged")
        assert left.status == "dismissed"

    async def test_an_old_fee_outside_the_lookback_stays_silent(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        account: FinanceAccount,
    ) -> None:
        """A historical import carries years of old fees; alerting on all of
        them buries the real, recent ones."""
        day = date(2026, 1, 5)
        await seed_txn(svc, account.id, -3500, day, name="MONTHLY SERVICE FEE")

        assert await _told(async_db_session, "fee_charged") == []
        # 0 disables the window and processes full history.
        assert len(await _told(async_db_session, "fee_charged", lookback_days=0)) == 1


class TestOverspend:
    """ "More than usual" has to mean "more than usual BY NOW": prior months
    are measured to the same day of the month. Against whole ones the rule
    could barely fire until the month was nearly over, by which point the
    money is spent and the warning is a post-mortem."""

    @pytest.mark.parametrize(
        ("months", "each", "now", "today", "told"),
        [
            # ~$100 in each of three prior months, $250 now (> 1.5x).
            ((4, 5, 6), {10: 10_000}, {10: 25_000}, _TODAY, [25_000]),
            # Only one prior month: not enough history.
            ((6,), {10: 10_000}, {10: 25_000}, _TODAY, []),
            # $100 by the 20th in a normal month, $250 this time. Against
            # whole prior months ($300) this never crossed 1.5x.
            ((4, 5, 6), {5: 10_000, 25: 20_000}, {5: 25_000}, _TODAY, [25_000]),
            # A baseline measured over three days is mostly noise, and one
            # early grocery run would read as a spending emergency.
            ((4, 5, 6), {2: 10_000}, {1: 90_000}, date(2026, 7, 3), []),
            # Ratios against a few dollars are arithmetic, not information.
            ((4, 5, 6), {5: 300}, {5: 4_000}, _TODAY, []),
        ],
        ids=["over", "one-month", "on-pace", "first-days", "small-change"],
    )
    async def test_a_month_is_judged_by_its_like(
        self,
        months: tuple[int, ...],
        each: dict[int, int],
        now: dict[int, int],
        today: date,
        told: list[int],
        svc: FinanceService,
        async_db_session: AsyncSession,
        account: FinanceAccount,
    ) -> None:
        dining = await seed_category(async_db_session, "Dining")
        for month, days in [*((m, each) for m in months), (7, now)]:
            for day, cents in days.items():
                await seed_txn(
                    svc,
                    account.id,
                    -cents,
                    date(2026, month, day),
                    name="DINING",
                    category_id=dining.id,
                )

        rows = await _told(async_db_session, "overspend_category", today)

        assert [row.detected_amount for row in rows] == told


async def _baseline(svc: FinanceService, count: int = 12, cash: int = 0) -> int:
    """An account carrying ``count`` ordinary $50 outflows, all older than
    the candidate window so they only ever act as the baseline."""
    account = await _account(svc, current_balance=cash)
    for index in range(count):
        day = _TODAY - timedelta(days=40 + index * 4)
        await seed_txn(svc, account.id, -5_000, day, name=f"CORNER STORE {index}")
    return account.id


class TestLargeTransaction:
    """A single outflow far outside the account's own recent norm."""

    @pytest.mark.parametrize(
        ("peers", "cents", "severities"),
        [
            (12, -40_000, ["warning"]),
            (12, -60_000, ["critical"]),
            # Above the account's median but under the absolute floor: a $150
            # charge is not news, however quiet the account usually is.
            (12, -15_000, []),
            # Six times the median, but too little history to trust that
            # median: only the absolute floor counts.
            (3, -30_000, []),
            (3, -60_000, ["warning"]),
        ],
    )
    async def test_a_charge_is_judged_by_its_own_account(
        self,
        peers: int,
        cents: int,
        severities: list[str],
        svc: FinanceService,
        async_db_session: AsyncSession,
    ) -> None:
        account_id = await _baseline(svc, peers)
        day = _TODAY - timedelta(days=5)
        await seed_txn(svc, account_id, cents, day, name="APPLIANCE WORLD")

        rows = await _told(async_db_session, "large_transaction")

        assert [
            (r.severity, r.detected_amount, r.related_account_id) for r in rows
        ] == [(severity, cents, account_id) for severity in severities]

    async def test_recurring_members_are_never_outliers(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """A mortgage payment is large every month; price_hike owns streams."""
        account_id = await _baseline(svc)
        day = _TODAY - timedelta(days=5)
        big = await seed_txn(svc, account_id, -218_400, day, name="MORTGAGE")
        stream = await _stream(async_db_session, name="MORTGAGE", amount=218_400)
        big.recurring_stream_id = stream.id
        async_db_session.add(big)
        await async_db_session.flush()

        assert await _told(async_db_session, "large_transaction") == []


@pytest.mark.usefixtures("usd")
class TestMissedRecurring:
    """A mature stream whose expected charge never showed up. Only
    commitments are chased: a shopping habit that happens to tick at a
    bill-like cadence is not a bill."""

    async def test_an_overdue_bill_says_which_and_how_much(
        self, async_db_session: AsyncSession
    ) -> None:
        stream = await _stream(async_db_session)

        # Nine days past due; monthly grace is five.
        (row,) = await _told(async_db_session, "missed_recurring", date(2026, 7, 10))

        assert row.severity == "warning"
        assert row.title == "ACME UTILITIES hasn't been paid"
        assert row.related_stream_id == stream.id
        assert row.detected_amount == 5_000

    async def test_income_does_not_arrive_and_is_not_unpaid(
        self, async_db_session: AsyncSession
    ) -> None:
        await _stream(async_db_session, name="PAYROLL", direction="inflow")

        (row,) = await _told(async_db_session, "missed_recurring", date(2026, 7, 10))

        assert row.title == "PAYROLL hasn't arrived"

    @pytest.mark.parametrize(
        ("fields", "today", "severities"),
        [
            # Inside the grace window.
            ({}, date(2026, 7, 4), []),
            # Four days late: past the weekly grace of three, inside the
            # monthly five.
            ({"frequency": "weekly"}, date(2026, 7, 5), ["warning"]),
            # Imported history leaves zombie streams whose expected date
            # passed years ago: cancelled subscriptions, not missed bills.
            (
                {
                    "last_date": date(2021, 2, 15),
                    "next_expected_date": date(2021, 3, 18),
                },
                _TODAY,
                [],
            ),
            # Its last charge is at or after the due date, so it is current.
            ({"last_date": date(2026, 7, 2)}, _TODAY, []),
            ({"is_muted": True}, date(2026, 7, 10), []),
            # Missing income is worse than a missed bill, and needs no
            # confirming.
            (
                {"direction": "inflow", "is_user_confirmed": False},
                date(2026, 7, 10),
                ["critical"],
            ),
            # "You have not been to Starbucks" is not an alert, however
            # overdue it looks.
            (
                {"name": "STARBUCKS", "is_user_confirmed": False},
                date(2026, 7, 10),
                [],
            ),
            # Confirming outranks a variable amount.
            (
                {"amount_is_variable": True, "frequency": "semi_monthly"},
                date(2026, 7, 10),
                ["warning"],
            ),
            # A bill typed in by hand is one, at any cadence.
            (
                {"source": "user", "frequency": "weekly", "is_user_confirmed": False},
                date(2026, 7, 10),
                ["warning"],
            ),
        ],
        ids=[
            "in-grace",
            "weekly-grace",
            "zombie",
            "paid",
            "muted",
            "income",
            "habit",
            "variable",
            "typed-in",
        ],
    )
    async def test_what_is_chased(
        self,
        fields: dict[str, Any],
        today: date,
        severities: list[str],
        async_db_session: AsyncSession,
    ) -> None:
        await _stream(async_db_session, **fields)

        rows = await _told(async_db_session, "missed_recurring", today)

        assert [row.severity for row in rows] == severities

    @pytest.mark.parametrize(
        "change",
        [
            # The payment lands late (a later import) and detection advances
            # the stream. Left alone, the alert sat as "new" forever, telling
            # every reader the bill was still missed.
            {
                "last_date": date(2026, 7, 12),
                "next_expected_date": date(2026, 8, 12),
            },
            # Pausing means "stop expecting this for a while", and the paused
            # stream never re-enters the rule's fetch to clear its alert.
            {"paused_until": date(9999, 12, 31)},
        ],
        ids=["paid", "paused"],
    )
    async def test_an_alert_that_stopped_being_true_is_taken_back(
        self, change: dict[str, date], async_db_session: AsyncSession
    ) -> None:
        stream = await _stream(async_db_session)
        before = await _told(async_db_session, "missed_recurring", date(2026, 7, 10))
        assert len(before) == 1
        stream.sqlmodel_update(change)
        async_db_session.add(stream)
        await async_db_session.flush()

        after = await _told(async_db_session, "missed_recurring", date(2026, 7, 13))

        assert after == []

    @pytest.mark.parametrize(
        ("already_told", "paid"),
        [
            (False, date(2026, 7, 3)),
            (True, date(2026, 7, 3)),
            # On the very day it was due.
            (False, date(2026, 7, 1)),
        ],
    )
    async def test_a_bill_that_moved_accounts_does_not_ghost_alert(
        self,
        already_told: bool,
        paid: date,
        svc: FinanceService,
        async_db_session: AsyncSession,
    ) -> None:
        """A commitment migrating accounts (card bill moved to checking)
        leaves the old stream permanently 'overdue'; a live sibling stream
        with the same payee proves the bill is still being paid. Learned only
        AFTER a pass already alerted, the wrong alert is taken back."""
        old_card = await _account(svc, name="AMEX", account_type="credit_card")
        await _stream(async_db_session, name="ELEANOR", account_id=old_card.id)
        if already_told:
            told = await _told(async_db_session, "missed_recurring", date(2026, 7, 15))
            assert len(told) == 1

        checking = await _account(svc)
        await _stream(
            async_db_session,
            name="ELEANOR",
            account_id=checking.id,
            last_date=paid,
            next_expected_date=date(2026, 8, 3),
        )

        day = date(2026, 7, 16)
        assert await _told(async_db_session, "missed_recurring", day) == []

    @pytest.mark.parametrize("already_told", [False, True])
    async def test_an_internal_transfer_rhythm_is_never_a_missed_bill(
        self,
        already_told: bool,
        svc: FinanceService,
        async_db_session: AsyncSession,
        account: FinanceAccount,
    ) -> None:
        """A monthly checking->savings sweep is money moved, not money owed.
        One leg can be imported before the other says so: the alert is then
        taken back, and the one of a real bill is not."""
        stream = await _stream(async_db_session, name="Transfer to Savings")
        bill = await _stream(async_db_session)
        if already_told:
            told = await _told(async_db_session, "missed_recurring", date(2026, 7, 15))
            assert len(told) == 2
        leg = await seed_txn(svc, account.id, -75_000, date(2026, 6, 1), name="Sweep")
        leg.is_transfer = True
        leg.recurring_stream_id = stream.id
        async_db_session.add(leg)
        await async_db_session.flush()

        rows = await _told(async_db_session, "missed_recurring")

        assert [row.related_stream_id for row in rows] == [bill.id]


@pytest.mark.parametrize(
    ("due", "last", "today", "floor", "reads"),
    [
        # No resolved cadence yet: nothing to be overdue against.
        (None, None, _TODAY, None, "fresh"),
        (date(2026, 7, 1), date(2026, 6, 1), date(2026, 7, 4), None, "fresh"),
        # Arrived late.
        (date(2026, 7, 1), date(2026, 7, 8), date(2026, 7, 10), None, "fresh"),
        (date(2026, 7, 1), date(2026, 6, 1), date(2026, 7, 10), None, "overdue"),
        (
            date(2021, 3, 18),
            date(2021, 2, 15),
            _TODAY,
            _TODAY - timedelta(days=90),
            "stale",
        ),
        # With the lookback off even a years-dead stream reads overdue, as the
        # rule itself then has no zombie skip.
        (date(2021, 3, 18), date(2021, 2, 15), _TODAY, None, "overdue"),
    ],
)
def test_how_a_stream_reads_on_a_day(
    due: date | None, last: date | None, today: date, floor: date | None, reads: str
) -> None:
    """The boundary the Bills & Income tab's dot reads directly."""
    stream = _bill(next_expected_date=due, last_date=last)
    assert stream_staleness(stream, today, floor) == reads


class TestAgainstTheDemoDataset:
    """Every rule has to stay quiet on ordinary data, and loud only where
    the seed put something to find.

    The demo household is months of jittered groceries, coffee and
    subscriptions paid on time, plus a handful of planted anomalies inside
    the rules' windows - a vet bill, an overdraft fee. A rule that fires
    on the ordinary part will bury a real finding, so this pins both the
    silence and the exact set of alerts the plants are allowed to raise.
    """

    async def test_ordinary_activity_does_not_produce_an_alert_storm(
        self, async_db_session: AsyncSession
    ) -> None:
        await demo_seed.seed_demo(async_db_session, owner_user_id=1)
        await async_db_session.commit()

        # Seeding runs the rules on its way through the import lane, so this
        # pass is already a repeat and must add nothing.
        again = await generate_insights(async_db_session, owner_user_id=1)

        rows = await rows_of(async_db_session, FinanceInsight)
        assert again.created == 0
        assert len(rows) <= 8, (
            f"rules are firing on ordinary activity: {[r.title for r in rows]}"
        )
        # Jittered groceries and coffee are never outliers; the one planted
        # outlier - the vet bill - is, and it is the only one.
        large = await _insights_of(async_db_session, "large_transaction")
        assert [r.detected_amount for r in large] == [-38_940], (
            f"an ordinary charge read as an outlier: {[r.title for r in large]}"
        )
        # Every seeded stream is paid up to date.
        assert await _insights_of(async_db_session, "missed_recurring") == []


def _apr(bps: int, carried: int | None = None) -> list[dict[str, Any]]:
    apr = {"apr_type": "purchase_apr", "apr_percentage_bps": bps}
    return [apr | ({"balance_subject_to_apr": carried} if carried else {})]


async def _card(
    session: AsyncSession,
    svc: FinanceService,
    *,
    balance: int = 4_429_651,
    credit_limit: int | None = None,
    **detail: Any,
) -> None:
    card = await _account(
        svc, "Amex Gold", "credit_card", "liability", current_balance=balance
    )
    card.credit_limit = credit_limit
    session.add_all(
        [
            card,
            FinanceLiabilityDetail(
                owner_user_id=1, account_id=card.id, liability_type="credit", **detail
            ),
        ]
    )
    await session.flush()


_DUE_SOON = {
    "minimum_payment_amount": 180_111,
    "next_payment_due_date": date(2026, 7, 25),
}


class TestCreditCardRules:
    """The predefined credit checks: past due, minimum vs cash, APR, limit.

    The point of these rules is that "your credit card is in trouble" is
    something the system is told to look for, never something a model has to
    happen to notice.
    """

    @pytest.mark.parametrize(
        ("kind", "cash", "card", "told"),
        [
            # $1,801.11 due against $1,203.96 of cash.
            ("min_payment_gap", 120_396, _DUE_SOON, ("critical", "short $597.15")),
            ("min_payment_gap", 180_110, _DUE_SOON, ("critical", "short $0.01")),
            ("min_payment_gap", 180_111, _DUE_SOON, None),
            (
                "min_payment_gap",
                0,
                _DUE_SOON | {"next_payment_due_date": _TODAY},
                ("critical", "short $1,801.11"),
            ),
            # A payday can land before a due date months out.
            (
                "min_payment_gap",
                100,
                {
                    "minimum_payment_amount": 180_111,
                    "next_payment_due_date": date(2026, 9, 20),
                },
                None,
            ),
            (
                "high_apr_carry",
                0,
                {"aprs": _apr(2_999, carried=4_341_575)},
                ("warning", "29.99% - roughly $1,085.03 a month"),
            ),
            # A 30% APR on a card that never carries a balance costs nothing,
            # and with no minimum stated there is no payment to fall short of.
            (
                "high_apr_carry",
                0,
                {
                    "next_payment_due_date": date(2026, 7, 25),
                    "aprs": _apr(2_999),
                    "last_statement_balance": 250_000,
                    "last_payment_amount": 250_000,
                },
                None,
            ),
            # AMEX-style institutions omit balance_subject_to_apr; a statement
            # not paid in full is the fallback proof.
            (
                "high_apr_carry",
                0,
                {
                    "aprs": _apr(2_999),
                    "last_statement_balance": 4_341_575,
                    "last_payment_amount": 180_111,
                },
                ("warning", "About $41,614.64"),
            ),
            (
                "high_apr_carry",
                0,
                {"aprs": _apr(2_000, carried=10_000)},
                ("warning", "20.00%"),
            ),
            ("high_apr_carry", 0, {"aprs": _apr(1_999, carried=4_341_575)}, None),
            (
                "credit_utilization",
                0,
                {"balance": 80_000, "credit_limit": 100_000},
                ("warning", "80%"),
            ),
            (
                "credit_utilization",
                0,
                {"balance": 95_000, "credit_limit": 100_000},
                ("critical", "95%"),
            ),
            (
                "credit_utilization",
                0,
                {"balance": 79_999, "credit_limit": 100_000},
                None,
            ),
            (
                "card_overdue",
                0,
                {
                    "minimum_payment_amount": 180_111,
                    "next_payment_due_date": date(2026, 7, 11),
                    "is_overdue": True,
                },
                ("critical", "$1,801.11"),
            ),
        ],
    )
    async def test_a_card_in_trouble_is_told(
        self,
        kind: str,
        cash: int,
        card: dict[str, Any],
        told: tuple[str, str] | None,
        svc: FinanceService,
        async_db_session: AsyncSession,
    ) -> None:
        await _account(svc, current_balance=cash)
        await _card(async_db_session, svc, **card)

        await generate_insights(async_db_session, owner_user_id=1, today=_TODAY)

        rows = await rows_of(async_db_session, FinanceInsight)
        said = [(row.insight_type, row.severity) for row in rows]
        assert said == ([(kind, told[0])] if told else [])
        assert all(told and told[1] in f"{row.title} {row.body}" for row in rows)


async def _rent(session: AsyncSession, account_id: int) -> None:
    await _stream(
        session,
        name="RENT",
        amount=200_000,
        account_id=account_id,
        last_date=date(2026, 6, 30),
        next_expected_date=date(2026, 7, 30),
    )


@pytest.mark.parametrize(
    ("cash", "severities"),
    [
        (100_000, ["critical"]),
        # Two rents, to the cent.
        (400_000, []),
        # Nothing may be a balance nobody has told.
        (0, []),
    ],
)
async def test_bills_that_outrun_the_cash_are_told_with_the_day(
    cash: int,
    severities: list[str],
    svc: FinanceService,
    async_db_session: AsyncSession,
) -> None:
    account = await _account(svc, current_balance=cash)
    await _rent(async_db_session, account.id)

    rows = await _told(async_db_session, "cash_runway")

    assert [row.severity for row in rows] == severities
    assert all("2026-07-30" in row.title for row in rows)


async def _subscribed(
    session: AsyncSession,
    svc: FinanceService,
    account_id: int,
    name: str,
    amount: int,
    days: list[date],
) -> None:
    stream = await _stream(
        session,
        name=name,
        amount=amount,
        last_date=days[-1],
        next_expected_date=days[-1] + timedelta(days=30),
        is_subscription=True,
    )
    for txn in await seed_spend_series(svc, account_id, days, -amount, name):
        txn.recurring_stream_id = stream.id
        session.add(txn)
    await session.flush()


class TestSubscriptionCreep:
    async def test_a_new_service_on_top_of_the_pile_is_flagged(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        account: FinanceAccount,
    ) -> None:
        """No single price hike, but the total drifted: a second streaming
        service appeared in July."""
        months = [date(2026, m, 6) for m in (4, 5, 6, 7)]
        for name, amount, days in [
            ("NETFLIX", 1_549, months),
            ("HBO MAX", 1_849, [date(2026, 7, 10)]),
        ]:
            await _subscribed(async_db_session, svc, account.id, name, amount, days)

        (row,) = await _told(async_db_session, "subscription_creep")

        assert "$33.98" in row.title
        assert "typical $15.49" in row.body

    @pytest.mark.parametrize("since", [4, 6], ids=["steady", "no-norm-yet"])
    async def test_a_pile_that_did_not_grow_stays_silent(
        self,
        since: int,
        svc: FinanceService,
        async_db_session: AsyncSession,
        account: FinanceAccount,
    ) -> None:
        """A brand-new subscriber has no norm to drift from."""
        days = [date(2026, m, 6) for m in range(since, 8)]
        await _subscribed(async_db_session, svc, account.id, "NETFLIX", 1_549, days)

        assert await _told(async_db_session, "subscription_creep") == []


@pytest.mark.parametrize("cash", [None, 100_000], ids=["no-accounts", "all-well"])
async def test_a_household_with_no_trouble_is_told_nothing(
    cash: int | None, svc: FinanceService
) -> None:
    if cash is not None:
        await _account(svc, current_balance=cash)
        await _account(svc, "Visa", "credit_card", "liability")

    told = await generate_insights(svc.db, owner_user_id=1, today=_TODAY)

    assert told.created == 0


class TestTheRulesTheDayAfter(Reruns):
    """A household with something for every rule, read again each day."""

    writes = (FinanceInsight,)

    async def given(self, db: AsyncSession) -> None:
        self.today = _TODAY
        svc = FinanceService(db)
        account_id = await _baseline(svc, cash=100_000)
        dining = await seed_category(db, "Dining")
        await seed_txn(svc, account_id, -40_000, date(2026, 7, 15), name="APPLIANCE")
        await seed_txn(svc, account_id, -3_500, date(2026, 7, 3), name="SERVICE FEE")
        for month, cents in ((4, 10_000), (5, 10_000), (6, 10_000), (7, 25_000)):
            day = date(2026, month, 10)
            await seed_txn(svc, account_id, -cents, day, category_id=dining.id)
        await _stream(db)
        await _stream(db, name="NETFLIX", average_amount=1_549, last_amount=1_799)
        await _rent(db, account_id)
        months = [date(2026, m, 6) for m in (4, 5, 6, 7)]
        await _subscribed(db, svc, account_id, "HULU", 1_549, months)
        await _subscribed(db, svc, account_id, "HBO MAX", 1_849, [date(2026, 7, 10)])
        await _card(
            db,
            svc,
            credit_limit=5_000_000,
            minimum_payment_amount=180_111,
            next_payment_due_date=date(2026, 7, 25),
            is_overdue=True,
            aprs=_apr(2_999, carried=4_341_575),
        )

    async def run(self, db: AsyncSession) -> None:
        await generate_insights(db, owner_user_id=1, today=self.today)
        self.today += timedelta(days=1)

    async def test_the_household_has_something_for_every_rule(
        self, async_db_session: AsyncSession
    ) -> None:
        await self.given(async_db_session)
        told = [
            await generate_insights(async_db_session, owner_user_id=1, today=_TODAY)
            for _again in range(2)
        ]

        rows = await rows_of(async_db_session, FinanceInsight)
        assert [each.created for each in told] == [len(rows), 0]
        assert {row.insight_type for row in rows} == {
            "price_hike",
            "fee_charged",
            "overspend_category",
            "large_transaction",
            "missed_recurring",
            "credit_utilization",
            "card_overdue",
            "min_payment_gap",
            "high_apr_carry",
            "cash_runway",
            "subscription_creep",
        }
