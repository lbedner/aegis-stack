"""An owner's pages (``owner_user_id``; ``None``: those with no owner, as
the terminal and Overseer make them), and which of them each meeting
shows, or by default a meeting that chose none (``queries.shown``). An
owner sees their own pages and those with no owner; a meeting's choice
is the meeting's, one per meeting, whoever made it."""

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.formatting import format_span, spoken_key
from app.core.time import utcnow
from app.services.meetings.domains.pages import boards, queries
from app.services.meetings.domains.pages.queries import chosen_pages
from app.services.meetings.models import (
    BOARDS,
    LEAST_ASK_SECONDS,
    LEAST_PAGE_SECONDS,
    MOST_TITLE_CHARS,
    PAGE_SECONDS,
    MeetingPage,
    MeetingPageChoice,
    PageIn,
    StepsIn,
    TilePage,
)
from app.services.meetings.service import MeetingsService

# What a question page says where it is not asked.
ASKED_IN_A_CALL = "Asked when its turn comes in a call"


class PageNotFoundError(LookupError):
    """No such page for this owner."""


class PageRefusedError(ValueError):
    """A page that cannot be kept as sent: no title, one another page it can
    be shown beside has, a board there is nothing to draw from, or figures
    sent to a page that draws none."""


class PagesService:
    def __init__(self, db: AsyncSession, owner_user_id: int | None) -> None:
        self.db = db
        self.owner_user_id = owner_user_id

    async def pages(self) -> list[MeetingPage]:
        """The pages the owner can show (theirs, and those with no owner),
        oldest first."""
        return await queries.pages_of(self.db, self.owner_user_id)

    async def choices(self) -> list[MeetingPageChoice]:
        """The owner's default and each of their meetings' choices."""
        return await queries.choices_of(self.db, self.owner_user_id)

    async def choice(self, meeting_id: int | None) -> MeetingPageChoice | None:
        """The pages ``meeting_id`` shows (None: the default), if chosen."""
        await self._meeting_owner(meeting_id)
        return await queries.choice_of(self.db, self.owner_user_id, meeting_id)

    async def in_choices(self, choices: list[MeetingPageChoice]) -> list[MeetingPage]:
        """Every page ``choices`` show, whoever's: what names them."""
        ids = sorted({i for c in choices for i in c.page_ids})
        return await queries.pages_in(self.db, ids)

    async def get(self, page_id: int) -> MeetingPage:
        """One of the owner's own pages: one with no owner is theirs to
        show, not to change."""
        found = await queries.pages_of(self.db, self.owner_user_id, [page_id], own=True)
        if not found:
            raise PageNotFoundError(f"Page {page_id} not found")
        return found[0]

    async def preview(self, page_id: int) -> TilePage:
        """A page the owner can show, as her tile would draw it now. A
        question is not asked for it: that is a turn of her model."""
        found = await queries.pages_of(self.db, self.owner_user_id, [page_id])
        if not found:
            raise PageNotFoundError(f"Page {page_id} not found")
        page = found[0]
        if page.board:
            return boards.board_page(page, await boards.bugs_board(self.db, found))
        text = ASKED_IN_A_CALL if page.asks else page.text
        return TilePage(title=page.title, text=text)

    async def add(self, page: PageIn) -> MeetingPage:
        """``page``, made the owner's."""
        kept = MeetingPage(owner_user_id=self.owner_user_id, title=page.title)
        await self._take(kept, page)
        self.db.add(kept)
        await self.db.commit()
        return kept

    async def edit(self, page_id: int, page: PageIn) -> MeetingPage:
        """The page as ``add`` would make it now."""
        kept = await self.get(page_id)
        await self._take(kept, page)
        await self.db.commit()
        return kept

    async def send(self, page_id: int, figures: StepsIn) -> MeetingPage:
        """``figures`` in place of those a steps page draws."""
        page = await self.get(page_id)
        if page.board != "steps":
            raise PageRefusedError(f"{page.title} is not a steps page")
        page.figures, page.figures_at = figures.model_dump(), utcnow()
        await self.db.commit()
        return page

    async def _take(self, kept: MeetingPage, page: PageIn) -> None:
        """What ``page`` says, its title checked, on ``kept``."""
        if page.board and page.board not in boards.offered():
            raise PageRefusedError("This app has no tracker to draw bugs from")
        # Kept as it was, there is nothing to refuse: two may share one already.
        title = page.title.strip()
        if kept.id is None or title != kept.title:
            title = await self._title(page.title, kept.id)
        kept.sqlmodel_update(
            page.model_dump() | {"title": title, "text": page.text.strip()}
        )
        if kept.board:  # drawn as it is: nothing to ask
            kept.asks, kept.every_seconds = False, 0
        if kept.every_seconds:
            kept.every_seconds = max(kept.every_seconds, LEAST_ASK_SECONDS)

    async def remove(self, page_id: int) -> None:
        """The page, and its place in every choice it was in."""
        page = await self.get(page_id)
        for choice in await queries.every_choice_with(self.db, page_id):
            choice.page_ids = [i for i in choice.page_ids if i != page_id]
        await self.db.delete(page)
        await self.db.commit()

    async def choose(
        self, meeting_id: int | None, page_ids: list[int], seconds: int = PAGE_SECONDS
    ) -> MeetingPageChoice:
        """``meeting_id`` (None: by default) shows ``page_ids`` in turn,
        each for ``seconds`` (one page is held still; none: stopped, the
        default too). A meeting's choice is kept as its owner's."""
        owner = await self._meeting_owner(meeting_id)
        found = await queries.pages_of(self.db, self.owner_user_id, page_ids)
        if missing := set(page_ids) - {p.id for p in found}:
            raise PageNotFoundError(f"Page {min(missing)} not found")
        choice = await queries.choice_of(self.db, owner, meeting_id)
        choice = choice or MeetingPageChoice(owner_user_id=owner, meeting_id=meeting_id)
        choice.page_ids = list(page_ids)
        choice.seconds = max(seconds, LEAST_PAGE_SECONDS)
        self.db.add(choice)
        await self.db.commit()
        return choice

    async def clear(self, meeting_id: int | None) -> None:
        """``meeting_id`` (None: the default) has no choice of its own: a
        meeting shows the default again."""
        if (choice := await self.choice(meeting_id)) is not None:
            await self.db.delete(choice)
            await self.db.commit()

    async def _meeting_owner(self, meeting_id: int | None) -> int | None:
        """Whose a choice for ``meeting_id`` is: the meeting's owner, once
        the caller is let see it (``MeetingNotFoundError`` if not); with
        no meeting, the caller's."""
        if meeting_id is None:
            return self.owner_user_id
        meeting = await MeetingsService(self.db, self.owner_user_id).get(meeting_id)
        return meeting.owner_user_id

    async def _title(self, title: str, page_id: int | None = None) -> str:
        """A page's title as kept: trimmed, never empty, and none of the
        pages it can be shown beside called the same, as it would be said."""
        if not (kept := title.strip()[:MOST_TITLE_CHARS]):
            raise PageRefusedError("A page needs a title")
        if any(
            spoken_key(taken) == spoken_key(kept) and taken_id != page_id
            for taken_id, taken in await queries.titles_beside(
                self.db, self.owner_user_id
            )
        ):
            raise PageRefusedError(f"There is a page called {kept} already")
        return kept


