"""``ai conversations`` lists them, and ``ai chat`` goes on in the right one,
as the right user, on the model in force."""

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from app.cli.ai import chat
from app.cli.ai.shared import cli_ai_service
from app.core.config import settings
from app.services.ai import service
from app.services.ai.service import AIService
from tests._cli import printed

HEATER, TAXES = "a" * 32, "b" * 32


@pytest.fixture
def conversations(monkeypatch: pytest.MonkeyPatch) -> None:
    async def listed(self: Any, user_id: str) -> list[SimpleNamespace]:
        return [
            SimpleNamespace(
                id=id,
                title=title,
                get_message_count=lambda: 2,
                updated_at=datetime(2026, 10, 25, 9, 30, tzinfo=UTC),
            )
            for id, title in ((HEATER, "Water heater"), (TAXES, "Taxes"))
        ]

    monkeypatch.setattr(AIService, "list_conversations", listed)


def test_it_lists_up_to_the_limit(conversations: None) -> None:
    said = printed("ai", "conversations", "--limit", "1")

    assert "Water heater" in said
    assert "Taxes" not in said


@pytest.mark.parametrize(
    ("args", "opened"),
    [
        # That user's last one: a turn under another name would not find it.
        (["-u", "alice"], (HEATER, "alice", True)),
        (["-u", "alice", "--new", "--no-stream"], (None, "alice", False)),
    ],
)
def test_an_interactive_chat_opens_as_it_was_asked_to(
    monkeypatch: pytest.MonkeyPatch,
    conversations: None,
    args: list[str],
    opened: tuple[str | None, str, bool],
) -> None:
    seen: list[tuple[str | None, str, bool]] = []

    async def session(
        _: Any, conversation_id: str | None, user_id: str, *, stream: bool = True
    ) -> None:
        seen.append((conversation_id, user_id, stream))

    monkeypatch.setattr(chat, "_interactive_chat_session", session)

    printed("ai", "chat", *args)

    assert seen == [opened]


@pytest.fixture
def configs(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """The settings each AI service is made with, ``.env``'s model being
    ``dotenv-model``; no model is called."""
    made: list[Any] = []

    def create_service(config: Any) -> SimpleNamespace:
        made.append(config)
        return SimpleNamespace()

    monkeypatch.setattr(settings, "AI_MODEL", "dotenv-model")
    monkeypatch.setattr(service, "AIService", create_service)
    monkeypatch.setattr(chat, "_send_message", AsyncMock())
    return made


def select(monkeypatch: pytest.MonkeyPatch, model: str | None) -> None:
    """``model`` as the one chosen in the app, or none chosen."""
    active_model = pytest.importorskip("app.services.ai.domains.llm.active_model")
    chosen = SimpleNamespace(model_id=model, provider=None) if model else None
    monkeypatch.setattr(
        active_model, "resolve_override", AsyncMock(return_value=chosen)
    )


@pytest.mark.parametrize(
    ("chosen", "used"),
    [("selected-model", "selected-model"), (None, "dotenv-model")],
)
def test_chat_uses_the_saved_model(
    monkeypatch: pytest.MonkeyPatch, configs: list[Any], chosen: str | None, used: str
) -> None:
    select(monkeypatch, chosen)

    printed("ai", "chat", "--new", "model check")

    assert [config.AI_MODEL for config in configs] == [used]


async def test_the_saved_model_leaves_a_voices_settings_as_they_are(
    monkeypatch: pytest.MonkeyPatch, configs: list[Any]
) -> None:
    select(monkeypatch, "selected-model")
    speaking = settings.model_copy(update={"TTS_PROVIDER": "local_server"})

    await cli_ai_service(speaking)

    assert [(c.AI_MODEL, c.TTS_PROVIDER) for c in configs] == [
        ("selected-model", "local_server")
    ]
