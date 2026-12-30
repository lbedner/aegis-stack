"""Actions for the Overseer Meetings page: the bot sent from there, one
meeting in the drawer (live, with which speaker is me and the notes
written again, as the Meetings page has them), the bot asked to leave it,
and the meeting deleted; and one person's guide, its owner's note kept
and the guide written again; and a meeting's threads, loaded into its
drawer; and one series, written again; and one meeting on a calendar;
and who owns what nobody pressed send for: a meeting nobody owns given to
someone, an agent's calendar meetings' default owner; and the pages her
tile shows between answers, by default or in one meeting. Mounted by ``routes/pages.py`` behind
Overseer's gate; the admin reads and writes every owner's meetings (``Every``), and
a meeting the admin sends is the admin's own (``Mine``).
"""

from collections.abc import Awaitable, Callable
from inspect import isawaitable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, Response, StreamingResponse

from app.components.web_frontend import overseer_meetings
from app.components.web_frontend.meeting_agents import agents_context
from app.components.web_frontend.meeting_pages import choose_context, pages_context
from app.components.web_frontend.overseer_live import (
    Marked,
    Since,
    event_stream,
    rings,
)
from app.components.web_frontend.rendering import (
    dialog,
    fragment,
    go_to,
    viewer_zone,
)
from app.components.web_frontend.routes.meetings import (
    meeting_context,
    meeting_routes,
    send_and_open,
)
from app.services.meetings.deps import (
    as_http,
    get_every_owners_meetings,
    get_every_owners_people,
    get_every_owners_series,
    get_meetings_service,
    get_unowned_pages,
    picture_response,
    take_picture,
)
from app.services.meetings.service import (
    MEETINGS,
    PAGE_SECONDS,
    AgentImageError,
    GuideRecord,
    MeetingNotFoundError,
    MeetingPage,
    MeetingsService,
    PageIn,
    PageNotFoundError,
    PageRefusedError,
    PagesService,
    PeopleService,
    SeriesRecord,
    SeriesService,
    Switch,
    asks_about,
    board_offered,
    clear_image,
    entry_of,
    meeting_threads,
    preview_document,
    set_default_owner,
    set_switch,
)
from app.services.meetings.service import give as give_away

PREFIX = overseer_meetings.PARTIALS
router = APIRouter(prefix=PREFIX)
Every = Annotated[MeetingsService, Depends(get_every_owners_meetings)]
Mine = Annotated[MeetingsService, Depends(get_meetings_service)]
People = Annotated[PeopleService, Depends(get_every_owners_people)]
Series = Annotated[SeriesService, Depends(get_every_owners_series)]
Pages = Annotated[PagesService, Depends(get_unowned_pages)]


@router.get("/events", include_in_schema=False)
async def meetings_stream() -> StreamingResponse:
    """The list and its figures, while the Meetings page is open."""
    return event_stream(overseer_meetings.meetings_events())


DRAWER = "pages/overseer/meetings/_drawer.html"
BODY = "pages/overseer/meetings/_drawer_body.html"
GUIDE = "pages/overseer/meetings/_guide.html"
GUIDE_BODY = "pages/overseer/meetings/_guide_body.html"
THREADS = "pages/overseer/meetings/_threads_body.html"
SERIES = "pages/overseer/meetings/_series_drawer.html"
SERIES_BODY = "pages/overseer/meetings/_series_body.html"
EVENT = "pages/overseer/meetings/_event_drawer.html"
AGENTS = "pages/overseer/meetings/_agents.html"
PAGES = "pages/overseer/meetings/_pages.html"


@router.post("")
async def send(
    svc: Mine,
    url: Annotated[str, Form()] = "",
    bot_name: Annotated[str, Form()] = "",
    agent: Annotated[str, Form()] = "",
) -> Response:
    """Send the bot as the admin, as the agent picked, then open its meeting
    in the drawer."""
    return await send_and_open(
        svc,
        url,
        bot_name,
        PREFIX,
        overseer_meetings.meeting_url,
        agent or None,
    )


@router.get("/{meeting_id}/drawer", response_class=HTMLResponse)
async def drawer(
    request: Request, meeting_id: int, svc: Every, line: int | None = None
) -> Response:
    """The meeting, at ``line`` (a search hit's) when given."""
    context = await meeting_context(svc, meeting_id) | {"prefix": PREFIX}
    context |= await overseer_meetings.owner_context(svc)
    return dialog(request, DRAWER, **context, hit_line=line)


