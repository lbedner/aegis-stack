"""The payment service on the test's session. Its provider is Stripe's, each
call a test makes of it replaced by an answer: nothing reaches the network.
"""

from collections.abc import Collection
from datetime import UTC, datetime, timedelta
from itertools import count
from typing import Any
from unittest.mock import AsyncMock

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.time import utcnow
from app.services.payment.adapters.providers.base import (
    CheckoutResult,
    CustomerResult,
    ProviderHealth,
    RefundResult,
    WebhookEvent,
)
from app.services.payment.constants import (
    DisputeStatus,
    SubscriptionStatus,
    TransactionStatus,
    TransactionType,
)
from app.services.payment.models import (
    PaymentCustomer,
    PaymentDispute,
    PaymentProvider,
    PaymentSubscription,
    PaymentTransaction,
)
from app.services.payment.service import PaymentService
from tests._services import Finds, Reruns
from tests._session import in_turn, rows_of


class Shop:
    """The service, what Stripe answers it, and rows for it to work on."""

    def __init__(self, db: AsyncSession) -> None:
        self.db, self.service = db, PaymentService(db)
        self.numbers = count(1)
        self.provider_id: int | None = None

    async def _add(self, row: Any) -> Any:
        self.db.add(row)
        await self.db.flush()
        return row

    async def _stripe(self) -> int | None:
        if self.provider_id is None:
            self.provider_id = (await self.service.get_or_create_provider()).id
        return self.provider_id

    async def customer(self, user_id: int, **said: Any) -> PaymentCustomer:
        facts = {
            "provider_customer_id": f"cus_{user_id}",
            "provider_id": await self._stripe(),
        }
        return await self._add(PaymentCustomer(user_id=user_id, **facts | said))

    async def charge(self, **said: Any) -> PaymentTransaction:
        facts = {
            "provider_id": await self._stripe(),
            "provider_transaction_id": f"pi_{next(self.numbers)}",
            "type": TransactionType.CHARGE,
            "status": TransactionStatus.SUCCEEDED,
            "amount": 5000,
        }
        return await self._add(PaymentTransaction(**facts | said))

    async def subscription(self, of: PaymentCustomer, **said: Any) -> Any:
        facts = {
            "customer_id": of.id,
            "provider_subscription_id": f"sub_{next(self.numbers)}",
            "plan_name": "Pro",
            "status": SubscriptionStatus.ACTIVE,
            "current_period_start": utcnow(),
            "current_period_end": utcnow() + timedelta(days=30),
        }
        return await self._add(PaymentSubscription(**facts | said))

    async def dispute(self, of: PaymentTransaction, **said: Any) -> PaymentDispute:
        facts = {
            "transaction_id": of.id,
            "provider_dispute_id": f"dp_{next(self.numbers)}",
            "status": DisputeStatus.NEEDS_RESPONSE,
            "amount": 1000,
        }
        return await self._add(PaymentDispute(**facts | said))

    async def hears(self, event_type: str, **data: Any) -> dict[str, str]:
        """An event Stripe sends, its signature taken as good."""
        event = WebhookEvent(event_type=event_type, provider_key="stripe", data=data)
        self.service.provider.verify_webhook = AsyncMock(return_value=event)
        return await self.service.handle_webhook(b"{}", "sig")

    async def rows(self, model: Any) -> list[Any]:
        return await rows_of(self.db, model)


@pytest.fixture
def shop(async_db_session: AsyncSession) -> Shop:
    return Shop(async_db_session)


async def test_the_provider_is_made_once(shop: Shop) -> None:
    first = await shop.service.get_or_create_provider()
    again = await shop.service.get_or_create_provider()

    assert first.key == "stripe"
    assert [p.id for p in await shop.rows(PaymentProvider)] == [first.id] == [again.id]


# --- What a customer sees, and what everyone's reads hold ---------------------


class OfACustomer(Finds):
    """Two users, each a customer. ``find`` asks as the user."""

    async def places(self, db: AsyncSession) -> tuple[Any, Any]:
        self.shop = Shop(db)
        return await self.shop.customer(1), await self.shop.customer(2)

    async def _charge(self, of: PaymentCustomer) -> PaymentTransaction:
        return await self.shop.charge(customer_id=of.id)


class TestTheirTransactions(OfACustomer):
    async def put(self, db: AsyncSession, place: Any) -> Any:
        return await self._charge(place)

    async def find(self, db: AsyncSession, place: Any, row: Any) -> Collection[int]:
        found, total = await self.shop.service.get_transactions(user_id=place.user_id)
        assert total == len(found)
        return [t.id for t in found if t.id]


