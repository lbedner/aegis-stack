"""Reads for the category taxonomy and what falls under it.

Lookups by id, slug and alias, plus the spend roll-ups that answer "how
much went to this category" - the shape budget suggestions and the
analyst snapshot both consume.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from datetime import date, timedelta

from app.services.finance.domains.ledger.queries.filters import (
    live_account_ids,
    split_aware_category_clause,
    uncategorized_catchall_ids,
)
from app.services.finance.models import (
    FinanceCategory,
    FinanceCategoryAlias,
    FinanceTransaction,
    FinanceTransactionSplit,
)
from app.services.finance.utils import current_date
from sqlalchemy import and_, func
from sqlmodel import or_, select
from sqlmodel.ext.asyncio.session import AsyncSession
from app.services.shared.queries import (
    is_visible_to,
    owner_clause,
    owner_filters,
    visible_to,
    within,
)


async def category_alias_ids(
    db: AsyncSession,
    hints: Iterable[str | None],
    *,
    owner_user_id: int | None = None,
) -> dict[str, int]:
    """hint -> category id via the alias table, one query for all hints.

    Same semantics as the single-hint ``resolve_category_alias``:
    normalized match over the seeds plus this owner's aliases, the
    owner's own winning. Unmatched hints are absent from the result.
    """
    from app.services.finance.utils import normalize_payee

    normalized_by_hint = {hint: normalize_payee(hint) for hint in hints if hint}
    wanted = {normalized for normalized in normalized_by_hint.values() if normalized}
    if not wanted:
        return {}
    rows = (
        await db.exec(
            select(
                FinanceCategoryAlias.normalized_alias,
                FinanceCategoryAlias.category_id,
            )
            .where(
                FinanceCategoryAlias.normalized_alias.in_(wanted),
                *visible_to(FinanceCategoryAlias.owner_user_id, owner_user_id),
            )
            # nulls_last: Postgres sorts NULL first under DESC, which let
            # the shared seed beat the owner's own alias there.
            .order_by(FinanceCategoryAlias.owner_user_id.desc().nulls_last())
        )
    ).all()
    by_normalized: dict[str, int] = {}
    for normalized, category_id in rows:
        by_normalized.setdefault(normalized, category_id)
    return {
        hint: by_normalized[normalized]
        for hint, normalized in normalized_by_hint.items()
        if normalized in by_normalized
    }


async def category_by_id(
    db: AsyncSession, category_id: int, *, owner_user_id: int | None
) -> FinanceCategory | None:
    """The category, if it is the owner's or a shared seed."""
    category = await db.get(FinanceCategory, category_id)
    if category is None or not is_visible_to(category, owner_user_id):
        return None
    return category


async def visible_category_ids(
    db: AsyncSession, ids: Collection[int], *, owner_user_id: int | None
) -> set[int]:
    """Those of ``ids`` that are the owner's categories or shared seeds."""
    if not ids:
        return set()
    query = select(FinanceCategory.id).where(
        FinanceCategory.id.in_(ids),
        *visible_to(FinanceCategory.owner_user_id, owner_user_id),
    )
    return set((await db.exec(query)).all())


async def category_by_slug(
    db: AsyncSession, slug: str, *, owner_user_id: int | None
) -> FinanceCategory | None:
    """The category with this slug in exactly one scope: the shared seeds
    for ``None``, else that owner's own rows."""
    return (
        await db.exec(
            select(FinanceCategory).where(
                FinanceCategory.slug == slug,
                owner_clause(FinanceCategory.owner_user_id, owner_user_id),
            )
        )
    ).first()


async def alias_by_normalized(
    db: AsyncSession, normalized: str, *, owner_user_id: int | None
) -> FinanceCategoryAlias | None:
    """The alias in exactly one scope, as ``category_by_slug``."""
    return (
        await db.exec(
            select(FinanceCategoryAlias).where(
                FinanceCategoryAlias.normalized_alias == normalized,
                owner_clause(FinanceCategoryAlias.owner_user_id, owner_user_id),
            )
        )
    ).first()


