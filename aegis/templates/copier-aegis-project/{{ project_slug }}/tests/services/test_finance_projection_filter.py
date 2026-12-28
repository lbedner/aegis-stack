"""The projection honours the dialog-wide account filter.

The forecast walks today's cash balance forward through scheduled bills.
Narrowing the view to one card and leaving the forecast global gives a
balance line for accounts you are not looking at - the number moves for
reasons that are off screen.
"""

from datetime import date

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.finance.domains.detection import detect_recurring, detect_transfers
from app.services.finance.models import FinanceAccount
from app.services.finance.service import FinanceService
from tests.services._finance_factories import (
    seed_account,
    seed_budget_line,
    seed_stream,
    seed_txn,
)

TODAY = date(2026, 8, 2)


async def _card(svc: FinanceService, name: str = "Amex") -> FinanceAccount:
    return await seed_account(svc, name, "credit_card", "liability")


async def _projected(
    svc: FinanceService, account_ids: list[int] | None = None
) -> set[str]:
    result = await svc.project_balances(
        owner_user_id=1, days=60, today=TODAY, account_ids=account_ids
    )
    return {point.name for point in result.points}


async def test_the_walk_covers_the_cash_you_are_viewing(svc: FinanceService) -> None:
    """A card purchase does not move cash on the day it happens.

    The walk starts from the balance of CASH accounts, so a bill sitting
    on a credit card has no business drawing that balance down: the money
    leaves when the card is paid, and the card payment is itself a stream
    in the same walk. Counting both charges the same dollars twice, which
    is how a household that breaks even on paper projects into the red.

    And a bill with no account still belongs in the forecast, narrowed or
    not. Hand-entered bills can be created without one, and a filter that
    asked ``stream.account_id not in allowed`` - always True for None -
    silently dropped every one. Confirmed live: $5,000 twice a month,
    missing from the forecast.
    """
    checking = await seed_account(svc)
    savings = await seed_account(svc, "Savings", "savings")
    card = await _card(svc)
    for name, account_id in {
        "Amex Autopay": checking.id,
        "Storage": savings.id,
        "Netflix": card.id,
        "By hand": None,
    }.items():
        await seed_stream(
            svc,
            name=name,
            expected_amount=9_000,
            next_expected_date=date(2026, 8, 15),
            account_id=account_id,
        )

    assert await _projected(svc) == {"Amex Autopay", "Storage", "By hand"}
    assert await _projected(svc, [checking.id]) == {"Amex Autopay", "By hand"}


async def test_the_walk_starts_from_the_cash_and_nothing_else(
    svc: FinanceService,
) -> None:
    checking = await seed_account(svc, current_balance=100_000)
    for name, kind, side, cents in (
        ("Savings", "savings", "asset", 50_000),
        ("Brokerage", "brokerage", "asset", 900_000),
        ("Overdraft", "checking", "liability", 30_000),
    ):
        await seed_account(svc, name, kind, side, current_balance=cents)

    starts = [
        (await svc.project_balances(owner_user_id=1, account_ids=ids)).start_balance
        for ids in (None, [checking.id])
    ]

    assert starts == [150_000, 100_000]


class TestTheCardPaymentCoversWhatWasSpentOnIt:
    """A budget envelope and a card payment can be the same money.

    Everyday spending goes on the card, so the plan for it (the envelope)
    and the cash that settles it (the payment) describe one outflow. The
    walk already suppresses an envelope a recurring BILL covers, but a
    card payment carries no category, so it suppressed nothing: a
    household whose spending is all on one card had its groceries
    charged twice and projected steadily into the red.
    """

    @pytest.fixture
    async def paid_card(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> FinanceAccount:
        """A real payment: both legs, paired, so the walk sees the card
        actually being settled from cash rather than a lookalike bill."""
        checking = await seed_account(svc)
        card = await _card(svc)
        for month in (5, 6, 7):
            for account_id, cents, day, name in (
                (checking.id, -120_000, 25, "Amex Autopay Payment"),
                (card.id, 120_000, 26, "Payment Received"),
            ):
                await seed_txn(
                    svc, account_id, cents, date(2026, month, day), name=name
                )
        await detect_transfers(
            async_db_session, owner_user_id=1, today=date(2026, 8, 1)
        )
        await detect_recurring(async_db_session, owner_user_id=1)
        for stream in await svc.list_recurring(owner_user_id=1):
            await svc.confirm_recurring(stream.id, owner_user_id=1)
        return card

    @pytest.mark.parametrize(
        ("spent_on", "drawn"),
        [
            # The card paid for it; the envelope would charge it again.
            ("the paid card", False),
            # Every non-cash account is not a card: nothing settles these rows.
            ("a brokerage", True),
            # Two cards, one autopay. Suppressing the other's envelope would
            # understate the cash the month still needs.
            ("a card nobody pays", True),
            # The suppression is about overlap, not about having a card.
            ("nothing", True),
        ],
    )
    async def test_an_envelope_draws_unless_the_card_payment_is_the_same_money(
        self,
        spent_on: str,
        drawn: bool,
        svc: FinanceService,
        paid_card: FinanceAccount,
    ) -> None:
        category = await svc.get_or_create_category_from_hint("Food:Groceries")
        account: FinanceAccount | None = None
        if spent_on == "the paid card":
            account = paid_card
        elif spent_on == "a brokerage":
            account = await seed_account(svc, "Brokerage", "brokerage")
        elif spent_on == "a card nobody pays":
            account = await _card(svc, "Visa")
        for month in (6, 7):
            if account is not None:
                await seed_txn(
                    svc,
                    account.id,
                    -22_000,
                    date(2026, month, 12),
                    name="Whole Foods Market",
                    category_id=category.id,
                )
        await seed_budget_line(svc, category.id, 40_000, 202608)

        result = await svc.project_balances(owner_user_id=1, days=60, today=TODAY)

        assert ("Food:Groceries" in {p.category for p in result.points}) is drawn
