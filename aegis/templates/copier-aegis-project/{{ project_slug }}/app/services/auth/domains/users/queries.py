"""Reads over user accounts that count rather than list."""

from typing import Any

from sqlalchemy import func
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.visitor import GUEST_EMAIL
from app.models.user import User
from app.services.shared.queries import live_filters


def people(*, with_deleted: bool = False) -> list[Any]:
    """Clauses keeping the users who are someone, not deleted: not row 0, the
    finance owner placeholder."""
    return [User.id != 0, *live_filters(User, None, with_deleted=with_deleted)]


async def member_count(db: AsyncSession) -> int:
    """Who has signed up, those since deleted among them: not the shared
    guest."""
    result = await db.exec(
        select(func.count())
        .select_from(User)
        .where(User.email != GUEST_EMAIL, *people(with_deleted=True))
    )
    return result.one()
