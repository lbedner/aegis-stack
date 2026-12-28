"""The payment API. Where a route asks Stripe for something the service is a
stand-in (``checkout``); the reads are of rows in the test's session.
"""

from collections.abc import Iterator
from functools import partial
from typing import Any
from unittest.mock import AsyncMock

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession
import stripe

from app.core.config import settings
from app.services.payment.adapters.providers.stripe import StripeProvider
from app.services.payment.deps import get_payment_service
from app.services.payment.domains.catalog.cache import invalidate_catalog_cache
from app.services.shared.deps import get_optional_owner_user_id
from tests._crud import with_sign_in
from tests._payment import Shop
from tests._session import in_turn

PAYMENT = "/api/v1/payment"
BUY = {"price_id": "price_x", "mode": "payment"}
WORDS, ASKED = "Not with this.", {"request-id": "req_1"}
# Two the suite seeds (``KNOWN_OWNER_IDS``); what each bought has their id.
BUYER, OTHER = 7, 8
PLAN = {"new_price_id": "price_1"}
CHANGES = [("cancel", {}), ("change-plan", PLAN)]


@pytest.fixture
def service(app: FastAPI) -> Iterator[AsyncMock]:
    service = AsyncMock()
    service.create_checkout.return_value = {
        "session_id": "cs_test_stub",
        "checkout_url": "https://checkout.stripe.com/stub",
    }
    app.dependency_overrides[get_payment_service] = lambda: service
    yield service
    app.dependency_overrides.pop(get_payment_service, None)


@pytest.fixture
def checkout(service: AsyncMock) -> AsyncMock:
    """The service's ``create_checkout``, and what it was asked."""
    return service.create_checkout


@pytest.fixture
async def bought(async_db_session: AsyncSession) -> None:
    """A charge, a plan and a dispute of each of the two."""
    shop = Shop(async_db_session)
    for n in (BUYER, OTHER):
        customer = await shop.customer(n, id=n)
        # Refunded here, with Stripe not asked.
        fake = f"pi_fake_{n}"
        charge = await shop.charge(id=n, customer_id=n, provider_transaction_id=fake)
        await shop.subscription(customer, id=n, provider_subscription_id=f"sub_{n}")
        await shop.dispute(charge, id=n)
    await async_db_session.commit()


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    """What Stripe is asked about a plan."""
    asked = AsyncMock(return_value="active")
    monkeypatch.setattr(StripeProvider, "cancel_subscription", asked)
    monkeypatch.setattr(StripeProvider, "change_subscription_plan", asked)
    return asked


@pytest.fixture
def buyer(async_client_with_db: TestClient, bought: None) -> TestClient:
    from tests._bearer import bearer

    async_client_with_db.headers.update(bearer(f"owner{BUYER}@example.com"))
    return async_client_with_db


@with_sign_in
@pytest.mark.parametrize(
    ("how", "at"),
    [
        ("GET", "transactions"),
        ("GET", "transactions/1"),
        ("POST", "refund/1"),
        ("GET", "subscriptions"),
        ("POST", "subscriptions/1/cancel"),
        ("POST", "subscriptions/1/change-plan"),
        ("GET", "disputes"),
        ("GET", "disputes/1"),
        ("GET", "status"),
        ("GET", "revenue-timeseries"),
    ],
)
def test_nobody_signed_out_is_answered(
    client: TestClient, service: AsyncMock, how: str, at: str
) -> None:
    response = client.request(how, f"{PAYMENT}/{at}", json=PLAN)

    assert response.status_code == 401
    assert not service.mock_calls


@with_sign_in
@pytest.mark.parametrize("of", ["transactions", "subscriptions", "disputes"])
def test_a_buyer_sees_only_their_own(buyer: TestClient, of: str) -> None:
    listed = buyer.get(f"{PAYMENT}/{of}").json()

    assert ([row["id"] for row in listed[of]], listed["total"]) == ([BUYER], 1)