async def category_names_by_id(
    db: AsyncSession, ids: set[int] | list[int], *, owner_user_id: int | None = None
) -> dict[int, str]:
    """Names by id. Give ``owner_user_id`` for ids that are not from the
    owner's own rows: another's category then has none."""
    wanted = [i for i in set(ids) if i is not None]
    if not wanted:
        return {}
    rows = (
        await db.exec(select(FinanceCategory).where(FinanceCategory.id.in_(wanted)))
    ).all()
    return {row.id: row.name for row in rows if is_visible_to(row, owner_user_id)}


async def all_categories(
    db: AsyncSession,
    *,
    owner_user_id: int | None = None,
    include_archived: bool = True,
) -> list[FinanceCategory]:
    """The taxonomy this owner sees - the shared seeds plus their own -
    name-sorted, single-table."""
    query = (
        select(FinanceCategory)
        .where(*visible_to(FinanceCategory.owner_user_id, owner_user_id))
        .order_by(FinanceCategory.name)
    )
    if not include_archived:
        query = query.where(FinanceCategory.is_archived == False)  # noqa: E712
    return list((await db.exec(query)).all())


async def category_usage_rows(
    db: AsyncSession,
    *,
    owner_user_id: int | None = None,
    days: int | None = None,
) -> list[tuple[int, str, str, bool, int, int, date | None]]:
    """Every category LEFT-joined to its live activity: (id, name,
    classification, is_system, count, total, last_used).

    Split-aware: a split parent contributes its LINES to their categories
    (second query, merged in Python) and nothing to its own."""
    filters = [
        FinanceTransaction.deleted_at.is_(None),
        FinanceTransaction.dedup_status != "duplicate",
        FinanceTransaction.excluded_from_reports.is_(False),
    ]
    filters.extend(owner_filters(FinanceTransaction.owner_user_id, owner_user_id))
    if days is not None:
        filters.append(
            FinanceTransaction.date_ >= current_date() - timedelta(days=days)
        )
    rows = (
        await db.exec(
            select(
                FinanceCategory.id,
                FinanceCategory.name,
                FinanceCategory.classification,
                FinanceCategory.is_system,
                func.count(FinanceTransaction.id),
                func.coalesce(func.sum(FinanceTransaction.amount), 0),
                func.max(FinanceTransaction.date_),
            )
            .join(
                FinanceTransaction,
                and_(
                    FinanceTransaction.category_id == FinanceCategory.id,
                    FinanceTransaction.is_split.is_(False),
                    *filters,
                ),
                isouter=True,
            )
            .group_by(
                FinanceCategory.id,
                FinanceCategory.name,
                FinanceCategory.classification,
                FinanceCategory.is_system,
            )
        )
    ).all()
    split_rows = (
        await db.exec(
            select(
                FinanceTransactionSplit.category_id,
                func.count(FinanceTransactionSplit.id),
                func.coalesce(func.sum(FinanceTransactionSplit.amount), 0),
                func.max(FinanceTransaction.date_),
            )
            .join(
                FinanceTransaction,
                FinanceTransaction.id == FinanceTransactionSplit.parent_transaction_id,
            )
            .where(
                *filters,
                FinanceTransaction.is_split.is_(True),
                FinanceTransactionSplit.category_id.is_not(None),
            )
            .group_by(FinanceTransactionSplit.category_id)
        )
    ).all()
    if not split_rows:
        return list(rows)
    extra = {cid: (count, total, last) for cid, count, total, last in split_rows}
    merged = []
    for cat_id, name, classification, is_system, count, total, last_used in rows:
        line_count, line_total, line_last = extra.get(cat_id, (0, 0, None))
        if line_count:
            count = int(count) + int(line_count)
            total = int(total) + int(line_total)
            last_used = max(d for d in (last_used, line_last) if d is not None)
        merged.append(
            (cat_id, name, classification, is_system, count, total, last_used)
        )
    return merged


