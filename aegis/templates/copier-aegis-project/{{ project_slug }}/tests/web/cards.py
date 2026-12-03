"""A drawn card in the Overseer chat, for a card kind's tests: kept as the
app keeps one, and fetched as the thread fetches it."""

from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.components.backend.api.ai.service import ai_service
from app.components.web_frontend.overseer_ai_chat import OVERSEER
from app.core.db import get_async_session
from app.services.ai.models import AIProvider
from app.services.ai.models.chat_card import ChatCard
from tests.web.overseer import VIEWER

CARDS = f"{OVERSEER.path}/cards"


async def stored(kind: str, card: BaseModel) -> str:
    """``card`` kept in a conversation of the viewer's; its id."""
    conversation = await ai_service.conversation_manager.create_conversation(
        provider=AIProvider.OLLAMA,
        model="gpt-6-luna",
        user_id=VIEWER,
        surface=OVERSEER.surface,
    )
    await ai_service.conversation_manager.save_conversation(conversation)
    async with get_async_session() as session:
        row = ChatCard(
            conversation_id=conversation.id,
            kind=kind,
            payload=card.model_dump(mode="json"),
        )
        session.add(row)
        return row.id


def opened(client: TestClient, card_id: str) -> str:
    """The card opened larger."""
    client.headers["HX-Request"] = "true"
    return client.get(f"{CARDS}/{card_id}?size=large").text
