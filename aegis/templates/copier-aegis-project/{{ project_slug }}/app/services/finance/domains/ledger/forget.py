"""Release every finance row owned by a user being permanently deleted.

Rows are deleted in foreign-key order — never reassigned to ``owner_user_id=None``,
which represents the standalone install's own ledger. Runs inside the caller's
transaction (no commit).
"""

from __future__ import annotations

from typing import Any

from sqlmodel import col, delete, select, update
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.finance.models import (
    FinanceAccount,
    FinanceAnalystSnapshot,
    FinanceAttachment,
    FinanceBalanceSnapshot,
    FinanceBudget,
    FinanceBudgetCategory,
    FinanceCategory,
    FinanceCategoryAlias,
    FinanceConnection,
    FinanceHolding,
    FinanceImportBatch,
    FinanceImportBatchRow,
    FinanceImportProfile,
    FinanceInsight,
    FinanceLiabilityDetail,
    FinanceMerchant,
    FinanceMerchantAlias,
    FinanceNetWorthSnapshot,
    FinanceRecurringStream,
    FinanceRule,
    FinanceSpendingBaseline,
    FinanceSubject,
    FinanceTag,
    FinanceTrade,
    FinanceTransaction,
    FinanceTransactionChangelog,
    FinanceTransactionSplit,
    FinanceTransactionTag,
    FinanceTransfer,
    FinanceValuation,
    FinanceWebhookEvent,
)
from app.services.shared.queries import live_filters

# Child-before-parent deletion order for every table carrying ``owner_user_id``.
# ``FinanceTransactionTag`` and ``FinanceWebhookEvent`` carry no owner column and
# are removed explicitly via their parent FKs; ``FinanceCategory`` clears its
# self-FK ``parent_id`` right before deletion.
_OWNED_BEFORE_WEBHOOKS: tuple[Any, ...] = (
    FinanceTransactionChangelog,
    FinanceAttachment,
    FinanceImportBatchRow,
    FinanceInsight,
    FinanceTransactionSplit,
    FinanceTrade,
    FinanceTransfer,
    FinanceTransaction,
    FinanceRecurringStream,
    FinanceImportBatch,
    FinanceImportProfile,
    FinanceBudgetCategory,
    FinanceBudget,
    FinanceSpendingBaseline,
    FinanceHolding,
    FinanceLiabilityDetail,
    FinanceBalanceSnapshot,
    FinanceValuation,
    FinanceNetWorthSnapshot,
    FinanceAnalystSnapshot,
    FinanceTag,
    FinanceRule,
    FinanceAccount,
)

_OWNED_AFTER_WEBHOOKS: tuple[Any, ...] = (
    FinanceConnection,
    FinanceSubject,
    FinanceMerchantAlias,
    FinanceMerchant,
    FinanceCategoryAlias,
)


async def forget_user(db: AsyncSession, user_id: int) -> None:
    """Delete every finance row belonging to ``user_id`` in FK-safe order."""
    # Break the transaction <-> transfer cycle and transaction self-FKs first.
    await db.exec(
        update(FinanceTransaction)
        .where(col(FinanceTransaction.owner_user_id) == user_id)
        .values(
            transfer_group_id=None,
            canonical_transaction_id=None,
            pending_transaction_id=None,
            transfer_pair_transaction_id=None,
            reverses_transaction_id=None,
        )
    )

    # Pure join table (no owner_user_id): references transaction, tag and split.
    user_txns = select(FinanceTransaction.id).where(
        *live_filters(FinanceTransaction, user_id, with_deleted=True)
    )
    user_tags = select(FinanceTag.id).where(
        *live_filters(FinanceTag, user_id, with_deleted=True)
    )
    user_splits = select(FinanceTransactionSplit.id).where(
        *live_filters(FinanceTransactionSplit, user_id, with_deleted=True)
    )
    await db.exec(
        delete(FinanceTransactionTag).where(
            col(FinanceTransactionTag.transaction_id).in_(user_txns)
            | col(FinanceTransactionTag.tag_id).in_(user_tags)
            | col(FinanceTransactionTag.split_id).in_(user_splits)
        )
    )

    for model in _OWNED_BEFORE_WEBHOOKS:
        await db.exec(delete(model).where(col(model.owner_user_id) == user_id))

    # Webhook deliveries carry no owner_user_id; clear those linked to user connections.
    user_connections = select(FinanceConnection.id).where(
        *live_filters(FinanceConnection, user_id, with_deleted=True)
    )
    await db.exec(
        delete(FinanceWebhookEvent).where(
            col(FinanceWebhookEvent.connection_id).in_(user_connections)
        )
    )

    for model in _OWNED_AFTER_WEBHOOKS:
        await db.exec(delete(model).where(col(model.owner_user_id) == user_id))

    # Break category parent_id self-FK before removing user categories.
    await db.exec(
        update(FinanceCategory)
        .where(col(FinanceCategory.owner_user_id) == user_id)
        .values(parent_id=None)
    )
    await db.exec(
        delete(FinanceCategory).where(col(FinanceCategory.owner_user_id) == user_id)
    )
