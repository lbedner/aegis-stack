"""Tests for user-declared recurring streams ("Make recurring").

Detection guesses and is allowed to decline; this is the override, so the
cases that matter are the ones detection refuses - two occurrences, or a
cadence matching no canonical gap - plus the reconciliation that has to
happen alongside, because the same bill routinely already exists once or
twice under a drifted descriptor.
"""

from collections.abc import Iterable
from datetime import date

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.time import utcnow
from app.services.finance.domains.detection import (
    declare_recurring,
    detect_recurring,
    plan_recurring,
)
from app.services.finance.models import FinanceRecurringStream, FinanceTransaction
from app.services.finance.service import FinanceService
from tests._services import Reruns
from tests._session import rows_of
from tests.services._finance_factories import live_streams as _live_streams
from tests.services._finance_factories import seed_account as _account
from tests.services._finance_factories import (
    seed_bill,
    seed_spend_series,
    seed_txn,
)
from tests.services._finance_factories import seed_payee_txn as _txn

JULY = date(2026, 7, 1)
# A cycle of 120 days, which no canonical band covers, and one of six months.
ODD_DAYS = [date(2025, 1, 5), date(2025, 5, 5), date(2025, 9, 2), date(2025, 12, 31)]
GEICO_DAYS = [
    date(2024, 2, 25),
    date(2024, 8, 25),
    date(2025, 2, 25),
    date(2025, 8, 25),
]


async def _detect(db: AsyncSession, today: date = JULY) -> int:
    """How many streams a pass finds."""
    return (await detect_recurring(db, owner_user_id=1, today=today)).detected


async def _monthly(
    svc: FinanceService,
    account_id: int,
    name: str,
    months: Iterable[int],
    *,
    day: int,
    cents: int,
) -> list[FinanceTransaction]:
    """One charge a month from the same payee."""
    days = [date(2026, month, day) for month in months]
    return await seed_spend_series(svc, account_id, days, cents, name)


async def _of_payee(
    svc: FinanceService, name: str, rows: list[FinanceTransaction]
) -> int:
    """Say all of them are one payee's."""
    merchant = await svc.create_merchant(name, owner_user_id=1)
    await svc.assign_merchant([t.id for t in rows], merchant.id, owner_user_id=1)
    return merchant.id


