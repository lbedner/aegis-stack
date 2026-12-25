"""Pages her tile shows between answers (``domains.pages``): each defined
once and tied to no meeting, and which of them a meeting shows, its own
choice else its owner's default, else the one made with no owner (from
the terminal or Overseer)."""

import asyncio
from typing import Any
from unittest.mock import AsyncMock

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.meetings.domains.bot import card, pages
from app.services.meetings.domains.pages import boards
from app.services.meetings.domains.pages.queries import shown
from app.services.meetings.domains.pages.service import (
    PageNotFoundError,
    PageRefusedError,
    PagesService,
    pages_named,
)
from app.services.meetings.models import (
    LEAST_ASK_SECONDS,
    LEAST_PAGE_SECONDS,
    LineAbout,
    MeetingPage,
    PageIn,
    PagesShown,
    TilePage,
)
from tests._meetings import a_meeting


async def _titles(db: AsyncSession, meeting_id: int) -> list[str] | None:
    found = await shown(db, meeting_id)
    return None if found is None else [p.title for p in found.pages]


@pytest.mark.queryspy(allow_n_plus_one=True)  # one flow, read back after each step
async def test_a_meeting_shows_its_own_pages_else_a_default(
    async_db_session: AsyncSession,
) -> None:
    """One page is held still, several take turns; a meeting that chose
    none shows its owner's default, else the one with no owner, else
    nothing (her tile shows her status, as before)."""
    mine, anyone = (
        PagesService(async_db_session, 1),
        PagesService(async_db_session, None),
    )
    bugs = await mine.add(PageIn(title="Top bugs", text="Login loops, slow search"))
    goals = await mine.add(PageIn(title="Goals", text="Ship pages"))
    standup = await anyone.add(
        PageIn(title="Standup", text="Yesterday, today, blockers")
    )
    chose, other = (
        await a_meeting(async_db_session, 1),
        await a_meeting(async_db_session, 1),
    )
    theirs = await a_meeting(async_db_session, 2)

    assert await _titles(async_db_session, other) is None
    await anyone.choose(None, [standup.id])  # type: ignore[list-item]
    assert await _titles(async_db_session, theirs) == ["Standup"]
    await mine.choose(None, [goals.id])  # type: ignore[list-item]
    await mine.choose(chose, [bugs.id, goals.id], seconds=20)  # type: ignore[list-item]

    found = await shown(async_db_session, chose)
    assert found is not None
    assert ([p.title for p in found.pages], found.seconds) == (
        ["Top bugs", "Goals"],
        20,
    )
    assert await _titles(async_db_session, other) == ["Goals"]
    assert await _titles(async_db_session, theirs) == ["Standup"]

    await mine.clear(chose)
    assert await _titles(async_db_session, chose) == ["Goals"]


@pytest.mark.queryspy(allow_n_plus_one=True)  # one flow, read back after each step
async def test_a_removed_page_leaves_every_meeting_that_showed_it(
    async_db_session: AsyncSession,
) -> None:
    svc = PagesService(async_db_session, 1)
    bugs, goals = (
        await svc.add(PageIn(title="Top bugs", text="")),
        await svc.add(PageIn(title="Goals", text="")),
    )
    meeting = await a_meeting(async_db_session, 1)
    await svc.choose(meeting, [bugs.id, goals.id])  # type: ignore[list-item]

    await svc.remove(bugs.id)  # type: ignore[arg-type]

    assert [p.title for p in await svc.pages()] == ["Goals"]
    assert await _titles(async_db_session, meeting) == ["Goals"]
    await svc.remove(goals.id)  # type: ignore[arg-type]
    assert await _titles(async_db_session, meeting) is None


