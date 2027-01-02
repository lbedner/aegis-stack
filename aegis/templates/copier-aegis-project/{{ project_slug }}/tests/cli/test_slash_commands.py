"""Tests for slash command handler."""

from io import StringIO
import sys
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from rich.console import Console

from app.cli.slash_commands import CommandResult, SlashCommandHandler
from app.cli.status_line import ChatSessionState


@pytest.fixture
def mock_ai_service() -> MagicMock:
    """Mock AIService for slash command handler."""
    service = MagicMock()
    service.config.provider.value = "openai"
    service.config.model = "gpt-4o"
    service.config.temperature = 0.7
    service.config.max_tokens = 4096
    return service


@pytest.fixture
def output() -> StringIO:
    """What the command prints."""
    return StringIO()


@pytest.fixture
def command_handler(
    mock_ai_service: MagicMock, output: StringIO
) -> SlashCommandHandler:
    """SlashCommandHandler with mocks and pre-populated cache."""
    handler = SlashCommandHandler(
        ai_service=mock_ai_service,
        session_state=ChatSessionState(provider="openai", model="gpt-4o"),
        console=Console(file=output, force_terminal=False, width=80),
    )
    handler._collection_cache = ["my-code", "docs", "tests"]
    handler._model_cache = ["gpt-4o", "gpt-4-turbo", "claude-sonnet-4"]
    return handler


@pytest.mark.parametrize(
    ("text", "command", "args"),
    [
        ("/help", "help", []),
        ("/HELP", "help", []),
        ("  /help", "help", []),
        ("\t/model", "model", []),
        ("/Model GPT-4o", "model", ["GPT-4o"]),
        ("hello world", None, []),
        ("help", None, []),
    ],
)
def test_a_line_that_starts_with_a_slash_is_a_command(
    command_handler: SlashCommandHandler,
    text: str,
    command: str | None,
    args: list[str],
) -> None:
    """Space before it is let go, the command is lowercased, and what it is
    given is left as typed."""
    assert command_handler.is_slash_command(text) is (command is not None)
    assert command_handler.parse_input(text) == (command, args)


def test_the_names_offered_are_every_command_in_order(
    command_handler: SlashCommandHandler,
) -> None:
    names = command_handler.get_command_names()

    assert names == sorted(names)
    assert set(names) >= {"help", "clear", "new", "model", "status", "exit"}


def test_models_and_collections_are_offered_as_loaded(
    command_handler: SlashCommandHandler,
) -> None:
    assert command_handler.get_model_completions() == [
        "gpt-4o",
        "gpt-4-turbo",
        "claude-sonnet-4",
    ]
    assert command_handler.get_collection_completions() == ["my-code", "docs", "tests"]