class TestDeclareRecurring:
    @pytest.mark.parametrize(
        ("days", "frequency", "due"),
        [
            # MIN_OCCURRENCES is 3. The user saying "this is my rent" outranks
            # a threshold that exists only to keep a guess honest.
            ([date(2026, 6, 1), date(2026, 7, 1)], "monthly", date(2026, 7, 31)),
            # Gaps of ~120 days, between quarterly's ceiling and semiannual's
            # floor: declaring keeps the real median.
            (
                [date(2026, 1, 5), date(2026, 5, 5), date(2026, 9, 2)],
                "irregular",
                date(2026, 12, 31),
            ),
            # One has no cadence to measure.
            ([date(2026, 7, 1)], "unknown", None),
        ],
    )
    async def test_what_detection_refuses_can_be_declared(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        days: list[date],
        frequency: str,
        due: date | None,
    ) -> None:
        account = await _account(svc)
        txns = await seed_spend_series(svc, account.id, days, -180_000, "ACME RENT")
        assert await _detect(async_db_session) == 0

        result = await declare_recurring(
            async_db_session, [t.id for t in txns], owner_user_id=1
        )

        assert (result.streams, result.transactions) == (1, len(days))
        [stream] = await _live_streams(async_db_session)
        assert stream.is_user_confirmed is True
        assert stream.frequency == frequency
        assert stream.next_expected_date == due

    @pytest.mark.asyncio
    async def test_selecting_some_sweeps_in_the_rest(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """Declaring from 2 of 5 must not leave 3 pointing elsewhere - that
        is what keeps the old stream alive as a duplicate."""
        account = await _account(svc)
        txns = await _monthly(
            svc, account.id, "ACME GYM", range(1, 6), day=3, cents=-3_000
        )

        result = await declare_recurring(
            async_db_session, [txns[0].id, txns[1].id], owner_user_id=1
        )

        assert result.transactions == 5  # not 2
        [stream] = await _live_streams(async_db_session)
        linked = await rows_of(async_db_session, FinanceTransaction)
        assert [t.recurring_stream_id for t in linked] == [stream.id] * 5

    @pytest.mark.asyncio
    async def test_it_absorbs_the_stream_detection_already_made(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """The reconciliation case. Detection found this bill already;
        declaring it must CONFIRM that row, not add a second one."""
        account = await _account(svc)
        txns = await _monthly(
            svc, account.id, "ACME UTILITIES", range(1, 5), day=9, cents=-8_800
        )
        assert await _detect(async_db_session) == 1
        detected = (await _live_streams(async_db_session))[0]
        assert detected.is_user_confirmed is False

        result = await declare_recurring(
            async_db_session, [txns[0].id], owner_user_id=1
        )

        assert result.streams == 1
        live = await _live_streams(async_db_session)
        assert len(live) == 1  # absorbed in place, not duplicated
        assert live[0].id == detected.id
        assert live[0].is_user_confirmed is True

    @pytest.mark.asyncio
    async def test_a_drifted_duplicate_is_reconciled_away(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """The case this feature exists for. One payee arrived under two
        descriptors, so detection keyed it twice. Naming the payee re-keys
        both groups onto ``merchant:{id}``; declaring then has to leave ONE
        stream standing, with the husks retired.
        """
        account = await _account(svc)
        old = await _monthly(
            svc, account.id, "NETFLIX.COM 866-579", range(1, 4), day=7, cents=-1_599
        )
        new = await _monthly(
            svc, account.id, "NETFLIX 4013 CA", range(4, 7), day=7, cents=-1_599
        )
        assert await _detect(async_db_session) == 2
        assert len(await _live_streams(async_db_session)) == 2

        merchant_id = await _of_payee(svc, "Netflix", old + new)

        result = await declare_recurring(async_db_session, [old[0].id], owner_user_id=1)

        assert result.streams == 1
        assert result.transactions == 6  # both descriptors, one bill
        assert result.reconciled == 2  # the two descriptor-keyed husks
        live = await _live_streams(async_db_session)
        assert len(live) == 1
        assert live[0].merchant_id == merchant_id
        assert live[0].is_user_confirmed is True

    @pytest.mark.asyncio
    async def test_curation_survives_the_declaration(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """A muted bill that un-mutes itself because it was re-keyed is
        worse than one that stays quiet."""
        account = await _account(svc)
        txns = await _monthly(
            svc, account.id, "ACME NEWS", range(1, 5), day=12, cents=-900
        )
        await _detect(async_db_session)
        [stream] = await _live_streams(async_db_session)
        stream.is_muted = True
        await async_db_session.flush()

        await declare_recurring(async_db_session, [txns[0].id], owner_user_id=1)

        live = await _live_streams(async_db_session)
        assert len(live) == 1
        assert live[0].is_muted is True

    @pytest.mark.asyncio
    async def test_separate_accounts_stay_separate_bills(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """The stream key includes the account, so the same payee billed on
        two cards is two commitments - merging them would understate what
        is actually leaving each account."""
        first = await _account(svc, "Checking")
        second = await _account(svc, "Savings")
        a = await _txn(svc, first.id, "ACME SAAS", date(2026, 5, 2), -1_000)
        b = await _txn(svc, second.id, "ACME SAAS", date(2026, 5, 2), -1_000)

        result = await declare_recurring(
            async_db_session, [a.id, b.id], owner_user_id=1
        )

        assert result.streams == 2

    @pytest.mark.asyncio
    async def test_empty_selection_is_a_no_op(
        self, async_db_session: AsyncSession
    ) -> None:
        result = await declare_recurring(async_db_session, [], owner_user_id=1)
        assert (result.streams, result.transactions, result.reconciled) == (0, 0, 0)


class TestRecurringPreview:
    """The preview must describe the write exactly, because its whole job
    is to let someone agree to a roll-up they cannot otherwise see."""

    @pytest.mark.asyncio
    async def test_preview_reports_the_full_rollup_not_the_selection(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        account = await _account(svc)
        txns = await _monthly(
            svc, account.id, "ACME GYM", range(1, 6), day=3, cents=-3_000
        )

        plan = await plan_recurring(async_db_session, [txns[0].id], owner_user_id=1)

        assert len(plan) == 1
        group = plan[0]
        assert group.occurrence_count == 5  # what would roll up
        assert group.selected_count == 1  # what was ticked
        assert len(group.members) == 5  # shown in the dialog
        assert group.frequency == "monthly"

    @pytest.mark.asyncio
    async def test_preview_names_the_streams_it_would_fold_in(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        account = await _account(svc)
        old = await _monthly(
            svc, account.id, "NETFLIX.COM 866-579", range(1, 4), day=7, cents=-1_599
        )
        new = await _monthly(
            svc, account.id, "NETFLIX 4013 CA", range(4, 7), day=7, cents=-1_599
        )
        await _detect(async_db_session)
        await _of_payee(svc, "Netflix", old + new)

        plan = await plan_recurring(async_db_session, [old[0].id], owner_user_id=1)

        assert len(plan) == 1
        assert plan[0].occurrence_count == 6
        # Both descriptor-keyed streams are named as folding in.
        assert len(plan[0].absorbs) == 2
        assert plan[0].name == "Netflix"  # the payee, not a descriptor

    @pytest.mark.asyncio
    async def test_preview_does_not_write_anything(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        account = await _account(svc)
        txns = await _monthly(
            svc, account.id, "ACME GYM", range(1, 4), day=3, cents=-3_000
        )

        await plan_recurring(async_db_session, [t.id for t in txns], owner_user_id=1)

        assert await _live_streams(async_db_session) == []

    @pytest.mark.asyncio
    async def test_a_typed_name_wins_over_the_proposal(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        account = await _account(svc)
        txns = await _monthly(
            svc, account.id, "SQ *JOES 0093", range(1, 4), day=3, cents=-3_000
        )
        plan = await plan_recurring(
            async_db_session, [t.id for t in txns], owner_user_id=1
        )
        assert plan[0].name == "SQ *JOES 0093"  # the raw descriptor

        await declare_recurring(
            async_db_session,
            [t.id for t in txns],
            owner_user_id=1,
            names={plan[0].key: "Joe's Coffee"},
        )

        [stream] = await _live_streams(async_db_session)
        assert stream.name == "Joe's Coffee"

    @pytest.mark.asyncio
    async def test_an_unnamed_group_keeps_what_the_preview_proposed(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        account = await _account(svc)
        txns = await _monthly(
            svc, account.id, "ACME GYM", range(1, 4), day=3, cents=-3_000
        )

        await declare_recurring(
            async_db_session,
            [t.id for t in txns],
            owner_user_id=1,
            names={"some-other-key": "Wrong"},
        )

        [stream] = await _live_streams(async_db_session)
        assert stream.name == "ACME GYM"

    @pytest.mark.asyncio
    async def test_plan_keys_are_stable_across_calls(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """The UI previews, then sends names back keyed by these - so a key
        that changed between the two calls would silently drop the rename.
        """
        account = await _account(svc)
        txns = await _monthly(
            svc, account.id, "ACME GYM", range(1, 4), day=3, cents=-3_000
        )
        ids = [t.id for t in txns]

        first = await plan_recurring(async_db_session, ids, owner_user_id=1)
        second = await plan_recurring(async_db_session, ids, owner_user_id=1)

        assert [g.key for g in first] == [g.key for g in second]


class TestExclusions:
    """Unticking a row has to mean it, permanently.

    ``detect_recurring`` runs nightly at 02:00, after every connection
    sync, after every file import, and on demand from Rescan - four ways
    for a regrouping pass to put an excluded charge straight back. So the
    exclusion is not enforced in the declare path; it is enforced by
    detection refusing to touch a confirmed bill's membership.
    """

    @pytest.mark.asyncio
    async def test_the_nightly_pass_does_not_put_it_back(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """The whole point. Without pinning, detection regroups every
        Anthropic row under ``merchant:{id}``, finds the confirmed bill,
        and re-adds the charge that was deliberately dropped: here the real
        shape, one odd charge from the same payee in the same month."""
        account = await _account(svc)
        subscription = await _monthly(
            svc, account.id, "CLAUDE.AI SUBSCRIPTI", range(1, 8), day=11, cents=-21_625
        )
        odd = await _txn(svc, account.id, "ANTHROPIC USAGE", date(2026, 7, 13), -2_209)
        await _of_payee(svc, "Anthropic", [*subscription, odd])

        result = await declare_recurring(
            async_db_session,
            [subscription[0].id],
            owner_user_id=1,
            exclude_transaction_ids=[odd.id],
            names={"": ""},
        )
        assert result.transactions == 7  # not 8
        [bill] = await _live_streams(async_db_session)

        await _detect(async_db_session)

        claims = {
            t.id: t.recurring_stream_id
            for t in await rows_of(async_db_session, FinanceTransaction)
        }
        assert claims == dict.fromkeys([t.id for t in subscription], bill.id) | {
            odd.id: None
        }

    @pytest.mark.asyncio
    async def test_detection_leaves_a_confirmed_bills_members_alone(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        account = await _account(svc)
        txns = await _monthly(
            svc, account.id, "ACME GYM", range(1, 5), day=3, cents=-3_000
        )
        await declare_recurring(async_db_session, [t.id for t in txns], owner_user_id=1)
        [bill] = await _live_streams(async_db_session)

        await _detect(async_db_session)

        assert len(await _live_streams(async_db_session)) == 1
        members = await rows_of(async_db_session, FinanceTransaction)
        assert [t.recurring_stream_id for t in members] == [bill.id] * 4


class TestDismissalsSurviveDetection:
    """A dismissed proposal is a decision, and detection changes must not
    amnesia it: a key respelling (normalization change, descriptor
    drift) has to re-key the tombstone, not purge it and repropose the
    same bill loud. And a pattern that DIED must not be proposed at all:
    a monthly bill silent for seven months is history, not a bill."""

    @pytest.mark.asyncio
    async def test_a_dismissed_proposals_mute_survives_a_key_rename(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        account = await _account(svc)
        tombstone = FinanceRecurringStream(
            owner_user_id=1,
            account_id=account.id,
            direction="outflow",
            source="derived",
            is_user_confirmed=False,
            is_muted=True,
            deleted_at=utcnow(),
            # The OLD spelling of the key, before a normalization change.
            normalized_payee="JUSTANSWER LLC XXX XXX 1371 CA XXXX3007",
            name="JUSTANSWER LLC",
            frequency="monthly",
            average_amount=4_600,
        )
        async_db_session.add(tombstone)
        await async_db_session.flush()
        await _monthly(
            svc,
            account.id,
            "JUSTANSWER LLC XXX-XXX-1371 CA XXXX3007",
            range(3, 7),
            day=16,
            cents=-4_600,
        )

        await _detect(async_db_session)

        assert await _live_streams(async_db_session) == []  # still silent
        [adopted] = await rows_of(async_db_session, FinanceRecurringStream)
        assert adopted.is_muted is True
        assert adopted.deleted_at is not None
        assert adopted.normalized_payee == "JUSTANSWER LLC CA"  # re-keyed
        assert adopted.occurrence_count == 4  # facts refreshed

    @pytest.mark.asyncio
    async def test_a_monthly_pattern_dead_for_months_is_not_proposed(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        account = await _account(svc)
        await _monthly(svc, account.id, "OLD GYM", range(1, 6), day=16, cents=-4_600)

        await _detect(async_db_session, date(2026, 12, 20))

        assert await _live_streams(async_db_session) == []

    @pytest.mark.asyncio
    async def test_an_annual_bill_survives_its_own_gap(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """The silence window scales with cadence: eleven quiet months
        is an annual bill mid-cycle, not a dead one."""
        account = await _account(svc)
        for y in (2024, 2025, 2026):
            await _txn(svc, account.id, "ACME INSURANCE", date(y, 1, 15), -80_000)

        await _detect(async_db_session, date(2026, 12, 20))

        live = await _live_streams(async_db_session)
        assert [s.frequency for s in live] == ["annually"]


class TestAConfirmedBillIsNotReproposed:
    """A confirmed bill's own history - a dead price era, a descriptor
    with a city tail - regroups as unlinked charges and came back as a
    "new" bill beside the one the user settled ("is it HBO or not?").
    Identity: key tokens nest, same cadence, roughly the bill's price."""

    @pytest.mark.parametrize(
        ("bill", "cents", "charge", "charged", "beside"),
        [
            ("HBO Max", 1_849, "HBO Max NEW YORK NY XXXX3007", -1_549, 0),
            # Tokens that OVERLAP but nest neither way are two bills - the
            # Anthropic case this machinery exists for.
            ("ANTHROPIC SUBS", 21_625, "ANTHROPIC USAGE", -2_209, 1),
            # Nested tokens alone are not identity: a premium tier at twice
            # the price is a different subscription, not an era.
            ("ACME GYM", 3_000, "ACME GYM PRO", -6_000, 1),
        ],
    )
    async def test_only_its_own_dead_era_is_suppressed(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        bill: str,
        cents: int,
        charge: str,
        charged: int,
        beside: int,
    ) -> None:
        account = await _account(svc)
        settled = await seed_bill(svc, account.id, bill, cents, date(2026, 9, 16))
        await _monthly(svc, account.id, charge, range(3, 7), day=15, cents=charged)

        await _detect(async_db_session)

        live = {s.id for s in await _live_streams(async_db_session)}
        assert settled.id in live
        assert len(live) == 1 + beside

    @pytest.mark.asyncio
    async def test_the_guard_reads_where_a_standalone_install_writes(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """detect(owner_user_id=None) - the standalone-install path -
        STORES streams under owner 0 (``store_owner``). The guard must
        look for confirmed bills there too: an IS NULL lookup finds
        nothing, and the dead era walks straight past it."""
        account = await _account(svc, owner_user_id=None)
        await seed_bill(
            svc, account.id, "HBO Max", 1_849, date(2026, 9, 16), owner_user_id=None
        )
        for m in range(3, 7):
            await seed_txn(
                svc,
                account.id,
                -1_549,
                date(2026, m, 15),
                name="HBO Max NEW YORK NY XXXX3007",
                owner_user_id=None,  # type: ignore[arg-type]
            )

        await detect_recurring(async_db_session, owner_user_id=None)

        live = await _live_streams(async_db_session)
        assert [s.name for s in live] == ["HBO Max"]


class TestDescriptorChurnStillGroups:
    """A processor that embeds the statement date makes every month a
    unique descriptor - one YouTube subscription became "...CA 05/25",
    "...CA 06/25", never reaching MIN_OCCURRENCES, never detected. The
    detection key must survive date fragments and reference numbers."""

    @pytest.mark.parametrize(
        "descriptors",
        [
            [f"YT PRIMETIME G.CO/HELPPAY# CA {m:02d}/25" for m in range(3, 8)],
            # A masked card reference that reformats, then a bare number.
            [
                f"DERMSTORE USD DE {tail}"
                for tail in (
                    "XXXX--X4013",
                    "XXXX4013",
                    "303450932",
                    "XXXX--X4013",
                    "319079930",
                )
            ],
        ],
    )
    async def test_a_drifting_descriptor_is_one_stream(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        descriptors: list[str],
    ) -> None:
        account = await _account(svc)
        for month, name in enumerate(descriptors, start=3):
            await _txn(svc, account.id, name, date(2026, month, 25), -999)

        await _detect(async_db_session)

        [stream] = await _live_streams(async_db_session)
        assert stream.frequency == "monthly"
        assert stream.occurrence_count == 5


class TestInterleavedAmountsSplit:
    """One payee, two subscriptions, one descriptor: Apple billing $2.99
    iCloud and $12.99 Music interleaves two monthly rhythms. Grouped as
    one, the gaps look like nothing and detection walks away - the
    charges must fall apart into their amount bands and detect as two."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("charges", "amounts"),
        [
            # The one charged more often keeps the payee's own key.
            (
                [(range(4, 8), 3, -299), (range(2, 8), 21, -1_299)],
                [1_299, 299],
            ),
            # Three months of each are enough.
            (
                [(range(5, 8), 3, -299), (range(5, 8), 21, -1_299)],
                [299, 1_299],
            ),
            # One that went up a little is the same one still.
            (
                [
                    (range(4, 8), 3, -2_000),
                    (range(2, 5), 21, -4_000),
                    (range(5, 8), 21, -4_500),
                ],
                [4_250, 2_000],
            ),
        ],
    )
    async def test_two_interleaved_subscriptions_become_two_streams(
        self,
        charges: list[tuple[range, int, int]],
        amounts: list[int],
        svc: FinanceService,
        async_db_session: AsyncSession,
    ) -> None:
        account = await _account(svc)
        for months, day, cents in charges:
            await _monthly(
                svc, account.id, "APPLE.COM/BILL", months, day=day, cents=cents
            )

        await _detect(async_db_session)

        live = await _live_streams(async_db_session)
        first, second = sorted(live, key=lambda s: s.normalized_payee)
        assert [int(s.average_amount) for s in (first, second)] == amounts
        assert {s.frequency for s in live} == {"monthly"}
        assert second.normalized_payee.startswith(f"{first.normalized_payee}#")

    @pytest.mark.asyncio
    async def test_a_live_band_survives_its_dead_sibling(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """One subscription of a pair ends; the mixed group has no whole
        rhythm and only ONE viable band - that band is still a real,
        living bill and must propose alone, not die with its sibling."""
        account = await _account(svc)
        # Interleaved for six months, then the $12.99 sub ends and the
        # $2.99 one runs on alone for a year.
        for m in range(1, 7):
            await _txn(svc, account.id, "APPLE.COM/BILL", date(2025, m, 21), -1_299)
        for m in range(1, 13):
            await _txn(svc, account.id, "APPLE.COM/BILL", date(2025, m, 3), -299)
        await _monthly(
            svc, account.id, "APPLE.COM/BILL", range(1, 9), day=3, cents=-299
        )

        await _detect(async_db_session, date(2026, 8, 20))

        live = await _live_streams(async_db_session)
        assert [int(s.average_amount) for s in live] == [299]

    @pytest.mark.asyncio
    async def test_a_variable_utility_stays_one_stream(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """Splitting is a fallback, never the first move: an electric
        bill swinging seasonally ($80 to $210) has one clean monthly
        rhythm, and amount bands must not carve it up."""
        account = await _account(svc)
        for m, cents in (
            (2, -8_000),
            (3, -12_000),
            (4, -9_500),
            (5, -21_000),
            (6, -8_400),
        ):
            await _txn(svc, account.id, "TOWN ELECTRIC", date(2026, m, 9), cents)

        await _detect(async_db_session)

        live = await _live_streams(async_db_session)
        assert len(live) == 1
        assert live[0].occurrence_count == 5


class TestMultipleBillsPerPayee:
    """One payee can sell you two things. Anthropic bills a subscription
    and API usage; Amazon bills Prime and AWS. The stream key used to be
    the payee, so the second one could not exist."""

    @pytest.mark.asyncio
    async def test_a_second_bill_lives_beside_the_first(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        account = await _account(svc)
        subscription = await _monthly(
            svc, account.id, "ANTHROPIC SUBS", range(1, 8), day=11, cents=-21_625
        )
        usage = await _monthly(
            svc, account.id, "ANTHROPIC USAGE", range(1, 8), day=24, cents=-2_209
        )
        merchant_id = await _of_payee(svc, "Anthropic", [*subscription, *usage])
        halves = [
            {
                "transaction_ids": [this[0].id],
                "exclude_transaction_ids": [t.id for t in other],
                "owner_user_id": 1,
            }
            for this, other in ((subscription, usage), (usage, subscription))
        ]

        [first] = await plan_recurring(async_db_session, **halves[0])
        await declare_recurring(
            async_db_session, **halves[0], names={first.key: "Claude Code"}
        )
        # Now the excluded half as its own bill.
        [second] = await plan_recurring(async_db_session, **halves[1])
        await declare_recurring(async_db_session, **halves[1])

        assert first.creates_new_bill is False
        assert second.creates_new_bill is True
        assert second.existing_bill_name == "Claude Code"
        live = await _live_streams(async_db_session)
        # Unnamed, one takes the PAYEE name, which is why renaming matters:
        # "Anthropic" twice would be two bills you cannot tell apart.
        assert sorted(s.name for s in live) == ["Anthropic", "Claude Code"]
        # Same payee on both, distinct keys so the unique index allows it.
        assert all(s.merchant_id == merchant_id for s in live)
        assert len({s.normalized_payee for s in live}) == 2


class TestDeclaringAgain(Reruns):
    """The fork is reserved for genuinely different rows: the same
    declaration twice updates one bill, and does not make two."""

    writes = (FinanceRecurringStream, FinanceTransaction)

    async def given(self, db: AsyncSession) -> None:
        svc = FinanceService(db)
        account = await _account(svc)
        self.txns = await _monthly(
            svc, account.id, "ACME GYM", range(1, 5), day=3, cents=-3_000
        )

    async def run(self, db: AsyncSession) -> None:
        await declare_recurring(db, [t.id for t in self.txns], owner_user_id=1)


class TestDetectionLeavesRealBillsAlone:
    """Re-scan is a proposal engine for the DETECTED queue only.

    Anything that reached Bills or Income - confirmed by hand, typed in,
    or shown there because the detector called it a subscription - is off
    limits, along with every transaction inside it. The button exists to
    pick up new payees; it must not be able to rename, re-key, merge,
    re-amount or prune a bill somebody curated.

    The cost is real and deliberate: a curated bill no longer absorbs
    next month's charge, and naming a payee no longer renames it. Growing
    or renaming a bill is now an explicit act.
    """

    @pytest.mark.asyncio
    async def test_a_confirmed_bill_is_not_renamed(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        account = await _account(svc)
        txns = await _monthly(
            svc, account.id, "ACME SUBSCRIPTION", range(1, 5), day=4, cents=-1_200
        )
        await declare_recurring(async_db_session, [t.id for t in txns], owner_user_id=1)
        await _of_payee(svc, "Acme", txns)

        await _detect(async_db_session)

        live = await _live_streams(async_db_session)
        assert len(live) == 1
        assert live[0].name == "ACME SUBSCRIPTION"  # untouched, not "Acme"
        assert live[0].is_user_confirmed is True

    @pytest.mark.asyncio
    async def test_a_detected_stream_is_still_fair_game(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """The other half - nothing above should stop detection doing its
        job on rows nobody has curated."""
        account = await _account(svc)
        await _monthly(
            svc, account.id, "SOME SHOP 123", range(1, 5), day=9, cents=-2_500
        )

        assert await _detect(async_db_session) == 1


class TestDeclaredAmount:
    """The amount the USER knows, not the median of whatever the sweep
    rounded up.

    Real case: one $5,000 payroll deposit was picked, the sweep pulled in
    all 32 transactions sharing that bank descriptor ($500 to $16,320),
    and the proposed amount came out $4,420 "varies". The user knew the
    figure; the detector could only average strangers.
    """

    async def _spread(self, svc: FinanceService, account_id: int):
        """One descriptor, wildly different amounts - the shape that makes
        a median meaningless."""
        # Median lands nowhere near the $5,000 pick, which is the point.
        amounts = [50_000, 60_000, 500_000, 70_000, 1_632_000]
        return [
            await _txn(
                svc, account_id, "PURE PROACTIVE H PAYROLL", date(2026, m, 15), a
            )
            for m, a in enumerate(amounts, start=1)
        ]

    @pytest.mark.asyncio
    async def test_the_plan_reports_what_you_actually_picked(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        account = await _account(svc)
        txns = await self._spread(svc, account.id)
        picked = txns[2]  # the $5,000 one

        plan = await plan_recurring(async_db_session, [picked.id], owner_user_id=1)

        assert plan[0].occurrence_count == 5  # the whole sweep...
        assert plan[0].selected_amount == 500_000  # ...but this is YOUR number
        assert plan[0].average_amount != 500_000  # the median disagrees

    @pytest.mark.asyncio
    async def test_a_stated_amount_pins_the_bill_fixed(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """Same rule update_recurring already follows: stating the amount
        beats the detector's average, so the bill stops reading "varies"."""
        account = await _account(svc)
        txns = await self._spread(svc, account.id)
        plan = await plan_recurring(async_db_session, [txns[2].id], owner_user_id=1)

        await declare_recurring(
            async_db_session,
            [txns[2].id],
            owner_user_id=1,
            amounts={plan[0].key: 500_000},
        )

        [stream] = await _live_streams(async_db_session)
        assert stream.expected_amount == 500_000
        assert stream.amount_is_variable is False

    @pytest.mark.asyncio
    async def test_without_a_stated_amount_nothing_is_pinned(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        account = await _account(svc)
        txns = await self._spread(svc, account.id)

        await declare_recurring(async_db_session, [txns[2].id], owner_user_id=1)

        [stream] = await _live_streams(async_db_session)
        assert stream.expected_amount is None


class TestDeclaringACadence:
    """The user states the cadence, because measuring it cannot always work.

    Detection now knows eight canonical gaps, semiannual included, so the
    case that first forced this - an insurance premium every February and
    August - is found on its own. Plenty is still unmeasurable: a bill on
    a 120-day cycle matches nothing, and an unmatched cadence is stored as
    "irregular", which the forecast cannot STEP. So the bill is correctly
    recognised as recurring and still never appears in the balance line.

    Stating the cadence is what puts it there.
    """

    async def _declared(
        self,
        svc: FinanceService,
        db: AsyncSession,
        days: list[date],
        stated: str | None = None,
    ) -> FinanceRecurringStream:
        account = await _account(svc)
        rows = await seed_spend_series(svc, account.id, days, -200_000, "Odd Bill")
        ids = [r.id for r in rows]
        [plan] = await plan_recurring(db, ids, owner_user_id=1)
        await declare_recurring(
            db,
            ids,
            owner_user_id=1,
            frequencies={plan.key: stated} if stated else None,
            amounts={plan.key: 200_000},
        )
        [stream] = await _live_streams(db)
        return stream

    @pytest.mark.parametrize(
        ("days", "stated", "frequency"),
        [
            # The premise: 120 days matches no band.
            (ODD_DAYS, None, "irregular"),
            # The bill that forced this feature is measured on its own now.
            (GEICO_DAYS, None, "semi_annually"),
            ([date(2026, m, 6) for m in (4, 5, 6)], None, "monthly"),
            # Accepting a label nothing can step would put the bill right
            # back where it started, only now looking deliberate.
            (ODD_DAYS, "whenever", "irregular"),
        ],
    )
    async def test_without_a_cadence_it_can_step_it_is_measured(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        days: list[date],
        stated: str | None,
        frequency: str,
    ) -> None:
        stream = await self._declared(svc, async_db_session, days, stated)

        assert stream.frequency == frequency

    async def test_a_stated_cadence_wins_and_reaches_the_forecast(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """The whole point. An irregular bill cannot be stepped, so it
        never lands in the projection; a stated one does."""
        stream = await self._declared(svc, async_db_session, ODD_DAYS, "quarterly")

        assert stream.frequency == "quarterly"
        # Last occurrence 2025-12-31, stepped a quarter, not a 120d median.
        assert stream.next_expected_date == date(2026, 3, 31)
        result = await svc.project_balances(
            owner_user_id=1, days=200, today=date(2026, 1, 1)
        )
        assert any(p.name == "Odd Bill" for p in result.points)
