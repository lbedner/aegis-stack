"""Reads for transfer pairs owned by the ledger domain."""

from __future__ import annotations

from collections.abc import Sequence

from sqlmodel import or_, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.finance.models import FinanceTransfer


async def transfers_touching_transactions(
    db: AsyncSession,
    transaction_ids: Sequence[int],
    *,
    include_rejected: bool = False,
) -> list[FinanceTransfer]:
    """Transfers naming any of ``transaction_ids`` on either leg."""
    ids = sorted(set(transaction_ids))
    if not ids:
        return []
    filters = [
        or_(
            FinanceTransfer.from_transaction_id.in_(ids),
            FinanceTransfer.to_transaction_id.in_(ids),
        )
    ]
    if not include_rejected:
        filters.append(FinanceTransfer.status != "rejected")
    return list((await db.exec(select(FinanceTransfer).where(*filters))).all())


async def transfers_touching_accounts(
    db: AsyncSession, account_ids: Sequence[int]
) -> list[FinanceTransfer]:
    """Transfers touching any of ``account_ids`` on either side."""
    ids = sorted(set(account_ids))
    if not ids:
        return []
    return list(
        (
            await db.exec(
                select(FinanceTransfer).where(
                    or_(
                        FinanceTransfer.from_account_id.in_(ids),
                        FinanceTransfer.to_account_id.in_(ids),
                    )
                )
            )
        ).all()
    )
