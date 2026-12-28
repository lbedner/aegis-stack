"""Predicate fragments the ledger's reads share.

Not reads themselves - subqueries and filter clauses several sections
build their WHERE out of. They live apart because "live accounts only"
and "which categories are catch-alls" have to mean one thing whether a
transaction, a category total, or a payee roll-up is asking.
"""

from __future__ import annotations

from decimal import Decimal
import re
from typing import Any

from sqlalchemy import func
from sqlmodel import and_, or_, select

from app.services.finance.constants import (
    UNCATEGORIZED_CATEGORY_NAMES,
)
from app.services.finance.models import (
    FinanceAccount,
    FinanceCategory,
    FinanceMerchant,
    FinanceTransaction,
    FinanceTransactionSplit,
    FinanceTransfer,
)
from app.services.shared.queries import live_filters


def live_account_ids():
    """Subquery: ids of accounts that are not soft-deleted.

    NOT the same function as ``detection.insights.rules.live_account_ids``,
    which takes an ``owner_user_id`` and scopes to it. This one is
    owner-blind on purpose - every caller here has already scoped the outer
    query by owner, and re-applying it would be a redundant join. Check
    which one you have imported before assuming a result set is scoped.
    """
    return select(FinanceAccount.id).where(*live_filters(FinanceAccount, None))


def payment_leg():
    """SQL predicate: this row is the CASH side of a confirmed transfer
    into a liability account - a credit-card or loan payment.

    A payment is a transfer, but it is a payment FIRST: it drains the
    checking account on a rhythm the cash forecast has to know about.
    Excluding all transfer legs from detection meant the largest single
    monthly outflow (the card autopay) could never form a stream -
    nothing to confirm, nothing to project, and a runway optimistic by
    the whole payment (confirmed live). Only the outflow leg qualifies;
    the card-side inflow, and asset-to-asset moves, stay out.
    """
    return (
        select(FinanceTransfer.id)
        .join(
            FinanceAccount,
            FinanceAccount.id
            == select(FinanceTransaction.account_id)
            .where(
                FinanceTransaction.id == FinanceTransfer.to_transaction_id,
                *live_filters(FinanceTransaction, None, with_deleted=True),
            )
            .scalar_subquery(),
        )
        .where(
            FinanceTransfer.from_transaction_id == FinanceTransaction.id,
            FinanceTransfer.status == "confirmed",
            FinanceAccount.classification == "liability",
            *live_filters(FinanceAccount, None, with_deleted=True),
        )
        .exists()
    )


def uncategorized_catchall_ids():
    """Subquery: category ids whose name is a source app's own catch-all
    bucket (see ``UNCATEGORIZED_CATEGORY_NAMES``)."""
    return select(FinanceCategory.id).where(
        func.lower(FinanceCategory.name).in_(list(UNCATEGORIZED_CATEGORY_NAMES))
    )


def transaction_search_filter(query: str):
    """One OR across every column the register actually shows.

    Searching only ``FinanceTransaction.name`` meant a query matching what
    was ON SCREEN could still return nothing: the Payee column shows the
    assigned merchant (not the descriptor), and the Category and Account
    columns are joins. An empty result then reads as "no such data"
    rather than "that column is not searched".

    A query that reads as money ("500", "1,502.00", "$8.99") ALSO
    matches the amount - exactly, either sign. Exact rather than
    substring, because substring-matching a formatted number finds "50"
    inside "$1,502.00". Date stays out: it has its own affordances
    (column sort, the range chips).
    """
    like = f"%{query}%"
    branches = [
        FinanceTransaction.name.ilike(like),
        FinanceTransaction.merchant_name.ilike(like),
        FinanceTransaction.original_description.ilike(like),
        FinanceTransaction.memo.ilike(like),
        # Subqueries rather than joins: these callers build a filter LIST
        # for an existing select, and a join would mean restructuring both.
        FinanceTransaction.merchant_id.in_(
            select(FinanceMerchant.id).where(
                *live_filters(FinanceMerchant, None, with_deleted=True),
                FinanceMerchant.name.ilike(like),
            )
        ),
        FinanceTransaction.category_id.in_(
            select(FinanceCategory.id).where(FinanceCategory.name.ilike(like))
        ),
        FinanceTransaction.account_id.in_(
            select(FinanceAccount.id).where(
                *live_filters(FinanceAccount, None, with_deleted=True),
                FinanceAccount.name.ilike(like),
            )
        ),
    ]
    cents = _query_cents(query)
    if cents is not None:
        branches.append(func.abs(FinanceTransaction.amount) == cents)
    return or_(*branches)


def _query_cents(query: str) -> int | None:
    """The query as an exact amount in cents, or None if it isn't money.

    Accepts what a person types from a statement: an optional leading
    ``$``, thousands commas, up to two decimals. Decimal arithmetic, so
    "1502.29" is 150229 and never a float neighbour.
    """
    text = query.strip().lstrip("$").replace(",", "")
    if not re.fullmatch(r"\d+(\.\d{1,2})?", text):
        return None
    return int(Decimal(text).scaleb(2))


def split_aware_category_clause(own: Any, line: Any) -> Any:
    """Category membership that respects splits: an unsplit row matches
    by its OWN category clause, a split parent by its LINES' clause -
    the parent's own category stops counting the moment it is split.
    ``own`` predicates ``FinanceTransaction`` columns; ``line``
    predicates ``FinanceTransactionSplit`` ones."""
    return or_(
        and_(FinanceTransaction.is_split.is_(False), own),
        FinanceTransaction.id.in_(
            select(FinanceTransactionSplit.parent_transaction_id).where(line)
        ),
    )
