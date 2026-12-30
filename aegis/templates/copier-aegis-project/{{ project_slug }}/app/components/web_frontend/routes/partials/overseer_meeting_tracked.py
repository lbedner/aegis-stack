"""A meeting's Tracked tab in Overseer's drawer: the cards it proposed to the
tracker, decided where they are read, and the meeting sorted again. Mounted
by ``routes/pages.py`` behind Overseer's gate."""

from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import HTMLResponse

from app.components.web_frontend.overseer_live import Marked
from app.components.web_frontend.overseer_meetings import PARTIALS
from app.components.web_frontend.rendering import fragment
from app.components.web_frontend.routes.partials.changes import card_views
from app.components.web_frontend.routes.partials.overseer_meetings import Every
from app.services.meetings.deps import as_http
from app.services.meetings.service import (
    MeetingsService,
    proposed_by,
    sort_again,
    tracked_state,
)
from app.services.shared.deps import get_owner_user_id

router = APIRouter(prefix=PARTIALS)
Viewer = Annotated[int | None, Depends(get_owner_user_id)]


async def _tab(
    svc: MeetingsService, meeting_id: int, viewer: int | None, since: str
) -> HTMLResponse:
    """The cards are the meeting's owner's to decide: another admin reads
    them. While it is being sorted there are none to show."""
    state = await tracked_state(svc, meeting_id)
    rows = [] if state.sorting else await proposed_by(svc, meeting_id)
    cards = await card_views(svc.db, rows, viewer=viewer)
    return HTMLResponse(
        fragment(
            "pages/overseer/meetings/_tracked_body.html",
            record=state,
            cards=cards,
            theirs=any(card.theirs and card.status == "pending" for card in cards),
            url=f"{PARTIALS}/{meeting_id}/tracked",
            base=f"{PARTIALS}/{meeting_id}",
            since=since,
        )
    )


@router.get("/{meeting_id}/tracked", response_class=HTMLResponse)
async def tracked(
    meeting_id: int, svc: Every, viewer: Viewer, since: Marked
) -> HTMLResponse:
    with as_http():
        return await _tab(svc, meeting_id, viewer, since)


@router.post("/{meeting_id}/tracked", response_class=HTMLResponse)
async def sort(
    meeting_id: int, svc: Every, viewer: Viewer, since: Marked
) -> HTMLResponse:
    with as_http():
        await sort_again(svc, meeting_id)
        return await _tab(svc, meeting_id, viewer, since)
