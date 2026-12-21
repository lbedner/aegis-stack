"""Overseer > Meetings > Pages: the pages her tile shows in a call between
answers (``domains.pages``), each made, edited and removed here; and
which of them every meeting shows by default, or one meeting of its own.
Made here, a page has no owner, as the terminal makes it."""

from typing import Any

from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.meetings.service import (
    PAGE_SECONDS,
    MeetingsService,
    PagesService,
    choice_line,
)

# The meetings a choice of its own is offered for: the latest.
LATEST = 20


async def pages_context(db: AsyncSession) -> dict[str, Any]:
    """The pages, the choices made and the meetings one can be made for."""
    svc = PagesService(db, None)
    pages, choices = await svc.pages(), await svc.choices()
    shown = await svc.in_choices(choices)
    meetings = await MeetingsService(db, None).list_meetings(LATEST)
    return {
        "pages": pages,
        "choices": [
            {"line": choice_line(c, shown), "meeting_id": c.meeting_id} for c in choices
        ],
        "meetings": [
            {"id": m.id, "name": f"Meeting {m.id}: {m.title or m.url}"}
            for m in meetings
        ],
        "seconds": PAGE_SECONDS,
    }