@with_sign_in
@pytest.mark.parametrize(("whose", "status"), [(BUYER, 200), (OTHER, 404)])
@pytest.mark.parametrize("of", ["transactions", "disputes"])
def test_someone_elses_is_as_if_it_were_not_there(
    buyer: TestClient, of: str, whose: int, status: int
) -> None:
    assert buyer.get(f"{PAYMENT}/{of}/{whose}").status_code == status


@with_sign_in
@pytest.mark.parametrize(("does", "body"), CHANGES)
def test_a_buyer_changes_only_their_own_plan(
    buyer: TestClient, provider: AsyncMock, does: str, body: dict[str, str]
) -> None:
    def ask(plan: int) -> int:
        at = f"{PAYMENT}/subscriptions/{plan}/{does}"
        return buyer.post(at, json=body).status_code

    assert ask(OTHER) == 404
    assert not provider.await_count
    assert ask(BUYER) == 200
    assert provider.await_args.args[0] == f"sub_{BUYER}"


@with_sign_in
def test_a_buyer_may_not_change_plan_unbilled(
    buyer: TestClient, provider: AsyncMock
) -> None:
    """Or they take the dearer plan at once and pay nothing for it."""
    asked = PLAN | {"proration_behavior": "none"}
    at = f"{PAYMENT}/subscriptions/{BUYER}/change-plan"

    assert buyer.post(at, json=asked).status_code == 403
    assert not provider.await_count


@with_sign_in
@pytest.mark.parametrize(
    ("how", "at"),
    [("POST", f"refund/{BUYER}"), ("GET", "status"), ("GET", "revenue-timeseries")],
)
def test_a_refund_and_the_takings_are_the_operators(
    buyer: TestClient, how: str, at: str
) -> None:
    """Not a buyer's, even of what they paid."""
    assert buyer.request(how, f"{PAYMENT}/{at}", json={}).status_code == 403


@pytest.mark.parametrize("of", ["transactions", "subscriptions", "disputes"])
def test_the_operator_sees_everyones(
    operator: TestClient, bought: None, of: str
) -> None:
    listed = operator.get(f"{PAYMENT}/{of}").json()

    assert {row["id"] for row in listed[of]} == {BUYER, OTHER}


def test_the_operator_changes_and_refunds_anyones(
    operator: TestClient, bought: None, provider: AsyncMock
) -> None:
    asked = [(f"subscriptions/{OTHER}/{does}", body) for does, body in CHANGES]

    for at, body in [*asked, (f"refund/{OTHER}", {})]:
        assert operator.post(f"{PAYMENT}/{at}", json=body).status_code == 200


@in_turn
def test_what_is_refunded_is_not_refunded_again(
    operator: TestClient, bought: None
) -> None:
    refund = partial(operator.post, f"{PAYMENT}/refund/{OTHER}", json={})

    assert [refund().status_code for _ in range(2)] == [200, 409]


@pytest.mark.parametrize("of", ["transactions", "subscriptions", "disputes"])
def test_there_is_nothing_to_list_at_first(operator: TestClient, of: str) -> None:
    listed = operator.get(f"{PAYMENT}/{of}").json()

    assert (listed[of], listed["total"]) == ([], 0)


async def test_a_charge_is_listed_read_and_counted(
    operator: TestClient, async_db_session: AsyncSession
) -> None:
    await Shop(async_db_session).charge(amount=4999, description="Test charge")
    await async_db_session.commit()
    ask = operator.get

    listed = ask(f"{PAYMENT}/transactions").json()
    status = ask(f"{PAYMENT}/status").json()

    [row] = listed["transactions"]
    assert listed["total"] == 1
    assert (row["amount"], row["description"]) == (4999, "Test charge")
    assert ask(f"{PAYMENT}/transactions/{row['id']}").json() == row
    assert ask(f"{PAYMENT}/transactions/{row['id'] + 1}").status_code == 404
    assert isinstance(status.pop("is_test_mode"), bool)
    assert status == {
        "provider": "stripe",
        "enabled": True,
        "total_transactions": 1,
        "total_revenue_cents": 4999,
        "currency": "usd",
        "active_subscriptions": 0,
    }


