"""The reads behind pages: the pages an owner sees, the choice a meeting
(or an owner, by default) made, and what a meeting shows now."""

from typing import Any

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.meetings.domains.pages.boards import bugs_board
from app.services.meetings.models import (
    Meeting,
    MeetingPage,
    MeetingPageChoice,
    PagesShown,
)
from app.services.shared.queries import owner_clause

PAGE_OWNER = col(MeetingPage.owner_user_id)
CHOICE_OWNER = col(MeetingPageChoice.owner_user_id)
CHOICE_MEETING = col(MeetingPageChoice.meeting_id)


def _seen_by(owner_user_id: int | None) -> Any:
    """The owner's pages and those with no owner (the terminal's and
    Overseer's), which every meeting can show."""
    if owner_user_id is None:
        return PAGE_OWNER.is_(None)
    return (PAGE_OWNER == owner_user_id) | PAGE_OWNER.is_(None)


async def pages_of(
    db: AsyncSession,
    owner_user_id: int | None,
    ids: list[int] | None = None,
    *,
    own: bool = False,
) -> list[MeetingPage]:
    """The pages the owner sees (``own``: only theirs; None: those with no
    owner), oldest first; only ``ids`` where given."""
    seen = owner_clause(PAGE_OWNER, owner_user_id) if own else _seen_by(owner_user_id)
    query = select(MeetingPage).where(seen)
    if ids is not None:
        query = query.where(col(MeetingPage.id).in_(ids))
    return list((await db.exec(query.order_by(col(MeetingPage.id)))).all())


async def titles_beside(
    db: AsyncSession, owner_user_id: int | None
) -> list[tuple[int | None, str]]:
    """The id and title of each page one of the owner's can be shown beside:
    one with no owner is shown beside anyone's."""
    query = select(MeetingPage.id, MeetingPage.title)
    if owner_user_id is not None:
        query = query.where(_seen_by(owner_user_id))
    return list((await db.exec(query)).all())


async def choices_of(
    db: AsyncSession, owner_user_id: int | None
) -> list[MeetingPageChoice]:
    """The owner's default and their meetings' choices (None: the default
    with no owner and every meeting's), the default first."""
    if owner_user_id is None:
        mine = CHOICE_OWNER.is_(None) | CHOICE_MEETING.is_not(None)
    else:
        mine = CHOICE_OWNER == owner_user_id
    query = select(MeetingPageChoice).where(mine)
    query = query.order_by(CHOICE_MEETING.is_not(None), CHOICE_MEETING)
    return list((await db.exec(query)).all())


async def every_choice_with(db: AsyncSession, page_id: int) -> list[MeetingPageChoice]:
    """Every choice ``page_id`` is in, whoever made it."""
    # ponytail: reads every choice (one per meeting that chose); a JSON
    # contains is per dialect, so filter in SQL if the table ever grows.
    found = (await db.exec(select(MeetingPageChoice))).all()
    return [c for c in found if page_id in c.page_ids]


async def choice_of(
    db: AsyncSession, owner_user_id: int | None, meeting_id: int | None
) -> MeetingPageChoice | None:
    """The choice of ``meeting_id`` (one per meeting, whoever made it), or
    with None, the owner's default."""
    if meeting_id is not None:
        query = select(MeetingPageChoice).where(CHOICE_MEETING == meeting_id)
    else:
        query = select(MeetingPageChoice).where(
            owner_clause(CHOICE_OWNER, owner_user_id), CHOICE_MEETING.is_(None)
        )
    return (await db.exec(query)).first()


async def shown(db: AsyncSession, meeting_id: int) -> PagesShown | None:
    """What ``meeting_id`` shows now: its own choice (none, where it chose
    none: stopped), else its owner's default, else the default with no
    owner; its pages in order, those since removed left out. None where
    that leaves no page. Two reads (the choices, then their pages), and
    a board's figures where a page shows them."""
    owner = select(Meeting.owner_user_id).where(Meeting.id == meeting_id)
    defaults = (CHOICE_OWNER == owner.scalar_subquery()) | CHOICE_OWNER.is_(None)
    query = select(MeetingPageChoice).where(
        (CHOICE_MEETING == meeting_id) | (CHOICE_MEETING.is_(None) & defaults)
    )
    found = (await db.exec(query)).all()
    # Its own first, then its owner's default, then the one with no owner.
    choice = min(
        found,
        key=lambda c: (c.meeting_id is None, c.owner_user_id is None),
        default=None,
    )
    if choice is None or not choice.page_ids:
        return None
    if kept := chosen_pages(choice.page_ids, await pages_in(db, choice.page_ids)):
        bugs = None
        if any(page.board == "bugs" for page in kept):
            bugs = await bugs_board(db)
        return PagesShown(pages=kept, seconds=choice.seconds, bugs=bugs)
    return None


async def pages_in(db: AsyncSession, ids: list[int]) -> list[MeetingPage]:
    """The pages ``ids``, whoever's: those a choice shows."""
    query = select(MeetingPage).where(col(MeetingPage.id).in_(ids))
    return list((await db.exec(query)).all())


def chosen_pages(page_ids: list[int], pages: list[MeetingPage]) -> list[MeetingPage]:
    """``page_ids`` as pages, in order, those no longer there left out."""
    by_id = {p.id: p for p in pages}
    return [by_id[i] for i in page_ids if i in by_id]
