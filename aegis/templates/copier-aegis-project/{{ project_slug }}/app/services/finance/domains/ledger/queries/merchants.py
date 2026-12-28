"""Reads for payees: the merchant rows and what points at them.

A merchant is the grouping key transactions and recurring streams share,
so most of these answer "what does this payee still own" - the question
a merge or a rename has to settle before it writes.
"""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import func
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.finance.models import (
    FinanceIcon,
    FinanceMerchant,
    FinanceMerchantAlias,
    FinanceRecurringStream,
    FinanceTransaction,
)
from app.services.shared.queries import (
    is_visible_to,
    live,
    live_filters,
    live_row,
    owner_clause,
    visible_to,
)


async def merchant_by_id(
    db: AsyncSession, merchant_id: int, *, owner_user_id: int | None
) -> FinanceMerchant | None:
    """The payee, the owner's or a shared seed, unless it was deleted
    (merged into another)."""
    row = await live_row(db, FinanceMerchant, merchant_id, None)
    return row if row is not None and is_visible_to(row, owner_user_id) else None


async def merchants_for_owner(
    db: AsyncSession, *, owner_user_id: int | None = None
) -> list[FinanceMerchant]:
    """The owner's payees plus global (NULL-owner) seeds, name-sorted."""
    query = live(FinanceMerchant, None).where(
        *visible_to(FinanceMerchant.owner_user_id, owner_user_id)
    )
    if owner_user_id is None:
        query = query.where(FinanceMerchant.owner_user_id.is_(None))
    rows = (await db.exec(query.order_by(FinanceMerchant.name))).all()
    return list(rows)


async def merchant_by_normalized(
    db: AsyncSession, *, normalized: str, owner_user_id: int | None = None
) -> FinanceMerchant | None:
    query = live(FinanceMerchant, None).where(
        FinanceMerchant.normalized_name == normalized,
        owner_clause(FinanceMerchant.owner_user_id, owner_user_id),
    )
    return (await db.exec(query)).first()


async def icons_by_domains(
    db: AsyncSession, domains: Iterable[str]
) -> dict[str, FinanceIcon]:
    """Stored favicon rows by domain in one query - positive and negative
    entries alike (a NULL ``icon_b64`` row is information: don't refetch)."""
    wanted = sorted(set(domains))
    if not wanted:
        return {}
    rows = (
        await db.exec(select(FinanceIcon).where(FinanceIcon.domain.in_(wanted)))
    ).all()
    return {row.domain: row for row in rows}


async def merchants_by_ids(
    db: AsyncSession, ids: set[int] | list[int]
) -> dict[int, FinanceMerchant]:
    """Merchants by id in one query (names and websites come off the
    same rows - callers project what they need)."""
    wanted = [i for i in set(ids) if i is not None]
    if not wanted:
        return {}
    query = live(FinanceMerchant, None, with_deleted=True).where(
        FinanceMerchant.id.in_(wanted)
    )
    return {row.id: row for row in (await db.exec(query)).all()}


async def live_merchants_by_ids(
    db: AsyncSession, ids: Iterable[int], *, owner_user_id: int | None
) -> list[FinanceMerchant]:
    """The owner's own payees among ``ids``."""
    query = live(FinanceMerchant, owner_user_id).where(FinanceMerchant.id.in_(ids))
    return list((await db.exec(query)).all())


async def live_transactions_by_merchants(
    db: AsyncSession, merchant_ids: Iterable[int]
) -> list[FinanceTransaction]:
    query = live(FinanceTransaction, None).where(
        FinanceTransaction.merchant_id.in_(merchant_ids)
    )
    return list((await db.exec(query)).all())


async def live_streams_by_merchants(
    db: AsyncSession, merchant_ids: Iterable[int]
) -> list[FinanceRecurringStream]:
    query = live(FinanceRecurringStream, None).where(
        FinanceRecurringStream.merchant_id.in_(merchant_ids)
    )
    return list((await db.exec(query)).all())


async def merchant_usage_rows(
    db: AsyncSession,
    *,
    owner_user_id: int | None = None,
    account_ids: list[int] | None = None,
) -> list[tuple]:
    """(merchant_id, count, total, last_date) per merchant, one grouped
    query over live rows."""
    query = (
        select(
            FinanceTransaction.merchant_id,
            func.count(FinanceTransaction.id),
            func.sum(FinanceTransaction.amount),
            func.max(FinanceTransaction.date_),
        )
        .where(
            *live_filters(FinanceTransaction, owner_user_id),
            FinanceTransaction.merchant_id.is_not(None),
        )
        .group_by(FinanceTransaction.merchant_id)
    )
    if account_ids is not None:
        query = query.where(FinanceTransaction.account_id.in_(account_ids))
    return list((await db.exec(query)).all())


async def live_transactions_for_merchant(
    db: AsyncSession, merchant_id: int, *, owner_user_id: int | None = None
) -> list[FinanceTransaction]:
    query = live(FinanceTransaction, owner_user_id).where(
        FinanceTransaction.merchant_id == merchant_id
    )
    return list((await db.exec(query)).all())


async def payeeless_transactions(
    db: AsyncSession, *, owner_user_id: int | None = None
) -> list[FinanceTransaction]:
    """Every live transaction with no assigned payee - the shared corpus
    behind payee grouping, group assignment, and the "similar" offer
    (one full scan each caller used to run independently)."""
    query = live(FinanceTransaction, owner_user_id).where(
        FinanceTransaction.merchant_id.is_(None)
    )
    return list((await db.exec(query)).all())


async def merchant_aliases_by_normalized(
    db: AsyncSession, normalized: Iterable[str], *, owner_user_id: int | None = None
) -> dict[str, FinanceMerchantAlias]:
    """The alias ROWS for these payee keys, one query.

    Returns rows rather than ids because the writer needs them: a key
    whose payee has been corrected is rewritten in place, and the unique
    index on ``(owner_user_id, normalized_alias)`` means inserting beside
    the old one would fail rather than win.
    """
    wanted = {text for text in normalized if text}
    if not wanted:
        return {}
    query = select(FinanceMerchantAlias).where(
        FinanceMerchantAlias.normalized_alias.in_(wanted),
        owner_clause(FinanceMerchantAlias.owner_user_id, owner_user_id),
    )
    return {row.normalized_alias: row for row in (await db.exec(query)).all()}


async def named_transactions(
    db: AsyncSession, *, owner_user_id: int | None = None
) -> list[FinanceTransaction]:
    """Every live transaction that HAS a payee - the mirror of
    ``payeeless_transactions``, and the corpus the payee memory is
    rebuilt from."""
    query = live(FinanceTransaction, owner_user_id).where(
        FinanceTransaction.merchant_id.isnot(None)
    )
    return list((await db.exec(query)).all())


async def delete_merchant_aliases(
    db: AsyncSession, *, owner_user_id: int | None = None
) -> None:
    """Clear this owner's payee memory, so a recompute answers to the
    transactions rather than to what it wrote last time."""
    query = select(FinanceMerchantAlias).where(
        owner_clause(FinanceMerchantAlias.owner_user_id, owner_user_id)
    )
    for row in (await db.exec(query)).all():
        await db.delete(row)
    await db.flush()
