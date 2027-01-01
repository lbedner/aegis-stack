"""A drawn card, kept as the app keeps one, and the stacks a stack card asks."""

from typing import Any

from app.core.db import get_async_session
from app.services.ai.domains.chat.stack_card import StackAsk
from app.services.ai.models.chat_card import ChatCard

ASK = StackAsk(title="A booking site", services="auth[org],ai[anthropic,rag]")
# Auth needs a database.
REFUSED = StackAsk(title="No", components="redis", services="auth")


async def kept_card(conversation_id: str, kind: str, payload: dict[str, Any]) -> str:
    """A card ``kind`` drew in the conversation: its id."""
    async with get_async_session() as session:
        card = ChatCard(conversation_id=conversation_id, kind=kind, payload=payload)
        session.add(card)
    return card.id
