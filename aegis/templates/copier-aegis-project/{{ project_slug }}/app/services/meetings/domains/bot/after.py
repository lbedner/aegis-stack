"""What a meeting comes to once the bot is out of it: its notes, its
questions cleaned up, each person's guide, its series, and what goes to the
tracker, in that order (the guides and the series read the notes)."""

from collections.abc import Awaitable, Callable

from app.core.discovery import optional
from app.services.meetings.domains.moments.tidy import cleaner
from app.services.meetings.domains.people.service import guides_writer
from app.services.meetings.domains.series.service import themes_writer
from app.services.meetings.service import notes_writer

# Only with the tracker service, and a model to ask.
SORTER = "app.services.meetings.domains.tracked.sorter"


def sorter() -> Callable[[int], Awaitable[None]] | None:
    """What proposes a meeting's talk as tracked work, where the stack has
    both."""
    return optional(SORTER, "sort_meeting")


async def write_up(meeting_id: int) -> None:
    """Each in turn, where the stack has what it takes to write it. One that
    fails keeps why, and the next still runs."""
    for writer in (notes_writer, cleaner, guides_writer, themes_writer, sorter):
        if (write := writer()) is not None:
            await write(meeting_id)