def test_a_webhook_with_a_bad_signature_is_refused(client: TestClient) -> None:
    response = client.post(
        f"{PAYMENT}/webhook",
        content=b'{"type": "test"}',
        headers={"stripe-signature": "bad_sig"},
    )
    assert response.status_code == 400


@pytest.mark.parametrize(
    "said",
    [
        {},
        {"success_url": "/thanks", "cancel_url": "/abort"},
        {"success_url": "/only-success"},
    ],
    ids=["neither", "both", "one"],
)
def test_a_checkout_returns_where_it_says_or_where_settings_do(
    client: TestClient, checkout: AsyncMock, said: dict[str, str]
) -> None:
    response = client.post(f"{PAYMENT}/checkout", json=BUY | said)

    assert response.status_code == 200
    assert response.json()["session_id"] == "cs_test_stub"
    asked = checkout.call_args.kwargs
    assert {key: asked[key] for key in ("success_url", "cancel_url")} == {
        "success_url": settings.PAYMENT_SUCCESS_URL,
        "cancel_url": settings.PAYMENT_CANCEL_URL,
    } | said


@pytest.mark.parametrize("buyer", [7, None])
def test_a_checkout_is_for_whoever_is_signed_in(
    app: FastAPI, client: TestClient, checkout: AsyncMock, buyer: int | None
) -> None:
    """Or their plan is nobody's here: they could not see it, stop it, or be
    kept from deletion while it renews. A guest may still buy."""
    app.dependency_overrides[get_optional_owner_user_id] = lambda: buyer
    try:
        assert client.post(f"{PAYMENT}/checkout", json=BUY).status_code == 200
    finally:
        app.dependency_overrides.pop(get_optional_owner_user_id)

    assert checkout.call_args.kwargs["user_id"] == buyer


@pytest.mark.parametrize(
    ("said", "status"),
    [
        ({"quantity": 10}, 200),
        ({"mode": "subscription", "quantity": 1}, 200),
        # Seats are a product decision: no caller makes it by accident.
        ({"mode": "subscription", "quantity": 5}, 422),
        # A browser reads these as another site.
        ({"success_url": "//evil.example/x"}, 422),
        ({"success_url": "/\\evil.example/x"}, 422),
    ],
)
def test_a_checkout_is_for_what_can_be_bought_here(
    client: TestClient, checkout: AsyncMock, said: dict[str, Any], status: int
) -> None:
    response = client.post(f"{PAYMENT}/checkout", json=BUY | said)

    assert response.status_code == status
    assert checkout.await_count == (status == 200)


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (stripe.InvalidRequestError(WORDS, param="mode", headers=ASKED), 400),
        (stripe.CardError(WORDS, param="", code="declined", headers=ASKED), 400),
        # The app's key, not the caller's sign-in: no 401.
        (stripe.AuthenticationError(WORDS, headers=ASKED), 502),
        (stripe.RateLimitError(WORDS, headers=ASKED), 502),
        (stripe.APIConnectionError(WORDS, headers=ASKED), 502),
    ],
    ids=["bad-request", "card", "bad-key", "too-many", "unreachable"],
)
@pytest.mark.parametrize(
    ("at", "body"),
    [
        ("checkout", BUY),
        ("refund/1", {}),
        ("subscriptions/1/cancel", {}),
        ("subscriptions/1/change-plan", PLAN),
        ("catalog", None),
    ],
)
def test_what_stripe_refuses_is_told_in_its_words(
    operator: TestClient,
    service: AsyncMock,
    error: stripe.StripeError,
    status: int,
    at: str,
    body: dict[str, str] | None,
) -> None:
    """Its words alone, not the id of what was asked of it."""
    invalidate_catalog_cache()
    for call in (
        service.create_checkout,
        service.refund_transaction,
        service.cancel_subscription,
        service.change_subscription_plan,
        service.provider.list_catalog,
    ):
        call.side_effect = error

    how = "GET" if body is None else "POST"
    response = operator.request(how, f"{PAYMENT}/{at}", json=body)

    assert (response.status_code, response.json()["detail"]) == (status, WORDS)