@pytest.mark.queryspy(allow_n_plus_one=True)  # one flow, read back after each step
async def test_pages_are_chosen_by_title_and_only_ones_own(
    async_db_session: AsyncSession,
) -> None:
    """Asked for by voice, a page is named by its title, as said, so no
    two it can show share one; a page or meeting of another owner's is not
    there to choose. A page swapped sooner than it can be read is held for
    the least."""
    svc = PagesService(async_db_session, 1)
    bugs = await svc.add(PageIn(title="  Top bugs ", text=""))
    theirs = await PagesService(async_db_session, 2).add(
        PageIn(title="Their page", text="")
    )
    meeting = await a_meeting(async_db_session, 1)

    assert pages_named(await svc.pages(), ["top  BUGS"]) == [bugs.id]
    with pytest.raises(PageNotFoundError):
        pages_named(await svc.pages(), ["Nothing like it"])
    with pytest.raises(PageRefusedError):
        await svc.add(PageIn(title="TOP BUGS", text="again"))
    with pytest.raises(PageNotFoundError):
        await svc.choose(meeting, [theirs.id])  # type: ignore[list-item]
    with pytest.raises(PageRefusedError):
        await svc.add(PageIn(title="   ", text="text"))
    chosen = await svc.choose(meeting, [bugs.id], seconds=1)  # type: ignore[list-item]
    assert chosen.seconds == LEAST_PAGE_SECONDS
    edited = await svc.edit(bugs.id, PageIn(title="Bugs", text="Fewer"))  # type: ignore[arg-type]
    assert (edited.title, edited.text) == ("Bugs", "Fewer")


@pytest.mark.queryspy(allow_n_plus_one=True)  # one flow, read back after each step
async def test_a_meetings_choice_is_the_meetings_whoever_made_it(
    async_db_session: AsyncSession,
) -> None:
    """Pages with no owner (the terminal's, Overseer's) can be shown in
    anyone's meeting; a choice Overseer makes for someone's meeting is that
    meeting's one choice, which its owner sees, changes and takes back."""
    anyone, mine = (
        PagesService(async_db_session, None),
        PagesService(async_db_session, 1),
    )
    standup = await anyone.add(PageIn(title="Standup", text=""))
    bugs = await mine.add(PageIn(title="Top bugs", text=""))
    meeting = await a_meeting(async_db_session, 1)

    await anyone.choose(meeting, [standup.id])  # type: ignore[list-item]
    seen = await mine.choice(meeting)
    assert seen is not None and seen.page_ids == [standup.id]
    assert [p.title for p in await mine.pages()] == ["Standup", "Top bugs"]
    await mine.choose(meeting, [bugs.id, standup.id])  # type: ignore[list-item]
    assert await _titles(async_db_session, meeting) == ["Top bugs", "Standup"]
    assert len(await anyone.choices()) == 1  # still the one choice

    await mine.clear(meeting)
    assert await _titles(async_db_session, meeting) is None


def _shown(*titles: str, seconds: int = 10) -> PagesShown:
    pages = [MeetingPage(title=t, text=f"{t} text") for t in titles]
    return PagesShown(pages=pages, seconds=seconds)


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
    from tests._meetings import FakeCall

    call = FakeCall([])
    top = _shown("Top bugs")
    turns = pages.Turns(lambda: top)
    shown = card.Card(call, captions=True, name="Notes", pages=turns)

    await shown.update([], set(), [])
    paged = call.cards[-1]
    await shown.update([], set(), [], [("Dana", "Notes, is Redis up?")])
    asked = call.cards[-1]
    await shown.update([], set(), [])

    assert paged["focus"] is None and paged["page"]["title"] == "Top bugs"
    assert asked["focus"]["question"] == "Is Redis up?" and asked["page"] is None
    assert call.cards[-1]["page"]["title"] == "Top bugs"


@pytest.mark.parametrize(
    ("asked", "kept"), [(0, 0), (5, LEAST_ASK_SECONDS), (600, 600)]
)
async def test_a_question_is_asked_no_more_than_once_a_minute(
    async_db_session: AsyncSession, asked: int, kept: int
) -> None:
    """What is kept is what she does; 0 is each time round."""
    page = await PagesService(async_db_session, None).add(
        PageIn(title="a", asks=True, every_seconds=asked)
    )

    assert page.every_seconds == kept


