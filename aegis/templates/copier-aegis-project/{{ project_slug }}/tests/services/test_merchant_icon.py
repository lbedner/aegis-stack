"""Tests for the payee icon domain guess and the durable icon store.

The upstream fetch itself is never exercised - a test that depends on it
would be testing Google's uptime, not this code. Everything around it is:
the domain guess (pure), and the read path's contract that a request
never waits on the network (DB hit serves, miss schedules a background
fill and returns nothing).
"""

import asyncio
from collections.abc import Coroutine
from datetime import timedelta
from typing import Any

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.db import get_async_session
from app.core.time import utcnow
from app.services.finance.domains.ledger import merchant_icon
from app.services.finance.domains.ledger.merchant_icon import (
    _schedule_fill,
    fund_family_domain,
    merchant_icon_domain,
)
from app.services.finance.models import FinanceIcon


@pytest.mark.parametrize(
    ("name", "domain"),
    [
        ("Netflix", "netflix.com"),
        ("AT&T", "att.com"),
        ("State Farm", "statefarm.com"),
        ("HP", "hp.com"),
        ("", None),
        (None, None),
        ("$", None),
        # A finance-charge line is not a merchant, and guessing a domain from
        # it can only ever miss - so it never costs a fetch.
        ("INTEREST CHARGED TO PUR PR-11/28/25.", None),
    ],
)
def test_a_domain_is_guessed_from_what_could_be_a_brand(
    name: str | None, domain: str | None
) -> None:
    assert merchant_icon_domain(name) == domain


@pytest.mark.parametrize(
    ("name", "domain"),
    [
        ("Vanguard Total Intl Stk Idx I", "vanguard.com"),
        ("T. Rowe Price Blue Chip Growth", "troweprice.com"),
        # Issued by State Street, whose site its first word is not.
        ("SPDR S&P 500 ETF Trust", "ssga.com"),
        ("AB Large Cap Growth", "ab.com"),
        ("A Fund", None),
        ("", None),
        (None, None),
    ],
)
def test_a_funds_domain_is_its_issuers(name: str | None, domain: str | None) -> None:
    assert fund_family_domain(name) == domain


class TestIconStore:
    """The read path never fetches: DB rows serve, misses only schedule."""

    @pytest.fixture(autouse=True)
    def _clean_slate(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(merchant_icon, "_CACHE", {})
        monkeypatch.setattr(merchant_icon, "_IN_FLIGHT", set())

    @pytest.fixture
    def scheduled(self, monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
        calls: list[list[str]] = []
        monkeypatch.setattr(
            merchant_icon, "_schedule_fill", lambda domains: calls.append(domains)
        )
        return calls

    @pytest.mark.parametrize(
        ("icon_b64", "days_old", "served", "fills"),
        [
            ("abc123", 0, {"Netflix": "abc123"}, []),
            (None, None, {}, [["netflix.com"]]),
            # A fresh "there is none" suppresses a refetch; a stale one does not.
            (None, 0, {}, []),
            (None, 8, {}, [["netflix.com"]]),
        ],
        ids=["stored", "unknown", "fresh-none", "stale-none"],
    )
    async def test_a_row_serves_and_a_miss_only_schedules(
        self,
        icon_b64: str | None,
        days_old: int | None,
        served: dict[str, str],
        fills: list[list[str]],
        async_db_session: AsyncSession,
        scheduled: list[list[str]],
    ) -> None:
        if days_old is not None:
            async_db_session.add(
                FinanceIcon(
                    domain="netflix.com",
                    icon_b64=icon_b64,
                    fetched_at=utcnow() - timedelta(days=days_old),
                )
            )
            await async_db_session.flush()

        icons = await merchant_icon.icons_for_names(async_db_session, ["Netflix"])

        assert icons == served
        assert scheduled == fills

    async def test_one_being_fetched_is_not_fetched_twice(
        self, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        started: list[str] = []

        def start(fill: Coroutine[Any, Any, None]) -> None:
            started.extend(merchant_icon._IN_FLIGHT)
            fill.close()

        monkeypatch.setattr(merchant_icon, "background", start)
        monkeypatch.setattr(merchant_icon, "_schedule_fill", _schedule_fill)

        for _page in range(2):
            await merchant_icon.icons_for_names(async_db_session, ["Blockbuster"])

        assert started == ["blockbuster.com"]

    async def test_fill_persists_results_and_serves_next_request(
        self, monkeypatch: pytest.MonkeyPatch, scheduled: list[list[str]]
    ) -> None:
        async def fake_fetch(domains: list[str]) -> dict[str, str | None]:
            return {"netflix.com": "xyz789", "unknowable.com": None}

        monkeypatch.setattr(merchant_icon, "fetch_icons", fake_fetch)
        await merchant_icon._fill_icons(["netflix.com", "unknowable.com"])

        assert merchant_icon._CACHE["netflix.com"] == "xyz789"
        assert merchant_icon._CACHE["unknowable.com"] is None

        # The rows outlive the process-local cache: a cold process (empty
        # memory cache) still serves without scheduling anything.
        monkeypatch.setattr(merchant_icon, "_CACHE", {})
        async with get_async_session() as db:
            icons = await merchant_icon.icons_for_names(db, ["Netflix", "Unknowable"])
        assert icons == {"Netflix": "xyz789"}
        assert scheduled == []

    async def test_an_unanswered_key_is_asked_again_later_not_every_page(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def no_network(domains: list[str]) -> dict[str, str | None]:
            return {}

        monkeypatch.setattr(merchant_icon, "fetch_icons", no_network)
        monkeypatch.setattr(merchant_icon, "_UNANSWERED_RETRY_SECONDS", 0.02)
        merchant_icon._IN_FLIGHT.add("offline.com")

        await merchant_icon._fill_icons(["offline.com"])

        assert "offline.com" not in merchant_icon._CACHE
        assert merchant_icon._IN_FLIGHT == {"offline.com"}
        await asyncio.sleep(0.05)
        assert merchant_icon._IN_FLIGHT == set()

    async def test_fill_refreshes_an_expired_negative_row(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        stale = utcnow() - timedelta(days=8)
        async with get_async_session() as db:
            db.add(
                FinanceIcon(domain="lateblooming.com", icon_b64=None, fetched_at=stale)
            )

        async def fake_fetch(domains: list[str]) -> dict[str, str | None]:
            return {"lateblooming.com": "found-at-last"}

        monkeypatch.setattr(merchant_icon, "fetch_icons", fake_fetch)
        await merchant_icon._fill_icons(["lateblooming.com"])

        monkeypatch.setattr(merchant_icon, "_CACHE", {})
        monkeypatch.setattr(merchant_icon, "_schedule_fill", lambda domains: None)
        async with get_async_session() as db:
            icons = await merchant_icon.icons_for_names(db, ["Late Blooming"])
        assert icons == {"Late Blooming": "found-at-last"}
