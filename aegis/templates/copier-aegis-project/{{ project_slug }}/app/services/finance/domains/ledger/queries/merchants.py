"""Reads for payees: the merchant rows and what points at them.

A merchant is the grouping key transactions and recurring streams share,
so most of these answer "what does this payee still own" - the question
a merge or a rename has to settle before it writes.
"""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import func
from sqlmodel import or_, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.finance.models import (
    FinanceIcon,
    FinanceMerchant,
    FinanceMerchantAlias,
    FinanceRecurringStream,
    FinanceTransaction,
)
from app.services.shared.queries import owner_filters


async def merchant_by_id(db: AsyncSession, merchant_id: int) -> FinanceMerchant | None:
    """The payee, unless it was deleted (merged into another)."""
    merchant = await db.get(FinanceMerchant, merchant_id)
    return merchant if merchant and merchant.deleted_at is None else None


async def merchants_for_owner(
    db: AsyncSession, *, owner_user_id: int | None = None
) -> list[FinanceMerchant]:
    """The owner's payees plus global (NULL-owner) seeds, name-sorted."""
    query = select(FinanceMerchant).where(FinanceMerchant.deleted_at.is_(None))
    if owner_user_id is not None:
        query = query.where(
            or_(
                FinanceMerchant.owner_user_id == owner_user_id,
                FinanceMerchant.owner_user_id.is_(None),
            )
        )
    else:
        query = query.where(FinanceMerchant.owner_user_id.is_(None))
    rows = (await db.exec(query.order_by(FinanceMerchant.name))).all()
    return list(rows)


async def merchant_by_normalized(
    db: AsyncSession, *, normalized: str, owner_user_id: int | None = None
) -> FinanceMerchant | None:
    return (
        await db.exec(
            select(FinanceMerchant).where(
                FinanceMerchant.normalized_name == normalized,
                FinanceMerchant.deleted_at.is_(None),
                FinanceMerchant.owner_user_id == owner_user_id
                if owner_user_id is not None
                else FinanceMerchant.owner_user_id.is_(None),
            )
        )
    ).first()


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
    rows = (
        await db.exec(select(FinanceMerchant).where(FinanceMerchant.id.in_(wanted)))
    ).all()
    return {row.id: row for row in rows}


async def live_merchants_by_ids(
    db: AsyncSession, ids: list[int]
) -> list[FinanceMerchant]:
    if not ids:
        return []
    return list(
        (
            await db.exec(
                select(FinanceMerchant).where(
                    FinanceMerchant.id.in_(ids),
                    FinanceMerchant.deleted_at.is_(None),
                )
            )
        ).all()
    )


async def live_transactions_by_merchants(
    db: AsyncSession, merchant_ids: list[int]
) -> list[FinanceTransaction]:
    if not merchant_ids:
        return []
    return list(
        (
            await db.exec(
                select(FinanceTransaction).where(
                    FinanceTransaction.merchant_id.in_(merchant_ids),
                    FinanceTransaction.deleted_at.is_(None),
                )
            )
        ).all()
    )


async def live_streams_by_merchants(
    db: AsyncSession, merchant_ids: list[int]
) -> list[FinanceRecurringStream]:
    if not merchant_ids:
        return []
    return list(
        (
            await db.exec(
                select(FinanceRecurringStream).where(
                    FinanceRecurringStream.merchant_id.in_(merchant_ids),
                    FinanceRecurringStream.deleted_at.is_(None),
                )
            )
        ).all()
    )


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
            FinanceTransaction.deleted_at.is_(None),
            FinanceTransaction.merchant_id.is_not(None),
        )
        .group_by(FinanceTransaction.merchant_id)
    )
    query = query.where(*owner_filters(FinanceTransaction.owner_user_id, owner_user_id))
    if account_ids is not None:
        query = query.where(FinanceTransaction.account_id.in_(account_ids))
    return list((await db.exec(query)).all())


async def live_transactions_for_merchant(
    db: AsyncSession, merchant_id: int, *, owner_user_id: int | None = None
) -> list[FinanceTransaction]:
    query = select(FinanceTransaction).where(
        FinanceTransaction.merchant_id == merchant_id,
        FinanceTransaction.deleted_at.is_(None),
    )
    query = query.where(*owner_filters(FinanceTransaction.owner_user_id, owner_user_id))
    return list((await db.exec(query)).all())


async def payeeless_transactions(
    db: AsyncSession, *, owner_user_id: int | None = None
) -> list[FinanceTransaction]:
    """Every live transaction with no assigned payee - the shared corpus
    behind payee grouping, group assignment, and the "similar" offer
    (one full scan each caller used to run independently)."""
    query = select(FinanceTransaction).where(
        FinanceTransaction.deleted_at.is_(None),
        FinanceTransaction.merchant_id.is_(None),
    )
    query = query.where(*owner_filters(FinanceTransaction.owner_user_id, owner_user_id))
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
        FinanceMerchantAlias.normalized_alias.in_(wanted)
    )
    query = (
        query.where(FinanceMerchantAlias.owner_user_id == owner_user_id)
        if owner_user_id is not None
        else query.where(FinanceMerchantAlias.owner_user_id.is_(None))
    )
    return {row.normalized_alias: row for row in (await db.exec(query)).all()}


async def named_transactions(
    db: AsyncSession, *, owner_user_id: int | None = None
) -> list[FinanceTransaction]:
    """Every live transaction that HAS a payee - the mirror of
    ``payeeless_transactions``, and the corpus the payee memory is
    rebuilt from."""
    query = select(FinanceTransaction).where(
        FinanceTransaction.deleted_at.is_(None),
        FinanceTransaction.merchant_id.isnot(None),
    )
    query = query.where(*owner_filters(FinanceTransaction.owner_user_id, owner_user_id))
    return list((await db.exec(query)).all())


async def delete_merchant_aliases(
    db: AsyncSession, *, owner_user_id: int | None = None
) -> None:
    """Clear this owner's payee memory, so a recompute answers to the
    transactions rather than to what it wrote last time."""
    query = select(FinanceMerchantAlias)
    query = (
        query.where(FinanceMerchantAlias.owner_user_id == owner_user_id)
        if owner_user_id is not None
        else query.where(FinanceMerchantAlias.owner_user_id.is_(None))
    )
    for row in (await db.exec(query)).all():
        await db.delete(row)
    await db.flush()
