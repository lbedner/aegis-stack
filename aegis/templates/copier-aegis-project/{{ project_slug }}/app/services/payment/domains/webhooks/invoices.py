"""Invoices paid and failed, as Stripe reports them."""

import logging
from typing import Any

from sqlmodel import select

from app.core.time import utcnow
from app.services.payment.adapters.providers.base import WebhookEvent
from app.services.payment.constants import (
    TransactionStatus,
    TransactionType,
)
from app.services.payment.domains.base import (
    PaymentServiceBase,
    _ts_to_naive,
)
from app.services.payment.domains.webhooks.events import (
    StripeInvoice,
)
from app.services.payment.models import (
    PaymentCustomer,
    PaymentSubscription,
    PaymentTransaction,
)

logger = logging.getLogger(__name__)


class InvoiceWebhookMixin(PaymentServiceBase):
    """An invoice paid or failed: the renewal and its money, or the
    failure to collect it. Each handler is idempotent on the event id.
    """

    async def _handle_invoice_payment(self, event: WebhookEvent) -> None:
        """Handle ``invoice.paid`` and ``invoice.payment_succeeded``.

        Subscription charges (initial + renewals) ride on Stripe invoices,
        not the ``checkout.session.completed`` event. We only see the real
        money here. Stripe sends both event types for the same payment for
        backward compat - the idempotency check on the invoice id makes
        the duplicate harmless.
        """
        invoice = StripeInvoice.model_validate(event.data)

        # Idempotency across redelivery and the duplicate ``invoice.paid``/
        # ``invoice.payment_succeeded`` event pair.
        existing = await self.db.exec(
            select(PaymentTransaction).where(
                PaymentTransaction.provider_transaction_id == invoice.id
            )
        )
        txn = existing.first()
        # One that failed is paid once a retry goes through.
        if txn and txn.status != TransactionStatus.FAILED:
            return

        provider = await self.get_or_create_provider()

        customer_id: int | None = None
        if invoice.customer:
            cust = await self.db.exec(
                select(PaymentCustomer).where(
                    PaymentCustomer.provider_customer_id == invoice.customer
                )
            )
            customer = cust.first()
            if customer:
                customer_id = customer.id
            else:
                logger.warning(
                    "invoice payment for unknown customer %s; recording with "
                    "customer_id=NULL",
                    invoice.customer,
                )

        amount = invoice.amount_paid or invoice.total or 0
        currency = invoice.currency or "usd"
        number = invoice.number or invoice.id

        metadata: dict[str, Any] = {}
        if invoice.subscription:
            metadata["subscription_id"] = invoice.subscription
        if invoice.hosted_invoice_url:
            metadata["hosted_invoice_url"] = invoice.hosted_invoice_url
        # Stash the invoice's payment_intent so ``_handle_charge_refunded``
        # AND the outbound ``refund_transaction`` flow can find this row
        # by PI later. Two places need it:
        #
        #   1. ``charge.refunded`` event carries ``payment_intent`` but
        #      NOT ``invoice``, so the inbound handler looks up the
        #      row via metadata.payment_intent.
        #   2. ``stripe.Refund.create`` needs a PI; we pass the stashed
        #      value as ``provider_transaction_id`` to bridge the
        #      ``in_xxx`` -> ``pi_xxx`` gap.
        #
        # Modern Stripe API versions (2025-* and later) removed
        # ``invoice.payment_intent`` and ``invoice.charge`` as top-level
        # fields, so we can't read it directly from the webhook payload.
        # Fetch the related charge via ``stripe.Charge.list(invoice=...)``;
        # one extra API call per invoice is cheap and runs only on the
        # ingest path.
        pi_from_invoice = invoice.payment_intent
        if not pi_from_invoice:
            try:
                import stripe as _stripe

                charges = await _stripe.Charge.list_async(invoice=invoice.id, limit=1)
                # Stripe SDK returns ``ListObject`` (StripeObject), not
                # a dict - attribute access only.
                data = list(getattr(charges, "data", []) or [])
                if data:
                    first = data[0]
                    pi_from_invoice = (
                        getattr(first, "payment_intent", None)
                        if not isinstance(first, dict)
                        else first.get("payment_intent")
                    )
            except Exception:
                logger.warning(
                    "invoice_payment: failed to resolve payment_intent for "
                    "%s; refund bridge will be unavailable for this row",
                    invoice.id,
                    exc_info=True,
                )
        if pi_from_invoice:
            metadata["payment_intent"] = pi_from_invoice

        paid: dict[str, Any] = {
            "status": TransactionStatus.SUCCEEDED,
            "amount": amount,
            "currency": currency,
            "description": f"Invoice {number}",
            "metadata_": metadata,
        }
        if txn:  # it failed first: the money is of the day it came
            now = utcnow()
            txn.sqlmodel_update(paid | {"created_at": now, "updated_at": now})
        else:
            txn = PaymentTransaction(
                provider_id=provider.id,  # type: ignore[arg-type]
                customer_id=customer_id,
                provider_transaction_id=invoice.id,
                type=TransactionType.CHARGE,
                **paid,
            )
        self.db.add(txn)
        await self.db.flush()

        # Receipt. If Stripe's automated receipts are disabled
        # (Settings -> Emails -> Successful payments OFF), this email
        # is the only payment confirmation the customer gets.
        from app.services.payment.domains.notifications.emails import send_invoice_paid

        to = await self._email_for_stripe_customer(invoice.customer)

        plan_name = await self._resolve_invoice_plan_name(invoice)

        # Period: line.period first (current API), fall back to top-level.
        line = invoice.first_line
        line_period = line.period if line else None
        period_start = _ts_to_naive(
            line_period.start if line_period else None
        ) or _ts_to_naive(invoice.period_start)
        period_end = _ts_to_naive(
            line_period.end if line_period else None
        ) or _ts_to_naive(invoice.period_end)

        paid_at_unix = (
            invoice.status_transitions.paid_at if invoice.status_transitions else None
        )
        charged_at = (
            _ts_to_naive(invoice.created) or _ts_to_naive(paid_at_unix) or utcnow()
        )

        email_result = await send_invoice_paid(
            to=to or "",
            plan_name=plan_name,
            invoice_number=number,
            amount_cents=amount,
            currency=currency,
            charged_at=charged_at,
            period_start=period_start,
            period_end=period_end,
            hosted_invoice_url=invoice.hosted_invoice_url,
        )
        await self._tag_with_email_result(txn, email_result)

    async def _handle_invoice_payment_failed(self, event: WebhookEvent) -> None:
        """Handle ``invoice.payment_failed`` - record a FAILED CHARGE row.

        Idempotent on the invoice id. If you want each dunning attempt
        as its own row instead, key off ``invoice_id + ":" + attempt_count``.
        """
        invoice = StripeInvoice.model_validate(event.data)

        existing = await self.db.exec(
            select(PaymentTransaction).where(
                PaymentTransaction.provider_transaction_id == invoice.id
            )
        )
        if existing.first():
            return

        provider = await self.get_or_create_provider()

        customer_id: int | None = None
        if invoice.customer:
            cust = await self.db.exec(
                select(PaymentCustomer).where(
                    PaymentCustomer.provider_customer_id == invoice.customer
                )
            )
            customer = cust.first()
            if customer:
                customer_id = customer.id

        amount = invoice.amount_due or invoice.total or 0
        currency = invoice.currency or "usd"
        number = invoice.number or invoice.id

        txn = PaymentTransaction(
            provider_id=provider.id,  # type: ignore[arg-type]
            customer_id=customer_id,
            provider_transaction_id=invoice.id,
            type=TransactionType.CHARGE,
            status=TransactionStatus.FAILED,
            amount=amount,
            currency=currency,
            description=f"Invoice {number} (payment failed)",
            metadata_=(
                {"subscription_id": invoice.subscription}
                if invoice.subscription
                else {}
            ),
        )
        self.db.add(txn)
        await self.db.flush()

        # Dunning email - Stripe retries the card on its own, but the
        # customer needs to know NOW so they can update payment before
        # service drops.
        from app.services.payment.domains.notifications.emails import (
            send_payment_failed,
        )

        to = await self._email_for_stripe_customer(invoice.customer)
        plan_name = await self._resolve_invoice_plan_name(invoice)

        attempted_at = _ts_to_naive(invoice.created) or utcnow()
        email_result = await send_payment_failed(
            to=to or "",
            plan_name=plan_name,
            amount_cents=amount,
            currency=currency,
            attempted_at=attempted_at,
            update_payment_url=invoice.hosted_invoice_url,
        )
        await self._tag_with_email_result(txn, email_result)

    async def _resolve_invoice_plan_name(self, invoice: object) -> str:
        """Resolve the human-readable plan name for an invoice email.

        Order of preference:
        1. Local ``PaymentSubscription.plan_name`` (the friendly nickname
           captured by ``_handle_subscription_event``). This is the
           common case for renewals + dunning where the sub row already
           exists - using the invoice line's bare ``product`` id here
           would regress receipts to read "Charged for prod_ABC123".
        2. Invoice line ``pricing.price_details.product`` id. The first-
           checkout race - Stripe can deliver ``invoice.paid`` before
           ``customer.subscription.created`` - means the sub row may
           not exist yet. Subclasses can override to call
           ``stripe.Product.retrieve(...)`` for a friendlier name.
        3. Bare price id, then a placeholder string, as last resorts.
        """
        sub_id = getattr(invoice, "subscription", None)
        if sub_id:
            result = await self.db.exec(
                select(PaymentSubscription).where(
                    PaymentSubscription.provider_subscription_id == sub_id
                )
            )
            sub = result.first()
            if sub and sub.plan_name:
                return sub.plan_name

        line = getattr(invoice, "first_line", None)
        pricing = getattr(line, "pricing", None) if line else None
        details = getattr(pricing, "price_details", None) if pricing else None
        if details:
            product_id = getattr(details, "product", None)
            if product_id:
                return product_id
            price_id = getattr(details, "price", None)
            if price_id:
                return price_id
        return "your subscription"