def _category_outflow_filters(
    owner_user_id: int | None,
    start: date | None,
    end: date | None,
    account_ids: list[int] | None,
) -> list[object]:
    """Report-included outflows on live accounts - the shared predicate
    behind every category-spend rollup. Callers add their own "which
    category column is non-NULL" clause: the parent's for unsplit rows,
    the line's when reading through ``finance_transaction_split``."""
    filters: list[object] = [
        FinanceTransaction.deleted_at.is_(None),
        FinanceTransaction.dedup_status != "duplicate",
        FinanceTransaction.excluded_from_reports.is_(False),
        FinanceTransaction.account_id.in_(live_account_ids()),
        FinanceTransaction.amount < 0,
        *within(FinanceTransaction.date_, start, end),
    ]
    if account_ids is not None:
        filters.append(FinanceTransaction.account_id.in_(account_ids))
    filters.extend(owner_filters(FinanceTransaction.owner_user_id, owner_user_id))
    return filters


async def category_spend_totals(
    db: AsyncSession,
    *,
    owner_user_id: int | None = None,
    start: date | None,
    end: date | None = None,
    account_ids: list[int] | None = None,
) -> list[tuple[str, int]]:
    """Signed spend total per LEAF category name over the window (from
    the first day, when ``start`` is None), two
    grouped queries (unsplit parents + split lines). Callers roll up /
    sign-flip as their surface needs."""
    filters = _category_outflow_filters(owner_user_id, start, end, account_ids)
    rows = (
        await db.exec(
            select(FinanceCategory.name, func.sum(FinanceTransaction.amount))
            .join(
                FinanceCategory,
                FinanceTransaction.category_id == FinanceCategory.id,
            )
            .where(*filters, FinanceTransaction.is_split.is_(False))
            .group_by(FinanceCategory.name)
        )
    ).all()
    split_rows = (
        await db.exec(
            select(FinanceCategory.name, func.sum(FinanceTransactionSplit.amount))
            .join(
                FinanceTransaction,
                FinanceTransaction.id == FinanceTransactionSplit.parent_transaction_id,
            )
            .join(
                FinanceCategory,
                FinanceTransactionSplit.category_id == FinanceCategory.id,
            )
            .where(*filters, FinanceTransaction.is_split.is_(True))
            .group_by(FinanceCategory.name)
        )
    ).all()
    totals: dict[str, int] = {}
    for name, total in [*rows, *split_rows]:
        totals[name] = totals.get(name, 0) + int(total)
    return list(totals.items())


async def spending_rows(
    db: AsyncSession,
    *,
    owner_user_id: int | None = None,
    start: date,
    account_ids: list[int] | None = None,
    categories: list[str] | None = None,
) -> list[FinanceTransaction]:
    """The rows behind a spend slice - same predicate as
    ``category_spend_totals``, minus the GROUP BY. ``categories`` matches
    exactly or as a "name:" prefix (parent rollup drill-down). A split
    parent surfaces when one of its LINES matches - the row shown is
    still the parent, badge and lines rendered by the register."""
    filters = _category_outflow_filters(owner_user_id, start, None, account_ids)
    if categories:
        matching_ids = select(FinanceCategory.id).where(
            or_(
                *[
                    or_(
                        FinanceCategory.name == name,
                        FinanceCategory.name.like(f"{name}:%"),
                    )
                    for name in categories
                ]
            )
        )
        own_category = FinanceTransaction.category_id.in_(matching_ids)
        line_category = FinanceTransactionSplit.category_id.in_(matching_ids)
    else:
        own_category = FinanceTransaction.category_id.is_not(None)
        line_category = FinanceTransactionSplit.category_id.is_not(None)
    filters.append(split_aware_category_clause(own_category, line_category))
    rows = (
        await db.exec(
            select(FinanceTransaction)
            .where(*filters)
            .order_by(FinanceTransaction.date_.desc())
        )
    ).all()
    return list(rows)


async def categorized_history(
    db: AsyncSession, *, owner_user_id: int | None = None
) -> list[FinanceTransaction]:
    """Every live categorized row (catch-all buckets excluded) - the
    precedent corpus for payee-based suggestions, one query."""
    filters = [
        FinanceTransaction.deleted_at.is_(None),
        FinanceTransaction.dedup_status != "duplicate",
        FinanceTransaction.category_id.is_not(None),
        FinanceTransaction.category_id.not_in(uncategorized_catchall_ids()),
    ]
    filters.extend(owner_filters(FinanceTransaction.owner_user_id, owner_user_id))
    return list((await db.exec(select(FinanceTransaction).where(*filters))).all())
