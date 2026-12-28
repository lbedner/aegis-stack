"""Batched read queries for provider connectivity (Plaid, SnapTrade).

Set-shaped inputs, map-shaped outputs. Statement builders only - no
business logic, no writes.
"""

from __future__ import annotations

from collections.abc import Collection

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.finance.models import (
    FinanceAccount,
    FinanceConnection,
    FinanceTransaction,
)
from app.services.shared.queries import live, live_filters, live_row, owner_clause


async def connection_by_provider_item(
    db: AsyncSession, *, provider: str, provider_item_id: str, live_only: bool = False
) -> FinanceConnection | None:
    query = live(FinanceConnection, None, with_deleted=not live_only).where(
        FinanceConnection.provider == provider,
        FinanceConnection.provider_item_id == provider_item_id,
    )
    return (await db.exec(query)).first()


async def account_by_persistent_id(
    db: AsyncSession,
    *,
    provider: str,
    persistent_account_id: str,
    owner_user_id: int | None,
) -> FinanceAccount | None:
    """``owner_user_id``'s own: a joint account has one id for each of its
    owners."""
    query = live(FinanceAccount, None, with_deleted=True).where(
        owner_clause(FinanceAccount.owner_user_id, owner_user_id),
        FinanceAccount.provider == provider,
        FinanceAccount.persistent_account_id == persistent_account_id,
    )
    return (await db.exec(query)).first()


async def account_by_provider_account_id(
    db: AsyncSession, *, provider: str, provider_account_id: str
) -> FinanceAccount | None:
    query = live(FinanceAccount, None, with_deleted=True).where(
        FinanceAccount.provider == provider,
        FinanceAccount.provider_account_id == provider_account_id,
    )
    return (await db.exec(query)).first()


async def account_first_where(db: AsyncSession, filters: list) -> FinanceAccount | None:
    return (await db.exec(live(FinanceAccount, None).where(*filters))).first()


async def provider_rows_by_external_id(
    db: AsyncSession,
    external_ids: Collection[str],
    *,
    source: str,
    account_ids: Collection[int] | None,
) -> list[FinanceTransaction]:
    """The live rows a provider knows by these ids, on ``account_ids`` (what
    the index on external ids starts with); None for any account."""
    if not external_ids:
        return []
    query = live(FinanceTransaction, None).where(
        FinanceTransaction.source == source,
        FinanceTransaction.external_id.in_(external_ids),
    )
    if account_ids is not None:
        query = query.where(FinanceTransaction.account_id.in_(account_ids))
    return list((await db.exec(query)).all())


async def provider_rows_for_accounts(
    db: AsyncSession, *, account_ids: set[int] | list[int], source: str
) -> list[FinanceTransaction]:
    """Live provider-sourced rows on the touched accounts - the sync
    dedup-lane preload."""
    if not account_ids:
        return []
    query = live(FinanceTransaction, None).where(
        FinanceTransaction.account_id.in_(account_ids),
        FinanceTransaction.source == source,
    )
    return list((await db.exec(query)).all())


async def connected_owner_ids(
    db: AsyncSession, providers: tuple[str, ...]
) -> list[int | None]:
    """Every owner with a live connection to one of ``providers``."""
    rows = (
        await db.exec(
            select(FinanceConnection.owner_user_id)
            .where(
                FinanceConnection.provider.in_(providers),
                *live_filters(FinanceConnection, None),
            )
            .distinct()
        )
    ).all()
    return list(rows)


async def connections_for_owner(
    db: AsyncSession,
    *,
    provider: str | None = None,
    owner_user_id: int | None = None,
) -> list[FinanceConnection]:
    query = live(FinanceConnection, owner_user_id)
    if provider is not None:
        query = query.where(FinanceConnection.provider == provider)
    return list((await db.exec(query)).all())


async def connection_by_id_live(
    db: AsyncSession, connection_id: int, *, owner_user_id: int | None = None
) -> FinanceConnection | None:
    return await live_row(db, FinanceConnection, connection_id, owner_user_id)


async def accounts_removed_with(
    db: AsyncSession, connection: FinanceConnection
) -> list[FinanceAccount]:
    """The accounts the disconnect took: it stamps them and the connection
    with one time, so one deleted earlier by hand is not among them."""
    if connection.deleted_at is None:
        return []
    query = live(FinanceAccount, connection.owner_user_id, with_deleted=True).where(
        FinanceAccount.connection_id == connection.id,
        FinanceAccount.deleted_at == connection.deleted_at,
    )
    return list((await db.exec(query)).all())


async def live_accounts_for_connection(
    db: AsyncSession, connection_id: int
) -> list[FinanceAccount]:
    query = live(FinanceAccount, None).where(
        FinanceAccount.connection_id == connection_id
    )
    return list((await db.exec(query)).all())
