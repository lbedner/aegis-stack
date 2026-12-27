"""Tests for internal-transfer detection + pairing (FIN-26).

Covers the ticket's acceptance scenarios: a credit-card payment auto-pairs and
drops out of spend; a near-miss is never silently hidden and
confirm/reject behave; same-account and one-sided cases never pair.
"""

from datetime import date
from typing import Any

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.finance.domains.detection import detect_transfers
from app.services.finance.models import (
    FinanceAccount,
    FinanceCategory,
    FinanceTransaction,
    FinanceTransfer,
)
from app.services.finance.service import FinanceService
from tests._services import Reruns
from tests._session import rows_of
from tests.services._finance_factories import seed_account as _account
from tests.services._finance_factories import seed_txn

TODAY = date(2026, 6, 10)
DAY = date(2026, 6, 1)
A_YEAR_AGO = date(2025, 6, 10)
DEBIT, CREDIT = "DR ADJ REDIST CADV PRIN XXXX3007", "Adj Redist Bal"


async def _detect(db: AsyncSession, **window: Any) -> Any:
    return await detect_transfers(db, owner_user_id=1, today=TODAY, **window)


async def _category(db: AsyncSession, classification: str) -> FinanceCategory:
    row = FinanceCategory(
        owner_user_id=None,
        name=f"A {classification}",
        slug=f"a-{classification}",
        classification=classification,
    )
    db.add(row)
    await db.flush()
    return row


@pytest.fixture
async def transfer(async_db_session: AsyncSession) -> FinanceCategory:
    return await _category(async_db_session, "transfer")


@pytest.fixture
async def expense(async_db_session: AsyncSession) -> FinanceCategory:
    return await _category(async_db_session, "expense")


@pytest.fixture
async def checking(svc: FinanceService) -> FinanceAccount:
    return await _account(svc)


@pytest.fixture
async def savings(svc: FinanceService) -> FinanceAccount:
    return await _account(svc, "Savings", "savings")


@pytest.fixture
async def card(svc: FinanceService) -> FinanceAccount:
    return await _account(svc, "Card", "credit_card", "liability")


def _kept_in_reports(*rows: FinanceTransaction) -> list[bool]:
    """Whether each still counts; a row out of reports for being a transfer
    says so, and one in them does not."""
    for row in rows:
        assert row.is_transfer is row.excluded_from_reports
    return [not row.excluded_from_reports for row in rows]