# The drawer's live part: re-read while the bot is in or the notes are being
# written; the bot asked to leave, which speaker the owner is, the notes
# written again, the same routes as the Meetings page's.
meeting_routes(
    router,
    get_every_owners_meetings,
    BODY,
    PREFIX,
    overseer_meetings.owner_context,
)


@router.post("/{meeting_id}/owner", response_class=HTMLResponse)
async def give(
    meeting_id: int, svc: Every, user_id: Annotated[int, Form()]
) -> HTMLResponse:
    """Give a meeting nobody owns to someone, its people and notes with it."""
    with as_http():
        await give_away(svc.db, await svc.get(meeting_id), user_id)
    context = await meeting_context(svc, meeting_id) | {"prefix": PREFIX}
    context |= await overseer_meetings.owner_context(svc)
    return HTMLResponse(fragment(BODY, **context))


@router.post("/agents/{name}/owner", response_class=HTMLResponse)
async def agent_owner(
    name: str, svc: Every, user_id: Annotated[str, Form()] = ""
) -> HTMLResponse:
    """Who owns a meeting the agent joins from its calendar when nobody on
    the invite has an account here (blank: nobody)."""
    with as_http():
        await set_default_owner(svc.db, name, int(user_id) if user_id else None)
    return await _agents(svc)


@router.get("/agents/{name}/image")
async def agent_image(name: str, svc: Every) -> Response:
    """The agent's picture, for its row."""
    return await picture_response(svc.db, name)


@router.post("/agents/{name}/image", response_class=HTMLResponse)
async def agent_image_set(name: str, svc: Every, file: UploadFile) -> HTMLResponse:
    """The picture on the agent's card; one it cannot take is said in the
    tab, which stays as it was."""
    try:
        await take_picture(svc.db, name, file)
    except AgentImageError as exc:
        return await _agents(svc, error=str(exc))
    return await _agents(svc)


@router.delete("/agents/{name}/image", response_class=HTMLResponse)
async def agent_image_clear(name: str, svc: Every) -> HTMLResponse:
    """The agent back to its initials."""
    with as_http():
        await clear_image(svc.db, name)
    return await _agents(svc)


@router.post("/agents/{name}/{switch}", response_class=HTMLResponse)
async def agent_switch(
    name: str, switch: Switch, svc: Every, on: Annotated[str, Form()] = ""
) -> HTMLResponse:
    """One of the agent's on/off settings (unticked: off). After the
    agent's other routes: any other name is not a switch."""
    with as_http():
        await set_switch(svc.db, name, switch, bool(on))
    return await _agents(svc)


async def _agents(svc: MeetingsService, error: str | None = None) -> HTMLResponse:
    """The Agents tab redrawn, after a change to one of them."""
    context = await agents_context(svc.db, overseer_meetings.meeting_url)
    return _tab(AGENTS, context, error=error)


# What a page write can be refused for: said in the modal, or the tab.
PAGE_REFUSALS = (PageRefusedError, PageNotFoundError, MeetingNotFoundError)
PAGE_FORM = "pages/overseer/meetings/_page_form.html"
PAGE_PREVIEW = "pages/overseer/meetings/_page_preview.html"
CHOOSE_FORM = "pages/overseer/meetings/_pages_choose.html"
PAGES_URL = f"{PREFIX}/pages"
PageForm = Annotated[PageIn, Form()]


@router.get("/pages/new", response_class=HTMLResponse)
async def page_new(request: Request) -> Response:
    return _page_form(request, PAGES_URL)


@router.get("/pages/choice/new", response_class=HTMLResponse)
async def pages_choose_form(request: Request, svc: Pages) -> Response:
    return await _choose_form(request, svc)


@router.get("/pages/{page_id}/preview", response_class=HTMLResponse)
async def page_preview(request: Request, page_id: int, svc: Pages) -> Response:
    with as_http():
        shown = await svc.preview(page_id)
    tile = preview_document(shown)
    return _modal(request, PAGE_PREVIEW, None, title=shown.title, tile=tile)


@router.get("/pages/{page_id}/edit", response_class=HTMLResponse)
async def page_edit_form(request: Request, page_id: int, svc: Pages) -> Response:
    with as_http():
        page = await svc.get(page_id)
    return _page_form(request, f"{PAGES_URL}/{page_id}", page)


