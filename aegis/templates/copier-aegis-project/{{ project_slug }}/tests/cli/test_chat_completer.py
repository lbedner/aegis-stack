"""Tests for chat autocomplete."""

from io import StringIO
from unittest.mock import MagicMock

from prompt_toolkit.completion import Completion
from prompt_toolkit.document import Document
import pytest
from rich.console import Console

from app.cli.chat_completer import ChatCompleter
from app.cli.slash_commands import SlashCommandHandler
from app.cli.status_line import ChatSessionState


@pytest.fixture
def mock_command_handler() -> SlashCommandHandler:
    """SlashCommandHandler with mocks and pre-populated cache."""
    mock_ai_service = MagicMock()
    mock_ai_service.config.provider.value = "openai"
    mock_ai_service.config.model = "gpt-4o"
    mock_ai_service.config.temperature = 0.7
    mock_ai_service.config.max_tokens = 4096

    output = StringIO()
    mock_console = Console(file=output, force_terminal=False, width=80)

    session_state = ChatSessionState(provider="openai", model="gpt-4o")
    # See note in ``test_slash_commands.py``: RAG params moved out of
    # ``SlashCommandHandler.__init__`` — tests now mutate attributes
    # directly for RAG-state scenarios.
    handler = SlashCommandHandler(
        ai_service=mock_ai_service,
        session_state=session_state,
        console=mock_console,
    )
    handler._collection_cache = ["my-code", "docs", "tests"]
    handler._model_cache = ["gpt-4o", "gpt-4-turbo", "claude-sonnet-4"]
    return handler


@pytest.fixture
def completer(mock_command_handler: SlashCommandHandler) -> ChatCompleter:
    """ChatCompleter with mocked command handler."""
    return ChatCompleter(mock_command_handler)


def completions(completer: ChatCompleter, text: str) -> list[Completion]:
    """What is offered with ``text`` typed and the cursor after it."""
    doc = Document(text, cursor_position=len(text))
    return list(completer.get_completions(doc, None))


@pytest.mark.parametrize(
    ("typed", "offers"),
    [
        ("hello", []),
        ("", []),
        ("/he", ["help"]),
        ("/model ", ["gpt-4o", "gpt-4-turbo", "claude-sonnet-4"]),
        ("/model GPT", ["gpt-4o", "gpt-4-turbo"]),  # whatever its case
        ("/rag ", ["off", "my-code", "docs", "tests"]),
        ("/rag my", ["my-code"]),
        ("/rag o", ["off"]),
    ],
)
def test_what_is_typed_is_offered_its_ways_to_end(
    completer: ChatCompleter, typed: str, offers: list[str]
) -> None:
    assert [c.text for c in completions(completer, typed)] == offers


def test_a_slash_offers_every_command_with_what_it_does(
    completer: ChatCompleter,
) -> None:
    offered = {c.text: c.display_meta_text for c in completions(completer, "/")}
    assert {"help", "model"} <= set(offered)
    assert "command" in offered["help"].lower()


def test_rag_off_says_what_it_does(completer: ChatCompleter) -> None:
    (off, *_) = completions(completer, "/rag ")
    assert "Disable RAG" in off.display_meta_text


def test_an_unknown_command_has_no_description(completer: ChatCompleter) -> None:
    assert completer._get_command_description("nonexistent") == ""