class TestATransactionByItsId(TestTheirTransactions):
    async def find(self, db: AsyncSession, place: Any, row: Any) -> Collection[int]:
        ask = self.shop.service.get_transaction_by_id
        found = await ask(row.id, user_id=place.user_id)
        return [found.id] if found and found.id else []


class TestTheirSubscriptions(OfACustomer):
    async def put(self, db: AsyncSession, place: Any) -> Any:
        # A customer has one active at most, and these are put twice.
        return await self.shop.subscription(place, status=SubscriptionStatus.CANCELED)

    async def find(self, db: AsyncSession, place: Any, row: Any) -> Collection[int]:
        found = await self.shop.service.get_subscriptions(user_id=place.user_id)
        return [s.id for s in found if s.id]


class TestTheirDisputes(OfACustomer):
    async def put(self, db: AsyncSession, place: Any) -> Any:
        return await self.shop.dispute(await self._charge(place))

    async def find(self, db: AsyncSession, place: Any, row: Any) -> Collection[int]:
        found = await self.shop.service.get_disputes(user_id=place.user_id)
        return [d.id for d in found if d.id]


class TestADisputeByItsId(TestTheirDisputes):
    async def find(self, db: AsyncSession, place: Any, row: Any) -> Collection[int]:
        ask = self.shop.service.get_dispute_by_id
        found = await ask(row.id, user_id=place.user_id)
        return [found.id] if found and found.id else []


async def test_a_read_for_nobody_in_particular_has_everyones(shop: Shop) -> None:
    """An operator's, and a charge with no customer is in it. A user who is
    no customer sees none of it."""
    ours, theirs = await shop.customer(1), await shop.customer(2)
    nobodys = await shop.charge()
    for customer in (ours, theirs):
        charge = await shop.charge(customer_id=customer.id)
        await shop.dispute(charge)
        await shop.subscription(customer)
    [dispute, *_] = await shop.rows(PaymentDispute)
    service = shop.service

    assert (await service.get_transactions())[1] == 3
    assert len(await service.get_subscriptions()) == 2
    assert len(await service.get_disputes()) == 2
    assert await service.get_transaction_by_id(nobodys.id or 0) is nobodys
    assert await service.get_dispute_by_id(dispute.id) is dispute
    assert await service.get_dispute_by_id(999_999) is None
    assert await service.get_transactions(user_id=42) == ([], 0)


async def test_transactions_are_narrowed_by_status(shop: Shop) -> None:
    good = await shop.charge()
    await shop.charge(status=TransactionStatus.FAILED)

    found = await shop.service.get_transactions(status=TransactionStatus.SUCCEEDED)

    assert found == ([good], 1)


@in_turn
async def test_transactions_come_a_page_at_a_time(shop: Shop) -> None:
    made = {(await shop.charge()).id for _ in range(5)}

    pages = [
        await shop.service.get_transactions(page=n, page_size=2) for n in (1, 2, 3)
    ]

    assert [(len(rows), total) for rows, total in pages] == [(2, 5), (2, 5), (1, 5)]
    assert {row.id for rows, _ in pages for row in rows} == made


async def test_an_open_dispute_is_one_still_to_be_decided(shop: Shop) -> None:
    charge = await shop.charge()
    for status in DisputeStatus.ALL:
        await shop.dispute(charge, status=status)

    found = await shop.service.get_disputes(status="open")

    assert {d.status for d in found} == {
        "warning_issued",
        "needs_response",
        "under_review",
    }


async def test_the_summary_of_an_empty_shop(shop: Shop) -> None:
    health = ProviderHealth(
        provider_key="stripe", healthy=True, is_test_mode=True, message="Connected"
    )
    shop.service.provider.health_check = AsyncMock(return_value=health)

    summary = await shop.service.get_status_summary()

    assert summary.provider_key == "stripe"
    assert summary.healthy is True and summary.is_test_mode is True
    assert summary.total_transactions == summary.total_revenue_cents == 0
    assert summary.active_subscriptions == summary.open_disputes == 0
    assert summary.recent_transactions == summary.recent_subscriptions == []
    assert summary.recent_disputes == []


