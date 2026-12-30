"""``meetings tracked``: what a meeting proposed to the tracker, from the
terminal. A card is decided with ``changes approve`` and ``changes reject``."""

import typer

from app.cli import theme
from app.cli.changes_cli import show
from app.core.db import get_async_session
from app.services.meetings.service import (
    MeetingNotFoundError,
    MeetingsService,
    NothingToWriteError,
    read_tracked,
    sorting,
)

console = theme.console()


async def tracked(
    meeting_id: int = typer.Argument(..., help="The meeting's id"),
    again: bool = typer.Option(
        False, "--again", help="Sort it again first, in place of its undecided cards"
    ),
) -> None:
    """What a meeting proposed to the tracker, each with the lines it came
    from."""
    try:
        if again:
            async with get_async_session() as session:
                sort = await sorting(MeetingsService(session, None), meeting_id)
            await sort(meeting_id)
        async with get_async_session() as session:
            record = await read_tracked(MeetingsService(session, None), meeting_id)
    except (MeetingNotFoundError, NothingToWriteError) as exc:
        theme.fail(str(exc))
    for card in record.cards:
        show(card)
    if record.error:
        theme.fail(f"Not sorted: {record.error}")
    if not record.cards:
        console.print("Nothing proposed.")