class TestTransferDetection:
    @pytest.mark.parametrize("categorized", [False, True])
    async def test_credit_card_payment_auto_pairs_and_excludes_spend(
        self,
        categorized: bool,
        svc: FinanceService,
        async_db_session: AsyncSession,
        checking: FinanceAccount,
        card: FinanceAccount,
        transfer: FinanceCategory,
        expense: FinanceCategory,
    ) -> None:
        """A transfer category is the fallback, not a replacement: two legs
        that CAN pair still get the full pairing (cross-link, transfer row,
        credit-card detection), not two disconnected flags."""
        filed = transfer if categorized else expense
        out = await seed_txn(
            svc,
            checking.id,
            -190_000,
            DAY,
            name="AMEX EPAYMENT",
            category_id=filed.id,
        )
        inflow = await seed_txn(
            svc, card.id, 190_000, date(2026, 6, 2), name="PAYMENT RECEIVED"
        )

        result = await _detect(async_db_session)

        assert result.auto_paired == 1
        assert _kept_in_reports(out, inflow) == [False, False]
        (pair,) = await rows_of(async_db_session, FinanceTransfer)
        assert (pair.status, pair.is_credit_card_payment) == ("confirmed", True)
        assert out.transfer_group_id == inflow.transfer_group_id == pair.id
        assert out.transfer_pair_transaction_id == inflow.id
        # The $1,900 must not show up as spend for the month.
        summary = await svc.spending_summary(owner_user_id=1, month="2026-06")
        assert filed.name not in {name for name, _ in summary}

    @pytest.mark.parametrize(
        "legs",
        [
            # Below the auto threshold nothing pairs and nothing hides: a
            # fuzzy lookalike (a Venmo to a friend) is real spending until an
            # exact match proves otherwise. $50 off, four days later.
            [("checking", -190_000, DAY), ("savings", 185_000, date(2026, 6, 5))],
            [("checking", -500, DAY), ("checking", 500, DAY)],
            [("checking", -190_000, DAY)],
        ],
        ids=["near-miss", "one-account", "one-sided"],
    )
    async def test_what_is_not_a_pair_stays_visible(
        self,
        legs: list[tuple[str, int, date]],
        svc: FinanceService,
        async_db_session: AsyncSession,
        checking: FinanceAccount,
        savings: FinanceAccount,
    ) -> None:
        accounts = {"checking": checking, "savings": savings}
        rows = [
            await seed_txn(svc, accounts[name].id, cents, day, name="ONLINE TRANSFER")
            for name, cents, day in legs
        ]

        result = await _detect(async_db_session)

        assert result.auto_paired == 0
        assert _kept_in_reports(*rows) == [True] * len(rows)
        assert await rows_of(async_db_session, FinanceTransfer) == []

    async def test_old_history_outside_the_lookback_is_left_alone(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        checking: FinanceAccount,
        savings: FinanceAccount,
    ) -> None:
        """A decade-deep import must not churn through ancient history;
        only activity inside the configured lookback window is considered."""
        for account, cents in ((checking, -50_000), (savings, 50_000)):
            # An exact same-day pair: auto grade.
            await seed_txn(
                svc, account.id, cents, date(2020, 3, 1), name="ONLINE TRANSFER"
            )

        assert (await _detect(async_db_session)).auto_paired == 0

        # 0 disables the window, so the gate (not the scorer) is what held it
        # back above.
        unbounded = await _detect(async_db_session, lookback_days=0)
        assert unbounded.auto_paired == 1

    async def test_deleting_one_half_undoes_transfer_and_allows_repairing(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        checking: FinanceAccount,
        card: FinanceAccount,
        expense: FinanceCategory,
    ) -> None:
        """Deleting one half of a transfer returns the surviving leg to reports,
        removes the transfer row, and lets a replacement leg pair with it."""
        out = await seed_txn(
            svc,
            checking.id,
            -50_000,
            DAY,
            name="AUTOPAY PAYMENT",
            category_id=expense.id,
        )
        inflow = await seed_txn(svc, card.id, 50_000, DAY, name="AUTOPAY PAYMENT")
        assert (await _detect(async_db_session)).auto_paired == 1

        deleted = await svc.soft_delete_transactions([out.id], owner_user_id=1)
        assert deleted == 1
        await async_db_session.refresh(inflow)
        assert _kept_in_reports(inflow) == [True]
        assert inflow.transfer_group_id is None
        assert inflow.transfer_pair_transaction_id is None
        assert await rows_of(async_db_session, FinanceTransfer) == []

        replacement = await seed_txn(
            svc,
            checking.id,
            -50_000,
            DAY,
            name="AUTOPAY PAYMENT",
            category_id=expense.id,
        )
        assert (await _detect(async_db_session)).auto_paired == 1
        await async_db_session.refresh(inflow)
        await async_db_session.refresh(replacement)
        assert _kept_in_reports(replacement, inflow) == [False, False]
        (pair,) = await rows_of(async_db_session, FinanceTransfer)
        assert (pair.from_transaction_id, pair.to_transaction_id, pair.status) == (
            replacement.id,
            inflow.id,
            "confirmed",
        )
        summary = await svc.spending_summary(owner_user_id=1, month="2026-06")
        assert expense.name not in {name for name, _ in summary}


