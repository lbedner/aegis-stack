"""Pages her tile shows between answers (``domains.pages``): each defined
once and tied to no meeting, and which of them a meeting shows, its own
choice else its owner's default, else the one made with no owner (from
the terminal or Overseer)."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
import json
from typing import Any

from pydantic import ValidationError
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.concurrency import settle
from app.core.db import get_async_session
from app.services.meetings.domains.bot import card, pages
from app.services.meetings.domains.bot.meet import CallState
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
    MOST_PARTS,
    MOST_STEPS,
    MeetingPage,
    PageIn,
    PagesShown,
    StepsIn,
    TilePage,
)
from tests._meetings import FakeCall, a_meeting, a_step, needs_her
from tests._session import rows_of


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


async def test_pages_that_share_a_title_already_can_still_be_edited(
    async_db_session: AsyncSession,
) -> None:
    pages = [MeetingPage(owner_user_id=1, title="Goals") for _ in range(2)]
    async_db_session.add_all(pages)
    await async_db_session.commit()

    svc = PagesService(async_db_session, 1)
    edited = await svc.edit(pages[0].id, PageIn(title="Goals", text="Ship"))  # type: ignore[arg-type]

    assert edited.text == "Ship"


@pytest.mark.queryspy(allow_n_plus_one=True)  # one flow, read back after each step
async def test_a_title_is_taken_by_any_page_it_can_be_shown_beside(
    async_db_session: AsyncSession,
) -> None:
    """A page with no owner is shown beside anyone's, so whichever of the
    two is made first has the title. Two owners' pages never meet."""
    anyone, mine, theirs = (
        PagesService(async_db_session, owner) for owner in (None, 1, 2)
    )
    await mine.add(PageIn(title="Top bugs", text=""))
    await anyone.add(PageIn(title="Standup", text=""))

    await theirs.add(PageIn(title="Top bugs", text=""))
    with pytest.raises(PageRefusedError):
        await anyone.add(PageIn(title="top bugs", text=""))
    with pytest.raises(PageRefusedError):
        await mine.add(PageIn(title="standup", text=""))


def test_of_two_pages_with_one_title_the_owners_own_is_meant() -> None:
    """Kept before the title was refused."""
    own = MeetingPage(id=1, owner_user_id=1, title="Top bugs")
    unowned = MeetingPage(id=2, owner_user_id=None, title="Top bugs")

    assert pages_named([own, unowned], ["top bugs"]) == [1]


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
    assert list(boards.offered()) == ["steps"]


async def _steps_page(svc: PagesService) -> int:
    return (await svc.add(PageIn(title="Onboarding", board="steps"))).id  # type: ignore[return-value]


@pytest.mark.queryspy(allow_n_plus_one=True)  # one flow, read back after each step
async def test_a_steps_page_draws_what_was_last_sent_to_it(
    async_db_session: AsyncSession,
) -> None:
    """New figures are on the tile without its turn starting over, and
    changing the page's title keeps them."""
    svc = PagesService(async_db_session, None)
    made, meeting = await _steps_page(svc), await a_meeting(async_db_session, None)
    await svc.choose(None, [made])
    held: list[PagesShown | None] = [await shown(async_db_session, meeting)]
    turns = pages.Turns(lambda: held[0])
    empty = turns.now(0.0)

    await svc.send(made, StepsIn(steps=[a_step(done=50)], note="Jan 4 to Jan 10"))
    await svc.send(made, StepsIn(steps=[a_step(done=51)], note="Jan 4 to Jan 10"))
    await svc.edit(made, PageIn(title="Onboarding", board="steps"))
    held[0] = await shown(async_db_session, meeting)
    drawn = turns.now(5.0)

    assert empty is not None and empty.board is None
    assert empty.text == "No figures sent yet"
    assert drawn is not None and drawn.board is not None
    assert [p.count for s in drawn.board.steps for p in s.parts] == [51]
    assert drawn.board.note == "Jan 4 to Jan 10"
    assert turns.since == 0.0


async def test_only_a_steps_page_is_sent_figures(
    async_db_session: AsyncSession,
) -> None:
    svc = PagesService(async_db_session, None)
    goals = await svc.add(PageIn(title="Goals", text="Ship"))

    with pytest.raises(PageRefusedError, match="Goals"):
        await svc.send(goals.id, StepsIn(steps=[a_step(done=1)]))  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "steps",
    [
        [],
        [a_step()],
        [a_step(done=-1)],
        [a_step(done=1)] * (MOST_STEPS + 1),
        [
            {
                "label": "One",
                "parts": [
                    {"label": str(n), "count": 1, "standing": "done"}
                    for n in range(MOST_PARTS + 1)
                ],
            }
        ],
        [a_step(done=1) | {"parts": a_step(done=1)["parts"] * (MOST_PARTS + 1)}],
        [
            a_step(done=1),
            {
                "label": "Two",
                "parts": [{"label": "done", "count": 1, "standing": "missed"}],
            },
        ],
    ],
    ids=[
        "no steps",
        "no parts",
        "negative",
        "too many steps",
        "too many labels",
        "too many parts",
        "one label, two standings",
    ],
)
def test_figures_a_tile_cannot_draw_are_refused(steps: list[Any]) -> None:
    with pytest.raises(ValidationError):
        StepsIn(steps=steps)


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


