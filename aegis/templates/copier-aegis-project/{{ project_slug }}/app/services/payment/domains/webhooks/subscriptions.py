"""Subscription lifecycle, as Stripe reports it."""

import logging

from sqlmodel import select

from app.core.time import utcnow
from app.services.payment import queries
from app.services.payment.adapters.providers.base import WebhookEvent
from app.services.payment.constants import (
    SubscriptionStatus,
    WebhookEventType,
)
from app.services.payment.domains.base import (
    PaymentServiceBase,
    _ts_to_naive,
)
from app.services.payment.domains.webhooks.events import (
    StripeSubscription,
)
from app.services.payment.models import (
    PaymentCustomer,
    PaymentSubscription,
)

logger = logging.getLogger(__name__)


class SubscriptionWebhookMixin(PaymentServiceBase):
    """Created, updated, ended, and the trial-ending warning that

    precedes a first charge.
    """

    async def _handle_subscription_event(self, event: WebhookEvent) -> None:
        """Handle subscription created/updated."""
        sub = StripeSubscription.model_validate(event.data)

        result = await self.db.exec(
            select(PaymentSubscription).where(
                PaymentSubscription.provider_subscription_id == sub.id
            )
        )
        existing = result.first()
        if existing and event.event_type == WebhookEventType.SUBSCRIPTION_CREATED:
            return  # sent again: what we hold is as new, or newer

        # Subscription items carry a full ``price`` dict (nickname,
        # unit_amount, etc.) - unlike invoice lines, which carry only
        # id references on ``pricing.price_details``.
        plan_name = ""
        unit_amount: int | None = None
        currency: str | None = None
        item = sub.first_item
        price = item.price if item else None
        if price:
            plan_name = price.nickname or price.id or ""
            unit_amount = price.unit_amount
            currency = price.currency

        # Stripe moved ``current_period_start``/``_end`` from the top-
        # level subscription onto each item in the 2025-* API versions.
        # Read the per-item fields first; fall back to top-level so
        # older webhook payloads still parse.
        # ``None`` when both per-item and top-level period are absent.
        # That happens on some events (``trial_will_end`` mid-trial in
        # particular), and we'd rather leave existing values alone (or
        # skip the insert) than write a 1970-01-01 epoch placeholder
        # that propagates into emails and dashboards.
        period_start = _ts_to_naive(
            item.current_period_start if item else None
        ) or _ts_to_naive(sub.current_period_start)
        period_end = _ts_to_naive(
            item.current_period_end if item else None
        ) or _ts_to_naive(sub.current_period_end)

        # Track whether plan_name actually changed on an update -
        # drives whether we email. Pure status / period rolls don't
        # need a "your plan changed" notification.
        plan_name_changed = False

        if existing:
            plan_name_changed = bool(plan_name and plan_name != existing.plan_name)
            existing.status = sub.status or existing.status
            existing.plan_name = plan_name or existing.plan_name
            # Only overwrite period when the event actually carried one.
            # Partial events shouldn't blow away good data with epoch
            # placeholders.
            if period_start is not None:
                existing.current_period_start = period_start
            if period_end is not None:
                existing.current_period_end = period_end
            existing.cancel_at_period_end = sub.cancel_at_period_end
            existing.updated_at = utcnow()
            self.db.add(existing)
        else:
            # Never insert a sub without a billing period -
            # ``current_period_*`` are NOT NULL on the schema, and a
            # 1970 placeholder is worse than skipping. Webhooks that
            # lack a period (or whose it is) for new subs are malformed.
            if not sub.customer or period_start is None or period_end is None:
                logger.warning(
                    "subscription_event: subscription %s missing customer or "
                    "period (customer=%s start=%s end=%s); dropping row insert",
                    sub.id,
                    sub.customer,
                    period_start,
                    period_end,
                )
            else:
                # Every one Stripe charges for, whoever bought it and
                # whatever else they have: one not kept is one nobody can
                # find here to cancel.
                customer = await self._customer_at_stripe(sub.customer)
                existing = PaymentSubscription(
                    customer_id=customer.id,  # type: ignore[arg-type]
                    provider_subscription_id=sub.id,
                    plan_name=plan_name,
                    status=sub.status or SubscriptionStatus.ACTIVE,
                    current_period_start=period_start,
                    current_period_end=period_end,
                    cancel_at_period_end=sub.cancel_at_period_end,
                )
                self.db.add(existing)

        await self.db.flush()

        # Notification side-effect. We email on:
        #   - SUBSCRIPTION_CREATED: always, when the row was new
        #   - SUBSCRIPTION_UPDATED: only when plan_name actually changed
        # Pure status flips / period rolls don't email - too noisy.
        if event.event_type == WebhookEventType.SUBSCRIPTION_CREATED:
            from app.services.payment.domains.notifications.emails import (
                send_subscription_started,
            )

            to = await self._email_for_stripe_customer(sub.customer)
            email_result = await send_subscription_started(
                to=to or "",
                plan_name=plan_name or "your subscription",
                period_start=period_start,
                period_end=period_end,
                amount_cents=unit_amount,
                currency=currency,
            )
            if existing is not None:
                await self._tag_with_email_result(existing, email_result)
        elif (
            event.event_type == WebhookEventType.SUBSCRIPTION_UPDATED
            and existing is not None
            and plan_name_changed
        ):
            from app.services.payment.domains.notifications.emails import (
                send_subscription_updated,
            )

            to = await self._email_for_stripe_customer(sub.customer)
            email_result = await send_subscription_updated(
                to=to or "",
                plan_name=plan_name or "your subscription",
                period_start=period_start,
                period_end=period_end,
                amount_cents=unit_amount,
                currency=currency,
            )
            await self._tag_with_email_result(existing, email_result)

    async def _customer_at_stripe(self, stripe_id: str) -> PaymentCustomer:
        """Our row for a customer of Stripe's, made with no user where a guest
        bought it: Stripe made that customer, from its own page."""
        customer = await queries.customer_at_stripe(self.db, stripe_id)
        if customer is None:
            provider = await self.get_or_create_provider()
            customer = PaymentCustomer(
                provider_id=provider.id,  # type: ignore[arg-type]
                provider_customer_id=stripe_id,
            )
            self.db.add(customer)
            await self.db.flush()
        return customer

    async def _handle_subscription_deleted(self, event: WebhookEvent) -> None:
        """Handle subscription deleted - mark as canceled."""
        sub_event = StripeSubscription.model_validate(event.data)

        result = await self.db.exec(
            select(PaymentSubscription).where(
                PaymentSubscription.provider_subscription_id == sub_event.id
            )
        )
        sub = result.first()
        if sub is None:
            return

        sub.status = SubscriptionStatus.CANCELED
        sub.updated_at = utcnow()
        self.db.add(sub)
        await self.db.flush()

        from app.services.payment.domains.notifications.emails import (
            send_subscription_canceled,
        )

        to = await self._email_for_stripe_customer(sub_event.customer)
        email_result = await send_subscription_canceled(
            to=to or "",
            plan_name=sub.plan_name or "your subscription",
            period_end=sub.current_period_end,
        )
        await self._tag_with_email_result(sub, email_result)

    async def _handle_subscription_trial_will_end(self, event: WebhookEvent) -> None:
        """Handle ``customer.subscription.trial_will_end``.

        Stripe fires this once per trial, ~3 days before the first
        paid charge. We send a heads-up email with the trial-end
        date and first-charge amount so the customer can cancel /
        swap cards in time. No DB state change - the trial transition
        itself (``trialing`` -> ``active``) lands later via the
        ``invoice.paid`` event.
        """
        sub_event = StripeSubscription.model_validate(event.data)

        result = await self.db.exec(
            select(PaymentSubscription).where(
                PaymentSubscription.provider_subscription_id == sub_event.id
            )
        )
        sub = result.first()
        if sub is None:
            logger.warning(
                "trial_will_end: no local row for %s; skipping email",
                sub_event.id,
            )
            return

        # Pull the upcoming charge amount + currency from the first
        # subscription line item. ``trial_end`` is the unix timestamp
        # Stripe will actually charge on.
        item = sub_event.first_item
        price = item.price if item else None
        unit_amount = price.unit_amount if price else None
        currency = price.currency if price else None
        trial_end = _ts_to_naive(sub_event.trial_end) or sub.current_period_end

        from app.services.payment.domains.notifications.emails import (
            send_trial_ending_soon,
        )

        to = await self._email_for_stripe_customer(sub_event.customer)
        email_result = await send_trial_ending_soon(
            to=to or "",
            plan_name=sub.plan_name or "your subscription",
            trial_end=trial_end,
            amount_cents=unit_amount,
            currency=currency,
        )
        await self._tag_with_email_result(sub, email_result)
