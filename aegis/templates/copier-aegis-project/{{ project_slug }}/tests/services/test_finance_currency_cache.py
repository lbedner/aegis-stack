"""A currency lookup is resolved once per session, not once per row.

``get_or_create_currency`` is called on every path that writes a row
carrying a currency FK - every security, price, holding, trade, budget
line, recurring stream, and every row of a provider sync loop. Each call
issued its own SELECT for a table that holds a handful of immutable rows,
which is the single largest source of repeated statements in the suite.
"""

from __future__ import annotations

from queryspy import assert_max_queries
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.finance.domains.ledger.accounts import get_or_create_currency


async def test_repeated_lookups_issue_one_select(
    async_db_session: AsyncSession,
) -> None:
    usd = await get_or_create_currency(async_db_session, "usd")

    # The insert for a brand new currency is one statement; every
    # lookup after it must add none.
    with assert_max_queries(0):
        for _ in range(5):
            again = await get_or_create_currency(async_db_session, "usd")
            assert again.id == usd.id

    eur = await get_or_create_currency(async_db_session, "eur")
    assert (usd.code, eur.code) == ("usd", "eur")
    assert usd.id != eur.id


async def test_a_currency_rolled_back_in_one_session_is_new_to_the_next(
    async_engine: AsyncEngine,
) -> None:
    """The cache dies with its session, or a currency nobody saved would be
    handed to the next request as if it existed."""
    async with AsyncSession(async_engine) as one:
        lost = await get_or_create_currency(one, "xts")
        await one.rollback()

    async with AsyncSession(async_engine) as two:
        found = await get_or_create_currency(two, "xts")

        assert found is not lost
        assert found in two


async def test_a_rolled_back_savepoint_does_not_poison_the_cache(
    async_db_session: AsyncSession,
) -> None:
    """Provider sync wraps each connection in a SAVEPOINT. A currency
    created inside one that then rolls back must not be handed to the
    next connection: the instance is expunged, and using it detaches
    every row that referenced it."""
    async with async_db_session.begin_nested() as savepoint:
        await get_or_create_currency(async_db_session, "jpy")
        await savepoint.rollback()

    after = await get_or_create_currency(async_db_session, "jpy")
    assert after in async_db_session
    assert after.code == "jpy"
