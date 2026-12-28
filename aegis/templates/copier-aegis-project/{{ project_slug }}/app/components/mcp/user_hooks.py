"""How MCP answers when a user is deleted (``app.services.auth``)."""

from sqlmodel.ext.asyncio.session import AsyncSession

from app.components.mcp import tokens


async def forget_user(db: AsyncSession, user_id: int) -> None:
    """Drop every MCP token held by ``user_id``."""
    await tokens.forget_user(db, user_id)
