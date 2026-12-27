"""Tests for AI chat rendering utilities."""

from collections.abc import Callable, Iterable
from io import StringIO
import re
from typing import Any

import pytest
from rich.console import Console

from app.cli.ai_rendering import (
    StreamingMarkdownRenderer,
    _clean_ai_content,
    render_ai_header,
    render_conversation_metadata,
    render_error_message,
    render_markdown_response,
    render_thinking_spinner,
)


def _written(render: Callable[..., Any], *args: Any, **options: Any) -> str:
    """What ``render`` writes to a terminal, its styling included."""
    output = StringIO()
    render(Console(file=output, force_terminal=True, width=80), *args, **options)
    return output.getvalue()


def _plain(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


@pytest.mark.parametrize("inline", [True, False])
def test_the_header_names_who_answers(inline: bool) -> None:
    """On the answer's own line, or on one before it."""
    header = _written(render_ai_header, inline=inline)

    assert "Illiana" in header and "\x1b[" in header
    assert "Response:" not in header
    assert header.endswith("\n") is not inline


@pytest.mark.parametrize("content", ["", "   \n\t  "])
def test_an_empty_answer_is_said_to_be_one(content: str) -> None:
    assert "No response content" in _written(render_markdown_response, content)


# What is sent, and what of it is read once drawn.
ANSWERS = [
    ("Hello world\n", ["Hello world"]),
    ("# Level 1\n## Level 2\n### Level 3\n", ["Level 1", "Level 2", "Level 3"]),
    ("- First bullet\n- Second bullet\n", ["First bullet", "Second bullet"]),
    ("**Bold text**\n\n`inline code`\n", ["Bold text", "inline code"]),
    (
        "```python\ndef hello():\n    return 'world'\n```\n",
        ["def hello():", "return 'world'"],
    ),
    (
        "# Main Header\n\nSome text here.\n\n- First item\n\n```python\nprint('hi')\n```\n",
        ["Main Header", "Some text here.", "First item", "print('hi')"],
    ),
    # No space to break at, and longer than the line.
    (f"https://example.com/{'long/' * 20}\n", ["example.com"]),
]


@pytest.mark.parametrize(("content", "read"), ANSWERS)
def test_a_whole_answer_is_drawn(content: str, read: list[str]) -> None:
    drawn = _plain(_written(render_markdown_response, content))

    assert [text for text in read if text not in drawn] == []


def _streamed(tokens: Iterable[str]) -> str:
    def stream(console: Console) -> None:
        renderer = StreamingMarkdownRenderer(console)
        for token in tokens:
            renderer.add_delta(token)
        renderer.finalize()

    return _plain(_written(stream))


@pytest.mark.parametrize("size", [1, 3, 1000])
@pytest.mark.parametrize(("content", "read"), ANSWERS)
def test_a_streamed_answer_is_drawn_however_it_is_cut(
    content: str, read: list[str], size: int
) -> None:
    """A letter at a time, within words and fences (LangChain), or whole
    lines: the same is drawn."""
    tokens = [content[at : at + size] for at in range(0, len(content), size)]

    drawn = _streamed(tokens)

    assert [text for text in read if text not in drawn] == []
    assert drawn == _streamed(content.splitlines(keepends=True))


def test_a_line_is_drawn_once_it_ends() -> None:
    output = StringIO()
    renderer = StreamingMarkdownRenderer(Console(file=output, width=80))

    renderer.add_delta("This is a partial")
    before = output.getvalue()
    renderer.add_delta(" line\n")

    assert before == ""
    assert "This is a partial line" in _plain(output.getvalue())


def test_what_is_left_open_is_drawn_at_the_end() -> None:
    assert "no newline" in _streamed(["no newline"])
    assert "print('hi')" in _streamed(["```python\n", "print('hi')\n"])


@pytest.mark.parametrize(
    ("known", "read"),
    [
        ({}, ["Conversation: conv-123"]),
        ({"message_count": 10}, ["Conversation: conv-123", "Messages: 10"]),
        (
            {"message_count": 5, "response_time": 1234.56789},
            ["Conversation: conv-123", "Messages: 5", "Response time: 1234.6ms"],
        ),
    ],
)
def test_a_conversation_is_summed_up_in_what_is_known(
    known: dict[str, Any], read: list[str]
) -> None:
    drawn = _plain(_written(render_conversation_metadata, "conv-123", **known))

    assert drawn.split("\n") == ["", *read, ""]


@pytest.mark.parametrize(
    ("said", "read"),
    [
        (["Connection failed"], "Error: Connection failed\n"),
        (
            ["API key invalid", "Check your .env file"],
            "Error: API key invalid\nTip: Check your .env file\n",
        ),
    ],
)
def test_an_error_is_said_with_its_tip_where_there_is_one(
    said: list[str], read: str
) -> None:
    assert _plain(_written(render_error_message, *said)) == read


def test_the_spinner_says_it_is_thinking() -> None:
    spinner, live = render_thinking_spinner(Console(file=StringIO(), width=80))

    live.start()
    live.stop()

    # Gone in a moment, so dim.
    assert (str(spinner.text), spinner.style) == ("Thinking...", "dim")


@pytest.mark.parametrize(
    ("content", "cleaned"),
    [
        ("\n\n  \nLine 1\n\n\n\nLine 2\n\n  ", "Line 1\n\nLine 2"),
        ("Line 1\n\nLine 2\n\nLine 3", "Line 1\n\nLine 2\n\nLine 3"),
        ("Line 1   \nLine 2\t\n  Line 3     ", "Line 1\nLine 2\n  Line 3"),
    ],
)
def test_empty_lines_and_trailing_space_are_tidied(content: str, cleaned: str) -> None:
    """At most one empty line between two, none around them; how far a line
    is set in is kept."""
    assert _clean_ai_content(content) == cleaned
