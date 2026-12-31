"""Her pages taking turns on her tile (``domains.bot.pages.Turns``): each
for its seconds, one that asks answered before its turn comes, and none of
it a question anyone put to her."""

import asyncio
from itertools import chain, repeat
from typing import Any
from unittest.mock import AsyncMock

import pytest

from app.core import steps
from app.services.meetings.domains.bot import card, pages
from app.services.meetings.models import (
    LEAST_ASK_SECONDS,
    LineAbout,
    MeetingPage,
    PagesShown,
    TilePage,
)
from tests._meetings import FakeCall


def _shown(*titles: str, seconds: int = 10) -> PagesShown:
    each = [MeetingPage(title=t, text=f"{t} text") for t in titles]
    return PagesShown(pages=each, seconds=seconds)


def _asking(*titles: str, seconds: int = 10, **question: Any) -> PagesShown:
    each = [MeetingPage(title=t, asks=True, **question) for t in titles]
    return PagesShown(pages=each, seconds=seconds)


def _with_question(**question: Any) -> PagesShown:
    """Two pages, the second a question."""
    projects = _asking("Projects", text="Top 5 projects?", **question)
    return PagesShown(
        pages=[*_shown("Goals").pages, *projects.pages],
        seconds=100,
    )


def _drew(card_id: str) -> LineAbout:
    return LineAbout(summary="Five projects.", card_id=card_id)


async def _never(_question: str) -> LineAbout:
    await asyncio.sleep(3600)
    raise AssertionError


class Tile:
    """Pages someone is there to see: ``shown`` is what the meeting shows
    now, and she answers as ``answers`` say, the last over and over (an id
    is a card she drew), or as ``ask`` does."""

    def __init__(
        self,
        shown: PagesShown | None,
        *answers: str | LineAbout | Exception,
        ask: Any = None,
    ) -> None:
        gives = [_drew(a) if isinstance(a, str) else a for a in answers or ["card-1"]]
        self.shown = shown
        self.ask = AsyncMock(side_effect=ask or chain(gives, repeat(gives[-1])))
        self.turns = pages.Turns(lambda: self.shown, self.ask)
        self.turns.watched = True

    async def at(self, at: float) -> TilePage:
        """Her page at ``at``, once what it asked for is back."""
        self.turns.now(at)
        if self.turns.asking is not None:
            await asyncio.wait({self.turns.asking[1]})
        page = self.turns.now(at)
        assert page is not None
        return page

    async def watched(self, start: int, until: int) -> int:
        """Looked at every 5 seconds up to ``until``: how often she had been
        asked by then."""
        for at in range(start, until, 5):
            await self.at(at)
        return self.ask.await_count


def test_her_pages_take_turns_and_one_holds_still() -> None:
    """Each page for its seconds, then the next, round again; a change made
    elsewhere (the terminal, Overseer, her voice), read on the bot's beat,
    starts from its first page."""
    read: list[PagesShown | None] = [_shown("Top bugs", "Goals")]
    turns = pages.Turns(lambda: read[0])

    seen = [p.title for t in (0, 9, 10, 25) if (p := turns.now(t))]
    assert seen == ["Top bugs", "Top bugs", "Goals", "Top bugs"]
    read[0] = _shown("Standup", "Goals")
    assert [p.title for t in (26, 35) if (p := turns.now(t))] == ["Standup", "Standup"]
    read[0] = _shown("Standup")
    held = [turns.now(t) for t in (40, 90)]
    assert [p.title for p in held if p] == ["Standup", "Standup"]
    read[0] = None
    assert turns.now(200) is None


async def test_a_question_takes_her_tile_and_her_page_comes_back() -> None:
    """Pages show while she listens; a line put to her takes the tile as
    before, and the page is back once she is listening again."""
    call = FakeCall([])
    turns = Tile(_shown("Top bugs")).turns
    shown = card.Card(call, captions=True, name="Notes", pages=turns)

    await shown.update([], set(), [])
    paged = call.cards[-1]
    await shown.update([], set(), [], [("Dana", "Notes, is Redis up?")])
    asked = call.cards[-1]
    await shown.update([], set(), [])

    assert paged["focus"] is None and paged["page"]["title"] == "Top bugs"
    assert asked["focus"]["question"] == "Is Redis up?" and asked["page"] is None
    assert call.cards[-1]["page"]["title"] == "Top bugs"


