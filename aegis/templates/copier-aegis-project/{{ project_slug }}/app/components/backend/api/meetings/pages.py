"""Her pages over HTTP: the caller's pages (``get_pages_service``), made,
edited and removed, and which of them a meeting shows, or with no
``meeting_id``, every meeting that chose none. In before the meeting
routes: ``pages`` is not a meeting id."""

from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel

from app.services.meetings.deps import as_http, get_pages_service
from app.services.meetings.service import (
    PAGE_SECONDS,
    MeetingPage,
    MeetingPageChoice,
    PageIn,
    PagesService,
    StepsIn,
    TilePage,
)

router = APIRouter(prefix="/meetings/pages", tags=["meetings"])
Pages = Depends(get_pages_service)


class ChoiceIn(BaseModel):
    """The pages shown in turn, each for ``seconds``; none: stopped."""

    page_ids: list[int]
    seconds: int = PAGE_SECONDS


@router.get("", response_model=list[MeetingPage])
async def pages(svc: PagesService = Pages) -> list[MeetingPage]:
    """The caller's pages, oldest first."""
    return await svc.pages()


@router.post("", response_model=MeetingPage, status_code=status.HTTP_201_CREATED)
async def add(body: PageIn, svc: PagesService = Pages) -> MeetingPage:
    with as_http():
        return await svc.add(body)


@router.get("/choice", response_model=MeetingPageChoice | None)
async def choice(
    meeting_id: int | None = None, svc: PagesService = Pages
) -> MeetingPageChoice | None:
    """What ``meeting_id`` (none: the default) chose, if it chose."""
    return await svc.choice(meeting_id)


@router.put("/choice", response_model=MeetingPageChoice)
async def choose(
    body: ChoiceIn, meeting_id: int | None = None, svc: PagesService = Pages
) -> MeetingPageChoice:
    with as_http():
        return await svc.choose(meeting_id, body.page_ids, body.seconds)


@router.delete("/choice", status_code=status.HTTP_204_NO_CONTENT)
async def clear(meeting_id: int | None = None, svc: PagesService = Pages) -> Response:
    """``meeting_id`` shows the default again (none: no default)."""
    await svc.clear(meeting_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put("/{page_id}", response_model=MeetingPage)
async def edit(page_id: int, body: PageIn, svc: PagesService = Pages) -> MeetingPage:
    with as_http():
        return await svc.edit(page_id, body)


@router.put("/{page_id}/figures", response_model=MeetingPage)
async def send(page_id: int, body: StepsIn, svc: PagesService = Pages) -> MeetingPage:
    """What a steps page draws, in place of what was sent before."""
    with as_http():
        return await svc.send(page_id, body)


@router.delete("/{page_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove(page_id: int, svc: PagesService = Pages) -> Response:
    with as_http():
        await svc.remove(page_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{page_id}/preview", response_model=TilePage)
async def preview(page_id: int, svc: PagesService = Pages) -> TilePage:
    """The page as her tile would draw it now."""
    with as_http():
        return await svc.preview(page_id)
