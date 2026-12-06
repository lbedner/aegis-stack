"""``ai conversations`` lists them (#1835).

The asyncio.run -> await rewrite (#1821) left
``await list_conversations(...)[:limit]``, which slices the coroutine
before awaiting it, so the command died with a TypeError every time.
"""

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from tests._cli import invoke


def _conversation(id: str, title: str) -> SimpleNamespace:
    return SimpleNamespace(
        id=id,
        title=title,
        get_message_count=lambda: 2,
        updated_at=datetime(2026, 10, 25, 9, 30, tzinfo=UTC),
    )


def test_it_lists_up_to_the_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services.ai.service import AIService

    async def listed(self: Any, user_id: str) -> list[SimpleNamespace]:
        return [
            _conversation("a" * 32, "Water heater"),
            _conversation("b" * 32, "Taxes"),
        ]

    monkeypatch.setattr(AIService, "list_conversations", listed)

    result = invoke(["ai", "conversations", "--limit", "1"])

    assert result.exit_code == 0, result.output
    assert "Water heater" in result.output
    assert "Taxes" not in result.output


def test_an_interactive_chat_is_the_named_users(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``-u`` picks the conversation resumed, so the session's turns are
    that user's too: a turn under another name finds no conversation."""
    from app.cli.ai import chat
    from app.services.ai.service import AIService

    async def listed(self: Any, user_id: str) -> list[SimpleNamespace]:
        return [_conversation("a" * 32, "Water heater")]

    seen: list[tuple[str | None, str]] = []

    async def session(
        _: Any, conversation_id: str | None, user_id: str, *, stream: bool = True
    ) -> None:
        seen.append((conversation_id, user_id))

    monkeypatch.setattr(AIService, "list_conversations", listed)
    monkeypatch.setattr(chat, "_interactive_chat_session", session)

    result = invoke(["ai", "chat", "-u", "alice"])

    assert result.exit_code == 0, result.output
    assert seen == [("a" * 32, "alice")]


@pytest.mark.parametrize(
    ("stored_model", "expected_model"),
    [("selected-model", "selected-model"), (None, "dotenv-model")],
)
def test_chat_uses_the_saved_model(
    monkeypatch: pytest.MonkeyPatch,
    stored_model: str | None,
    expected_model: str,
) -> None:
    from app.cli.ai import chat
    from app.core.config import settings
    from app.services.ai import service

    active_model = pytest.importorskip("app.services.ai.domains.llm.active_model")
    selection = (
        SimpleNamespace(model_id=stored_model, provider=None) if stored_model else None
    )
    resolved = AsyncMock(return_value=selection)
    seen: list[str] = []

    def create_service(config: Any) -> SimpleNamespace:
        seen.append(config.AI_MODEL)
        return SimpleNamespace()

    monkeypatch.setattr(settings, "AI_MODEL", "dotenv-model")
    monkeypatch.setattr(active_model, "_env_defaults", None)
    monkeypatch.setattr(active_model, "resolve_override", resolved)
    monkeypatch.setattr(service, "AIService", create_service)
    monkeypatch.setattr(chat, "_send_message", AsyncMock())

    result = invoke(["ai", "chat", "--new", "model check"])

    assert result.exit_code == 0, result.output
    assert seen == [expected_model]


def test_interactive_chat_forwards_no_stream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``ai chat --no-stream`` reaches the interactive session with streaming off."""
    from app.cli.ai import chat
    from app.services.ai.service import AIService

    async def listed(self: Any, user_id: str) -> list[SimpleNamespace]:
        return []

    seen: list[bool] = []

    async def session(
        _: Any, conversation_id: str | None, user_id: str, *, stream: bool = True
    ) -> None:
        seen.append(stream)

    monkeypatch.setattr(AIService, "list_conversations", listed)
    monkeypatch.setattr(chat, "_interactive_chat_session", session)

    result = invoke(["ai", "chat", "--new", "--no-stream"])

    assert result.exit_code == 0, result.output
    assert seen == [False]


@pytest.mark.asyncio
async def test_cli_ai_service_syncs_model_onto_speaking_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``cli_ai_service(speaking_settings)`` applies the stored chat model without
    dropping the active voice profile's settings."""
    from app.cli.ai.shared import cli_ai_service
    from app.core.config import settings
    from app.services.ai import service

    active_model = pytest.importorskip("app.services.ai.domains.llm.active_model")
    selection = SimpleNamespace(model_id="selected-model", provider=None)
    resolved = AsyncMock(return_value=selection)
    seen: list[tuple[str, str]] = []

    def create_service(config: Any) -> SimpleNamespace:
        seen.append((config.AI_MODEL, config.TTS_PROVIDER))
        return SimpleNamespace()

    voice_settings = settings.model_copy(
        update={"AI_MODEL": "dotenv-model", "TTS_PROVIDER": "local_server"}
    )
    monkeypatch.setattr(active_model, "_env_defaults", None)
    monkeypatch.setattr(active_model, "resolve_override", resolved)
    monkeypatch.setattr(service, "AIService", create_service)

    await cli_ai_service(voice_settings)

    assert seen == [("selected-model", "local_server")]
