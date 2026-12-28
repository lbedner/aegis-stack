"""The payment service on the test's session. Its provider is Stripe's, each
call a test makes of it replaced by an answer: nothing reaches the network.
"""

from collections.abc import Collection
from datetime import UTC, datetime, timedelta
import hmac
from itertools import count
import json
import time
from typing import Any
from unittest.mock import AsyncMock

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession
import stripe

from app.core.config import settings
from app.core.time import utcnow
from app.services.payment import user_hooks
from app.services.payment.adapters.providers import stripe as stripe_adapter
from app.services.payment.adapters.providers.base import (
    CheckoutResult,
    CustomerResult,
    ProviderHealth,
    RefundResult,
    WebhookEvent,
)
from app.services.payment.adapters.providers.stripe import StripeProvider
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
from tests._secret_settings import secret_settings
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

    async def user(self, **said: Any) -> int:
        """Someone with an account, where a project has them; their id."""
        try:
            from app.models.user import User
        except ImportError:
            return 1
        return (await self._add(User(hashed_password="-", **said))).id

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


async def test_the_summary_names_who_each_subscription_is_for(shop: Shop) -> None:
    ours = await shop.customer(1, email="one@example.com", metadata_={"name": "One"})
    for customer in (ours, await shop.customer(2)):
        await shop.subscription(customer)
    await shop.subscription(ours, status=SubscriptionStatus.PAST_DUE)
    await shop.charge(amount=700)
    await shop.charge(amount=20, status=TransactionStatus.FAILED)
    await shop.charge(amount=3, type=TransactionType.REFUND)
    owed = await shop.service.get_subscriptions(status=SubscriptionStatus.PAST_DUE)

    summary = await shop.service.get_status_summary()

    assert {
        s["customer_id"]: (s["customer_name"], s["customer_email"])
        for s in summary.recent_subscriptions
    } == {ours.id: ("One", "one@example.com"), (ours.id or 0) + 1: (None, None)}
    assert (summary.active_subscriptions, len(owed)) == (2, 1)
    assert (summary.total_transactions, summary.total_revenue_cents) == (3, 700)


