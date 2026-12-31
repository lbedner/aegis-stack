"""A drawn card in the Overseer chat, for a card kind's tests: kept as the
app keeps one, and fetched as the thread fetches it."""

from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel
import pytest

from app.components.backend.api.ai.service import ai_service
from app.components.web_frontend.overseer_ai_chat import OVERSEER
from app.services.ai.models import AIProvider
from tests.services.ai._cards import kept_card
from tests.web.conftest import HX
from tests.web.overseer import AI, VIEWER, sign_in, status_with


@pytest.fixture
def client(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """Overseer with an assistant. A test file takes it by name."""
    sign_in(app, monkeypatch, status_with(services=[AI]))
    return TestClient(app)


CARDS = f"{OVERSEER.path}/cards"
# A card of each kind, as the app keeps one.
PAYLOADS: dict[str, dict[str, Any]] = {
    "trend": {
        "title": "Groceries by month",
        "measure": "Spent",
        "rows": [
            {"date": "2026-08-01", "value": 61_250},
            {"date": "2026-09-01", "value": 58_900},
        ],
    },
    "bar": {
        "title": "Top payees, Sep 1 - Sep 25",
        "measure": "Spent",
        "rows": [
            {"label": "ShopRite", "value": 40_000},
            {"label": "Amazon", "value": 25_000},
            {"label": "Starbucks", "value": 10_000},
        ],
    },
    "compare": {
        "title": "Eating out",
        "measure": "Spent",
        "before_label": "August",
        "before": 40_000,
        "after_label": "September",
        "after": 30_000,
    },
    "pie": {
        "title": "Spending by category, Jul - Sep 2026",
        "measure": "Spent",
        "rows": [
            {"label": "Long Term Care", "value": 610_000},
            {"label": "Groceries", "value": 369_354},
        ],
    },
    "table": {
        "title": "State Farm by month",
        "columns": ["Month", "Charged", "Note"],
        "rows": [{"label": "Aug", "values": ["$18.00", "Paid late; letter sent"]}],
    },
}


async def stored(
    kind: str, card: BaseModel | dict[str, Any], *, user_id: str = VIEWER
) -> str:
    """``card`` kept in a conversation of the viewer's (or ``user_id``'s);
    its id."""
    conversation = await ai_service.conversation_manager.create_conversation(
        provider=AIProvider.OLLAMA,
        model="gpt-6-luna",
        user_id=user_id,
        surface=OVERSEER.surface,
    )
    await ai_service.conversation_manager.save_conversation(conversation)
    payload = card if isinstance(card, dict) else card.model_dump(mode="json")
    return await kept_card(conversation.id, kind, payload)


def inline(client: TestClient, card_id: str, size: str = "") -> str:
    """The card as the thread draws it."""
    return client.get(f"{CARDS}/{card_id}", params={"size": size}, headers=HX).text


def opened(client: TestClient, card_id: str) -> str:
    """The card opened larger."""
    return inline(client, card_id, size="large")
