"""Tests for CLI status line component."""

from typing import Any

from prompt_toolkit.formatted_text import HTML
import pytest

from app.cli.status_line import ChatSessionState, create_toolbar_callback


class TestChatSessionState:
    def test_a_new_session_has_spent_nothing_and_looks_nothing_up(self) -> None:
        state = ChatSessionState()

        assert (state.provider, state.model, state.version) == ("", "", "")
        assert (state.rag_enabled, state.rag_collection) == (False, None)
        assert (state.cumulative_tokens, state.cumulative_cost) == (0, 0.0)

    def test_tokens_and_cost_add_up_over_a_session(self) -> None:
        state = ChatSessionState()

        for sent, received, cost in [(100, 50, 0.001), (200, 100, 0.0025), (0, 0, 0.0)]:
            state.add_tokens(sent, received)
            state.add_cost(cost)

        assert (state.cumulative_tokens, state.cumulative_cost) == (450, 0.0035)


FULL: dict[str, Any] = {
    "provider": "google",
    "model": "gemini-3-flash",
    "rag_enabled": True,
    "rag_collection": "my-codebase",
    "cumulative_tokens": 12345,
    "cumulative_cost": 0.12345,
    "version": "1.2.3",
}


def _wide(monkeypatch: pytest.MonkeyPatch, columns: int) -> None:
    monkeypatch.setenv("COLUMNS", str(columns))


@pytest.mark.parametrize(
    ("columns", "changed", "shown", "left_out"),
    [
        (
            80,
            {},
            [
                "google/gemini-3-flash",
                "RAG: ON (my-codebase)",
                "12,345 tokens",
                "$0.1235",
                "v1.2.3",
            ],
            [],
        ),
        (80, {"provider": ""}, ["not connected"], ["gemini-3-flash"]),
        (80, {"rag_collection": None}, ["RAG: ON"], ["(", "RAG: OFF"]),
        (80, {"rag_enabled": False}, ["RAG: OFF"], ["my-codebase"]),
        (70, {}, ["google/gemini-3-flash", "RAG: ON", "12,345 tokens"], ["v1.2.3"]),
        (
            50,
            {},
            ["gemini-3-flash", "12,345 tokens", "$0.1235"],
            ["google/", "RAG", "v1.2.3"],
        ),
    ],
)
def test_the_line_says_what_fits(
    monkeypatch: pytest.MonkeyPatch,
    columns: int,
    changed: dict[str, Any],
    shown: list[str],
    left_out: list[str],
) -> None:
    _wide(monkeypatch, columns)

    line = ChatSessionState(**FULL | changed).format_status_line()

    assert isinstance(line, HTML)
    assert [text for text in shown if text not in line.value] == []
    assert [text for text in left_out if text in line.value] == []
    assert "─" * columns in line.value


def test_the_toolbar_follows_the_session() -> None:
    state = ChatSessionState(provider="anthropic", model="claude", version="0.4.1")
    toolbar = create_toolbar_callback(state)
    before = toolbar().value

    state.add_tokens(100, 50)

    assert " 0 tokens" in before
    assert "150 tokens" in toolbar().value
