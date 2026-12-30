"""What a meeting, a guide and a series announce as they change
(``app.core.series_changes``), which the pages that show them follow, in
whichever process the bot runs; and the work under way on one, marked
while it goes."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TypeVar

from app.components.runner.runs import RUNS
from app.core.series_changes import announce

# A meeting in the list stands differently, or a guide or a series is no
# longer being written: rare enough that one name says all three.
MEETINGS = "meetings"
Key = TypeVar("Key")


def meeting(meeting_id: int) -> str:
    """One meeting: its status, its transcript, what the bot did, its
    notes written, its questions cleaned up or its talk sorted into
    tracked work."""
    return f"meeting:{meeting_id}"


def shown_with(meeting_id: int) -> set[str]:
    """All that a page showing the meeting follows: it, and the runs asked
    of what was said in it."""
    return {meeting(meeting_id), RUNS}


@asynccontextmanager
async def under_way(going: set[Key], key: Key, name: str) -> AsyncIterator[None]:
    """``key`` among those ``going`` in this process while inside; ``name``
    announced once it is not, however it ended."""
    going.add(key)
    try:
        yield
    finally:
        going.discard(key)
        await announce(name)


async def moved(*meeting_ids: int) -> None:
    """These meetings' status changed, and is saved: their pages are told,
    and the list of them."""
    for name in (*map(meeting, meeting_ids), MEETINGS):
        await announce(name)