def pages_named(pages: list[MeetingPage], titles: list[str]) -> list[int]:
    """The ids of ``pages`` by title, as said ("top bugs"), in that order.
    Of two with one title (kept before it was refused), the owner's own."""
    own_last = sorted(pages, key=lambda p: p.owner_user_id is not None)
    by_title = {spoken_key(p.title): p.id for p in own_last}
    # Cut as a title is where it is kept.
    said = {t: spoken_key(t.strip()[:MOST_TITLE_CHARS]) for t in titles}
    if missing := [t for t, key in said.items() if key not in by_title]:
        raise PageNotFoundError(f"No page called {', '.join(missing)}")
    return [by_title[said[t]] for t in titles]  # type: ignore[misc]


def page_kind(page: MeetingPage) -> str:
    """What a page is: text, or a question and how often it is asked."""
    if page.board:
        return BOARDS[page.board]
    if not page.asks:
        return "Text"
    if not page.every_seconds:
        return "Question"
    return f"Question, every {format_span(page.every_seconds)}"


def choice_line(choice: MeetingPageChoice, pages: list[MeetingPage]) -> str:
    """One choice in a line: whose (the default, or a meeting), which
    pages, and how long each where they take turns."""
    whose = "Default" if choice.meeting_id is None else f"Meeting {choice.meeting_id}"
    shown = [p.title for p in chosen_pages(choice.page_ids, pages)]
    if not shown:
        return f"{whose}: no pages"
    every = f", every {choice.seconds}s" if len(shown) > 1 else ""
    return f"{whose}: {', '.join(shown)}{every}"
