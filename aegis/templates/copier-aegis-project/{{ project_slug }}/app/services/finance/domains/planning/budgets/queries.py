"""Reads against the budget tables, and the outflow fetches that feed them.

Statement builders only - no business logic, no writes. These are here
rather than in the planning package's shared ``queries`` because nothing
outside this package asks for them: a period's lines, a dismissal marker,
the tallied outflow rows a summary is built from.

``month_bounds`` sits with them on purpose: every one of these reads is
scoped by a YYYYMM period, and turning that period into a date range is
the first half of building the predicate.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import func
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.finance.constants import add_months
from app.services.finance.domains.planning.queries import spend_filters
from app.services.finance.models import (
    FinanceBudget,
    FinanceBudgetCategory,
    FinanceTransaction,
    FinanceTransactionSplit,
)
from app.services.shared.queries import live, live_filters, owner_filters


def month_bounds(period_month: int) -> tuple[date, date]:
    """``[start, end)`` date range for a YYYYMM period."""
    year, month = divmod(period_month, 100)
    start = date(year, month, 1)
    return start, add_months(start, 1)


async def monthly_budget(
    db: AsyncSession, *, owner_user_id: int | None = None
) -> FinanceBudget | None:
    """The owner's standing "Monthly" budget row, if it exists."""
    query = live(FinanceBudget, owner_user_id).where(FinanceBudget.name == "Monthly")
    return (await db.exec(query.order_by(FinanceBudget.id))).first()


async def budget_lines_for_period(
    db: AsyncSession, budget_id: int, period_month: int
) -> list[FinanceBudgetCategory]:
    return list(
        (
            await db.exec(
                select(FinanceBudgetCategory).where(
                    FinanceBudgetCategory.budget_id == budget_id,
                    FinanceBudgetCategory.period_month == period_month,
                )
            )
        ).all()
    )


async def latest_period_with_lines(
    db: AsyncSession, budget_id: int, before_period: int
) -> int | None:
    """The most recent period before ``before_period`` that has any lines.

    Not simply "last month": a month nobody opened should not break the
    chain, or a budget set in August would be lost by skipping September
    and looking at October.
    """
    return (
        await db.exec(
            select(FinanceBudgetCategory.period_month)
            .where(
                FinanceBudgetCategory.budget_id == budget_id,
                FinanceBudgetCategory.period_month < before_period,
            )
            .order_by(FinanceBudgetCategory.period_month.desc())
            .limit(1)
        )
    ).first()


async def budget_lines_with_category(
    db: AsyncSession, budget_id: int
) -> list[FinanceBudgetCategory]:
    """Category-carrying lines across ALL periods, dismissal markers
    included (period-less rows)."""
    return list(
        (
            await db.exec(
                select(FinanceBudgetCategory).where(
                    FinanceBudgetCategory.budget_id == budget_id,
                    FinanceBudgetCategory.category_id.is_not(None),
                )
            )
        ).all()
    )


async def dismissal_marker_lines(
    db: AsyncSession, budget_id: int
) -> list[FinanceBudgetCategory]:
    """Period-less category rows - the "declined suggestion" markers."""
    return list(
        (
            await db.exec(
                select(FinanceBudgetCategory).where(
                    FinanceBudgetCategory.budget_id == budget_id,
                    FinanceBudgetCategory.category_id.is_not(None),
                    FinanceBudgetCategory.period_month.is_(None),
                )
            )
        ).all()
    )


async def budget_line_for_target(
    db: AsyncSession,
    budget_id: int,
    *,
    period_month: int,
    category_id: int | None,
    payee_key: str | None,
) -> FinanceBudgetCategory | None:
    """The period's line for one target: a category, a payee key, or the
    overall (both-NULL) line."""
    filters = [
        FinanceBudgetCategory.budget_id == budget_id,
        FinanceBudgetCategory.period_month == period_month,
    ]
    if category_id is not None:
        filters.append(FinanceBudgetCategory.category_id == category_id)
    elif payee_key is not None:
        filters.append(FinanceBudgetCategory.payee_key == payee_key)
    else:
        filters.append(FinanceBudgetCategory.category_id.is_(None))
        filters.append(FinanceBudgetCategory.payee_key.is_(None))
    return (await db.exec(select(FinanceBudgetCategory).where(*filters))).first()


async def budget_line_by_id(
    db: AsyncSession, line_id: int, *, owner_user_id: int | None = None
) -> FinanceBudgetCategory | None:
    filters = [FinanceBudgetCategory.id == line_id]
    filters.extend(owner_filters(FinanceBudgetCategory.owner_user_id, owner_user_id))
    return (await db.exec(select(FinanceBudgetCategory).where(*filters))).first()