@router.post("/pages/choice", response_class=HTMLResponse)
async def pages_choose(
    request: Request,
    svc: Pages,
    page_ids: Annotated[list[int], Form()] = [],  # noqa: B006
    seconds: Annotated[int, Form()] = PAGE_SECONDS,
    meeting_id: Annotated[str, Form()] = "",
) -> Response:
    """These pages shown in turn by every meeting (no meeting picked), or
    by the one picked."""
    meeting = int(meeting_id) if meeting_id.isdigit() else None
    return await _modal_write(
        svc.choose(meeting, page_ids, seconds),
        lambda error: _choose_form(request, svc, error),
        "Pages shown",
    )


@router.delete("/pages/choice", response_class=HTMLResponse)
async def pages_reset(svc: Pages, meeting_id: int | None = None) -> HTMLResponse:
    """A meeting back to the default, or no default."""
    return await _page_write(svc, svc.clear(meeting_id))


@router.post("/pages", response_class=HTMLResponse)
async def page_add(
    request: Request,
    svc: Pages,
    page: PageForm,
) -> Response:
    return await _modal_write(
        svc.add(page),
        lambda error: _page_form(request, PAGES_URL, page, error),
        "Page added",
    )


@router.post("/pages/{page_id}", response_class=HTMLResponse)
async def page_edit(
    request: Request,
    page_id: int,
    svc: Pages,
    page: PageForm,
) -> Response:
    url = f"{PAGES_URL}/{page_id}"
    return await _modal_write(
        svc.edit(page_id, page),
        lambda error: _page_form(request, url, page, error),
        "Page saved",
    )


@router.delete("/pages/{page_id}", response_class=HTMLResponse)
async def page_remove(page_id: int, svc: Pages) -> HTMLResponse:
    return await _page_write(svc, svc.remove(page_id))


def _page_form(
    request: Request,
    url: str,
    page: PageIn | MeetingPage | None = None,
    error: str | None = None,
) -> Response:
    """A page's form in the one modal: new, or editing the one ``url``
    names."""
    return _modal(
        request,
        PAGE_FORM,
        error,
        url=url,
        editing=url != PAGES_URL,
        page=page or PageIn(),
        answers=asks_about(),
        boards=[{"id": k, "name": v} for k, v in board_offered().items()],
    )


async def _choose_form(
    request: Request, svc: PagesService, error: str | None = None
) -> Response:
    """Which pages a meeting shows, asked in the one modal."""
    context = await choose_context(svc)
    return _modal(request, CHOOSE_FORM, error, url=f"{PAGES_URL}/choice", **context)


def _modal(
    request: Request, template: str, error: str | None, **context: Any
) -> Response:
    """A form in the one modal; refused (a 422), with why, what was typed
    kept by the caller."""
    errors = [error] if error else []
    return dialog(request, template, 422 if error else 200, errors=errors, **context)


async def _modal_write(
    write: Awaitable[object],
    refused: Callable[[str], Response | Awaitable[Response]],
    toast: str,
) -> Response:
    """A modal's write: done, it closes and the tab is shown again with
    ``toast``; refused, its form again with why."""
    try:
        await write
    except PAGE_REFUSALS as exc:
        answer = refused(str(exc))
        return await answer if isawaitable(answer) else answer
    return go_to(overseer_meetings.PAGES, toast, "#overseer-meeting-pages")


async def _page_write(svc: PagesService, write: Awaitable[object]) -> HTMLResponse:
    """The Pages tab redrawn after a write from it; with why it was
    refused, when it was."""
    try:
        await write
    except PAGE_REFUSALS as exc:
        return _tab(PAGES, await pages_context(svc.db), error=str(exc))
    return _tab(PAGES, await pages_context(svc.db))


def _tab(
    template: str, context: dict[str, Any], error: str | None = None
) -> HTMLResponse:
    """A tab redrawn after a change; with why a change was refused (a 422,
    which the page swaps in), when it was."""
    body = fragment(template, **context, partials=PREFIX, error=error)
    return HTMLResponse(body, status_code=422 if error else 200)


@router.get("/{meeting_id}/threads", response_class=HTMLResponse)
async def threads(meeting_id: int, svc: Every) -> HTMLResponse:
    """The meeting's threads, for the drawer's slot."""
    with as_http():
        sections = await meeting_threads(svc, meeting_id)
    context = overseer_meetings.threads_context(sections, meeting_id)
    return HTMLResponse(fragment(THREADS, **context))