async def test_a_question_page_is_answered_before_its_turn_and_again_each_round() -> (
    None
):
    """She is asked shortly before the page's turn, not as it comes up (the
    swap waits for nothing) nor long before it, and again the next time
    round."""
    tile = Tile(_with_question(), "card-1", "card-2")

    await tile.at(0)
    tile.ask.assert_not_awaited()  # its turn is a while off
    before = await tile.at(100 - pages.AHEAD_SECONDS)
    assert before.title == "Goals"
    tile.ask.assert_awaited_once_with("Top 5 projects?")
    first = await tile.at(100)
    await tile.at(199)
    assert (first.title, first.card, tile.ask.await_count) == ("Projects", "card-1", 1)
    await tile.at(300 - pages.AHEAD_SECONDS)
    again = await tile.at(300)
    assert (again.card, tile.ask.await_count) == ("card-2", 2)


async def test_a_question_page_is_asked_again_on_its_own_interval() -> None:
    """One whose answer changes slowly keeps its answer for its interval,
    however often it comes round."""
    tile = Tile(_with_question(every_seconds=600))

    assert await tile.watched(0, 600) == 1
    assert await tile.watched(600, 700) == 2


@pytest.mark.parametrize("seconds", [5, 600])
async def test_a_page_held_still_is_asked_once_a_minute(seconds: int) -> None:
    """Alone, it has no turns: how long each page shows says nothing of it."""
    tile = Tile(_asking("Projects", seconds=seconds, every_seconds=60))

    assert await tile.watched(0, 600) == 600 // LEAST_ASK_SECONDS


async def test_a_new_interval_counts_from_the_last_answer() -> None:
    """Changed during the call, not once the old one is out; the answer it
    has stays up."""
    tile = Tile(_asking("a", id=7, every_seconds=3600), "card-1", "card-2")
    await tile.at(0)
    assert (await tile.at(120)).card == "card-1"

    tile.shown = _asking("a", id=7, every_seconds=60)
    page = tile.turns.now(125)

    assert page is not None and page.card == "card-1"
    assert (await tile.at(185)).card == "card-2"


async def test_every_page_gets_its_question_however_long_she_takes() -> None:
    """An answer that outlasts a few turns ends as the same pages come round
    again: the one that waited longest is asked, not they each time."""
    asked: list[tuple[str, asyncio.Future[LineAbout]]] = []

    async def ask(question: str) -> LineAbout:
        asked.append((question, asyncio.get_running_loop().create_future()))
        return await asked[-1][1]

    turns, since = Tile(_asking(*"abcd", seconds=15), ask=ask).turns, 0
    for at in range(0, 600, 2):
        going = len(asked)
        turns.now(at)
        await asyncio.sleep(0)
        if len(asked) > going:
            since = at
        if at - since == 28 and not asked[-1][1].done():
            asked[-1][1].set_result(_drew("card-1"))
            assert turns.asking is not None
            await asyncio.wait({turns.asking[1]})
    turns.close()

    times = [[q for q, _ in asked].count(title) for title in "abcd"]
    assert min(times) >= 4 and max(times) - min(times) <= 1, times


async def test_an_answer_that_fails_keeps_the_last_and_the_pages_move_on() -> None:
    """Failed, a page keeps the answer it had, or says it has none under its
    title, and the next page has its turn."""
    tile = Tile(
        _with_question(), RuntimeError("no model"), "card-1", LineAbout(summary=" ")
    )

    await tile.at(0)
    await tile.at(50)
    failed = await tile.at(100)
    assert (failed.title, failed.text, failed.card) == (
        "Projects",
        pages.NO_ANSWER,
        None,
    )
    assert (await tile.at(250)).title == "Goals"  # and it is asked again
    assert (await tile.at(300)).card == "card-1"
    await tile.at(450)
    assert (await tile.at(500)).card == "card-1"
    assert tile.ask.await_count == 3


