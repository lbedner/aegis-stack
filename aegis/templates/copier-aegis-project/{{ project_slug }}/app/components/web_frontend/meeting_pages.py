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
    page_kind,
)

# The meetings a choice of its own is offered for: the latest.
LATEST = 20


async def pages_context(db: AsyncSession) -> dict[str, Any]:
    """The pages and the choices made."""
    svc = PagesService(db, None)
    pages, choices = await svc.pages(), await svc.choices()
    shown = await svc.in_choices(choices)
    return {
        "pages": [
            {"id": p.id, "title": p.title, "kind": page_kind(p), "text": p.text}
            for p in pages
        ],
        "choices": [
            {"line": choice_line(c, shown), "meeting_id": c.meeting_id} for c in choices
        ],
    }


async def choose_context(svc: PagesService) -> dict[str, Any]:
    """What Show pages asks from: the pages, the meetings a choice of its
    own can be made for, and how long each shows unless said."""
    meetings = await MeetingsService(svc.db, None).list_meetings(LATEST)
    return {
        "pages": await svc.pages(),
        "meetings": [
            {
                "id": m.id,
                "name": f"Meeting {m.id}: {m.name}" if m.title else m.name,
            }
            for m in meetings
        ],
        "seconds": PAGE_SECONDS,
    }