# --- Checkout ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("user_id", "email", "sent", "made"),
    [
        (None, None, None, 0),
        # Stripe makes one from what is typed at checkout.
        (2, None, None, 0),
        (2, "new@example.com", "cus_new", 1),
        # A customer already: reused.
        (42, "old@example.com", "cus_42", 0),
    ],
    ids=["anonymous", "no-email", "first-time", "again"],
)
async def test_a_checkout_is_for_the_users_own_customer(
    shop: Shop, user_id: int | None, email: str | None, sent: str | None, made: int
) -> None:
    await shop.customer(42)
    stripe = shop.service.provider
    stripe.create_customer = AsyncMock(
        return_value=CustomerResult(provider_customer_id="cus_new", email=email or "")
    )
    stripe.create_checkout = AsyncMock(
        return_value=CheckoutResult(
            session_id="cs", checkout_url="https://stub", provider_key="stripe"
        )
    )

    await shop.service.create_checkout(
        price_id="price_x",
        quantity=1,
        mode="payment",
        success_url="https://s",
        cancel_url="https://c",
        user_id=user_id,
        user_email=email,
    )

    assert stripe.create_checkout.call_args.kwargs["customer_id"] == sent
    asked = [call.kwargs for call in stripe.create_customer.await_args_list]
    assert asked == [{"email": email}] * made
    kept = [
        (c.user_id, c.provider_customer_id, c.email)
        for c in await shop.rows(PaymentCustomer)
        if c.user_id != 42
    ]
    assert kept == [(user_id, sent, email)] * made


# --- Refunds and cancelling --------------------------------------------------


def _refunds(shop: Shop, amount: int) -> AsyncMock:
    answer = RefundResult(
        provider_refund_id="re_1", status="succeeded", amount=amount, currency="usd"
    )
    shop.service.provider.refund = AsyncMock(return_value=answer)
    return shop.service.provider.refund


@pytest.mark.parametrize(
    ("asked", "amount", "left"),
    [(None, 5000, "refunded"), (2000, 2000, "partially_refunded")],
    ids=["full", "partial"],
)
async def test_a_refund_is_a_row_of_its_own_and_marks_the_charge(
    shop: Shop, asked: int | None, amount: int, left: str
) -> None:
    customer = await shop.customer(1)
    charge = await shop.charge(customer_id=customer.id)
    _refunds(shop, amount)

    refund = await shop.service.refund_transaction(
        charge.id or 0, amount=asked, user_id=1
    )

    assert refund is not None
    assert (refund.type, refund.amount) == ("refund", amount)
    assert refund.provider_transaction_id == "re_1"
    assert refund.metadata_ == {"original_transaction_id": charge.id}
    assert charge.status == left


async def test_a_charge_that_is_not_theirs_is_not_refunded(shop: Shop) -> None:
    await shop.customer(1)
    charge = await shop.charge()
    refund = _refunds(shop, 5000)

    assert await shop.service.refund_transaction(charge.id or 0, user_id=1) is None
    assert await shop.service.refund_transaction(999_999) is None
    refund.assert_not_awaited()


async def test_a_refunded_charge_is_not_refunded_again(shop: Shop) -> None:
    charge = await shop.charge(status=TransactionStatus.REFUNDED)
    refund = _refunds(shop, 5000)

    with pytest.raises(RuntimeError, match="already fully refunded"):
        await shop.service.refund_transaction(charge.id or 0)

    refund.assert_not_called()
    assert await shop.rows(PaymentTransaction) == [charge]


@in_turn
async def test_two_partial_refunds_of_a_seeded_charge_are_two_rows(shop: Shop) -> None:
    """Seeded rows never reach Stripe, so the id is made here; it was once
    the same for both, and the second collided."""
    charge = await shop.charge(provider_transaction_id="pi_fake_alice_sub")

    made = [
        await shop.service.refund_transaction(charge.id or 0, amount=1000)
        for _ in range(2)
    ]

    ids = {refund.provider_transaction_id for refund in made if refund}
    assert len(ids) == 2
    assert all(i.startswith("re_fake_alice_sub_refund_") for i in ids)
    assert charge.status == TransactionStatus.PARTIALLY_REFUNDED


async def test_a_subscription_is_canceled_by_its_customer_only(shop: Shop) -> None:
    await shop.customer(1)
    sub = await shop.subscription(await shop.customer(2))
    cancel = shop.service.cancel_subscription

    assert await cancel(sub.id, user_id=1) is None
    assert sub.cancel_at_period_end is False
    assert await cancel(sub.id, user_id=2) is sub
    assert sub.cancel_at_period_end is True


# --- What Stripe reports -----------------------------------------------------