BUGS = {
    "title": "Top bugs",
    "measure": "Reports",
    "rows": [
        {"label": "Login loops", "value": 4},
        {"label": "Slow search", "value": 2},
    ],
}


class _Her:
    """Illiana's own turn on a scripted model: she draws a card, then says
    so, or does ``then`` with the card already kept."""

    def __init__(self, then: Callable[[], Awaitable[None]] | None = None) -> None:
        self.then = then
        self.told: list[str] = []  # what each turn began with

    async def get_agent(self, *_: Any, **__: Any) -> Any:
        from pydantic_ai import Agent
        from pydantic_ai.models.function import DeltaToolCall, FunctionModel

        from app.services.ai.domains.chat.cards import draw_card

        async def answers(messages: Any, _info: Any) -> AsyncIterator[Any]:
            if messages[-1].parts[-1].part_kind != "tool-return":
                self.told.append(str(messages))
                drawn = json.dumps({"kind": "bar", "payload": BUGS})
                yield {0: DeltaToolCall(name="draw_card", json_args=drawn)}
                return
            if self.then is not None:
                await self.then()
            yield "Two bugs are open."

        return Agent(FunctionModel(stream_function=answers), tools=[draw_card])


class _Call(FakeCall):
    """Her call, which can picture only a card still kept."""

    async def picture(self, card_id: str) -> bool:
        from app.services.ai.models.chat_card import ChatCard

        async with get_async_session() as db:
            assert await db.get(ChatCard, card_id) is not None
        return await super().picture(card_id)


def _asker(her: _Her, monkeypatch: pytest.MonkeyPatch) -> pages.Ask:
    from app.services.ai.service import prompt

    monkeypatch.setattr(prompt, "get_agent", her.get_agent)
    ask = pages.asker(_Call([CallState.IN_CALL]), None)
    assert ask is not None
    return ask


async def _kept() -> tuple[dict[str, int], int]:
    """How many rows a turn's answer has, by table, and how many its cost."""
    from app.models.conversation import Conversation, ConversationMessage
    from app.services.ai.models.chat_card import ChatCard
    from app.services.ai.models.llm import LLMUsage

    await settle()  # the forgetting, aside
    async with get_async_session() as db:
        answers = {
            table.__name__: len(await rows_of(db, table))
            for table in (Conversation, ConversationMessage, ChatCard)
        }
        return answers, len(await rows_of(db, LLMUsage))


@needs_her
async def test_a_page_answered_twice_leaves_only_what_it_cost(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each answer goes once its card is pictured, and is not read back into
    the next; a question a person asked in the call is kept."""
    from app.services.meetings.domains.actions import ask_ai

    her = _Her()
    ask = _asker(her, monkeypatch)
    before, _ = await _kept()
    await ask_ai.answer("Who owns billing?", None)
    asked, cost = await _kept()

    said = [await ask("Top bugs?"), await ask("Top bugs?")]

    assert [s.summary for s in said] == ["Two bugs are open."] * 2
    assert len({s.card_id for s in said}) == 2
    assert "Two bugs are open." not in her.told[-1]
    assert all(asked[table] > before[table] for table in before)
    assert await _kept() == (asked, cost + 2)


@needs_her
async def test_an_answer_that_fails_leaves_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fail() -> None:
        raise RuntimeError("The model went away")

    ask = _asker(_Her(fail), monkeypatch)
    before, _ = await _kept()
    with pytest.raises(Exception, match="The model went away"):
        await ask("Top bugs?")

    assert (await _kept())[0] == before


@needs_her
async def test_an_answer_cancelled_leaves_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    drew, never = asyncio.Event(), asyncio.Event()

    async def hang() -> None:
        drew.set()
        await never.wait()

    before, _ = await _kept()
    asking = asyncio.ensure_future(_asker(_Her(hang), monkeypatch)("Top bugs?"))
    await asyncio.wait_for(drew.wait(), 10)
    asking.cancel()
    await asyncio.wait({asking})

    assert asking.cancelled()
    assert (await _kept())[0] == before
