"""What a meeting proposed to the tracker, over HTTP: its cards, each with
the lines it came from, and the meeting sorted again. An operator's, as the
tracker's changes are; a card is decided over the change queue's routes."""

from fastapi import APIRouter, Depends, status

from app.services.meetings.deps import as_http, get_every_owners_meetings
from app.services.meetings.service import (
    MeetingsService,
    TrackedRecord,
    read_tracked,
    sort_again,
)
from app.services.shared.deps import get_admin_actor, get_admin_reader

admin_router = APIRouter(prefix="/meetings/admin", tags=["meetings"])


@admin_router.get(
    "/{meeting_id}/tracked",
    response_model=TrackedRecord,
    dependencies=[Depends(get_admin_reader)],
)
async def tracked(
    meeting_id: int, svc: MeetingsService = Depends(get_every_owners_meetings)
) -> TrackedRecord:
    """Its cards, and how the last pass over it went."""
    with as_http():
        return await read_tracked(svc, meeting_id)


@admin_router.post(
    "/{meeting_id}/tracked",
    response_model=TrackedRecord,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(get_admin_actor)],
)
async def sort(
    meeting_id: int, svc: MeetingsService = Depends(get_every_owners_meetings)
) -> TrackedRecord:
    """Sort it again in the background, in place of its undecided cards."""
    with as_http():
        await sort_again(svc, meeting_id)
        return await read_tracked(svc, meeting_id)
