"""
Tests for the payment catalog cache, CatalogEntry validation, and
StripeProvider.list_catalog mapping.

Mirrors the shape of ``test_payment_service.py`` — no live Stripe calls;
we mock ``stripe.Price.list`` at the SDK boundary.
"""

from __future__ import annotations

from collections.abc import Generator
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from app.services.payment.adapters.providers import stripe as stripe_mod
from app.services.payment.adapters.providers.base import CatalogEntry
from app.services.payment.adapters.providers.stripe import StripeProvider
from app.services.payment.domains.catalog import cache as catalog_module
from app.services.payment.domains.catalog.cache import (
    _CACHE_TTL_SECONDS,
    get_catalog,
    invalidate_catalog_cache,
)


def _entry(**said: Any) -> CatalogEntry:
    facts = {"price_id": "price_1", "product_name": "Pro", "amount": 1000}
    return CatalogEntry(**{**facts, "currency": "usd", **said})


@pytest.mark.parametrize(
    ("said", "refusal"),
    [
        ({"interval": "fortnight"}, "Invalid interval"),
        ({"price_type": "installment"}, "Invalid price_type"),
    ],
)
def test_a_price_is_only_what_stripe_can_charge(
    said: dict[str, str], refusal: str
) -> None:
    with pytest.raises(ValueError, match=refusal):
        _entry(**said)


# ---------------------------------------------------------------------------
# Catalog cache behaviour
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def now(monkeypatch: pytest.MonkeyPatch) -> Generator[list[float]]:
    """The cache's clock, to be moved. Every test starts with nothing kept."""
    clock = [1000.0]
    fake = SimpleNamespace(monotonic=lambda: clock[0])
    monkeypatch.setattr(catalog_module, "time", fake)
    invalidate_catalog_cache()
    yield clock
    invalidate_catalog_cache()


@pytest.mark.parametrize("ends", ["not", "invalidated", "expired"])
async def test_a_catalog_is_kept_until_it_ends(now: list[float], ends: str) -> None:
    first, later = [_entry()], [_entry(price_id="price_2")]
    ask = AsyncMock(side_effect=[first, later])
    service: Any = SimpleNamespace(provider=SimpleNamespace(list_catalog=ask))

    assert await get_catalog(service) == first
    if ends == "invalidated":
        invalidate_catalog_cache()
    if ends == "expired":
        now[0] += _CACHE_TTL_SECONDS + 1

    kept = ends == "not"
    assert await get_catalog(service) == (first if kept else later)
    assert ask.await_count == (1 if kept else 2)


# ---------------------------------------------------------------------------
# StripeProvider.list_catalog mapping
# ---------------------------------------------------------------------------


def _fake_price(
    price_id: str,
    unit_amount: int | None,
    currency: str = "usd",
    interval: str | None = "month",
    product_name: str = "Pro",
    product_active: bool = True,
) -> SimpleNamespace:
    """Shape the test payload like the real Stripe SDK attr object."""
    product = SimpleNamespace(name=product_name, active=product_active)
    recurring = SimpleNamespace(interval=interval) if interval else None
    return SimpleNamespace(
        id=price_id,
        unit_amount=unit_amount,
        currency=currency,
        recurring=recurring,
        product=product,
    )


async def _listed(key: str, *prices: SimpleNamespace) -> list[CatalogEntry]:
    """What ``list_catalog`` makes of Stripe's prices."""
    provider = StripeProvider()
    answer = AsyncMock(return_value=SimpleNamespace(data=list(prices)))
    with (
        patch.object(provider, "_api_key", AsyncMock(return_value=key)),
        patch.object(stripe_mod.stripe.Price, "list_async", new=answer),
    ):
        return await provider.list_catalog()


async def test_without_a_key_there_is_no_catalog() -> None:
    assert await _listed("", _fake_price("price_live", 1000)) == []


async def test_a_price_recurs_or_is_paid_once() -> None:
    monthly, lifetime = await _listed(
        "sk_test_fake",
        _fake_price("price_monthly", 1000, interval="month"),
        _fake_price("price_lifetime", 50000, interval=None, product_name="Lifetime"),
    )

    assert (monthly.interval, monthly.price_type) == ("month", "recurring")
    assert (lifetime.interval, lifetime.price_type) == (None, "one_time")
    assert lifetime.product_name == "Lifetime"


async def test_archived_products_and_tiered_prices_are_left_out() -> None:
    entries = await _listed(
        "sk_test_fake",
        _fake_price("price_live", 1000),
        _fake_price("price_archived_product", 1000, product_active=False),
        _fake_price("price_tiered", None),  # unit_amount missing
    )

    assert [e.price_id for e in entries] == ["price_live"]
