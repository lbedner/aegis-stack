"""What the assistant is cued to say on a live call (``chat_live``): how
it opens, into the quiet, about a picture shown, and at the time limit.
Cues, not scripts, so the words vary; the server's own, so the page never
puts words in its mouth. Their text is rows (``lines``)."""

from typing import Any

from pydantic_ai.messages import SystemPromptPart

from app.components.web_frontend.chat_surface import ChatSurface, builds
from app.services.ai.service import line, realtime_calls

# Into the quiet: no provider ends a call on silence, so the page counts
# it (call-state.js) and names one of these; the assistant says it.
CUES = frozenset({"check_in", "goodbye"})
# What of a picture's look is spoken: a few sentences, not all of it.
SEEN_CHARS = 1_000
# Said to the page when the call reaches a mount's longest call.
TIME_UP = "The call reached its time limit. You can carry on by typing."


# A cue: the line's name, and its ``{...}`` fields.
Cue = tuple[str, dict[str, str]]


# What a page may open a new call on (the stage's ``?opening=``), as the
# line it opens with: only these, so the page never picks her words.
OPENINGS = {"build": "building"}


def allowed(chat: ChatSurface, asked: str | None) -> str | None:
    """What the page ``asked`` to open on, where ``chat`` may (``builds``)."""
    return asked if asked in OPENINGS and builds(chat) else None


def opening(conversation: Any, asked: str | None = None) -> Cue:
    """How the call opens: picking up a dropped one, carrying on a
    conversation, or a first call, on what the page ``asked`` it to open
    on (``OPENINGS``), else a greeting."""
    if conversation is not None:
        if picked := realtime_calls.resumed(conversation):
            return "resuming", {"asked": picked}
        if conversation.messages:
            return "continuing", {}
    return OPENINGS.get(asked or "", "greeting"), {}


# The cues that are the app's words alone. One quoting what the caller
# asked or what a picture said (``resuming``, ``saw``) carries words from
# outside, and is never sent with the app's authority.
OWN_WORDS = (
    "greeting",
    "building",
    "continuing",
    "check_in",
    "goodbye",
    "not_seen",
    "wrap_up",
)


async def say(session: Any, key: str, *, as_app: bool, **fields: str) -> None:
    """Cue her to say the line ``key`` (``lines``), its ``fields`` filled.
    GPT-Live (``as_app``) takes one of the app's own (``OWN_WORDS``) as
    the app's line, not the caller's: as
    text, its voice and its backend both answered it, and it was said
    twice; as a note to its voice alone, it went unsaid or came minutes
    late (2026-11-29). Its backend answers the app's line at once, and its
    voice says that."""
    cue = line(key, **fields)
    own = as_app and key in OWN_WORDS
    await session.send(SystemPromptPart(content=cue) if own else cue)
