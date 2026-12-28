"""The terminal chat: its loop, and its banner's health line: the app's whole
health (``live_status``), or "not available" when only the CLI's own process
can be seen."""

from datetime import UTC, datetime
from io import StringIO
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from rich.console import Console

from app.cli.ai import session
import app.services.ai.service as ai_service
from app.services.system import live_status
from app.services.system.models import SystemStatus


def _printed(monkeypatch: pytest.MonkeyPatch, note: str | None) -> StringIO:
    async def status() -> tuple[SystemStatus, str | None]:
        now = datetime.now(UTC)
        return SystemStatus(components={}, overall_healthy=True, timestamp=now), note

    out = StringIO()
    monkeypatch.setattr(live_status, "live_status", status)
    monkeypatch.setattr(session, "console", Console(file=out, width=200))
    return out


async def test_the_banner_shows_the_apps_health(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    out = _printed(monkeypatch, None)

    await session._print_health()

    assert "%" in out.getvalue()


async def test_a_partial_walk_is_not_shown_as_the_apps_health(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    out = _printed(monkeypatch, live_status.PARTIAL)

    await session._print_health()

    assert "%" not in out.getvalue()


@pytest.mark.parametrize("leaving", ["/exit", "bye", EOFError()])
async def test_a_chat_goes_on_until_it_is_left(
    monkeypatch: pytest.MonkeyPatch, leaving: str | Exception
) -> None:
    """One conversation from its first answer on, until /new starts another;
    a blank line asks nothing."""
    typed = AsyncMock(side_effect=["hi", " ", "and?", "/new", "hi", leaving])
    monkeypatch.setattr(
        session, "PromptSession", lambda **_: SimpleNamespace(prompt_async=typed)
    )
    _printed(monkeypatch, None)
    monkeypatch.setattr(session.asyncio, "sleep", AsyncMock())
    # What it is opened with: an agent, or LangChain's model.
    opens = "get_agent" if hasattr(ai_service, "get_agent") else "model_for"
    monkeypatch.setattr(ai_service, opens, AsyncMock())
    monkeypatch.setattr(
        "app.cli.slash_commands.SlashCommandHandler.load_model_cache", AsyncMock()
    )
    asked: list[tuple[str, str | None]] = []

    async def answer(
        service: Any, message: str, conversation_id: str | None, *_: Any, **__: Any
    ) -> str:
        asked.append((message, conversation_id))
        return conversation_id or f"c{len(asked)}"

    monkeypatch.setattr(session, "_use_streaming", lambda *_, **__: True)
    monkeypatch.setattr(session, "_stream_chat_response", answer)
    service = SimpleNamespace(config=session.get_ai_config(session.settings))

    await session._interactive_chat_session(service)

    assert asked == [("hi", None), ("and?", "c1"), ("hi", None)]
