"""Reads for subjects: whose money an account holds."""

from __future__ import annotations

from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.finance.models import FinanceSubject
from app.services.shared.queries import live


async def subjects_for_owner(
    db: AsyncSession, *, owner_user_id: int | None = None
) -> list[FinanceSubject]:
    query = live(FinanceSubject, owner_user_id).order_by(FinanceSubject.name)
    return list((await db.exec(query)).all())


async def subject_by_id(
    db: AsyncSession, subject_id: int, *, owner_user_id: int | None = None
) -> FinanceSubject | None:
    query = live(FinanceSubject, owner_user_id).where(FinanceSubject.id == subject_id)
    return (await db.exec(query)).first()
