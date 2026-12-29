"""How finance answers when a user is deleted (``app.services.auth``)."""

from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.finance.service import connections
from app.services.finance.service import forget_user as _forget_user


async def forget_user(db: AsyncSession, user_id: int) -> list[connections.Revoke]:
    """Drop every finance row owned by ``user_id``; what comes back closes
    their banks at the provider, once that is committed."""
    revokes = await connections.revokes_for_owner(db, user_id)
    await _forget_user(db, user_id)
    return revokes
