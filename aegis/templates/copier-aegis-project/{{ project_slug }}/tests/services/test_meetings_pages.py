"""Pages her tile shows between answers (``domains.pages``): each defined
once and tied to no meeting, and which of them a meeting shows, its own
choice else its owner's default, else the one made with no owner (from
the terminal or Overseer)."""

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.meetings.domains.bot import card, pages
from app.services.meetings.domains.pages.queries import shown
from app.services.meetings.domains.pages.service import (
    PageNotFoundError,
    PagesService,
    PageTitleError,
    pages_named,
)
from app.services.meetings.models import LEAST_PAGE_SECONDS, MeetingPage, PagesShown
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
    bugs = await mine.add("Top bugs", "Login loops, slow search")
    goals = await mine.add("Goals", "Ship pages")
    standup = await anyone.add("Standup", "Yesterday, today, blockers")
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
    bugs, goals = await svc.add("Top bugs", ""), await svc.add("Goals", "")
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
    bugs = await svc.add("  Top bugs ", "")
    theirs = await PagesService(async_db_session, 2).add("Their page", "")
    meeting = await a_meeting(async_db_session, 1)

    assert pages_named(await svc.pages(), ["top  BUGS"]) == [bugs.id]
    with pytest.raises(PageNotFoundError):
        pages_named(await svc.pages(), ["Nothing like it"])
    with pytest.raises(PageTitleError):
        await svc.add("TOP BUGS", "again")
    with pytest.raises(PageNotFoundError):
        await svc.choose(meeting, [theirs.id])  # type: ignore[list-item]
    with pytest.raises(PageTitleError):
        await svc.add("   ", "text")
    chosen = await svc.choose(meeting, [bugs.id], seconds=1)  # type: ignore[list-item]
    assert chosen.seconds == LEAST_PAGE_SECONDS
    edited = await svc.edit(bugs.id, "Bugs", "Fewer")  # type: ignore[arg-type]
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
    standup = await anyone.add("Standup", "")
    bugs = await mine.add("Top bugs", "")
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

    seen = [(p.title, p.at, p.of) for t in (0, 9, 10, 25) if (p := turns.now(t))]
    assert seen == [
        ("Top bugs", 1, 2),
        ("Top bugs", 1, 2),
        ("Goals", 2, 2),
        ("Top bugs", 1, 2),
    ]
    read[0] = _shown("Standup", "Goals")
    assert [p.title for t in (26, 35) if (p := turns.now(t))] == ["Standup", "Standup"]
    read[0] = _shown("Standup")
    held = [turns.now(t) for t in (40, 90)]
    assert [(p.title, p.of) for p in held if p] == [("Standup", 1), ("Standup", 1)]
    read[0] = None
    assert turns.now(200) is None


async def test_a_question_takes_her_tile_and_her_page_comes_back() -> None:
    """Pages show while she listens; a line put to her takes the tile as
    before, and the page is back once she is listening again."""
    from tests._meetings import FakeCall

    call = FakeCall([])
    top = _shown("Top bugs")
    shown = card.Card(call, captions=True, name="Notes", pages=lambda: top)

    await shown.update([], set(), [])
    paged = call.cards[-1]
    await shown.update([], set(), [], [("Dana", "Notes, is Redis up?")])
    asked = call.cards[-1]
    await shown.update([], set(), [])

    assert paged["focus"] is None and paged["page"]["title"] == "Top bugs"
    assert asked["focus"]["question"] == "Is Redis up?" and asked["page"] is None
    assert call.cards[-1]["page"]["title"] == "Top bugs"
