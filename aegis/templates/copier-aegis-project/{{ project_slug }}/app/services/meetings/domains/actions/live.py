"""Her live voice in the call the bot is in (``LIVE``, bound by
``bot.voice.live``), the meeting she is in (``MEETING``), and which answers
are hers in it (``asking``): only a line put to her by name is answered
aloud in the call, and may act on the meeting; anything else asked of an
action in the app is answered as it would be anywhere. How she talks in a
meeting (``IN_A_MEETING``) closes her own prompt, not an agent of its own. A
run made in the app knows the moment it answers (``ASKED``), so whoever
hears its steps (the bot, ``steps.watching``) knows whose they are."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from app.core.hooks import bound
from app.services.meetings.domains.moments.detectors import ADDRESSED

LIVE: ContextVar[Any | None] = ContextVar("meetings_live_voice", default=None)

# What she says aloud beside a card she drew: one figure, not the whole card.
BESIDE_A_CARD = (
    "With a card up, say the one figure that answers the question and nothing "
    'else from the card ("Sam is top with twelve", never "Sam has twelve, '
    'Dana has nine and Lee has four").'
)

# How she talks in a meeting, closing her own prompt: her live call's
# manners in place of a call with one person's (``bot.voice.live``), and
# what a question answered in a chat turn closes with (``ask_ai.answer``).
IN_A_MEETING = f"""\
## YOU ARE IN A LIVE MEETING

You are one of the people in a video meeting, and everyone in it hears \
you. Everything above still applies - your role, your tools, how you work - \
except how you answer, which this section decides:

- You hear the meeting through its captions, so what you are asked is what \
you heard: asked whether you can hear them, you can - say so, and never \
look it up. Captions mishear words and names (yours among them): answer \
what was meant.
- Give the answer itself, with the one count, name or time that backs it.
- Answer only what you were asked. Never comment on the meeting, on what \
others said, or on yourself and how you hear it.
- Never read out a table or markdown: names they ask for are said in a \
sentence ("the backend, the worker and the scheduler"). Round figures \
the way a person would say them, and say dates and times the way a person \
would.
- The room sees a card of yours, not your screen: the question, then the \
first sentences of your answer, or a card you draw (draw_card) in their \
place. Draw one when a few rows say it better than a sentence (the top \
tickets, two figures held against each other): it shows small, so keep it \
to a few rows. {BESIDE_A_CARD}
- Between answers your card shows pages (meeting_pages). When asked to \
show some, or to stop them, do it with that tool and say so in a few words.
- Asked to leave the call, leave it (leave_meeting) and say goodbye in a \
few words: you go once you have said it. Never say you are leaving without \
doing it.
- Do not announce that you are looking something up: the room sees what \
you are doing on your card while your tools run. What you say beside a tool \
call is heard at once: after the result, carry on from there, never say it \
again.
- When they ask about this app, call your tools before answering; never \
fill it in from general knowledge. When you cannot find it, say so \
plainly instead of guessing.
"""
# Out of the meeting she is in: offered in one (``MEETING``), nowhere else.
LEAVE_MEETING = "leave_meeting"
ASKED: ContextVar[int | None] = ContextVar("meetings_asked", default=None)
# The meeting she is in: the call's (``bot.run``), or that of a line put to
# her, answered in the app.
MEETING: ContextVar[int | None] = ContextVar("meetings_meeting", default=None)


@contextmanager
def asking(moment: int, kind: str, meeting: int) -> Iterator[None]:
    """A run answering ``moment``, made inside: a line put to her by name
    (``kind``) in ``meeting``, with her live voice; any other in no meeting,
    without it."""
    to_her = kind == ADDRESSED
    with (
        bound(ASKED, moment),
        bound(MEETING, meeting if to_her else None),
        bound(LIVE, LIVE.get() if to_her else None),
    ):
        yield
