"""What a board page draws (``MeetingPage.board``), with no model asked:
figures read from another service's tables where the stack has it, or
those sent to the page."""

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.discovery import optional
from app.services.meetings.models import (
    BOARDS,
    Board,
    BoardRow,
    BoardStat,
    MeetingPage,
    TilePage,
)

TRACKER = "app.services.tracker.service"
NO_TRACKER = "This app has no tracker"
NO_FIGURES = "No figures sent yet"


def offered() -> dict[str, str]:
    """The boards this stack can draw, by name."""
    tracked = optional(TRACKER) is not None
    return {k: v for k, v in BOARDS.items() if k != "bugs" or tracked}


async def bugs_board(db: AsyncSession, pages: list[MeetingPage]) -> Board | None:
    """Open, new and closed bugs against the week before, over the weeks'
    new and closed; None where none of ``pages`` draws them, or the stack
    has no tracker."""
    if not any(page.board == "bugs" for page in pages):
        return None
    if (read := optional(TRACKER, "bug_weeks")) is None:
        return None
    found = await read(db)
    return Board(
        stats=[
            BoardStat(
                label="Open",
                value=found.open,
                was=found.open_before,
                # Only more open bugs than a week ago is bad news.
                alarm=found.open > found.open_before,
            ),
            BoardStat(label="New", value=found.opened[-1], was=found.opened[-2]),
            BoardStat(label="Closed", value=found.closed[-1], was=found.closed[-2]),
        ],
        rows=[
            BoardRow(label="New", values=found.opened),
            BoardRow(label="Closed", values=found.closed),
        ],
        note="" if found.synced else "Nothing synced yet",
    )


def steps_board(page: MeetingPage) -> Board | None:
    """The figures last sent to the page; None before any."""
    if page.figures is None:
        return None
    return Board(steps=page.figures["steps"], note=page.figures["note"])


def board_page(page: MeetingPage, bugs: Board | None) -> TilePage:
    """A board page as drawn, saying why where there is nothing to draw it
    from (the tracker since removed, or nothing sent yet)."""
    if page.board == "steps":
        board, missing = steps_board(page), NO_FIGURES
    else:
        board, missing = bugs, NO_TRACKER
    return TilePage(title=page.title, text="" if board else missing, board=board)