PERIOD = {
    "current_period_start": int(datetime(2026, 5, 1, tzinfo=UTC).timestamp()),
    "current_period_end": int(datetime(2026, 6, 1, tzinfo=UTC).timestamp()),
}
CHECKOUT = {"id": "cs_1", "payment_intent": "pi_wh", "amount_total": 7500}
WARNING = {"id": "issfr_1", "charge": "ch_1", "fraud_type": "fraudulent"}
DISPUTE = {"id": "dp_1", "charge": "ch_1", "reason": "fraudulent", "amount": 5000}


class TestStripeSendsItAgain(Reruns):
    """It retries, and the local forwarder doubles up as it reconnects."""

    writes = (
        PaymentProvider,
        PaymentTransaction,
        PaymentSubscription,
        PaymentDispute,
    )

    async def given(self, db: AsyncSession) -> None:
        self.shop = Shop(db)
        await self.shop.customer(1)
        await self.shop.charge(provider_transaction_id="ch_1")

    async def run(self, db: AsyncSession) -> None:
        hears = self.shop.hears
        await hears("checkout.session.completed", **CHECKOUT)
        await hears("radar.early_fraud_warning.created", **WARNING)
        await hears("charge.dispute.created", **DISPUTE, status="needs_response")
        await hears(
            "customer.subscription.created",
            id="sub_1",
            customer="cus_1",
            status="active",
            items={"data": [PERIOD]},
        )


@pytest.mark.parametrize(
    ("said", "kept"),
    [
        ({"mode": "payment"}, ("pi_wh", "charge")),
        ({"mode": "subscription"}, ("pi_wh", "subscription")),
        # A subscription's checkout has none of its own; the column is NOT NULL.
        (
            {"mode": "subscription", "payment_intent": None},
            ("cs_1", "subscription"),
        ),
    ],
    ids=["payment", "subscription", "no-intent"],
)
async def test_a_checkout_that_completes_is_a_transaction(
    shop: Shop, said: dict[str, Any], kept: tuple[str, str]
) -> None:
    result = await shop.hears("checkout.session.completed", **CHECKOUT | said)

    assert result["event_type"] == "checkout.session.completed"
    [made] = await shop.rows(PaymentTransaction)
    assert (made.provider_transaction_id, made.type) == kept
    assert (made.status, made.amount) == ("succeeded", 7500)


@pytest.mark.parametrize(
    ("back", "left"), [(5000, "refunded"), (1000, "partially_refunded")]
)
async def test_a_refund_made_at_stripe_marks_the_charge(
    shop: Shop, back: int, left: str
) -> None:
    charge = await shop.charge(provider_transaction_id="pi_1")

    await shop.hears(
        "charge.refunded",
        id="ch_1",
        payment_intent="pi_1",
        amount=5000,
        amount_refunded=back,
    )

    assert charge.status == left


async def test_an_event_nobody_handles_is_acknowledged(shop: Shop) -> None:
    result = await shop.hears("some.event.we.dont.handle")

    assert result["event_type"] == "some.event.we.dont.handle"


@pytest.mark.parametrize("status", ["active", "", None])
async def test_a_second_active_subscription_is_not_kept(
    shop: Shop, status: str | None
) -> None:
    """One with no status is kept as active, so it is checked as active: the
    unique index would refuse it, with nothing there to catch that."""
    first = await shop.subscription(await shop.customer(1))

    await shop.hears(
        "customer.subscription.created",
        id="sub_new",
        customer="cus_1",
        status=status,
        items={"data": [PERIOD]},
    )

    assert await shop.rows(PaymentSubscription) == [first]


async def test_a_subscriptions_row_is_read_once_to_change_it(shop: Shop) -> None:
    """The N+1 gate fails this if it is read again."""
    sub = await shop.subscription(await shop.customer(1), provider_subscription_id="s")

    await shop.hears(
        "customer.subscription.updated",
        id="s",
        customer="cus_1",
        status="past_due",
        cancel_at_period_end=True,
    )

    assert (sub.status, sub.cancel_at_period_end) == ("past_due", True)


async def test_a_subscription_goes_where_stripe_says(shop: Shop) -> None:
    sub = await shop.subscription(await shop.customer(1), provider_subscription_id="s")

    await shop.hears("customer.subscription.updated", id="s", status="past_due")
    late = sub.status
    await shop.hears("customer.subscription.deleted", id="s", status="canceled")

    assert late == SubscriptionStatus.PAST_DUE
    assert sub.status == SubscriptionStatus.CANCELED


