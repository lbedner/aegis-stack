"""Attaching a stray transaction to the bill it paid.

The matcher unites bills and transactions automatically when the payee
key lines up - but a changed descriptor, a hand-entered bill, or an
excluded row breaks the link, and the bill nags "hasn't been paid"
about money that visibly left (12 overdue-but-paid bills, confirmed
live). Attach is the reconciliation verb: consume the occurrence AND
teach the payee key, so future months match on their own - the half
Quicken's "mark as paid" never had.

The backfill half - claiming the payee's other unclaimed rows - was cast
over the WHOLE payee: every unclaimed row of that merchant in the bill's
direction, with no amount test and no cadence test. One "mark as paid"
on the CVS ExtraCare charge swept in all 273 CVS purchases ever made.
Measured on the live ledger, members against what each stream's own
cadence and span allow:

    Wix          annually   36 members    7 expected   4.8x
    Citi         monthly   109 members   33 expected   3.2x
    Cvs          monthly   273 members   88 expected   3.1x
    Foam & Wash  monthly   175 members   86 expected   2.0x
    Apple        monthly   131 members   87 expected   1.5x
    Spotify      monthly   130 members   88 expected   1.5x
    YouTube      monthly   112 members   77 expected   1.4x

Citi is the clearest shape: three "INTEREST CHARGED TO ..." lines per
statement - $117.90, $29.24, $4.07 - all claimed by one monthly stream,
so the bill's own median landed on the small ones and the figure shown
was a third of the real charge.

The picker beside this already knew both rules and earned them the hard
way (``recurring_match_candidates``: half to double the expected figure,
within a cadence-scaled window of the due date), which made two answers
to "could this row be this bill's payment" in one codebase. The amount
band is now shared. The cadence half differs in kind - the picker asks
which payment was THIS due date, the backfill asks which past rows were
this bill - so the backfill caps itself at one row per period instead.
"""

from datetime import date

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.finance.service import FinanceService
from tests.services._finance_factories import seed_account as _account
from tests.services._finance_factories import seed_category, seed_stream


async def _bill(svc, account, **overrides):
    defaults = dict(
        name="World Anvil",
        expected_amount=1_500,
        next_expected_date=date(2026, 7, 30),
        account_id=account.id,
    )
    defaults.update(overrides)
    return await seed_stream(svc, **defaults)


async def _claimed_ids(db: AsyncSession, stream_id: int) -> set[int]:
    """The stream's members, read in ONE query. Refreshing rows one by
    one to check membership re-loads a column per object - an N+1, and
    a test that models the very shape the gate exists to catch."""
    from app.services.finance.domains.planning.recurring import queries

    return {t.id for t in await queries.stream_members(db, stream_id)}


async def _payment(
    svc, account, *, day=date(2026, 8, 2), cents=-1_500, name="WORLDANVIL.COM 88291"
):
    return await svc.create_transaction(
        account_id=account.id,
        amount=cents,
        txn_date=day,
        owner_user_id=1,
        name=name,
    )


