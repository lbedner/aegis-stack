"""Her pages in a call (``domains.pages``), turn by turn: what her tile
shows while she is listening (``card.Card.update``). What the meeting
shows is read on the bot's beat (``run._Pulse``), so a change made
anywhere (the terminal, the API, Overseer, her voice) is on her tile by
the next one, starting from its first page.

A page that asks (``MeetingPage.asks``) is her answer: she is asked
shortly before its turn (``AHEAD_SECONDS``), aside (``ask_ai.for_a_page``),
and the card she draws is pictured before it is shown, so the swap waits
for nothing. One question at a time, and only of a page about to be seen."""

import asyncio
from collections.abc import Awaitable, Callable
import contextvars
import math
from typing import Any
import uuid

from app.core.concurrency import background
from app.core.discovery import optional
from app.core.log import logger
from app.services.meetings.domains.actions.registry import ASK_ILLIANA
from app.services.meetings.domains.bot.voice import brief
from app.services.meetings.domains.pages.boards import board_page
from app.services.meetings.models import (
    LEAST_ASK_SECONDS,
    LineAbout,
    MeetingPage,
    PagesShown,
    TilePage,
)

Read = Callable[[], PagesShown | None]
Ask = Callable[[str], Awaitable[LineAbout]]
Asks = tuple[int | None, str]  # a page (its id), and what it asks
# How long before its page's turn a question is asked, and how long she has:
# a local model takes most of a minute over a few tool calls, and as long
# again to wake.
AHEAD_SECONDS = 60.0
ANSWER_SECONDS = 180.0
LOOKING = "Looking this up"
NO_ANSWER = "Couldn't answer that"


def asker(call: Any, owner_user_id: int | None) -> Ask | None:
    """Who answers the pages of this call (``MeetPage``): Illiana, as the
    meeting's owner, the card she draws handed to the call as a picture.
    None where the stack has no Illiana, or her camera is off."""
    answer = optional(ASK_ILLIANA, "for_a_page")
    forget = optional(ASK_ILLIANA, "forget_page_answer")
    if answer is None or not call.camera:
        return None

    async def ask(question: str) -> LineAbout:
        if forget is None:
            said = await answer(question, owner_user_id)
            if said.card_id is None or await call.picture(said.card_id):
                return said
            return LineAbout(summary=said.summary)  # no picture: her words
        token = f"page:{uuid.uuid4().hex}"
        try:
            said = await answer(question, owner_user_id, page_token=token)
            if said.card_id is None or await call.picture(said.card_id):
                return said
            return LineAbout(summary=said.summary)  # no picture: her words
        finally:
            try:
                await asyncio.shield(forget(owner_user_id, token))
            except Exception as exc:
                logger.warning(
                    f"Could not clean up page answer {token}: {exc!r}"
                )

    return ask


