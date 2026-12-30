"""One turn of ``ai chat`` (``app/cli/ai/streaming.py``): the conversation
the next turn goes on in, and what is printed of the answer, streamed or
whole. The AI service is a stand-in."""

import asyncio
from collections.abc import AsyncIterator, Callable
import signal
from types import SimpleNamespace
from typing import Any

import pytest

from app.cli.ai import streaming
from app.core.config import settings
from app.services.ai.models import (
    AIProvider,
    Conversation,
    ConversationMessage,
    MessageRole,
    StreamingMessage,
)

CONVERSATION = "conversation-1"


def chunk(content: str, **given: Any) -> StreamingMessage:
    values = {"is_final": False, "is_delta": True, "conversation_id": CONVERSATION}
    return StreamingMessage(
        content=content, message_id="m", metadata={}, **{**values, **given}
    )


def service(
    answer: Callable[[], AsyncIterator[StreamingMessage]] | None = None,
    provider: AIProvider = AIProvider.OPENAI,
) -> SimpleNamespace:
    """An AI service streaming ``answer``, or answering whole; ``asked`` is
    what each turn was given."""
    asked: list[dict[str, Any]] = []

    def stream_chat(**given: Any) -> AsyncIterator[StreamingMessage]:
        assert answer is not None
        asked.append(given)
        return answer()

    async def chat(**given: Any) -> ConversationMessage:
        asked.append(given)
        return ConversationMessage(
            id="m",
            role=MessageRole.ASSISTANT,
            content="Said whole.",
            metadata={"conversation_id": CONVERSATION},
        )

    async def get_conversation(conversation_id: str) -> Conversation:
        return Conversation(id=conversation_id, provider=provider, model="a-model")

    return SimpleNamespace(
        config=SimpleNamespace(provider=provider),
        asked=asked,
        stream_chat=stream_chat,
        chat=chat,
        get_conversation=get_conversation,
    )


async def turn(ai: SimpleNamespace, conversation_id: str | None = None) -> str | None:
    return await streaming._stream_chat_response(ai, "Hi", conversation_id, "test-user")


@pytest.mark.parametrize("asked_in", [None, CONVERSATION])
@pytest.mark.parametrize("answered_in", [None, CONVERSATION])
async def test_a_turn_hands_back_the_conversation_it_was_answered_in(
    asked_in: str | None, answered_in: str | None
) -> None:
    """So the next turn goes on in it; the turn itself is asked in the one
    it was given."""

    async def answer() -> AsyncIterator[StreamingMessage]:
        yield chunk("Hello.", is_final=True, conversation_id=answered_in)

    ai = service(answer)

    assert await turn(ai, asked_in) == answered_in
    assert ai.asked[0]["conversation_id"] == asked_in


async def test_the_whole_answer_at_the_end_is_not_printed_again(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The last chunk carries all of it, for a client that read no deltas."""

    async def answer() -> AsyncIterator[StreamingMessage]:
        yield chunk("All ")
        yield chunk("of it.")
        yield chunk("All of it.", is_final=True, is_delta=False)

    assert await turn(service(answer)) == CONVERSATION
    assert capsys.readouterr().out.count("All of it.") == 1


async def test_an_interrupted_turn_stops_and_hands_back_no_conversation(
    capsys: pytest.CaptureFixture[str],
) -> None:
    async def answer() -> AsyncIterator[StreamingMessage]:
        yield chunk("Started.\n")
        signal.raise_signal(signal.SIGINT)  # Ctrl-C
        yield chunk("Never said.\n", is_final=True)

    before = signal.getsignal(signal.SIGINT)

    assert await turn(service(answer)) is None
    printed = capsys.readouterr().out
    assert "Started." in printed and "Never said." not in printed
    assert signal.getsignal(signal.SIGINT) is before


async def test_an_answer_that_never_comes_times_out(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def answer() -> AsyncIterator[StreamingMessage]:
        await asyncio.Event().wait()
        yield chunk("Never said.")

    monkeypatch.setattr(settings, "AI_TIMEOUT_SECONDS", 0)

    async with asyncio.timeout(5):
        assert await turn(service(answer)) is None
    assert capsys.readouterr().out.strip()  # it says so


@pytest.mark.parametrize("verbose", [False, True])
async def test_a_provider_that_cannot_stream_is_answered_whole(
    capsys: pytest.CaptureFixture[str], verbose: bool
) -> None:
    ai = service(provider=AIProvider.PUBLIC)

    await streaming._send_message(
        ai, "Hi", CONVERSATION, "test-user", stream=True, verbose=verbose
    )

    (asked,) = ai.asked
    assert (asked["message"], asked["conversation_id"]) == ("Hi", CONVERSATION)
    printed = capsys.readouterr().out
    assert printed.count("Said whole.") == 1
    assert (CONVERSATION in printed) is verbose