class TestCategoryClassifiedTransfers:
    """A transaction CATEGORIZED as a transfer is one, even unpaired.

    Pairing needs both legs, and the other leg often is not imported at
    all - a card payment where only the checking side syncs, a "Transfer
    Out" to an account the app has never seen. Measured live: $6,700 a
    month of rows the user's own categories call transfers, sitting in
    every spending figure because no counterpart ever arrived.

    The category classification is the user's own curation (Quicken paths
    fold into categories at import), so it outranks the absence of a
    pair. These flags carry NO ``transfer_group_id`` - that column keeps
    meaning "paired", which is what lets a recategorize undo a category
    flag without ever touching a real pairing.
    """

    @pytest.mark.parametrize(
        ("cents", "day"),
        [
            (-333_200, DAY),
            # "Transfer In" from an unseen account inflates income the same
            # way the outflow side inflates spending.
            (217_200, DAY),
            # Pairing has a lookback because deep history accumulates
            # COINCIDENTAL amount matches. A category classification is not a
            # coincidence - it is what the row says it is, at any age.
            (-100_000, date(2023, 1, 15)),
        ],
        ids=["out", "in", "old"],
    )
    async def test_a_transfer_categorized_row_is_flagged_without_a_pair(
        self,
        cents: int,
        day: date,
        svc: FinanceService,
        async_db_session: AsyncSession,
        checking: FinanceAccount,
        transfer: FinanceCategory,
        expense: FinanceCategory,
    ) -> None:
        flagged, spent = [
            await seed_txn(svc, checking.id, cents, day, category_id=category.id)
            for category in (transfer, expense)
        ]

        await _detect(async_db_session, lookback_days=90)

        assert _kept_in_reports(flagged, spent) == [False, True]
        assert flagged.transfer_group_id is None  # flagged, not paired

    async def test_recategorizing_moves_the_flag_with_it(
        self,
        svc: FinanceService,
        checking: FinanceAccount,
        transfer: FinanceCategory,
        expense: FinanceCategory,
    ) -> None:
        """Fixing a miscategorized card payment by hand must fix the numbers
        in the same gesture, not on the next import. And "actually that was
        real spending" has to bring the money back."""
        txn = await seed_txn(svc, checking.id, -50_000, DAY, name="VENMO")

        await svc.categorize_transaction(txn.id, transfer.id, owner_user_id=1)
        assert _kept_in_reports(txn) == [False]

        await svc.categorize_transaction(txn.id, expense.id, owner_user_id=1)
        assert _kept_in_reports(txn) == [True]

    async def test_recategorizing_a_paired_leg_keeps_the_pairing(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        checking: FinanceAccount,
        card: FinanceAccount,
        expense: FinanceCategory,
    ) -> None:
        """A pairing is evidence from both sides of the money; a category
        edit on one leg must not dissolve it. Un-pairing is Review's
        reject, which restores both legs together."""
        out = await seed_txn(svc, checking.id, -190_000, DAY, name="AMEX EPAYMENT")
        await seed_txn(svc, card.id, 190_000, DAY, name="PAYMENT RECEIVED")
        await _detect(async_db_session)
        paired = out.transfer_group_id
        assert paired is not None

        await svc.categorize_transaction(out.id, expense.id, owner_user_id=1)

        assert _kept_in_reports(out) == [False]
        assert out.transfer_group_id == paired


@pytest.mark.parametrize(
    ("rows", "flagged"),
    [
        ([(DEBIT, -23_171, DAY), (CREDIT, 23_171, DAY)], 2),
        # Not a coincidence at any age: a 2024 pair inflates every historical
        # figure until it is neutralized.
        (
            [(DEBIT, -309, date(2024, 9, 16)), (CREDIT, 309, date(2024, 9, 16))],
            2,
        ),
        # Three debits against two credits: the odd debit stays in reports.
        ([(DEBIT, -1_000, DAY)] * 3 + [(CREDIT, 1_000, DAY)] * 2, 4),
        # The token gate is the safety: equal-and-opposite alone must not
        # vanish a real purchase refunded the same day.
        ([("BOOKSTORE", -5_000, DAY), ("BOOKSTORE REFUND", 5_000, DAY)], 0),
        ([(DEBIT, -23_171, DAY), (CREDIT, 23_100, DAY)], 0),
        # A reversal that lands the NEXT day is plausible but ambiguous.
        ([(DEBIT, -23_171, DAY), (CREDIT, 23_171, date(2026, 6, 2))], 0),
    ],
    ids=["pair", "old", "odd-one", "refund", "unbalanced", "next-day"],
)
async def test_an_offsetting_pair_of_adjustments_drops_out_of_reports(
    rows: list[tuple[str, int, date]],
    flagged: int,
    svc: FinanceService,
    async_db_session: AsyncSession,
    card: FinanceAccount,
) -> None:
    """Amex reshuffles balance between its own buckets as a same-day pair -
    "DR ADJ REDIST CADV PRIN" out, "Adj Redist Bal" back, netting zero.
    Nine such pairs sat in real books inflating spend AND income, one of
    them ($231.71) wearing a critical large-charge finding. Not transfers
    (no money moved between accounts), so they take excluded_from_reports
    only and stay out of the Transfers review queue."""
    for name, cents, day in rows:
        await seed_txn(svc, card.id, cents, day, name=name)

    result = await _detect(async_db_session)

    assert result.adjustment_flagged == flagged
    legs = await rows_of(async_db_session, FinanceTransaction)
    assert sum(leg.excluded_from_reports for leg in legs) == flagged
    assert not any(leg.is_transfer for leg in legs)