@router.get("/{meeting_id}/confirm-delete", response_class=HTMLResponse)
async def confirm_delete(request: Request, meeting_id: int) -> Response:
    return dialog(
        request,
        "pages/overseer/_confirm.html",
        title=f"Delete meeting {meeting_id}?",
        body="Its transcript, notes and speakers go with it, for good.",
        url=f"{PREFIX}/{meeting_id}",
        label="Delete",
        method="delete",
        done="Meeting deleted",
    )


@router.delete("/{meeting_id}", status_code=204)
async def delete(meeting_id: int, svc: Every) -> Response:
    with as_http():
        await svc.delete(meeting_id)
    return Response(status_code=204)


@router.get("/people/{guide_id}/drawer", response_class=HTMLResponse)
async def guide(
    request: Request, guide_id: int, svc: People, since: Marked
) -> Response:
    with as_http():
        record = await svc.read(guide_id)
    return dialog(request, GUIDE, **overseer_meetings.guide_context(record, since))


def _guide_body(record: GuideRecord, since: str) -> HTMLResponse:
    return HTMLResponse(
        fragment(GUIDE_BODY, **overseer_meetings.guide_context(record, since))
    )


@router.get("/people/{guide_id}/body", response_class=HTMLResponse)
async def guide_body(guide_id: int, svc: People, since: Marked) -> HTMLResponse:
    """The guide's live part, re-read while it is being written."""
    with as_http():
        return _guide_body(await svc.read(guide_id), since)


@router.get("/people/{guide_id}/events", include_in_schema=False)
async def guide_events(guide_id: int, svc: People, since: Since) -> StreamingResponse:
    """The guide's live part told to read itself again, once it is written."""
    with as_http():
        await svc.get(guide_id)
    return event_stream(rings({MEETINGS}, since))


@router.post("/people/{guide_id}/note", response_class=HTMLResponse)
async def guide_note(
    guide_id: int, svc: People, since: Marked, note: Annotated[str, Form()] = ""
) -> HTMLResponse:
    """The owner's note on the person; blank clears it."""
    with as_http():
        return _guide_body(await svc.set_note(guide_id, note), since)


@router.post("/people/{guide_id}/guide", response_class=HTMLResponse)
async def write_guide(guide_id: int, svc: People, since: Marked) -> HTMLResponse:
    """Write the guide again from every meeting, in the background."""
    with as_http():
        return _guide_body(await svc.write_again(guide_id), since)


@router.get("/calendar/{event_id}/drawer", response_class=HTMLResponse)
async def calendar_event(request: Request, event_id: int, svc: Every) -> Response:
    """One meeting on any agent's calendar, in the viewer's time zone."""
    with as_http():
        entry = await entry_of(svc.db, event_id, viewer_zone(request))
    return dialog(request, EVENT, **overseer_meetings.event_context(entry))


@router.get("/series/{series_id}/drawer", response_class=HTMLResponse)
async def series(
    request: Request, series_id: int, svc: Series, since: Marked
) -> Response:
    with as_http():
        record = await svc.read(series_id)
    return dialog(request, SERIES, **overseer_meetings.series_context(record, since))


def _series_body(record: SeriesRecord, since: str) -> HTMLResponse:
    context = overseer_meetings.series_context(record, since)
    return HTMLResponse(fragment(SERIES_BODY, **context))


@router.get("/series/{series_id}/body", response_class=HTMLResponse)
async def series_body(series_id: int, svc: Series, since: Marked) -> HTMLResponse:
    """The series' live part, re-read while it is being written."""
    with as_http():
        return _series_body(await svc.read(series_id), since)


@router.get("/series/{series_id}/events", include_in_schema=False)
async def series_events(series_id: int, svc: Series, since: Since) -> StreamingResponse:
    """The series' live part told to read itself again, once it is written."""
    with as_http():
        await svc.get(series_id)
    return event_stream(rings({MEETINGS}, since))


@router.post("/series/{series_id}/write", response_class=HTMLResponse)
async def write_series(series_id: int, svc: Series, since: Marked) -> HTMLResponse:
    """Write the series again from its latest meetings, in the background."""
    with as_http():
        return _series_body(await svc.write_again(series_id), since)
