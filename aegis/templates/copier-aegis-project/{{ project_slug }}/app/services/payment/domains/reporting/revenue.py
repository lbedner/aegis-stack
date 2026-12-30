"""Revenue over time, and where the account stands right now."""

from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func
from sqlmodel import select

from app.core.time import today as utc_today
from app.services.payment.adapters.providers.base import ProviderHealth
from app.services.payment.constants import (
    DisputeStatus,
    SubscriptionStatus,
    TransactionStatus,
    TransactionType,
)
from app.services.payment import queries
from app.services.payment.domains.base import PaymentServiceBase
from app.services.payment.models import (
    PaymentCustomer,
    PaymentDispute,
    PaymentStatusSummary,
    PaymentSubscription,
    PaymentTransaction,
)
from app.services.shared.queries import day_of


class ReportingMixin(PaymentServiceBase):
    """Reads only: both aggregate what the other modules wrote."""

    async def get_revenue_timeseries(self, days: int = 30) -> list[dict[str, Any]]:
        """Return daily succeeded-charge revenue for the last ``days`` days.

        Emits a dense series — days with no successful charges are filled
        with zero so the chart doesn't collapse across gaps. Refunds and
        failed charges are excluded; the series mirrors the "Revenue" KPI
        on the Overview tab.

        Result shape::

            [{"date": "2026-03-23", "amount_cents": 29900}, ...]
        """
        if days < 1:
            days = 1

        today = utc_today()
        start_date = today - timedelta(days=days - 1)
        start_dt = datetime.combine(start_date, datetime.min.time())

        result = await self.db.exec(
            select(
                func.date(PaymentTransaction.created_at).label("day"),
                func.coalesce(func.sum(PaymentTransaction.amount), 0).label("amount"),
            )
            .where(
                PaymentTransaction.status == TransactionStatus.SUCCEEDED,
                PaymentTransaction.type == TransactionType.CHARGE,
                PaymentTransaction.created_at >= start_dt,
            )
            .group_by(func.date(PaymentTransaction.created_at))
        )
        totals = {day_of(day): int(amount or 0) for day, amount in result.all()}

        series: list[dict[str, Any]] = []
        for offset in range(days):
            day = start_date + timedelta(days=offset)
            key = day.isoformat()
            series.append({"date": key, "amount_cents": totals.get(key, 0)})
        return series

    async def get_customers(
        self, ids: Iterable[int | None]
    ) -> dict[int, PaymentCustomer]:
        """The customers behind a list of rows, by id, in one query."""
        wanted = {i for i in ids if i is not None}
        if not wanted:
            return {}
        result = await self.db.exec(
            select(PaymentCustomer).where(
                PaymentCustomer.id.in_(wanted)  # type: ignore[attr-defined]
            )
        )
        return {c.id: c for c in result.all() if c.id is not None}

    async def get_customer_names(self, ids: Iterable[int | None]) -> dict[int, str]:
        """What to call the customers behind a list of rows, by id. One whose
        user deleted their account is said to have: a plan of theirs that
        renews is an admin's to cancel, as they cannot sign in to."""
        customers = await self.get_customers(ids)
        gone = await queries.deleted_users(
            self.db, {c.user_id for c in customers.values() if c.user_id is not None}
        )
        return {
            id_: f"{c.display_name} (account deleted)"
            if c.user_id in gone
            else c.display_name
            for id_, c in customers.items()
        }

    async def get_status_summary(
        self, provider_health: ProviderHealth | None = None
    ) -> PaymentStatusSummary:
        """Get payment service status.

        Returns a typed summary holding actual SQLModel instances. Serialization
        (if any) is the caller's responsibility — the API router shapes it into
        ``PaymentStatusResponse``, the health check dumps to JSON for the
        dashboard, the CLI reads attributes directly.

        Includes recent lists (10 each) so dashboard tabs render without
        extra round-trips. If these grow too large, the dashboard should
        switch to per-tab API fetches instead.

        ``provider_health`` lets callers inject a cached provider health
        result to avoid hammering the upstream API on every dashboard poll;
        when ``None`` a fresh check is performed.
        """
        provider = await self.get_or_create_provider()
        health = (
            provider_health
            if provider_health is not None
            else await self.provider.health_check()
        )

        # Transaction counts
        total_result = await self.db.exec(
            select(func.count()).select_from(PaymentTransaction)
        )
        total_transactions = total_result.one()

        # Revenue (succeeded charges only)
        revenue_result = await self.db.exec(
            select(func.coalesce(func.sum(PaymentTransaction.amount), 0)).where(
                PaymentTransaction.status == TransactionStatus.SUCCEEDED,
                PaymentTransaction.type == TransactionType.CHARGE,
            )
        )
        total_revenue = revenue_result.one()

        # Active subscriptions
        sub_result = await self.db.exec(
            select(func.count())
            .select_from(PaymentSubscription)
            .where(PaymentSubscription.status == SubscriptionStatus.ACTIVE)
        )
        active_subs = sub_result.one()

        # Open disputes count
        open_disputes_result = await self.db.exec(
            select(func.count())
            .select_from(PaymentDispute)
            .where(PaymentDispute.status.in_(DisputeStatus.OPEN))  # type: ignore[attr-defined]
        )
        open_disputes = open_disputes_result.one()

        # Recent lists for the dashboard tabs
        recent_transactions, _ = await self.get_transactions(page=1, page_size=10)
        recent_subscriptions_raw = await self.get_subscriptions(limit=10)
        recent_disputes = await self.get_disputes()

        # Enrich each subscription row with what to call its customer so the
        # Subscriptions tab can render a "Customer" column without a per-row
        # round-trip. Batch-fetch the names once.
        names = await self.get_customer_names(
            s.customer_id for s in recent_subscriptions_raw
        )

        recent_subscriptions: list[dict[str, Any]] = []
        for s in recent_subscriptions_raw:
            recent_subscriptions.append(
                {
                    "id": s.id,
                    "customer_id": s.customer_id,
                    "customer": names.get(s.customer_id),
                    "provider_subscription_id": s.provider_subscription_id,
                    "plan_name": s.plan_name,
                    "status": s.status,
                    "current_period_start": s.current_period_start.isoformat(),
                    "current_period_end": s.current_period_end.isoformat(),
                    "cancel_at_period_end": s.cancel_at_period_end,
                    "created_at": s.created_at.isoformat(),
                    "updated_at": s.updated_at.isoformat(),
                }
            )

        return PaymentStatusSummary(
            provider_key=provider.key,
            provider_display_name=provider.display_name,
            enabled=provider.enabled,
            is_test_mode=health.is_test_mode,
            healthy=health.healthy,
            health_message=health.message,
            api_version=health.api_version,
            total_transactions=total_transactions,
            total_revenue_cents=total_revenue,
            active_subscriptions=active_subs,
            open_disputes=open_disputes,
            recent_transactions=list(recent_transactions),
            recent_subscriptions=recent_subscriptions,
            recent_disputes=list(recent_disputes[:10]),
        )
