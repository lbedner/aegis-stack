"""The AI service's reads."""

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.ai.models.chat_card import ChatCard


async def cards_drawn(session: AsyncSession, conversation_id: str) -> list[ChatCard]:
    """The cards drawn in a conversation, newest first."""
    rows = await session.exec(
        select(ChatCard)
        .where(ChatCard.conversation_id == conversation_id)
        .order_by(col(ChatCard.created_at).desc())
    )
    return list(rows.all())