async def test_a_model_is_offered_where_its_provider_has_a_key(
    command_handler: SlashCommandHandler,
    output: StringIO,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    llm_service = pytest.importorskip(
        "app.services.ai.domains.llm.llm_service", reason="no catalog"
    )
    from app.services.ai.domains.llm import provider_management

    async def listed(vendor: str, **_: Any) -> list[SimpleNamespace]:
        return [SimpleNamespace(model_id=f"{vendor}-model")]

    keys = {"openai": "sk", "groq": "gsk"}
    local = AsyncMock(return_value=[SimpleNamespace(model_id="local-model")])
    engine = SimpleNamespace(fetch_models=local)
    # The engine is a part a stack may not have.
    inference = SimpleNamespace(get_inference_engine=lambda: engine)
    monkeypatch.setitem(sys.modules, "app.components.inference", inference)
    monkeypatch.setattr(llm_service, "list_models", listed)
    monkeypatch.setattr(provider_management, "get_existing_api_key", keys.get)
    monkeypatch.setattr(
        provider_management,
        "check_provider_dependency_installed",
        lambda provider: provider != "groq",
    )

    await command_handler.load_model_cache()
    offered = command_handler.get_model_completions()
    keys.clear()
    local.side_effect = ConnectionError("not running")
    await command_handler.load_model_cache()

    assert offered == ["local-model", "OpenAI-model"]
    assert "No models available" in output.getvalue()


async def _run(handler: SlashCommandHandler, text: str) -> CommandResult:
    result = await handler.execute(text)
    assert result is not None, "not taken as a command"
    return result


async def test_new_leaves_the_conversation(
    command_handler: SlashCommandHandler,
) -> None:
    command_handler.current_conversation_id = "existing-123"

    result = await _run(command_handler, "/new")

    assert (result.success, result.new_conversation_id) == (True, "new")
    assert command_handler.current_conversation_id is None


async def test_help_shows_every_command(
    command_handler: SlashCommandHandler, output: StringIO
) -> None:
    result = await _run(command_handler, "/help")

    shown = output.getvalue()
    assert result.success is True
    assert [n for n in command_handler.commands if f"/{n}" not in shown] == []


@pytest.mark.parametrize(
    ("text", "says"),
    [
        ("/model", ["openai", "gpt-4o"]),
        ("/status", ["openai", "gpt-4o", "0.7", "4096"]),
    ],
)
async def test_what_is_in_use_is_shown(
    command_handler: SlashCommandHandler, output: StringIO, text: str, says: list[str]
) -> None:
    result = await _run(command_handler, text)

    assert (result.success, result.update_model) == (True, None)
    assert [word for word in says if word not in output.getvalue()] == []


async def test_clear_clears_the_screen_and_nothing_else(
    command_handler: SlashCommandHandler, monkeypatch: pytest.MonkeyPatch
) -> None:
    ran: list[str] = []
    monkeypatch.setattr("app.cli.slash_commands.os.system", ran.append)

    assert await _run(command_handler, "/clear") == CommandResult(success=True)
    assert ran in (["clear"], ["cls"])


async def test_exit_ends_the_chat(command_handler: SlashCommandHandler) -> None:
    result = await _run(command_handler, "/exit")

    assert (result.success, result.should_exit) == (True, True)


async def test_an_unknown_command_is_refused_by_name(
    command_handler: SlashCommandHandler,
) -> None:
    result = await _run(command_handler, "/unknown")

    assert result.success is False
    assert "/unknown" in (result.message or "")


class TestRag:
    """``/rag``, where the project looks documents up (``ai[rag]``)."""

    @pytest.fixture
    def handler(self, command_handler: SlashCommandHandler) -> SlashCommandHandler:
        pytest.importorskip("app.services.rag", reason="no documents to look up")
        return command_handler

    @pytest.mark.parametrize(
        ("text", "enabled", "collection"),
        [
            ("/rag", None, None),
            ("/rag off", False, None),
            ("/rag my-code", True, "my-code"),
        ],
    )
    async def test_it_is_shown_turned_off_or_pointed_at_a_collection(
        self,
        handler: SlashCommandHandler,
        text: str,
        enabled: bool | None,
        collection: str | None,
    ) -> None:
        result = await _run(handler, text)

        assert result.success is True
        assert (result.update_rag, result.update_rag_collection) == (
            enabled,
            collection,
        )

    async def test_a_collection_there_is_none_of_is_refused(
        self, handler: SlashCommandHandler
    ) -> None:
        result = await _run(handler, "/rag nonexistent")

        assert (result.success, result.update_rag) == (False, None)
        assert "nonexistent" in (result.message or "")


async def test_model_refused_for_an_unkeyed_provider_stays_refused(
    command_handler: SlashCommandHandler, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A catalog model whose provider has no key is not forced through, and
    the command says why instead of claiming a switch."""
    llm_service = pytest.importorskip(
        "app.services.ai.domains.llm.llm_service", reason="no catalog"
    )

    calls: list[bool] = []

    async def refuse(model_id: str, force: bool = False) -> llm_service.SetModelResult:
        calls.append(force)
        return llm_service.SetModelResult(
            success=False,
            model_id=model_id,
            vendor="openai",
            provider_updated=False,
            message="OpenAI has no API key. Set OPENAI_API_KEY in .env first.",
        )

    monkeypatch.setattr(llm_service, "set_active_model", refuse)
    result = await command_handler._cmd_model(["gpt-6-luna"])
    assert calls == [False]
    assert result.success is False
    assert "OPENAI_API_KEY" in (result.message or "")


@pytest.mark.parametrize(
    ("vendor", "known", "provider"),
    [
        ("Anthropic", True, "anthropic"),
        ("OpenAI", False, None),  # the one in use already
    ],
)
async def test_a_model_is_switched_to_with_its_provider(
    command_handler: SlashCommandHandler,
    monkeypatch: pytest.MonkeyPatch,
    vendor: str,
    known: bool,
    provider: str | None,
) -> None:
    llm_service = pytest.importorskip(
        "app.services.ai.domains.llm.llm_service", reason="no catalog"
    )

    async def switch(model_id: str, force: bool = False) -> llm_service.SetModelResult:
        return llm_service.SetModelResult(
            success=True,
            model_id=model_id,
            vendor=vendor,
            provider_updated=known,
            message="",
        )

    monkeypatch.setattr(llm_service, "set_active_model", switch)
    monkeypatch.setattr("dotenv.load_dotenv", lambda **_: True)

    result = await _run(command_handler, "/model Some-Model")

    assert (result.success, result.update_model) == (True, "Some-Model")
    assert result.update_provider == provider
    assert "Some-Model" in (result.message or "")


async def test_a_model_named_with_its_provider_is_switched_to_without_it(
    command_handler: SlashCommandHandler, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``/model provider/model`` is checked, not forced, and the chat goes on
    with the model's own name."""
    llm_service = pytest.importorskip(
        "app.services.ai.domains.llm.llm_service", reason="no catalog"
    )
    asked: list[tuple[str, bool]] = []

    async def switch(model_id: str, force: bool = False) -> llm_service.SetModelResult:
        asked.append((model_id, force))
        return llm_service.SetModelResult(
            success=True,
            model_id="claude-made-up",
            vendor="anthropic",
            provider_updated=True,
            message="",
        )

    monkeypatch.setattr(llm_service, "set_active_model", switch)
    monkeypatch.setattr("dotenv.load_dotenv", lambda **_: True)

    result = await _run(command_handler, "/model anthropic/claude-made-up")

    assert asked == [("anthropic/claude-made-up", False)]
    assert (result.update_provider, result.update_model) == (
        "anthropic",
        "claude-made-up",
    )


async def test_a_model_found_nowhere_is_refused_not_forced(
    command_handler: SlashCommandHandler, monkeypatch: pytest.MonkeyPatch
) -> None:
    llm_service = pytest.importorskip(
        "app.services.ai.domains.llm.llm_service", reason="no catalog"
    )
    forced: list[bool] = []

    async def refuse(model_id: str, force: bool = False) -> llm_service.SetModelResult:
        forced.append(force)
        return llm_service.SetModelResult(
            success=force,
            model_id=model_id,
            vendor=None,
            provider_updated=False,
            message="not found in catalog",
        )

    monkeypatch.setattr(llm_service, "set_active_model", refuse)

    result = await _run(command_handler, "/model made-up")

    assert forced == [False]
    assert (result.success, result.update_model) == (False, None)
    assert "not found in catalog" in (result.message or "")