def _drew(card_id: str) -> LineAbout:
    return LineAbout(summary="Five projects.", card_id=card_id)


def _with_question(**question: Any) -> PagesShown:
    """Two pages, the second a question."""
    asks = MeetingPage(title="Projects", text="Top 5 projects?", asks=True, **question)
    return PagesShown(
        pages=[MeetingPage(title="Goals", text="Ship"), asks], seconds=100
    )


def _turns(read: pages.Read, ask: Any) -> pages.Turns:
    """Pages someone is there to see."""
    turns = pages.Turns(read, ask)
    turns.watched = True
    return turns


async def _at(turns: pages.Turns, at: float) -> TilePage:
    """Her page at ``at``, once what it asked for is back."""
    turns.now(at)
    if turns.asking is not None:
        await asyncio.wait({turns.asking[1]})
    page = turns.now(at)
    assert page is not None
    return page


async def test_a_question_page_is_answered_before_its_turn_and_again_each_round() -> (
    None
):
    """She is asked shortly before the page's turn, not as it comes up (the
    swap waits for nothing) nor long before it, and again the next time
    round."""
    ask = AsyncMock(side_effect=[_drew("card-1"), _drew("card-2")])
    shown = _with_question()
    turns = _turns(lambda: shown, ask)

    await _at(turns, 0)
    ask.assert_not_awaited()  # its turn is a while off
    before = await _at(turns, 100 - pages.AHEAD_SECONDS)
    assert before.title == "Goals"
    ask.assert_awaited_once_with("Top 5 projects?")
    first = await _at(turns, 100)
    await _at(turns, 199)
    assert (first.title, first.card, ask.await_count) == ("Projects", "card-1", 1)
    await _at(turns, 300 - pages.AHEAD_SECONDS)
    again = await _at(turns, 300)
    assert (again.card, ask.await_count) == ("card-2", 2)


async def test_a_question_page_is_asked_again_on_its_own_interval() -> None:
    """One whose answer changes slowly keeps its answer for its interval,
    however often it comes round."""
    ask = AsyncMock(return_value=_drew("card-1"))
    shown = _with_question(every_seconds=600)
    turns = _turns(lambda: shown, ask)
    for at in range(0, 600, 5):
        await _at(turns, at)
    assert ask.await_count == 1
    for at in range(600, 700, 5):
        await _at(turns, at)
    assert ask.await_count == 2


@pytest.mark.parametrize("seconds", [5, 600])
async def test_a_page_held_still_is_asked_once_a_minute(seconds: int) -> None:
    """Alone, it has no turns: how long each page shows says nothing of it."""
    ask = AsyncMock(return_value=_drew("card-1"))
    held = PagesShown(pages=_with_question(every_seconds=60).pages[1:], seconds=seconds)
    turns = _turns(lambda: held, ask)

    for at in range(0, 600, 5):
        await _at(turns, at)

    assert ask.await_count == 600 // LEAST_ASK_SECONDS


async def test_a_new_interval_counts_from_the_last_answer() -> None:
    """Changed during the call, not once the old one is out; the answer it
    has stays up."""
    ask = AsyncMock(side_effect=[_drew("card-1"), _drew("card-2")])
    read = [
        PagesShown(
            pages=[MeetingPage(id=7, title="a", asks=True, every_seconds=every)],
            seconds=10,
        )
        for every in (3600, 60)
    ]
    turns = _turns(lambda: read[0], ask)
    await _at(turns, 0)
    assert (await _at(turns, 120)).card == "card-1"

    read.pop(0)
    page = turns.now(125)

    assert page is not None and page.card == "card-1"
    assert (await _at(turns, 185)).card == "card-2"


