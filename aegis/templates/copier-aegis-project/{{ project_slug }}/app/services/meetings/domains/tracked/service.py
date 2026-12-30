"""What a meeting proposed to the place its work is tracked, as Overseer, the
API and the terminal read it, and having it sorted again. Only with the
tracker service."""

from collections.abc import Awaitable, Callable

from pydantic import BaseModel

from app.core.concurrency import background
from app.services import change_queue
from app.services.change_queue.schemas import PendingChangeResponse
from app.services.meetings.domains.bot.after import sorter
from app.services.meetings.domains.tracked import queries
from app.services.meetings.models import NOT_DONE
from app.services.meetings.service import MeetingsService, NothingToWriteError
from app.services.tracker.service import TrackerService

# The meetings this process is sorting now.
SORTING: set[int] = set()


class TrackedState(BaseModel):
    """How a meeting's last pass went, and whether it can have another."""

    error: str | None
    model_name: str | None
    sorting: bool
    can_sort: bool


class TrackedRecord(TrackedState):
    """With its cards, those it took back left out."""

    cards: list[PendingChangeResponse]


async def tracked_state(svc: MeetingsService, meeting_id: int) -> TrackedState:
    meeting = await svc.get(meeting_id)
    # Before what it writes is read: one done meanwhile is still followed.
    running = meeting_id in SORTING
    last = await queries.last_pass(svc.db, meeting_id)
    ready = not running and sorter() is not None and meeting.status not in NOT_DONE
    return TrackedState(
        error=last.error if last else None,
        model_name=last.model_name if last else None,
        sorting=running,
        can_sort=ready
        and await queries.anything_said(svc.db, meeting_id)
        and bool(await TrackerService(svc.db).sources()),
    )


async def proposed_by(
    svc: MeetingsService, meeting_id: int
) -> list[change_queue.PendingChange]:
    """The changes the meeting proposed, those it took back left out. Whether
    the caller may see it is ``tracked_state``'s to say first."""
    return [
        row
        for _, row in await queries.changes_of(svc.db, [meeting_id])
        if change_queue.outcome_of(row) != "withdrawn"
    ]


async def read_tracked(svc: MeetingsService, meeting_id: int) -> TrackedRecord:
    state = await tracked_state(svc, meeting_id)
    cards = await change_queue.cards(svc.db, await proposed_by(svc, meeting_id))
    return TrackedRecord(**state.model_dump(), cards=cards)


async def sorting(
    svc: MeetingsService, meeting_id: int
) -> Callable[[int], Awaitable[None]]:
    """What sorts the meeting, where it can be sorted now."""
    state = await tracked_state(svc, meeting_id)
    sort = sorter()
    if sort is None or not state.can_sort:
        raise NothingToWriteError(
            "This meeting cannot be sorted now: it takes a model to ask, a source "
            "in the tracker, and a finished meeting where something was said"
        )
    return sort


async def sort_again(svc: MeetingsService, meeting_id: int) -> None:
    """Start sorting the meeting again, in the background."""
    sort = await sorting(svc, meeting_id)
    SORTING.add(meeting_id)
    background(sort(meeting_id))