# --- Checkout ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("user_id", "email", "sent", "made"),
    [
        (None, None, None, 0),
        # Nobody we have an address for: Stripe makes one from what is typed
        # at checkout.
        (123_456, None, None, 0),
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
    [
        (None, 5000, "refunded"),
        (5000, 5000, "refunded"),
        (2000, 2000, "partially_refunded"),
    ],
    ids=["full", "all-of-it", "partial"],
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
    assert [refund.amount for refund in made if refund] == [1000, 1000]
    assert all(i.startswith("re_fake_alice_sub_refund_") for i in ids)
    assert charge.status == TransactionStatus.PARTIALLY_REFUNDED


async def test_a_subscription_is_canceled_by_its_customer_only(shop: Shop) -> None:
    await shop.customer(1)
    ours = await shop.customer(2)
    sub = await shop.subscription(ours, provider_subscription_id="sub_ours")
    active = SubscriptionStatus.ACTIVE
    asked = shop.service.provider.cancel_subscription = AsyncMock(return_value=active)
    cancel = shop.service.cancel_subscription

    assert await cancel(sub.id, user_id=1) is None
    asked.assert_not_awaited()
    # Not said to be canceled where Stripe goes on charging for it.
    asked.side_effect = stripe.StripeError("down")
    with pytest.raises(stripe.StripeError):
        await cancel(sub.id, user_id=2)
    assert sub.cancel_at_period_end is False
    # Asked with no transaction open: Stripe can take its time.
    held: list[bool] = []
    asked.side_effect = lambda _: (
        held.append(shop.service.db.in_transaction()) or active
    )
    assert await cancel(sub.id, user_id=2) is sub
    assert held == [False]
    asked.assert_awaited_with("sub_ours")
    assert sub.cancel_at_period_end is True


@pytest.mark.parametrize(
    ("said", "renews"),
    [
        ({}, True),
        ({"status": SubscriptionStatus.TRIALING}, True),
        ({"status": SubscriptionStatus.PAST_DUE}, True),
        ({"cancel_at_period_end": True}, False),
        ({"status": SubscriptionStatus.CANCELED}, False),
        # Never paid for: it goes away by itself, and nothing is charged.
        ({"status": SubscriptionStatus.INCOMPLETE}, False),
        ({"status": SubscriptionStatus.INCOMPLETE_EXPIRED}, False),
    ],
)
async def test_a_user_is_kept_while_a_plan_of_theirs_renews(
    shop: Shop, said: dict[str, Any], renews: bool
) -> None:
    """Deleted, they could not sign in to stop it, and Stripe charges on."""
    ours, others = [await shop.customer(user_id) for user_id in (1, 2)]
    await shop.subscription(
        ours, plan_name="Pro", current_period_end=datetime(2027, 1, 14), **said
    )
    await shop.subscription(others, plan_name="Theirs")

    why = await user_hooks.keeps_user(shop.db, 1)

    assert (why is not None) is renews
    if why is not None:
        assert "Pro" in why and "Jan 14, 2027" in why and "Theirs" not in why


async def test_a_checkout_keeps_its_customer_whatever_stripe_says_next(
    shop: Shop,
) -> None:
    """Saved before Stripe is asked for the page, with no transaction open
    over either wait: a refusal leaves one customer, not one per try."""
    held: list[bool] = []

    def asked(answer: CustomerResult | Exception) -> AsyncMock:
        async def say(**_: Any) -> CustomerResult:
            held.append(shop.service.db.in_transaction())
            if isinstance(answer, Exception):
                raise answer
            return answer

        return AsyncMock(side_effect=say)

    provider = shop.service.provider
    made = CustomerResult(provider_customer_id="cus_new", email="a@example.com")
    provider.create_customer = asked(made)
    provider.create_checkout = asked(stripe.APIConnectionError("Down."))

    with pytest.raises(stripe.APIConnectionError):
        await shop.service.create_checkout(
            "price_x", 1, "payment", "/s", "/c", user_id=2, user_email="a@example.com"
        )
    await shop.service.db.rollback()

    assert held == [False, False]
    [customer] = await shop.rows(PaymentCustomer)
    assert customer.provider_customer_id == "cus_new"


async def test_a_user_known_by_id_alone_is_a_customer_at_their_email(
    shop: Shop,
) -> None:
    pytest.importorskip("app.services.auth.service")
    user_id = await shop.user(email="buys@example.com")
    made = CustomerResult(provider_customer_id="cus_new", email="buys@example.com")
    ask = shop.service.provider.create_customer = AsyncMock(return_value=made)

    assert await shop.service._ensure_customer_for_user(user_id, None) == "cus_new"

    ask.assert_awaited_once_with(email="buys@example.com")
    [customer] = await shop.rows(PaymentCustomer)
    assert (customer.user_id, customer.email) == (user_id, "buys@example.com")


@pytest.mark.parametrize("delete", ["delete_user", "hard_delete_user"])
async def test_deleting_a_user_waits_for_their_plan_to_be_canceled(
    shop: Shop, delete: str
) -> None:
    """Either delete; one for good keeps what they paid, with no name on it."""
    auth = pytest.importorskip("app.services.auth.service")
    user_id = await shop.user(email="sub@example.com")
    customer = await shop.customer(user_id, email="sub@example.com")
    charge = await shop.charge(customer_id=customer.id)
    sub = await shop.subscription(customer)
    users = auth.UserService(shop.db)

    with pytest.raises(auth.UserKeptError, match="Pro"):
        await getattr(users, delete)(user_id)
    assert await users.get_user_by_id(user_id) is not None

    sub.cancel_at_period_end = True
    assert await getattr(users, delete)(user_id) is True
    assert await users.get_user_by_id(user_id) is None
    await shop.db.refresh(customer)
    gone = delete == "hard_delete_user"
    assert (customer.user_id, customer.email) == (
        (None, None) if gone else (user_id, "sub@example.com")
    )
    assert [row.id for row in await shop.rows(PaymentTransaction)] == [charge.id]


def _at_stripe(status: str) -> stripe.Subscription:
    return stripe.Subscription.construct_from({"id": "sub_1", "status": status}, "k")


async def test_stripe_is_asked_to_stop_at_the_periods_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    modify = AsyncMock(return_value=_at_stripe("active"))
    monkeypatch.setattr(stripe.Subscription, "modify_async", modify)

    assert await StripeProvider().cancel_subscription("sub_1") == "active"

    modify.assert_awaited_once_with("sub_1", cancel_at_period_end=True)


@pytest.mark.parametrize("stands", ["canceled", "active"])
async def test_a_plan_over_at_stripe_is_over_here_once_canceled(
    shop: Shop, monkeypatch: pytest.MonkeyPatch, stands: str
) -> None:
    """Stripe refuses to stop one that has ended. Where we missed its saying
    so, our row would renew for ever, and its user could not be deleted."""
    sub = await shop.subscription(await shop.customer(1))
    for call, answer in {
        "modify_async": AsyncMock(side_effect=stripe.InvalidRequestError("No.", "id")),
        "retrieve_async": AsyncMock(return_value=_at_stripe(stands)),
    }.items():
        monkeypatch.setattr(stripe.Subscription, call, answer)

    if stands == "active":  # refused for some other reason
        with pytest.raises(stripe.InvalidRequestError):
            await shop.service.cancel_subscription(sub.id)
        assert sub.renews
    else:
        await shop.service.cancel_subscription(sub.id)
        assert sub.status == SubscriptionStatus.CANCELED and not sub.renews


@in_turn
async def test_a_plan_is_changed_by_its_customer_only(shop: Shop) -> None:
    await shop.customer(1)
    ours = await shop.customer(2)
    await shop.subscription(ours, status=SubscriptionStatus.CANCELED)
    sub = await shop.subscription(ours, provider_subscription_id="sub_ours")
    asked = shop.service.provider.change_subscription_plan = AsyncMock()
    change = shop.service.change_subscription_plan

    with pytest.raises(ValueError, match="proration"):
        await change(sub.id, "price_new", user_id=2, proration_behavior="half")
    assert await change(sub.id, "price_new", user_id=1) is None
    asked.assert_not_awaited()
    held: list[bool] = []
    asked.side_effect = lambda *_, **__: held.append(shop.service.db.in_transaction())
    assert await change(sub.id, "price_new", user_id=2) is sub
    assert held == [False]
    asked.assert_awaited_once_with(
        "sub_ours", "price_new", proration_behavior="create_prorations"
    )


@pytest.mark.parametrize(
    ("billed", "invoice", "answer", "owed"),
    [
        # On the next invoice, which is not there to read yet.
        ("create_prorations", "in_1", {"amount_paid": 700}, 0),
        ("always_invoice", "in_1", {"amount_paid": 700}, 700),
        ("always_invoice", {"id": "in_1"}, {"amount_paid": 700}, 700),
        ("always_invoice", None, {"amount_paid": 700}, 0),
        # The plan is changed all the same.
        ("always_invoice", "in_1", stripe.StripeError("down"), 0),
    ],
    ids=["later", "now", "now-in-full", "no-invoice", "unread"],
)
async def test_a_plan_is_changed_in_place_and_says_what_it_billed(
    monkeypatch: pytest.MonkeyPatch, billed: str, invoice: Any, answer: Any, owed: int
) -> None:
    held = {"id": "sub_1", "items": {"object": "list", "data": [{"id": "si_1"}]}}
    changed = {"id": "sub_1", "status": "active", "latest_invoice": invoice}
    modify = AsyncMock(return_value=stripe.Subscription.construct_from(changed, "k"))
    read = AsyncMock(return_value=stripe.Subscription.construct_from(held, "k"))
    paid = AsyncMock(side_effect=[answer])
    if isinstance(answer, dict):
        paid = AsyncMock(return_value=stripe.Invoice.construct_from(answer, "k"))
    monkeypatch.setattr(stripe.Subscription, "retrieve_async", read)
    monkeypatch.setattr(stripe.Subscription, "modify_async", modify)
    monkeypatch.setattr(stripe.Invoice, "retrieve_async", paid)

    result = await StripeProvider().change_subscription_plan(
        "sub_1", "price_new", proration_behavior=billed
    )

    modify.assert_awaited_once_with(
        "sub_1",
        items=[{"id": "si_1", "price": "price_new"}],
        proration_behavior=billed,
    )
    assert (result.status, result.new_price_id) == ("active", "price_new")
    assert result.proration_amount_cents == owed


# --- What Stripe is asked, and how it answers ---------------------------------


@pytest.mark.parametrize(
    ("said", "sent"),
    [
        ({}, {}),
        (
            {"customer_id": "cus_1", "metadata": {"of": "me"}},
            {"customer": "cus_1", "metadata": {"of": "me"}},
        ),
        ({"trial_period_days": 14}, {"subscription_data": {"trial_period_days": 14}}),
        ({"trial_period_days": 0}, {}),
        # Stripe refuses a trial of a thing bought once.
        ({"trial_period_days": 14, "mode": "payment"}, {"mode": "payment"}),
    ],
    ids=["plain", "a-customers", "trial", "no-trial", "bought-once"],
)
async def test_a_checkout_asks_stripe_for_what_was_picked(
    monkeypatch: pytest.MonkeyPatch, said: dict[str, Any], sent: dict[str, Any]
) -> None:
    answer = {"id": "cs_1", "url": "https://checkout.stripe.com/cs_1"}
    create = AsyncMock(return_value=stripe.checkout.Session.construct_from(answer, "k"))
    monkeypatch.setattr(stripe.checkout.Session, "create_async", create)
    pages = {"success_url": "https://s", "cancel_url": "https://c"}

    made = await StripeProvider().create_checkout(
        **{"price_id": "price_x", "quantity": 2, "mode": "subscription"} | pages | said
    )

    assert (made.session_id, made.checkout_url) == (answer["id"], answer["url"])
    items = [{"price": "price_x", "quantity": 2}]
    asked = {"line_items": items, "mode": "subscription"} | pages | sent
    create.assert_awaited_once_with(**asked)


@pytest.mark.parametrize(
    ("amount", "reason", "sent"),
    [
        (None, None, {}),
        (0, "duplicate", {"amount": 0, "reason": "duplicate"}),
        # A reason of ours, which Stripe would refuse the refund for.
        (1000, "other", {"amount": 1000}),
    ],
)
async def test_a_refund_asks_stripe_for_the_amount_and_a_reason_it_takes(
    monkeypatch: pytest.MonkeyPatch,
    amount: int | None,
    reason: str | None,
    sent: dict[str, Any],
) -> None:
    answer = {"id": "re_1", "status": "succeeded", "amount": 1000, "currency": "eur"}
    create = AsyncMock(return_value=stripe.Refund.construct_from(answer, "k"))
    monkeypatch.setattr(stripe.Refund, "create_async", create)

    made = await StripeProvider().refund("pi_1", amount, reason)

    create.assert_awaited_once_with(payment_intent="pi_1", **sent)
    assert (made.provider_refund_id, made.status) == ("re_1", "succeeded")
    assert (made.amount, made.currency) == (1000, "eur")


@pytest.mark.parametrize(
    ("key", "answer", "healthy", "test_mode", "says"),
    [
        ("sk_test_1", {}, True, True, "test mode"),
        ("sk_live_1", {}, True, False, "live mode"),
        ("", {}, False, None, "not configured"),
        ("sk_1", stripe.AuthenticationError("no"), False, None, "Invalid API key"),
        ("sk_1", stripe.APIConnectionError("down"), False, None, "down"),
    ],
    ids=["test", "live", "no-key", "bad-key", "down"],
)
async def test_health_is_what_stripe_answers_the_key(
    monkeypatch: pytest.MonkeyPatch,
    key: str,
    answer: Any,
    healthy: bool,
    test_mode: bool | None,
    says: str,
) -> None:
    asked = AsyncMock(side_effect=[answer])
    monkeypatch.setattr(stripe.Balance, "retrieve_async", asked)
    with secret_settings("STRIPE_SECRET_KEY") as said:
        said.STRIPE_SECRET_KEY = key
        health = await StripeProvider().health_check()

    assert health.healthy is healthy and says in health.message
    assert not healthy or health.is_test_mode is test_mode
    assert asked.await_count == (1 if key else 0)


@pytest.mark.parametrize(
    ("signed_with", "forwarded", "taken"),
    [
        ("whsec_kept", None, True),
        ("whsec_other", None, False),
        # What ``stripe listen`` signs with wins while it runs.
        ("whsec_listen", "whsec_listen", True),
        ("whsec_kept", "whsec_listen", False),
    ],
)
async def test_an_event_is_taken_only_as_stripe_signed_it(
    monkeypatch: pytest.MonkeyPatch,
    signed_with: str,
    forwarded: str | None,
    taken: bool,
) -> None:
    monkeypatch.setattr(stripe_adapter, "_RUNTIME_WEBHOOK_SECRET", forwarded)
    event = {"object": "event", "type": "invoice.paid", "data": {"object": {"id": "i"}}}
    payload, now = json.dumps(event), int(time.time())
    signed = hmac.new(signed_with.encode(), f"{now}.{payload}".encode(), "sha256")
    with secret_settings("STRIPE_WEBHOOK_SECRET") as said:
        said.STRIPE_WEBHOOK_SECRET = "whsec_kept"
        hearing = StripeProvider().verify_webhook(
            payload.encode(), f"t={now},v1={signed.hexdigest()}"
        )
        if not taken:
            with pytest.raises(stripe.SignatureVerificationError):
                await hearing
            return
        heard = await hearing

    assert (heard.event_type, heard.data) == ("invoice.paid", {"id": "i"})


# --- What Stripe reports -----------------------------------------------------

PERIOD = {
    "current_period_start": int(datetime(2026, 5, 1, tzinfo=UTC).timestamp()),
    "current_period_end": int(datetime(2026, 6, 1, tzinfo=UTC).timestamp()),
}
HALF = {"current_period_end": PERIOD["current_period_end"]}
PRICE = {"id": "price_1", "nickname": "Team", "unit_amount": 2000}
INVOICE = {
    "id": "in_1",
    "customer": "cus_1",
    "currency": "eur",
    "subscription": "sub_1",
    "payment_intent": "pi_9",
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
    ours = await shop.customer(1)
    await shop.charge(customer_id=(await shop.customer(2)).id)
    of = {"customer": "cus_1"}

    result = await shop.hears("checkout.session.completed", **CHECKOUT | of | said)

    assert result["event_type"] == "checkout.session.completed"
    [made] = [t for t in await shop.rows(PaymentTransaction) if t.amount == 7500]
    assert made.customer_id == ours.id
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


@in_turn
@pytest.mark.parametrize(
    ("event", "said", "kept"),
    [
        ("invoice.paid", {"amount_paid": 1905}, ("succeeded", 1905, 1)),
        ("invoice.payment_failed", {"amount_due": 1905}, ("failed", 1905, 1)),
        # Kept as money though nobody here is known to have paid it.
        (
            "invoice.paid",
            {"amount_paid": 1905, "customer": "cus_9"},
            ("succeeded", 1905, None),
        ),
    ],
    ids=["paid", "failed", "unknown-customer"],
)
async def test_an_invoice_is_one_charge_of_its_customer(
    shop: Shop, event: str, said: dict[str, Any], kept: tuple[str, int, int | None]
) -> None:
    for user_id in (2, 1):
        await shop.charge(customer_id=(await shop.customer(user_id)).id)

    for _ in range(2):  # Stripe says it twice
        await shop.hears(event, **INVOICE | said)

    [made] = [t for t in await shop.rows(PaymentTransaction) if t.currency == "eur"]
    users = {c.id: c.user_id for c in await shop.rows(PaymentCustomer)}
    assert (made.provider_transaction_id, made.type) == ("in_1", "charge")
    assert (made.status, made.amount, users.get(made.customer_id)) == kept
    assert made.metadata_["subscription_id"] == "sub_1"


@pytest.mark.parametrize(
    ("said", "answer"),
    [
        ({"payment_intent": "pi_9"}, None),
        # Not in the event any more: read from the charge.
        ({"payment_intent": None}, "pi_9"),
    ],
    ids=["in-the-event", "asked"],
)
async def test_a_paid_invoice_can_be_refunded_here_and_at_stripe(
    shop: Shop,
    monkeypatch: pytest.MonkeyPatch,
    said: dict[str, Any],
    answer: str | None,
) -> None:
    """Stripe refunds the payment, never the invoice."""
    charges = {
        "object": "list",
        "data": [{"object": "charge", "payment_intent": answer}],
    }
    asked = AsyncMock(return_value=stripe.ListObject.construct_from(charges, "k"))
    monkeypatch.setattr(stripe.Charge, "list_async", asked)
    await shop.charge()
    await shop.hears("invoice.paid", **INVOICE | {"amount_paid": 5000} | said)
    [paid] = [t for t in await shop.rows(PaymentTransaction) if t.currency == "eur"]
    refund = _refunds(shop, 1000)

    await shop.service.refund_transaction(paid.id, amount=1000)
    here = paid.status
    whole = {"amount": 5000, "amount_refunded": 5000}
    await shop.hears("charge.refunded", id="ch_9", payment_intent="pi_9", **whole)

    assert refund.await_args.kwargs["provider_transaction_id"] == "pi_9"
    assert (here, paid.status) == ("partially_refunded", "refunded")


@pytest.mark.parametrize(
    ("said", "kept"),
    [
        ({"items": {"data": [PERIOD | {"price": PRICE}]}}, "Team"),
        # As older versions of Stripe's API say it; a price with no name.
        (PERIOD | {"items": {"data": [{"price": {"id": "price_1"}}]}}, "price_1"),
        ({"items": {"data": [{"price": PRICE}]}}, None),  # of no period
        ({"items": {"data": [HALF | {"price": PRICE}]}}, None),
        ({"customer": "cus_9", "items": {"data": [PERIOD]}}, None),
    ],
    ids=["item-period", "older", "no-period", "no-start", "unknown-customer"],
)
async def test_a_new_subscription_is_kept_for_its_customer(
    shop: Shop, said: dict[str, Any], kept: str | None
) -> None:
    await shop.customer(2)
    ours = await shop.customer(1)
    new = {"id": "sub_1", "customer": "cus_1", "status": "trialing"}

    await shop.hears("customer.subscription.created", **new | said)

    assert [
        (s.customer_id, s.plan_name, s.status, s.current_period_start)
        for s in await shop.rows(PaymentSubscription)
        if s.current_period_end == datetime(2026, 6, 1)
    ] == ([(ours.id, kept, "trialing", datetime(2026, 5, 1))] if kept else [])


@pytest.mark.parametrize(
    ("items", "plan", "ends"),
    [
        ({"data": [PERIOD | {"price": PRICE}]}, "Team", datetime(2026, 6, 1)),
        ({"data": []}, "Pro", datetime(2026, 1, 1)),
    ],
    ids=["another-plan", "says-nothing-of-it"],
)
async def test_a_plan_changed_at_stripe_is_the_one_kept(
    shop: Shop, items: dict[str, Any], plan: str, ends: datetime
) -> None:
    sub = await shop.subscription(
        await shop.customer(1),
        provider_subscription_id="s",
        current_period_end=datetime(2026, 1, 1),
    )

    await shop.hears("customer.subscription.updated", id="s", items=items)

    assert (sub.plan_name, sub.current_period_end) == (plan, ends)
    assert sub.status == SubscriptionStatus.ACTIVE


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
    theirs = await shop.subscription(await shop.customer(2))
    sub = await shop.subscription(await shop.customer(1), provider_subscription_id="s")

    await shop.hears("customer.subscription.updated", id="s", status="past_due")
    late = sub.status
    await shop.hears("customer.subscription.deleted", id="s", status="canceled")

    assert late == SubscriptionStatus.PAST_DUE
    assert sub.status == SubscriptionStatus.CANCELED
    assert theirs.status == SubscriptionStatus.ACTIVE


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


# --- What the customer is sent ------------------------------------------------

PERIOD = {
    "current_period_start": int(datetime(2026, 5, 1, tzinfo=UTC).timestamp()),
    "current_period_end": int(datetime(2026, 6, 1, tzinfo=UTC).timestamp()),
}
AT = int(datetime(2026, 5, 2, tzinfo=UTC).timestamp())
BILL = INVOICE | {"created": AT}
PAY = "https://pay.stripe.com/in_1"
PRICED = {"data": [{"price": {"nickname": "Team", "unit_amount": 2000}, **PERIOD}]}


@pytest.fixture
def mailed(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    """What is asked of the mail service, in a project that has one."""
    comms = pytest.importorskip("app.services.comms.service")
    monkeypatch.setattr(comms, "send_email_simple", AsyncMock())
    monkeypatch.setattr(settings, "PUBLIC_BASE_URL", "https://app.test/")
    return comms.send_email_simple


@pytest.mark.parametrize(
    ("event", "said", "subject", "tells"),
    [
        (
            "invoice.payment_failed",
            BILL | {"amount_due": 1905, "hosted_invoice_url": PAY},
            "Action required: we couldn't charge your card",
            ("$19.05 EUR", "May 2, 2026", PAY),
        ),
        (
            "invoice.paid",
            BILL | {"amount_paid": 1905, "number": "A-1", "hosted_invoice_url": PAY},
            "Receipt: $19.05 EUR for Pro",
            ("A-1", "May 2, 2026", PAY),
        ),
        # Stripe gave no page of its own.
        (
            "invoice.paid",
            BILL | {"amount_paid": 1905},
            "Receipt: $19.05 EUR for Pro",
            ("in_1", "https://app.test/settings/billing"),
        ),
        (
            "customer.subscription.updated",
            {"items": PRICED},
            "You're now on Team",
            ("$20.00 USD", "Jun 1, 2026"),
        ),
        (
            "customer.subscription.trial_will_end",
            {"items": PRICED, "trial_end": AT},
            "Your Pro trial ends soon",
            ("$20.00 USD", "May 2, 2026"),
        ),
        (
            "customer.subscription.deleted",
            {},
            "Your Pro subscription was canceled",
            ("Pro",),
        ),
    ],
)
async def test_the_customer_is_told_what_happened(
    shop: Shop,
    mailed: AsyncMock,
    event: str,
    said: dict[str, Any],
    subject: str,
    tells: tuple[str, ...],
) -> None:
    ours = await shop.customer(
        await shop.user(email="one@example.com"),
        provider_customer_id="cus_1",
        email="one@example.com",
    )
    await shop.subscription(ours, provider_subscription_id="sub_1")
    of = {"id": "sub_1", "customer": "cus_1", "subscription": "sub_1"}

    await shop.hears(event, **of | said)

    sent = mailed.await_args.kwargs
    assert (sent["to"], sent["subject"]) == ("one@example.com", subject)
    assert [part for part in tells if part not in sent["html"]] == []


@pytest.mark.parametrize(
    ("email", "answer", "kept"),
    [
        ("one@example.com", None, "sent_at"),
        ("one@example.com", RuntimeError("down"), "error"),
        (None, None, "skipped"),
    ],
)
async def test_how_the_email_went_is_kept_and_never_fails_the_event(
    shop: Shop, mailed: AsyncMock, email: str | None, answer: Any, kept: str
) -> None:
    """An event that fails is sent again by Stripe, for days."""
    mailed.side_effect = answer
    if email:
        user_id = await shop.user(email=email)
        await shop.customer(user_id, provider_customer_id="cus_1", email=email)

    await shop.hears("invoice.paid", **BILL, amount_paid=1905)

    [charge] = await shop.rows(PaymentTransaction)
    told = charge.metadata_["email"]
    assert [k for k in ("sent_at", "error", "skipped") if told[k]] == [kept]
    assert mailed.await_count == (1 if email else 0)


@pytest.mark.parametrize(
    ("own", "deleted", "to"),
    [
        (None, False, ["buyer@example.com"]),
        ("bills@example.com", False, ["bills@example.com"]),
        (None, True, []),
        ("bills@example.com", True, []),
    ],
)
async def test_mail_goes_to_a_customer_while_they_have_an_account(
    shop: Shop, mailed: AsyncMock, own: str | None, deleted: bool, to: list[str]
) -> None:
    """At their own address, else their user's: one who deleted their account
    is written to no more, at either."""
    pytest.importorskip("app.models.user")
    gone = utcnow() if deleted else None
    user_id = await shop.user(email="buyer@example.com", deleted_at=gone)
    await shop.customer(user_id, provider_customer_id="cus_1", email=own)

    await shop.hears("invoice.paid", **BILL, amount_paid=1905)

    assert [call.kwargs["to"] for call in mailed.await_args_list] == to


async def test_an_invoice_paid_on_the_second_try_is_money(shop: Shop) -> None:
    """Of the day it was paid, not of the one it failed on."""
    await shop.hears("invoice.payment_failed", **BILL, amount_due=1905)
    [failed] = await shop.rows(PaymentTransaction)
    failed.created_at = failed.updated_at = utcnow() - timedelta(days=6)
    await shop.hears("invoice.paid", **BILL, amount_paid=1905)

    [paid] = await shop.rows(PaymentTransaction)
    assert paid.status == TransactionStatus.SUCCEEDED
    today = utcnow() - timedelta(hours=1)
    assert paid.created_at > today and paid.updated_at > today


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