class Turns:
    """The meeting's pages in turn (``read``: the last read of them), each
    for its seconds from the moment they changed; one page is held still.
    Those that ask are answered by ``ask``, while anyone is there to see
    them (``watched``), in the context this was made in: not under a
    question put to her, nor watched as her steps for one."""

    def __init__(self, read: Read, ask: Ask | None = None) -> None:
        self.read, self.ask = read, ask
        self.key: tuple[object, ...] | None = None
        self.since = 0.0
        self.watched = False
        self.context = contextvars.copy_context()
        self.asking: tuple[Asks, asyncio.Task[None]] | None = None
        # The turn each question was last asked for (when it starts) and
        # whether it was answered, and its last answer.
        self.asked: dict[Asks, tuple[float, bool]] = {}
        self.answers: dict[Asks, LineAbout] = {}

    def now(self, at: float) -> TilePage | None:
        """The page at ``at`` (the loop's clock), if the meeting has any."""
        shown = self.read()
        if (key := _key(shown)) != self.key:
            self.key, self.since = key, at
            self._keep(shown)
        if shown is None:
            return None
        if self.ask is not None and self.watched:
            self._ask_ahead(self.ask, shown, at)
        page = shown.pages[int((at - self.since) // shown.seconds) % len(shown.pages)]
        if page.board:
            return board_page(page, shown.bugs)
        said = LineAbout(summary=page.text)
        if page.asks:
            none_yet = LineAbout(summary=LOOKING if self.ask else NO_ANSWER)
            said = self.answers.get(_asks(page), none_yet)
        return TilePage(title=page.title, text=said.summary, card=said.card_id)

    def close(self) -> None:
        """She is leaving: an answer still being made is for nobody."""
        self._keep(None)

    def _keep(self, shown: PagesShown | None) -> None:
        """Forget every page not among ``shown``, one being answered
        stopped: it holds up those that are. Back again, it is asked
        afresh."""
        kept = {_asks(page) for page in shown.pages if page.asks} if shown else set()
        self.asked = {page: at for page, at in self.asked.items() if page in kept}
        self.answers = {
            page: said for page, said in self.answers.items() if page in kept
        }
        if self.asking is not None and self.asking[0] not in kept:
            self.asking[1].cancel()

    def _ask_ahead(self, ask: Ask, shown: PagesShown, at: float) -> None:
        """Ask the page due longest of the one showing and those about to,
        unless one is being asked: the first due would be the same one each
        time where she takes a few turns to answer. Due counts from the
        turn, not from when it was asked: the looks come late, and the head
        start would wear away round by round."""
        if self.asking is not None and not self.asking[1].done():
            return
        # Alone, a page has no turns: it is looked at as often as it may ask.
        count = len(shown.pages)
        seconds = shown.seconds if count > 1 else LEAST_ASK_SECONDS
        first = int((at - self.since) // seconds)
        ahead = int((at + AHEAD_SECONDS - self.since) // seconds)
        due = []
        # No further than a round: a page's next turn, not the one after.
        for turn in range(first, min(ahead, first + count - 1) + 1):
            page, starts = shown.pages[turn % count], self.since + turn * seconds
            since = self._due(page, seconds * count)
            # Half a second: two sums of the same turns differ in the last digits.
            if page.asks and since <= starts + 0.5:
                due.append((since, starts, _asks(page)))
        if not due:
            return
        _, starts, asks = min(due, key=lambda each: each[0])
        self.asked[asks] = (starts, False)
        task = self.context.run(background, self._answer(ask, asks, starts))
        self.asking = (asks, task)

    def _due(self, page: MeetingPage, around: float) -> float:
        """When ``page`` is next asked: at once if it never was, after its
        interval if answered, else the next time round."""
        if (last := self.asked.get(_asks(page))) is None:
            return -math.inf
        turn, answered = last
        every = page.every_seconds if answered else 0
        return turn + max(every or around, LEAST_ASK_SECONDS)

    async def _answer(self, ask: Ask, page: Asks, starts: float) -> None:
        """Her answer to ``page`` for its turn at ``starts``, kept; failed,
        the last stands."""
        try:
            async with asyncio.timeout(ANSWER_SECONDS):
                said = await ask(page[1])
            text = "\n".join(filter(None, brief(said.summary)))
            if not text and said.card_id is None:
                raise ValueError("She said nothing")
        except Exception as exc:
            logger.warning(f"A page was not answered: {exc!r}", page_id=page[0])
            self.answers.setdefault(page, LineAbout(summary=NO_ANSWER))
            return
        self.answers[page] = said.model_copy(update={"summary": text})
        self.asked[page] = (starts, True)


def _asks(page: MeetingPage) -> Asks:
    """A page and what it asks: its text, else its title."""
    return page.id, page.text or page.title


def _key(shown: PagesShown | None) -> tuple[object, ...] | None:
    """What makes a change of pages: which, in what order, how long each."""
    if shown is None:
        return None
    return (
        shown.seconds,
        *((p.id, p.title, p.text, p.asks, p.board) for p in shown.pages),
    )