@pytest.mark.parametrize(
    ("into", "cents", "paired"),
    [
        ("card", 170_490, 1),
        ("card", 170_400, 0),
        # The precision comes FROM the liability destination; without it this
        # is exactly the coincidental-match noise the lookback exists to
        # prevent.
        ("savings", 170_490, 0),
    ],
)
async def test_an_old_card_payment_pairs_whatever_the_lookback(
    into: str,
    cents: int,
    paired: int,
    svc: FinanceService,
    async_db_session: AsyncSession,
    checking: FinanceAccount,
    card: FinanceAccount,
    savings: FinanceAccount,
) -> None:
    """The lookback window protects ordinary pairing from coincidental
    matches in deep history - but it left an entire Amex payment history
    unpaired (one pair out of three years, confirmed live), and the
    category phase's flag made it worse: flagged rows are excluded from
    pairing candidates entirely, so history could NEVER pair. A
    liability-destination pair with an exact amount and a tight date
    window is not a coincidence at any age.
    """
    destination = card if into == "card" else savings
    for account, amount, name in (
        (checking, -170_490, "American Express"),
        (destination, cents, "AUTOPAY PAYMENT - THANK YOU"),
    ):
        txn = await seed_txn(svc, account.id, amount, A_YEAR_AGO, name=name)
        # As the category phase leaves it: flagged, with no group.
        txn.is_transfer = txn.excluded_from_reports = True
    await async_db_session.flush()

    result = await _detect(async_db_session, lookback_days=90)

    assert result.payment_paired == paired
    pairs = await rows_of(async_db_session, FinanceTransfer)
    assert [(p.status, p.is_credit_card_payment) for p in pairs] == [
        ("confirmed", True)
    ] * paired
    legs = await rows_of(async_db_session, FinanceTransaction)
    assert [leg.transfer_group_id for leg in legs] == (
        [pairs[0].id] * 2 if paired else [None, None]
    )


class TestDetectingAgain(Reruns):
    """A pair of each kind, and nothing paired or flagged twice."""

    writes = (FinanceTransaction, FinanceTransfer)

    async def given(self, db: AsyncSession) -> None:
        svc = FinanceService(db)
        checking = await _account(svc)
        card = await _account(svc, "Card", "credit_card", "liability")
        for account, cents, day, name in (
            (checking, -190_000, DAY, "AMEX EPAYMENT"),
            (card, 190_000, DAY, "PAYMENT RECEIVED"),
            (checking, -170_490, A_YEAR_AGO, "American Express"),
            (card, 170_490, A_YEAR_AGO, "AUTOPAY PAYMENT"),
            (card, -23_171, DAY, DEBIT),
            (card, 23_171, DAY, CREDIT),
        ):
            await seed_txn(svc, account.id, cents, day, name=name)
        self.told: list[tuple[int, int, int]] = []

    async def run(self, db: AsyncSession) -> None:
        result = await _detect(db, lookback_days=90)
        self.told.append(
            (result.auto_paired, result.payment_paired, result.adjustment_flagged)
        )
        assert self.told in ([(1, 1, 2)], [(1, 1, 2), (0, 0, 0)])
