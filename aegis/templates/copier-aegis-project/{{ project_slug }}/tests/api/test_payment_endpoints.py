"""The payment API. Where a route asks Stripe for something the service is a
stand-in (``checkout``); the reads are of rows in the test's session.
"""

from collections.abc import Iterator
from typing import Any
from unittest.mock import AsyncMock

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession
import stripe

from app.core.config import settings
from app.services.payment.deps import get_payment_service
from app.services.payment.domains.catalog.cache import invalidate_catalog_cache
from app.services.payment.models import PaymentProvider, PaymentTransaction
from app.services.shared.deps import get_optional_owner_user_id

PAYMENT = "/api/v1/payment"
BUY = {"price_id": "price_x", "mode": "payment"}
WORDS, ASKED = "Not with this.", {"request-id": "req_1"}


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


@pytest.mark.parametrize("of", ["transactions", "subscriptions", "disputes"])
def test_there_is_nothing_to_list_at_first(
    async_client_with_db: TestClient, of: str
) -> None:
    listed = async_client_with_db.get(f"{PAYMENT}/{of}").json()

    assert (listed[of], listed["total"]) == ([], 0)


async def test_a_charge_is_listed_read_and_counted(
    async_client_with_db: TestClient, async_db_session: AsyncSession
) -> None:
    async_db_session.add(PaymentProvider(id=1, key="stripe", display_name="Stripe"))
    await async_db_session.flush()
    charge = PaymentTransaction(
        provider_id=1,
        provider_transaction_id="pi_1",
        type="charge",
        status="succeeded",
        amount=4999,
        description="Test charge",
    )
    async_db_session.add(charge)
    await async_db_session.commit()
    ask = async_client_with_db.get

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
        # An operator notices a bad key fast.
        (stripe.AuthenticationError(WORDS, headers=ASKED), 401),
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
        ("subscriptions/1/change-plan", {"new_price_id": "price_1"}),
        ("catalog", None),
    ],
)
def test_what_stripe_refuses_is_told_in_its_words(
    client: TestClient,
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
    response = client.request(how, f"{PAYMENT}/{at}", json=body)

    assert (response.status_code, response.json()["detail"]) == (status, WORDS)
