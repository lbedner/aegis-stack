"""The words of a chain call: where a spoken answer's
sentences end, the caller's sounds of thinking, and the text a model's
stream adds."""

import re
from typing import Any

from pydantic_ai.messages import PartDeltaEvent, PartStartEvent, TextPart, TextPartDelta

# Where a sentence ends, as the chat's own voice splits a streamed answer.
ENDS = re.compile(r"(?<=[.!?])\s+|\n+")
# A turn of these alone is the caller thinking aloud: "Um" and "Hm." were
# each answered ("No rush, take your time") while they gathered the
# question (2026-11-22). Held, they lead the words that come next.
FILLERS = frozenset({"ah", "er", "erm", "hm", "hmm", "mm", "uh", "uhm", "um"})

# How an answer closes on an offer of more, which the length rule forbids
# (``answer_length``) and a local model made on most answers all the same.
_OFFER = re.compile(
    r"(?:do you )?want me to\b|would you like me to\b|shall i\b|let me know if\b"
    r"|anything else\b",
    re.IGNORECASE,
)
# The same hung on the end of what she said ("... - want me to sort them?"):
# after a dash, never a comma, whose question is the sentence's own ("Before
# I file it, shall I use July's?").
_HUNG_OFFER = re.compile(
    rf"\s+[\u2013\u2014-]+\s+(?:{_OFFER.pattern})[^?]*\?$", re.IGNORECASE
)


def without_offer(text: str) -> str:
    """``text`` without the offer it closes on ("Want me to dig in?"); one
    that is all it says is a question, and stays."""
    *said, last = ENDS.split(text.strip())
    if said and _OFFER.match(last):
        return " ".join(said)
    kept, hung = _HUNG_OFFER.subn("", last)
    return " ".join([*said, f"{kept}."]) if hung and kept else text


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
