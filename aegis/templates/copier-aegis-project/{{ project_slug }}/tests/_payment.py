"""A shop to test payments on: the service, and rows for it to work on."""

from datetime import timedelta
from itertools import count
from typing import Any
from unittest.mock import AsyncMock

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.time import utcnow
from app.services.payment.adapters.providers.base import WebhookEvent
from app.services.payment.constants import (
    DisputeStatus,
    SubscriptionStatus,
    TransactionStatus,
    TransactionType,
)
from app.services.payment.models import (
    PaymentCustomer,
    PaymentDispute,
    PaymentSubscription,
    PaymentTransaction,
)
from app.services.payment.service import PaymentService
from tests._session import rows_of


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

    async def customer(self, user_id: int | None, **said: Any) -> PaymentCustomer:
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
