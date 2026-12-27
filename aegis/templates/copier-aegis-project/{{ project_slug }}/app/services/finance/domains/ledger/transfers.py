"""Transfer lifecycle: undoing pairings when a leg is deleted or replaced."""

from __future__ import annotations

from collections.abc import Sequence

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.time import utcnow
from app.services.finance.domains.ledger import queries
from app.services.finance.models import FinanceTransfer


async def release_transfers(
    db: AsyncSession,
    *,
    transaction_ids: Sequence[int] | None = None,
    account_ids: Sequence[int] | None = None,
    replacements: dict[int, int] | None = None,
    include_rejected: bool = False,
) -> int:
    """Undo transfers touching the given transactions or accounts.

    Unflags every paired leg (``is_transfer``, ``excluded_from_reports``,
    ``transfer_group_id``, ``transfer_pair_transaction_id``), flushes to clear
    the circular FK, and deletes the ``finance_transfer`` rows so surviving
    legs return to reports and can be paired again.

    Rejected pairings are left alone unless ``include_rejected`` is set (demo
    hard-delete). When ``replacements`` maps a tombstoned pending leg id to
    its posted successor, any rejected transfer naming that pending leg is
    repointed to the posted id so the rejected pairing is not suggested again.
    """
    transfers: list[FinanceTransfer] = []
    seen_ids: set[int] = set()
    if transaction_ids:
        for transfer in await queries.transfers_touching_transactions(
            db,
            transaction_ids,
            include_rejected=include_rejected or bool(replacements),
        ):
            if transfer.id is not None and transfer.id not in seen_ids:
                seen_ids.add(transfer.id)
                transfers.append(transfer)
    if account_ids:
        for transfer in await queries.transfers_touching_accounts(db, account_ids):
            if not include_rejected and transfer.status == "rejected":
                continue
            if transfer.id is not None and transfer.id not in seen_ids:
                seen_ids.add(transfer.id)
                transfers.append(transfer)
    if not transfers:
        return 0

    to_delete: list[FinanceTransfer] = []
    rejected_to_repoint: list[FinanceTransfer] = []
    for transfer in transfers:
        if transfer.status == "rejected" and not include_rejected:
            if replacements:
                rejected_to_repoint.append(transfer)
            continue
        to_delete.append(transfer)

    repointed = False
    if rejected_to_repoint and replacements:
        # Guard partial-unique indexes on from/to legs before repointing.
        existing_for_targets = await queries.transfers_touching_transactions(
            db, list(replacements.values()), include_rejected=True
        )
        claimed_from = {
            t.from_transaction_id
            for t in existing_for_targets
            if t.from_transaction_id is not None
        }
        claimed_to = {
            t.to_transaction_id
            for t in existing_for_targets
            if t.to_transaction_id is not None
        }
        for transfer in rejected_to_repoint:
            new_from = (
                replacements.get(transfer.from_transaction_id)
                if transfer.from_transaction_id is not None
                else None
            )
            new_to = (
                replacements.get(transfer.to_transaction_id)
                if transfer.to_transaction_id is not None
                else None
            )
            target_from = (
                new_from
                if new_from is not None and new_from not in claimed_from
                else transfer.from_transaction_id
            )
            target_to = (
                new_to
                if new_to is not None and new_to not in claimed_to
                else transfer.to_transaction_id
            )
            if target_from is not None and target_from == target_to:
                continue
            changed = False
            if target_from != transfer.from_transaction_id:
                transfer.from_transaction_id = target_from
                if target_from is not None:
                    claimed_from.add(target_from)
                changed = True
            if target_to != transfer.to_transaction_id:
                transfer.to_transaction_id = target_to
                if target_to is not None:
                    claimed_to.add(target_to)
                changed = True
            if changed:
                db.add(transfer)
                repointed = True

    if to_delete:
        leg_ids = sorted(
            {
                leg_id
                for transfer in to_delete
                for leg_id in (
                    transfer.from_transaction_id,
                    transfer.to_transaction_id,
                )
                if leg_id is not None
            }
        )
        if leg_ids:
            now = utcnow()
            legs = await queries.transactions_by_ids(db, leg_ids)
            for leg in legs.values():
                leg.is_transfer = False
                leg.excluded_from_reports = False
                leg.transfer_group_id = None
                leg.transfer_pair_transaction_id = None
                leg.updated_at = now
                db.add(leg)
            await db.flush()
        for transfer in to_delete:
            await db.delete(transfer)
        await db.flush()
    elif repointed:
        await db.flush()
    return len(to_delete)