async def test_she_is_given_up_on_when_she_takes_too_long(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(pages, "ANSWER_SECONDS", 0.01)
    tile = Tile(_asking("Projects"), ask=_never)

    assert (await tile.at(0)).text == pages.NO_ANSWER


async def test_a_page_never_shown_is_never_asked() -> None:
    """The pages went before its turn came, or it was only ever text."""
    tile = Tile(_with_question())

    await tile.at(0)
    tile.shown = _shown("Goals")

    assert await tile.watched(5, 200) == 0


async def test_answering_a_page_is_no_question_put_to_her() -> None:
    """What she does for a page is not a step of a question waited on, and
    the tile never says one was heard."""

    async def ask(_question: str) -> LineAbout:
        steps.heard("read_logs")
        steps.drew("card-1")
        return LineAbout(summary="Let me check. All well. Nothing is failing.")

    call = FakeCall([])
    turns = Tile(_asking("How are things?"), ask=ask).turns
    tile = card.Card(call, captions=True, name="Notes", pages=turns)
    with tile.watching(lambda _tool: 7, lambda: None):
        await tile.update([], set(), [])
        assert turns.asking is not None
        await turns.asking[1]
        await tile.update([], set(), [])

    assert (tile.steps, tile.drawn, tile.looked) == ({}, {}, set())
    assert {c["status"] for c in call.cards} == {card.LISTENING}
    assert [c["page"]["text"] for c in call.cards] == [
        pages.LOOKING,
        "All well.\nNothing is failing.",
    ]


async def test_the_head_start_holds_however_late_the_looks_come() -> None:
    """Looked at every couple of seconds, never on the second: each round is
    asked as long before its turn as the first, not later each time until
    the answer lands on a page already up."""
    each = [*_shown(*"abc").pages, *_asking("Projects").pages]
    tile, asked_at = Tile(PagesShown(pages=each, seconds=15)), []
    at = 0.0
    while at < 1800:
        before = tile.ask.await_count
        await tile.at(at)
        if tile.ask.await_count > before:
            asked_at.append(at)
        at += 2.05

    leads = [45 - at % 60 for at in asked_at]
    assert len(leads) == 30 and min(leads) > 45 - 2.1


async def test_a_failure_is_asked_again_the_next_round_not_after_its_interval() -> None:
    tile = Tile(_with_question(every_seconds=3600), RuntimeError("no model"), "card-1")

    assert await tile.watched(0, 500) == 2
    assert (await tile.at(500)).card == "card-1"


async def test_nothing_is_asked_with_nobody_there_to_see_it() -> None:
    """Waiting for the others, or left alone, her pages turn unasked."""
    tile = Tile(_with_question())
    tile.turns.watched = False
    assert await tile.watched(0, 300) == 0

    tile.turns.watched = True
    await tile.at(300)
    tile.ask.assert_awaited_once()


async def test_an_answer_for_pages_gone_is_stopped_and_the_new_one_asked() -> None:
    """Another page chosen while one is being answered: that one is not
    waited for, and leaving stops whichever is."""
    tile = Tile(_asking("a"), ask=_never)
    turns = tile.turns
    turns.now(0)
    assert turns.asking is not None
    first = turns.asking[1]
    await asyncio.sleep(0)

    tile.shown = _asking("b")
    turns.now(1)
    await asyncio.wait({first})
    turns.now(2)
    second = turns.asking[1]
    await asyncio.sleep(0)
    turns.close()
    await asyncio.wait({second})

    assert first.cancelled() and second.cancelled()
    assert [call.args for call in tile.ask.await_args_list] == [("a",), ("b",)]


async def test_a_page_taken_off_and_put_back_is_asked_afresh() -> None:
    """Its last answer is as old as its time away, and her tile may have let
    that card's picture go: what is not shown is not remembered."""
    asks = _asking("a", every_seconds=3600)
    tile = Tile(asks, "card-1", "card-2")
    assert (await tile.at(0)).card == "card-1"

    tile.shown = _shown("b")
    tile.turns.now(100)
    tile.shown = asks

    assert (await tile.at(200)).card == "card-2"
