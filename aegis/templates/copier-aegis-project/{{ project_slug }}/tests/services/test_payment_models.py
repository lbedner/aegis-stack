"""The rules the payment tables hold whoever writes to them."""

from typing import Any

import pytest
from sqlalchemy.exc import IntegrityError
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.payment.models import (
    PaymentCustomer,
    PaymentProvider,
    PaymentTransaction,
)

CHARGE = {
    "provider_id": 1,
    "provider_transaction_id": "pi_1",
    "type": "charge",
    "status": "succeeded",
    "amount": 1000,
}


@pytest.mark.parametrize(
    ("model", "facts"),
    [
        (PaymentProvider, {"key": "stripe", "display_name": "Stripe"}),
        (PaymentTransaction, CHARGE),
    ],
    ids=["provider", "transaction"],
)
async def test_what_the_provider_names_is_kept_once(
    async_db_session: AsyncSession, model: Any, facts: dict[str, Any]
) -> None:
    async_db_session.add(PaymentProvider(id=1, key="first", display_name="First"))
    await async_db_session.flush()
    async_db_session.add(model(**facts))
    await async_db_session.flush()

    async_db_session.add(model(**facts))
    with pytest.raises(IntegrityError, match="UNIQUE"):
        await async_db_session.flush()


async def test_a_customer_need_not_be_a_user(async_db_session: AsyncSession) -> None:
    async_db_session.add(PaymentProvider(id=1, key="stripe", display_name="Stripe"))
    await async_db_session.flush()
    guest = PaymentCustomer(provider_id=1, provider_customer_id="cus_1")
    async_db_session.add(guest)
    await async_db_session.flush()