class TestAttach:
    @pytest.mark.asyncio
    async def test_it_consumes_the_occurrence(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """Membership set, due date stepped from the PAYMENT's date (the
        same rule the automatic matcher follows), occurrence counted."""
        account = await _account(svc)
        bill = await _bill(svc, account)
        payment = await _payment(svc, account)

        updated = await svc.attach_transaction_to_stream(
            payment.id, bill.id, owner_user_id=1
        )

        await async_db_session.refresh(payment)
        assert payment.recurring_stream_id == bill.id
        assert updated.next_expected_date == date(2026, 9, 2)
        assert updated.last_date == date(2026, 8, 2)
        assert updated.occurrence_count == 1

    @pytest.mark.asyncio
    async def test_it_teaches_the_bill_the_payees_key(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """The half that ends the treadmill: the bill adopts the
        transaction's merchant, so NEXT month's charge matches without
        anyone doing anything."""
        account = await _account(svc)
        merchant = await svc.create_merchant("World Anvil", owner_user_id=1)
        bill = await _bill(svc, account)
        payment = await _payment(svc, account)
        payment.merchant_id = merchant.id
        async_db_session.add(payment)
        await async_db_session.flush()

        updated = await svc.attach_transaction_to_stream(
            payment.id, bill.id, owner_user_id=1
        )

        assert updated.merchant_id == merchant.id

    @pytest.mark.asyncio
    async def test_it_teaches_the_transaction_when_the_bill_knows_more(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        account = await _account(svc)
        merchant = await svc.create_merchant("World Anvil", owner_user_id=1)
        bill = await _bill(svc, account)
        bill.merchant_id = merchant.id
        async_db_session.add(bill)
        payment = await _payment(svc, account)

        await svc.attach_transaction_to_stream(payment.id, bill.id, owner_user_id=1)

        await async_db_session.refresh(payment)
        assert payment.merchant_id == merchant.id

    @pytest.mark.asyncio
    async def test_it_backfills_the_payees_history(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """Attaching one payment claims the payee's OTHER unclaimed rows
        too. Teaching the key only helps future months; without the
        backfill, last quarter's payments still read as unplanned
        spending and the "Everything else" figure double-counts the bill
        (confirmed live: a nursing-home bill counted once in BILLS and
        again in the observed run rate)."""
        account = await _account(svc)
        bill = await _bill(svc, account)
        payee = await svc.create_merchant("World Anvil", owner_user_id=1)
        history = []
        for month, cents in ((5, -1_500), (6, -1_800), (7, -1_500)):
            row = await _payment(svc, account, day=date(2026, month, 2), cents=cents)
            row.merchant_id = payee.id
            async_db_session.add(row)
            history.append(row)
        await async_db_session.flush()
        latest = history[-1]

        await svc.attach_transaction_to_stream(latest.id, bill.id, owner_user_id=1)

        for row in history:
            await async_db_session.refresh(row)
            assert row.recurring_stream_id == bill.id

    @pytest.mark.asyncio
    async def test_backfill_never_steals_claimed_rows(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """A row another live bill already claims stays claimed - the
        backfill sweeps strays, it does not re-litigate memberships."""
        account = await _account(svc)
        bill = await _bill(svc, account)
        other = await _bill(svc, account, name="Other bill")
        payee = await svc.create_merchant("World Anvil", owner_user_id=1)
        claimed = await _payment(svc, account, day=date(2026, 6, 2))
        claimed.merchant_id = payee.id
        claimed.recurring_stream_id = other.id
        stray = await _payment(svc, account, day=date(2026, 7, 2))
        stray.merchant_id = payee.id
        async_db_session.add(claimed)
        async_db_session.add(stray)
        await async_db_session.flush()
        latest = await _payment(svc, account, day=date(2026, 8, 2))
        latest.merchant_id = payee.id
        async_db_session.add(latest)
        await async_db_session.flush()

        await svc.attach_transaction_to_stream(latest.id, bill.id, owner_user_id=1)

        await async_db_session.refresh(claimed)
        await async_db_session.refresh(stray)
        assert claimed.recurring_stream_id == other.id
        assert stray.recurring_stream_id == bill.id

    @pytest.mark.asyncio
    async def test_an_older_payment_never_moves_the_date_backward(
        self, svc: FinanceService
    ) -> None:
        """Attaching June's charge for the record must not re-arm July's
        nag by dragging next_expected_date into the past."""
        account = await _account(svc)
        bill = await _bill(svc, account, next_expected_date=date(2026, 8, 30))
        payment = await _payment(svc, account, day=date(2026, 6, 2))

        updated = await svc.attach_transaction_to_stream(
            payment.id, bill.id, owner_user_id=1
        )

        assert updated.next_expected_date == date(2026, 8, 30)

    @pytest.mark.asyncio
    async def test_an_older_payment_is_not_what_it_costs_now(
        self, svc: FinanceService
    ) -> None:
        account = await _account(svc)
        bill = await _bill(svc, account)
        for day, cents in ((date(2026, 7, 30), -2_054), (date(2026, 6, 2), -1_549)):
            payment = await _payment(svc, account, day=day, cents=cents)
            bill = await svc.attach_transaction_to_stream(
                payment.id, bill.id, owner_user_id=1
            )

        assert bill.last_amount == 2_054

    @pytest.mark.asyncio
    async def test_a_once_bill_completes_instead_of_stepping(
        self, svc: FinanceService
    ) -> None:
        """ "Pay someone back" has no next occurrence; its payment
        arriving is the end of it, not a reschedule."""
        account = await _account(svc)
        bill = await _bill(
            svc, account, frequency="once", next_expected_date=date(2026, 8, 1)
        )
        payment = await _payment(svc, account)

        updated = await svc.attach_transaction_to_stream(
            payment.id, bill.id, owner_user_id=1
        )

        assert updated.next_expected_date is None

    @pytest.mark.asyncio
    async def test_wrong_owner_touches_nothing(self, svc: FinanceService) -> None:
        account = await _account(svc)
        bill = await _bill(svc, account)
        payment = await _payment(svc, account)

        assert (
            await svc.attach_transaction_to_stream(
                payment.id, bill.id, owner_user_id=99
            )
            is None
        )


class TestMatchCandidates:
    @pytest.mark.asyncio
    async def test_candidates_look_like_the_bill(self, svc: FinanceService) -> None:
        """Same direction, unclaimed, amount in the neighborhood, recent
        first - the shortlist a human would scan for."""
        account = await _account(svc)
        bill = await _bill(svc, account)
        lookalike = await _payment(svc, account, day=date(2026, 8, 2), cents=-1_500)
        await _payment(
            svc, account, day=date(2026, 8, 3), cents=-90_000, name="MORTGAGE"
        )
        inflow = await svc.create_transaction(
            account_id=account.id,
            amount=1_500,
            txn_date=date(2026, 8, 2),
            owner_user_id=1,
            name="REFUND",
        )

        rows = await svc.recurring_match_candidates(bill.id, owner_user_id=1)

        ids = [t.id for t in rows]
        assert lookalike.id in ids
        assert inflow.id not in ids
        assert all(t.amount < 0 for t in rows)

    @pytest.mark.asyncio
    async def test_already_claimed_rows_stay_out(self, svc: FinanceService) -> None:
        account = await _account(svc)
        bill = await _bill(svc, account)
        other = await _bill(svc, account, name="Other")
        payment = await _payment(svc, account)
        await svc.attach_transaction_to_stream(payment.id, other.id, owner_user_id=1)

        rows = await svc.recurring_match_candidates(bill.id, owner_user_id=1)

        assert payment.id not in [t.id for t in rows]

    @pytest.mark.asyncio
    async def test_the_likeliest_candidate_sorts_first(
        self, svc: FinanceService
    ) -> None:
        """A $7.57 bill's band admits every coffee in the register; the
        REAL payment (exact amount, dated near the due date) must not
        drown under twenty newer lookalikes (confirmed live: the World
        Anvil payment sat below a page of Targets)."""
        account = await _account(svc)
        bill = await _bill(
            svc, account, expected_amount=757, next_expected_date=date(2026, 7, 30)
        )
        real = await _payment(
            svc,
            account,
            day=date(2026, 7, 27),
            cents=-757,
            name="ROSE OF ETERNITY - DEVELOPMENT",
        )
        for day in (date(2026, 8, 7), date(2026, 8, 8)):
            await _payment(svc, account, day=day, cents=-756, name="TARGET")

        rows = await svc.recurring_match_candidates(bill.id, owner_user_id=1)

        assert rows[0].id == real.id

    @pytest.mark.asyncio
    async def test_another_bills_payment_stays_out_of_the_fallback(
        self, svc: FinanceService
    ) -> None:
        """Rows carrying a DIFFERENT live bill's name are that bill's
        business, not answers here - the YouTube picker offered DoorDash
        rows because their amounts landed in the window (confirmed live).
        A genuinely unknown descriptor stays offered: that is the case
        the fallback shortlist exists for."""
        account = await _account(svc)
        bill = await _bill(
            svc,
            account,
            name="YouTube",
            expected_amount=2_703,
            next_expected_date=date(2026, 8, 17),
        )
        await _bill(
            svc,
            account,
            name="DoorDash",
            expected_amount=2_791,
            next_expected_date=date(2026, 8, 20),
        )
        doordash_row = await _payment(
            svc, account, day=date(2026, 8, 3), cents=-2_791, name="DOORDASH 8291"
        )
        unknown_row = await _payment(
            svc,
            account,
            day=date(2026, 8, 10),
            cents=-2_805,
            name="SP TRIQUETRA HEALTH",
        )

        rows = await svc.recurring_match_candidates(bill.id, owner_user_id=1)

        ids = [t.id for t in rows]
        assert doordash_row.id not in ids
        assert unknown_row.id in ids

    @pytest.mark.asyncio
    async def test_own_name_beats_another_bills_claim(
        self, svc: FinanceService
    ) -> None:
        """A row naming THIS bill is offered even if another live bill's
        name also appears in the descriptor - the tie belongs to the
        human, not to silence."""
        account = await _account(svc)
        bill = await _bill(
            svc,
            account,
            name="YouTube",
            expected_amount=2_703,
            next_expected_date=date(2026, 8, 17),
        )
        await _bill(
            svc,
            account,
            name="Google",
            expected_amount=2_700,
            next_expected_date=date(2026, 8, 20),
        )
        both = await _payment(
            svc,
            account,
            day=date(2026, 8, 16),
            cents=-2_703,
            name="GOOGLE *YOUTUBE",
        )

        rows = await svc.recurring_match_candidates(bill.id, owner_user_id=1)

        assert both.id in [t.id for t in rows]

    @pytest.mark.asyncio
    async def test_rows_the_categorizer_already_identified_stay_out(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """A $9 bill's band admits every $9 purchase in the register, and
        they all arrived pre-labelled - McDonald's as Fast Food, CVS as
        Pharmacy (confirmed live: the Patreon picker offered nine of
        them). A row the system already identifies as someone else is not
        a candidate; the fallback exists for UNRECOGNIZABLE descriptors,
        which stay offered."""
        account = await _account(svc)
        patreon_cat = await seed_category(async_db_session, "Patreon")
        fast_food = await seed_category(async_db_session, "Fast Food")
        bill = await _bill(
            svc,
            account,
            name="Patreon",
            expected_amount=900,
            next_expected_date=date(2026, 8, 1),
        )
        await svc.update_recurring(bill.id, owner_user_id=1, category_id=patreon_cat.id)
        labelled = await svc.create_transaction(
            account_id=account.id,
            amount=-939,
            txn_date=date(2026, 8, 18),
            owner_user_id=1,
            name="MCDONALD'S F32812",
            category_id=fast_food.id,
        )
        unknown = await _payment(
            svc, account, day=date(2026, 8, 2), cents=-900, name="WEB PMT 8817-A"
        )

        rows = await svc.recurring_match_candidates(bill.id, owner_user_id=1)

        ids = [t.id for t in rows]
        assert labelled.id not in ids
        assert unknown.id in ids

    @pytest.mark.asyncio
    async def test_a_row_sharing_the_bills_category_stays_offered(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """Categorized is only disqualifying when it points at someone
        ELSE - a row already carrying the bill's own category is more
        likely the payment, not less."""
        account = await _account(svc)
        patreon_cat = await seed_category(async_db_session, "Patreon")
        bill = await _bill(
            svc,
            account,
            name="Patreon",
            expected_amount=900,
            next_expected_date=date(2026, 8, 1),
        )
        await svc.update_recurring(bill.id, owner_user_id=1, category_id=patreon_cat.id)
        same_cat = await svc.create_transaction(
            account_id=account.id,
            amount=-900,
            txn_date=date(2026, 8, 2),
            owner_user_id=1,
            name="INTERNET PAYMENT 22981",
            category_id=patreon_cat.id,
        )

        rows = await svc.recurring_match_candidates(bill.id, owner_user_id=1)

        assert same_cat.id in [t.id for t in rows]

    @pytest.mark.asyncio
    async def test_a_paycheck_with_its_own_merchant_stays_offered(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """Income always arrives pre-labelled: the deposit carries the
        payroll processor's merchant, which never equals the human-named
        stream. Category agreement is identification FOR the stream and
        must outrank the merchant mismatch - ranked the old way, the
        $5,000 paycheck was "identified as someone else" and the picker
        offered nothing (confirmed live)."""
        account = await _account(svc)
        paycheck_cat = await seed_category(async_db_session, "Paycheck")
        payroll = await svc.create_merchant("Pure Proactive", owner_user_id=1)
        stream = await seed_stream(
            svc,
            name="Betr Health",
            direction="inflow",
            frequency="semi_monthly",
            expected_amount=500_000,
            next_expected_date=date(2026, 8, 15),
            account_id=account.id,
        )
        await svc.update_recurring(
            stream.id, owner_user_id=1, category_id=paycheck_cat.id
        )
        deposit = await svc.create_transaction(
            account_id=account.id,
            amount=500_000,
            txn_date=date(2026, 8, 17),
            owner_user_id=1,
            name="PURE PROACTIVE H PAYROLL PPD ID:",
            category_id=paycheck_cat.id,
        )
        deposit.merchant_id = payroll.id
        async_db_session.add(deposit)
        await async_db_session.flush()

        rows = await svc.recurring_match_candidates(stream.id, owner_user_id=1)

        assert deposit.id in [t.id for t in rows]

    @pytest.mark.asyncio
    async def test_bill_without_a_category_infers_one_from_its_members(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """The Citi shape (confirmed live): the bill row stores no
        category, but its matched history is all Finance Charge - the
        same inference the list display makes. Without it, no grocery
        run got cut and the picker showed nine of them; with it, the
        register noise goes and the interest rows - the actual
        answers - stay."""
        account = await _account(svc)
        finance_charge = await seed_category(async_db_session, "Finance Charge")
        groceries = await seed_category(async_db_session, "Groceries")
        bill = await _bill(
            svc,
            account,
            name="Citi",
            expected_amount=9_977,
            next_expected_date=date(2026, 8, 6),
        )
        member = await svc.create_transaction(
            account_id=account.id,
            amount=-9_977,
            txn_date=date(2026, 7, 7),
            owner_user_id=1,
            name="INTEREST CHARGED TO BALTRNOFFER",
            category_id=finance_charge.id,
        )
        await svc.attach_transaction_to_stream(member.id, bill.id, owner_user_id=1)
        grocery_run = await svc.create_transaction(
            account_id=account.id,
            amount=-10_818,
            txn_date=date(2026, 8, 8),
            owner_user_id=1,
            name="SHOPRITE",
            category_id=groceries.id,
        )
        interest = await svc.create_transaction(
            account_id=account.id,
            amount=-11_790,
            txn_date=date(2026, 8, 7),
            owner_user_id=1,
            name="INTEREST CHARGED TO PUR PR-00/00/00.",
            category_id=finance_charge.id,
        )

        rows = await svc.recurring_match_candidates(bill.id, owner_user_id=1)

        ids = [t.id for t in rows]
        assert grocery_run.id not in ids
        assert interest.id in ids


class TestDeleteReleasesMembers:
    """Deleting a stream must free its transactions.

    It never did: soft-delete kept every member's ``recurring_stream_id``
    pointing at the corpse, leaving them invisible to Match (claimed),
    invisible to re-detection (pinned), and the user's CONFIRMED twin
    starving forever (confirmed live: 366 transactions zombie-claimed by
    20 dead streams; the Fidelity bill sat overdue while every $347.48
    payment belonged to a stream deleted on Aug 5)."""

    @pytest.mark.asyncio
    async def test_members_are_freed_on_delete(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        account = await _account(svc)
        bill = await _bill(svc, account)
        payment = await _payment(svc, account)
        await svc.attach_transaction_to_stream(payment.id, bill.id, owner_user_id=1)

        assert await svc.delete_recurring(bill.id, owner_user_id=1) is True

        await async_db_session.refresh(payment)
        assert payment.recurring_stream_id is None


class TestNameTakesPrecedence:
    @pytest.mark.asyncio
    async def test_a_payee_match_outranks_a_closer_amount(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """ "Fidelity" in the candidate beats a stranger a dollar nearer:
        the list ranked purely on figures, so Etsy and DoorDash from last
        year outranked rows that carry the bill's own name."""
        account = await _account(svc)
        merchant = await svc.create_merchant("Fidelity", owner_user_id=1)
        bill = await _bill(
            svc,
            account,
            name="Fidelity",
            expected_amount=34_748,
            next_expected_date=date(2026, 8, 1),
        )
        bill.merchant_id = merchant.id
        async_db_session.add(bill)
        stranger = await _payment(
            svc, account, day=date(2026, 8, 1), cents=-34_748, name="ETSY PURCHASE"
        )
        named = await _payment(
            svc,
            account,
            day=date(2026, 8, 3),
            cents=-34_700,
            name="FIDELITY CONTRIBUTION",
        )
        await async_db_session.flush()

        rows = await svc.recurring_match_candidates(bill.id, owner_user_id=1)

        assert rows[0].id == named.id
        # When rows carry the bill's own name, strangers are noise and
        # stay out entirely - "it's so obviously Fidelity and not AT&T".
        assert stranger.id not in [t.id for t in rows]

    @pytest.mark.asyncio
    async def test_a_dead_streams_claim_does_not_hide_a_candidate(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """A dismissed detector guess keeps claiming its pattern's rows
        (by design - that is how a dismissal stays silent), but a human
        reconciling a CONFIRMED bill outranks a dead proposal: the row
        must appear, and attaching it re-parents the claim."""
        account = await _account(svc)
        bill = await _bill(svc, account, name="Fidelity", expected_amount=34_748)
        twin = await _bill(svc, account, name="Fidelity twin", expected_amount=34_748)
        payment = await _payment(
            svc, account, cents=-34_748, name="FIDELITY CONTRIBUTION"
        )
        await svc.attach_transaction_to_stream(payment.id, twin.id, owner_user_id=1)
        await svc.delete_recurring(twin.id, owner_user_id=1)
        # simulate detection re-claiming into the corpse
        payment.recurring_stream_id = twin.id
        async_db_session.add(payment)
        await async_db_session.flush()

        rows = await svc.recurring_match_candidates(bill.id, owner_user_id=1)

        assert payment.id in [t.id for t in rows]

        updated = await svc.attach_transaction_to_stream(
            payment.id, bill.id, owner_user_id=1
        )
        await async_db_session.refresh(payment)
        assert payment.recurring_stream_id == bill.id
        assert updated is not None

    @pytest.mark.asyncio
    async def test_strangers_still_show_when_nothing_wears_the_name(
        self, svc: FinanceService
    ) -> None:
        """The amount shortlist is the whole value when the payment came
        through under an unrecognizable descriptor."""
        account = await _account(svc)
        bill = await _bill(
            svc,
            account,
            name="World Anvil",
            expected_amount=757,
            next_expected_date=date(2026, 7, 30),
        )
        renamed = await _payment(
            svc,
            account,
            day=date(2026, 7, 27),
            cents=-757,
            name="ROSE OF ETERNITY - DEV",
        )

        rows = await svc.recurring_match_candidates(bill.id, owner_user_id=1)

        assert renamed.id in [t.id for t in rows]

    @pytest.mark.asyncio
    async def test_history_stays_out_of_a_reconciliation(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """The dialog answers "which payment was THIS due date" - last
        year's identical charges are not answers to that question, and
        six of them crowded out everything else (confirmed live)."""
        account = await _account(svc)
        merchant = await svc.create_merchant("Fidelity", owner_user_id=1)
        bill = await _bill(
            svc,
            account,
            name="Fidelity",
            expected_amount=34_748,
            next_expected_date=date(2026, 8, 1),
        )
        bill.merchant_id = merchant.id
        async_db_session.add(bill)
        current = await _payment(
            svc,
            account,
            day=date(2026, 8, 3),
            cents=-34_748,
            name="FIDELITY CONTRIBUTION",
        )
        ancient = await _payment(
            svc,
            account,
            day=date(2025, 9, 2),
            cents=-34_748,
            name="FIDELITY CONTRIBUTION",
        )
        await async_db_session.flush()

        rows = await svc.recurring_match_candidates(bill.id, owner_user_id=1)

        ids = [t.id for t in rows]
        assert current.id in ids
        assert ancient.id not in ids


class TestTheBackfillClaimsPaymentsNotPurchases:
    """The net used to be the whole payee. These read the membership
    back in ONE query rather than refreshing row by row: a per-row
    refresh re-loads a column per object, which is an N+1 and which the
    queryspy gate is right to fail on."""

    @pytest.mark.asyncio
    async def test_a_shop_that_is_also_a_bill_keeps_its_purchases(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """The CVS shape: a small monthly charge at a payee where the
        same merchant also rings up shopping. Nothing stopped the
        backfill claiming the shopping."""
        account = await _account(svc)
        bill = await _bill(svc, account)
        payee = await svc.create_merchant("World Anvil", owner_user_id=1)
        purchases = []
        for month, cents in ((4, -4_312), (5, -8_900), (6, -6_750)):
            row = await _payment(svc, account, day=date(2026, month, 14), cents=cents)
            row.merchant_id = payee.id
            async_db_session.add(row)
            purchases.append(row)
        payment = await _payment(svc, account, day=date(2026, 7, 2))
        payment.merchant_id = payee.id
        async_db_session.add(payment)
        await async_db_session.flush()

        await svc.attach_transaction_to_stream(payment.id, bill.id, owner_user_id=1)

        claimed = await _claimed_ids(async_db_session, bill.id)
        assert claimed.isdisjoint({row.id for row in purchases})
        assert payment.id in claimed

    @pytest.mark.asyncio
    async def test_the_small_lines_on_a_statement_are_not_the_bill(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """The Citi shape: three interest lines post on the same day and
        only the large one is the charge the bill tracks. Claiming all
        three put three members in every month and dragged the bill's
        own amount down to a third of the real charge."""
        account = await _account(svc)
        bill = await _bill(svc, account, expected_amount=11_790)
        payee = await svc.create_merchant("World Anvil", owner_user_id=1)
        smalls = []
        for cents in (-2_924, -407):
            row = await _payment(svc, account, day=date(2026, 8, 2), cents=cents)
            row.merchant_id = payee.id
            async_db_session.add(row)
            smalls.append(row)
        payment = await _payment(svc, account, day=date(2026, 8, 2), cents=-11_790)
        payment.merchant_id = payee.id
        async_db_session.add(payment)
        await async_db_session.flush()

        await svc.attach_transaction_to_stream(payment.id, bill.id, owner_user_id=1)

        claimed = await _claimed_ids(async_db_session, bill.id)
        assert claimed.isdisjoint({row.id for row in smalls})

    @pytest.mark.asyncio
    async def test_one_period_claims_one_row(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """A monthly bill is paid once a month. Two lookalike rows in
        one month are not two payments, however alike they look - and
        the nearer of the two is the one that is."""
        account = await _account(svc)
        bill = await _bill(svc, account)
        payee = await svc.create_merchant("World Anvil", owner_user_id=1)
        far = await _payment(svc, account, day=date(2026, 6, 4), cents=-2_400)
        near = await _payment(svc, account, day=date(2026, 6, 18), cents=-1_500)
        payment = await _payment(svc, account, day=date(2026, 8, 2))
        for row in (far, near, payment):
            row.merchant_id = payee.id
            async_db_session.add(row)
        await async_db_session.flush()

        await svc.attach_transaction_to_stream(payment.id, bill.id, owner_user_id=1)

        claimed = await _claimed_ids(async_db_session, bill.id)
        assert near.id in claimed
        assert far.id not in claimed