async def categorized_outflow_history(
    db: AsyncSession, *, owner_user_id: int | None = None, start: date, end: date
) -> list[tuple[int, date, int]]:
    """(category_id, date, amount) of the live, non-transfer, categorized
    outflows from ``start`` to before ``end`` - the lookback corpus budget
    suggestions average over."""
    rows = await category_dated_amounts_where(
        db,
        [
            *owner_filters(FinanceTransaction.owner_user_id, owner_user_id),
            FinanceTransaction.is_transfer.is_(False),
            FinanceTransaction.amount < 0,
            FinanceTransaction.category_id.is_not(None),
            FinanceTransaction.date_ >= start,
            FinanceTransaction.date_ < end,
        ],
    )
    return [(cid, day, amount) for cid, day, amount in rows if cid is not None]


async def outflow_tuples(
    db: AsyncSession,
    *,
    owner_user_id: int | None = None,
    start: date,
    end: date | None = None,
    account_ids: list[int] | None = None,
) -> list[tuple]:
    """(category_id, merchant_name, original_description, name, amount,
    recurring_stream_id) for every countable outflow in the window - one
    fetch (plus one for split lines) a caller tallies by category / payee
    key / stream in a single Python pass. This is the query that keeps
    budget_summary O(1) in the number of lines and streams.

    Split-aware: a split parent is swapped for its lines, each carrying
    the parent's payee columns and stream - so category tallies see the
    lines while payee and stream tallies still add up to the parent."""
    filters = [
        *live_filters(FinanceTransaction, None),
        *spend_filters(owner_user_id, start, end, account_ids),
    ]
    rows = (
        await db.exec(
            select(
                FinanceTransaction.category_id,
                FinanceTransaction.merchant_name,
                FinanceTransaction.original_description,
                FinanceTransaction.name,
                FinanceTransaction.amount,
                FinanceTransaction.recurring_stream_id,
            ).where(*filters, FinanceTransaction.is_split.is_(False))
        )
    ).all()
    split_rows = (
        await db.exec(
            select(
                FinanceTransactionSplit.category_id,
                FinanceTransaction.merchant_name,
                FinanceTransaction.original_description,
                FinanceTransaction.name,
                FinanceTransactionSplit.amount,
                FinanceTransaction.recurring_stream_id,
            )
            .join(
                FinanceTransaction,
                FinanceTransaction.id == FinanceTransactionSplit.parent_transaction_id,
            )
            .where(*filters, FinanceTransaction.is_split.is_(True))
        )
    ).all()
    return [*rows, *split_rows]


async def sum_amount_where(db: AsyncSession, filters: list) -> int:
    """Signed sum of live rows' ``FinanceTransaction.amount`` under
    caller-built predicate fragments (see ``spend_filters``)."""
    total = (
        await db.exec(
            select(func.coalesce(func.sum(FinanceTransaction.amount), 0)).where(
                *live_filters(FinanceTransaction, None), *filters
            )
        )
    ).one()
    return int(total or 0)


async def category_dated_amounts_where(
    db: AsyncSession, filters: list
) -> list[tuple[int | None, date, int]]:
    """(category_id, date, amount) of live rows under caller-built predicates.

    Row-level rather than grouped: whether a category's spending recurs
    is a question about WHICH MONTHS it landed in, and grouping by month
    in SQL means date functions that differ per dialect.
    """
    rows = (
        await db.exec(
            select(
                FinanceTransaction.category_id,
                FinanceTransaction.date_,
                FinanceTransaction.amount,
            ).where(*live_filters(FinanceTransaction, None), *filters)
        )
    ).all()
    return [(row[0], row[1], int(row[2])) for row in rows]


async def category_first_spend(
    db: AsyncSession, category_ids: set[int | None], *, owner_user_id: int | None
) -> dict[int, date]:
    """The owner's first-ever outflow date per category - the length of its
    record. Deliberately unfiltered beyond "real spending": whether a
    given month's charge ended up covered by a bill or a budget later
    does not change when the category entered the user's life."""
    ids = {cid for cid in category_ids if cid is not None}
    if not ids:
        return {}
    rows = (
        await db.exec(
            select(
                FinanceTransaction.category_id,
                func.min(FinanceTransaction.date_),
            )
            .where(
                *live_filters(FinanceTransaction, owner_user_id),
                FinanceTransaction.category_id.in_(ids),  # type: ignore[union-attr]
                FinanceTransaction.amount < 0,
                FinanceTransaction.is_transfer.is_(False),  # type: ignore[attr-defined]
            )
            .group_by(FinanceTransaction.category_id)
        )
    ).all()
    return {cid: seen for cid, seen in rows if cid is not None and seen is not None}
