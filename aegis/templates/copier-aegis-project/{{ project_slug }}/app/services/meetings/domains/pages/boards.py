"""What a board page draws (``MeetingPage.board``): figures read from
another service's tables where the stack has it, so no model is asked."""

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


def offered() -> dict[str, str]:
    """The boards this stack can draw, by name."""
    return BOARDS if optional(TRACKER) is not None else {}


async def bugs_board(db: AsyncSession) -> Board | None:
    """Open, new and closed bugs against the week before, over the weeks'
    new and closed; None where the stack has no tracker."""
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


def board_page(page: MeetingPage, bugs: Board | None) -> TilePage:
    """A board page as drawn, saying why where there is nothing to draw it
    from (the tracker since removed)."""
    text = NO_TRACKER if bugs is None else ""
    return TilePage(title=page.title, text=text, board=bugs)