async def test_a_fraud_warning_is_a_dispute_on_its_charge(shop: Shop) -> None:
    charge = await shop.charge(provider_transaction_id="ch_1")

    await shop.hears("radar.early_fraud_warning.created", **WARNING)

    [made] = await shop.rows(PaymentDispute)
    assert (made.transaction_id, made.amount) == (charge.id, charge.amount)
    assert (made.status, made.reason) == ("warning_issued", "fraudulent")
    assert made.event_type == "radar.early_fraud_warning.created"


async def test_a_warning_on_a_charge_we_do_not_have_is_let_go(shop: Shop) -> None:
    await shop.hears("radar.early_fraud_warning.created", **WARNING)

    assert await shop.rows(PaymentDispute) == []


@pytest.mark.parametrize(
    ("event", "said", "kept"),
    [
        ("updated", "under_review", DisputeStatus.UNDER_REVIEW),
        ("closed", "won", DisputeStatus.WON),
        ("closed", "lost", DisputeStatus.LOST),
        ("closed", "charge_refunded", DisputeStatus.CHARGE_REFUNDED),
        ("closed", "warning_closed", DisputeStatus.WARNING_CLOSED),
    ],
)
async def test_a_dispute_is_one_row_from_opened_to_closed(
    shop: Shop, event: str, said: str, kept: str
) -> None:
    charge = await shop.charge(provider_transaction_id="ch_1")
    due = {"due_by": int(datetime(2026, 5, 2, tzinfo=UTC).timestamp())}

    await shop.hears(
        "charge.dispute.created",
        **DISPUTE,
        status="needs_response",
        evidence_details=due,
    )
    [made] = await shop.rows(PaymentDispute)
    opened = made.status
    await shop.hears(f"charge.dispute.{event}", **DISPUTE, status=said)

    assert await shop.rows(PaymentDispute) == [made]
    assert (made.transaction_id, made.reason) == (charge.id, "fraudulent")
    assert made.evidence_due_by == datetime(2026, 5, 2)
    assert (opened, made.status) == (DisputeStatus.NEEDS_RESPONSE, kept)
    assert made.event_type == f"charge.dispute.{event}"


# --- Money over time ---------------------------------------------------------


async def test_revenue_has_a_point_a_day_of_what_was_charged(shop: Shop) -> None:
    """Zero on a day with nothing, and not a refund, a charge that failed or
    one from before the window."""
    now = utcnow()
    await shop.charge(amount=5000, created_at=now)
    await shop.charge(amount=1000, type=TransactionType.REFUND, created_at=now)
    await shop.charge(amount=2000, status=TransactionStatus.FAILED, created_at=now)
    await shop.charge(amount=9999, created_at=now - timedelta(days=60))

    series = await shop.service.get_revenue_timeseries(days=7)

    days = [(now - timedelta(days=ago)).date().isoformat() for ago in range(6, -1, -1)]
    assert [point["date"] for point in series] == days
    assert [point["amount_cents"] for point in series] == [0] * 6 + [5000]


async def test_revenue_is_of_one_day_at_least(shop: Shop) -> None:
    assert len(await shop.service.get_revenue_timeseries(days=0)) == 1


async def test_the_demo_seed_loads(shop: Shop) -> None:
    """``payment seed`` fills every UI state without breaking the one
    active-or-trialing subscription per customer rule."""
    from app.services.payment.demo_seed import seed_fake_data

    provider = await shop.service.get_or_create_provider()
    made = await seed_fake_data(shop.db, provider)
    assert made["subscriptions"] and made["transactions"] and made["disputes"]


async def test_the_status_aggregate_counts_and_sums_each_status(shop: Shop) -> None:
    """``payment.status``: transactions and their cents by status, over a
    window; never a transaction."""
    from app.services.payment import aggregates

    for status, cents, ago in [
        (TransactionStatus.SUCCEEDED, 5000, 0),
        (TransactionStatus.SUCCEEDED, 2500, 1),
        (TransactionStatus.FAILED, 2000, 0),
        (TransactionStatus.SUCCEEDED, 9999, 60),
    ]:
        made = utcnow() - timedelta(days=ago)
        await shop.charge(status=status, amount=cents, created_at=made)
    week = await aggregates.status(shop.db, 7)

    assert week.count_by_status == {"succeeded": 2, "failed": 1}
    assert week.cents_by_status == {"succeeded": 7500, "failed": 2000}
