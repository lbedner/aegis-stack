"""Actions for the Overseer Tracker page: add a source, sync one now, remove
one, open an item in the drawer, and propose a change to one. Mounted by ``routes/pages.py`` at
``overseer_tracker.PARTIALS``; every write goes through ``TrackerService`` on
the request's session. A change is filed on the approval queue and its card
shown to approve: nothing is sent before that.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, Response, StreamingResponse

from app.components.web_frontend import overseer_tracker
from app.components.web_frontend.overseer_access import overseer_actor
from app.components.web_frontend.overseer_live import event_stream
from app.components.web_frontend.rendering import (
    dialog,
    form_fields,
    or_404,
    with_toast,
)
from app.components.web_frontend.routes.partials.changes import FORM, card_views
from app.core.formatting import refusals
from app.services import change_queue
from app.services.shared.deps import Actor, get_owner_user_id
from app.services.tracker.deps import get_tracker_service
from app.services.tracker.service import (
    SourceConfiguredError,
    SourceNameError,
    SourceNotFoundError,
    SyncFailedError,
    SyncUnderWayError,
    TrackerService,
)

router = APIRouter(prefix=overseer_tracker.PARTIALS)
Tracker = Annotated[TrackerService, Depends(get_tracker_service)]


async def _overview(
    request: Request, service: TrackerService, said: str, tone: str = "ok"
) -> Response:
    """The Overview drawn again (``#tracker-overview``), and what happened."""
    context = await overseer_tracker.overview(service)
    page = dialog(request, "pages/overseer/tracker/_overview.html", **context)
    return with_toast(page, said, tone)


@router.post("/sources", response_class=HTMLResponse)
async def add_source(
    request: Request,
    service: Tracker,
    location: Annotated[str, Form()] = "",
    actor: Actor = Depends(overseer_actor),
) -> Response:
    """Keep a repo in sync, read with the viewer's connected GitHub account
    where they have one."""
    try:
        source = await service.add_source("github", location, actor.id)
    except SourceNameError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return await _overview(request, service, f"Added {source.location}: sync it now")


@router.post("/sources/{source_id}/sync", response_class=HTMLResponse)
async def sync_source(request: Request, source_id: int, service: Tracker) -> Response:
    """Read a source again now. One that could not be read is drawn with why."""
    try:
        source = await service.sync(source_id)
    except SyncUnderWayError as exc:
        return await _overview(request, service, str(exc))
    except (SourceNotFoundError, SyncFailedError) as exc:
        return await _overview(request, service, str(exc), "error")
    return await _overview(request, service, f"{source.location} is up to date")


@router.get("/sources/{source_id}/confirm-remove", response_class=HTMLResponse)
async def confirm_remove(
    request: Request, source_id: int, service: Tracker
) -> Response:
    context = or_404(await overseer_tracker.confirm_context(service, source_id))
    return dialog(request, "pages/overseer/_confirm.html", **context)


@router.delete("/sources/{source_id}", status_code=204)
async def remove_source(source_id: int, service: Tracker) -> Response:
    try:
        await service.remove_source(source_id)
    except SourceNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except SourceConfiguredError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return Response(status_code=204)


@router.get("/{section}/events", include_in_schema=False)
async def section_events(section: str, request: Request) -> StreamingResponse:
    """What a section shows, while it is open."""
    if section not in overseer_tracker.LIVE:
        raise HTTPException(status_code=404)
    return event_stream(overseer_tracker.events(section, request.query_params))


@router.get("/items/{source_id}/{number}/drawer", response_class=HTMLResponse)
async def item_drawer(
    request: Request, source_id: int, number: int, service: Tracker
) -> Response:
    context = or_404(await overseer_tracker.item_context(service, source_id, number))
    return dialog(request, "pages/overseer/tracker/_drawer.html", **context)


@router.get("/changes/{source_id}/{change_type}", response_class=HTMLResponse)
async def change_form(
    request: Request,
    source_id: int,
    change_type: str,
    service: Tracker,
    item: str | None = None,
    milestone: str | None = None,
) -> Response:
    form, _ = or_404(
        await overseer_tracker.change_form(
            service, source_id, change_type, item=item, milestone=milestone
        )
    )
    return dialog(request, FORM, **form, errors=[])


@router.post("/changes/{source_id}/{change_type}", response_class=HTMLResponse)
async def propose_change(
    request: Request,
    source_id: int,
    change_type: str,
    service: Tracker,
    item: str | None = None,
    milestone: str | None = None,
    owner: int | None = Depends(get_owner_user_id),
) -> Response:
    """File the change and answer with its card, to approve or turn down there
    and then; left alone, it waits on the Overview. Refused, the form comes
    back as typed, with why."""
    form, payload = or_404(
        await overseer_tracker.change_form(
            service,
            source_id,
            change_type,
            item=item,
            milestone=milestone,
            typed=await form_fields(request),
        )
    )
    try:
        row = await change_queue.propose(
            service.db, change_type, payload, owner_user_id=owner
        )
    except ValueError as exc:
        return dialog(request, FORM, 422, **form, errors=refusals(exc))
    (card,) = await card_views(service.db, [row])
    await service.db.commit()
    return dialog(request, "pages/overseer/tracker/_proposed.html", card=card)