async def test_every_page_gets_its_question_however_long_she_takes() -> None:
    """An answer that outlasts a few turns ends as the same pages come round
    again: the one that waited longest is asked, not they each time."""
    asked: list[tuple[str, asyncio.Future[LineAbout]]] = []

    async def ask(question: str) -> LineAbout:
        asked.append((question, asyncio.get_running_loop().create_future()))
        return await asked[-1][1]

    shown = PagesShown(
        pages=[MeetingPage(title=t, asks=True) for t in "abcd"], seconds=15
    )
    turns, since = _turns(lambda: shown, ask), 0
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


async def test_an_answer_that_fails_keeps_the_last_and_the_pages_move_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Failed, or too long about it, a page keeps the answer it had, or
    says it has none under its title, and the next page has its turn."""
    failure = RuntimeError("no model")
    nothing = LineAbout(summary=" ")
    ask = AsyncMock(side_effect=[failure, _drew("card-1"), nothing])
    shown = _with_question()
    turns = _turns(lambda: shown, ask)

    await _at(turns, 0)
    await _at(turns, 50)
    failed = await _at(turns, 100)
    assert (failed.title, failed.text, failed.card) == (
        "Projects",
        pages.NO_ANSWER,
        None,
    )
    assert (await _at(turns, 250)).title == "Goals"  # and it is asked again
    assert (await _at(turns, 300)).card == "card-1"
    await _at(turns, 450)
    assert (await _at(turns, 500)).card == "card-1"
    assert ask.await_count == 3

    async def never(_question: str) -> LineAbout:
        await asyncio.sleep(3600)
        raise AssertionError

    monkeypatch.setattr(pages, "ANSWER_SECONDS", 0.01)
    slow = _turns(lambda: shown, never)
    await _at(slow, 0)
    await _at(slow, 50)
    assert (await _at(slow, 100)).text == pages.NO_ANSWER


async def test_a_page_never_shown_is_never_asked() -> None:
    """The pages went before its turn came, or it was only ever text."""
    ask = AsyncMock(return_value=_drew("card-1"))
    read: list[PagesShown | None] = [_with_question()]
    turns = _turns(lambda: read[0], ask)

    await _at(turns, 0)
    read[0] = _shown("Goals")
    for at in range(5, 200, 5):
        await _at(turns, at)

    ask.assert_not_awaited()


async def test_answering_a_page_is_no_question_put_to_her() -> None:
    """What she does for a page is not a step of a question waited on, and
    the tile never says one was heard."""
    from app.core import steps
    from tests._meetings import FakeCall

    async def ask(_question: str) -> LineAbout:
        steps.heard("read_logs")
        steps.drew("card-1")
        return LineAbout(summary="Let me check. All well. Nothing is failing.")

    call = FakeCall([])
    shown = PagesShown(
        pages=[MeetingPage(title="How are things?", asks=True)], seconds=10
    )
    turns = _turns(lambda: shown, ask)
    tile = card.Card(call, captions=True, name="Notes", pages=turns)
    with tile.watching(lambda: 7, lambda: None):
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
    ask = AsyncMock(return_value=_drew("card-1"))
    shown = PagesShown(
        pages=[
            *(MeetingPage(title=t, text=t) for t in "abc"),
            MeetingPage(title="Projects", asks=True),
        ],
        seconds=15,
    )
    turns, asked_at = _turns(lambda: shown, ask), []
    at = 0.0
    while at < 1800:
        before = ask.await_count
        await _at(turns, at)
        if ask.await_count > before:
            asked_at.append(at)
        at += 2.05

    leads = [45 - at % 60 for at in asked_at]
    assert len(leads) == 30 and min(leads) > 45 - 2.1


async def test_a_failure_is_asked_again_the_next_round_not_after_its_interval() -> None:
    ask = AsyncMock(side_effect=[RuntimeError("no model"), _drew("card-1")])
    slow = _with_question(every_seconds=3600)
    turns = _turns(lambda: slow, ask)

    for at in range(0, 500, 5):
        await _at(turns, at)

    assert ask.await_count == 2
    assert (await _at(turns, 500)).card == "card-1"


async def test_nothing_is_asked_with_nobody_there_to_see_it() -> None:
    """Waiting for the others, or left alone, her pages turn unasked."""
    ask = AsyncMock(return_value=_drew("card-1"))
    shown = _with_question()
    turns = _turns(lambda: shown, ask)
    turns.watched = False

    for at in range(0, 300, 5):
        await _at(turns, at)
    ask.assert_not_awaited()

    turns.watched = True
    await _at(turns, 300)
    ask.assert_awaited_once()


async def test_an_answer_for_pages_gone_is_stopped_and_the_new_one_asked() -> None:
    """Another page chosen while one is being answered: that one is not
    waited for, and leaving stops whichever is."""

    async def never(_question: str) -> LineAbout:
        await asyncio.sleep(3600)
        raise AssertionError

    ask = AsyncMock(side_effect=never)
    read: list[PagesShown] = [
        PagesShown(pages=[MeetingPage(title=t, asks=True)], seconds=10) for t in "ab"
    ]
    turns = _turns(lambda: read[0], ask)
    turns.now(0)
    assert turns.asking is not None
    first = turns.asking[1]
    await asyncio.sleep(0)

    read.pop(0)
    turns.now(1)
    await asyncio.wait({first})
    turns.now(2)
    second = turns.asking[1]
    await asyncio.sleep(0)
    turns.close()
    await asyncio.wait({second})

    assert first.cancelled() and second.cancelled()
    assert [call.args for call in ask.await_args_list] == [("a",), ("b",)]


async def test_a_page_taken_off_and_put_back_is_asked_afresh() -> None:
    """Its last answer is as old as its time away, and her tile may have let
    that card's picture go: what is not shown is not remembered."""
    ask = AsyncMock(side_effect=[_drew("card-1"), _drew("card-2")])
    asks = PagesShown(
        pages=[MeetingPage(title="a", asks=True, every_seconds=3600)], seconds=10
    )
    read = [asks]
    turns = _turns(lambda: read[0], ask)
    assert (await _at(turns, 0)).card == "card-1"

    read[0] = PagesShown(pages=[MeetingPage(title="b", text="b")], seconds=10)
    turns.now(100)
    read[0] = asks

    assert (await _at(turns, 200)).card == "card-2"


