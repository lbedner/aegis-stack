"""The words of a chain call: where a spoken answer's
sentences end, the caller's sounds of thinking, and the text a model's
stream adds."""

from dataclasses import replace
import re
from typing import Any

from pydantic_ai.messages import (
    ModelResponse,
    PartDeltaEvent,
    PartStartEvent,
    TextPart,
    TextPartDelta,
    ToolCallPart,
)

# Where a sentence ends, as the chat's own voice splits a streamed answer.
ENDS = re.compile(r"(?<=[.!?])\s+|\n+")
# A turn of these alone is the caller thinking aloud: "Um" and "Hm." were
# each answered ("No rush, take your time") while they gathered the
# question (2026-11-22). Held, they lead the words that come next.
FILLERS = frozenset({"ah", "er", "erm", "hm", "hmm", "mm", "uh", "uhm", "um"})


def filler(words: str) -> bool:
    """Only sounds of thinking ("Um", "Hm."), no words (``FILLERS``)."""
    return set(re.findall(r"[a-z]+", words.lower())) <= FILLERS


def text_of(event: Any) -> str:
    """The answer's words an event of the stream adds, if any."""
    if isinstance(event, PartStartEvent) and isinstance(event.part, TextPart):
        return event.part.content
    if isinstance(event, PartDeltaEvent) and isinstance(event.delta, TextPartDelta):
        return event.delta.content_delta
    return ""


def without(response: ModelResponse, tool_name: str) -> ModelResponse:
    """``response`` with any call to ``tool_name`` dropped, so it is neither
    handed to the session nor kept in the history the model reads back."""
    kept = [
        part
        for part in response.parts
        if not (isinstance(part, ToolCallPart) and part.tool_name == tool_name)
    ]
    if len(kept) == len(response.parts):
        return response
    return replace(response, parts=kept)