async def test_a_bugs_board_page_shows_the_trackers_figures(
    async_db_session: AsyncSession,
) -> None:
    """Drawn from the tracker's tables: nothing is asked of her."""
    pytest.importorskip("app.services.tracker")
    svc = PagesService(async_db_session, None)
    made = await svc.add(PageIn(title="Bugs", board="bugs", asks=True))
    assert made.asks is False
    meeting = await a_meeting(async_db_session, None)
    await svc.choose(None, [made.id])  # type: ignore[list-item]

    found = await shown(async_db_session, meeting)
    assert found is not None and found.bugs is not None
    page = pages.Turns(lambda: found).now(0.0)

    assert page is not None and page.board == found.bugs
    assert [s.label for s in page.board.stats] == ["Open", "New", "Closed"]
    assert page.board.note == "Nothing synced yet"


async def test_a_bugs_board_needs_the_tracker(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(boards, "optional", lambda *_: None)

    with pytest.raises(PageRefusedError, match="tracker"):
        await PagesService(async_db_session, None).add(
            PageIn(title="Bugs", board="bugs")
        )


async def test_a_board_with_nothing_to_draw_it_says_why(
    async_db_session: AsyncSession,
) -> None:
    """A page kept from before the tracker was removed."""
    page = MeetingPage(id=1, title="Bugs", board="bugs")
    found = pages.Turns(lambda: PagesShown(pages=[page], seconds=15)).now(0.0)

    assert found is not None and found.board is None
    assert found.text == "This app has no tracker"


@pytest.mark.queryspy(allow_n_plus_one=True)  # one flow, read back after each step
async def test_a_page_is_previewed_as_her_tile_draws_it(
    async_db_session: AsyncSession,
) -> None:
    """A question page is not asked for a preview."""
    svc = PagesService(async_db_session, None)
    text = await svc.add(PageIn(title="Goals", text="Ship pages"))
    asked = await svc.add(PageIn(title="Top bugs", asks=True))

    previews = [await svc.preview(p.id) for p in (text, asked)]  # type: ignore[arg-type]

    assert [(p.title, p.text) for p in previews] == [
        ("Goals", "Ship pages"),
        ("Top bugs", "Asked when its turn comes in a call"),
    ]
    with pytest.raises(PageNotFoundError):
        await svc.preview(99)


def test_a_preview_document_keeps_a_title_inside_its_script() -> None:
    document = card.preview_document(TilePage(title="</script><b>", text=""))

    assert document.count("</script>") == 1


async def test_asker_forgets_each_page_answer_after_picturing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each answer gets a fresh page_token (no history reused) and is deleted
    after call.picture finishes, even when the same page is answered twice."""
    events: list[tuple[str, str]] = []
    tokens: list[str] = []

    async def fake_answer(
        question: str, owner_user_id: int | None, *, page_token: str | None = None
    ) -> LineAbout:
        assert page_token is not None
        tokens.append(page_token)
        events.append(("answer", page_token))
        return LineAbout(summary=f"ans:{question}", card_id=f"card-{len(tokens)}")

    async def fake_forget(owner_user_id: int | None, token: str) -> int:
        assert owner_user_id == 7
        events.append(("forget", token))
        return 1

    class FakeCall:
        camera = True

        async def picture(self, card_id: str) -> bool:
            events.append(("picture", card_id))
            return True

    def fake_optional(_mod: str, name: str) -> Any:
        return {"for_a_page": fake_answer, "forget_page_answer": fake_forget}.get(name)

    monkeypatch.setattr(pages, "optional", fake_optional)
    ask = pages.asker(FakeCall(), 7)
    assert ask is not None

    first = await ask("Top bugs?")
    second = await ask("Top bugs?")

    assert first == LineAbout(summary="ans:Top bugs?", card_id="card-1")
    assert second == LineAbout(summary="ans:Top bugs?", card_id="card-2")
    assert tokens[0] != tokens[1]
    assert events == [
        ("answer", tokens[0]),
        ("picture", "card-1"),
        ("forget", tokens[0]),
        ("answer", tokens[1]),
        ("picture", "card-2"),
        ("forget", tokens[1]),
    ]


async def test_asker_forgets_page_answer_on_failure_and_cancellation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    forgotten: list[str] = []

    async def failing_answer(
        _q: str, _owner: int | None, *, page_token: str | None = None
    ) -> LineAbout:
        raise RuntimeError("boom")

    async def fake_forget(_owner: int | None, token: str) -> int:
        forgotten.append(token)
        return 1

    class FakeCall:
        camera = True

        async def picture(self, _card_id: str) -> bool:
            return True

    monkeypatch.setattr(
        pages,
        "optional",
        lambda _m, name: {
            "for_a_page": failing_answer,
            "forget_page_answer": fake_forget,
        }.get(name),
    )
    ask = pages.asker(FakeCall(), 7)
    assert ask is not None

    with pytest.raises(RuntimeError, match="boom"):
        await ask("Top bugs?")
    assert len(forgotten) == 1

    async def cancelled_answer(
        _q: str, _owner: int | None, *, page_token: str | None = None
    ) -> LineAbout:
        raise asyncio.CancelledError()

    monkeypatch.setattr(
        pages,
        "optional",
        lambda _m, name: {
            "for_a_page": cancelled_answer,
            "forget_page_answer": fake_forget,
        }.get(name),
    )
    ask_cancelled = pages.asker(FakeCall(), 7)
    assert ask_cancelled is not None

    with pytest.raises(asyncio.CancelledError):
        await ask_cancelled("Top bugs?")
    assert len(forgotten) == 2
