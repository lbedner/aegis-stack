"""Context for the Overseer Tracker page's sections.

Overview is what the tracker holds and each source it reads: when it last
synced and, where that failed, why. Milestones come down whole and are
filtered in the browser; items are too many for that, so they are filtered
and paged on the server, and an item opens in the drawer. Everything reads
through ``TrackerService`` on the request's session. A source read again while
one of them is open is on it as that sync lands (``events``). Registered only in
projects with the tracker service (see ``overseer_sections``).
"""

from collections.abc import AsyncIterator
from typing import Any, get_args

from app.components.web_frontend.routes.partials.changes import waiting_url
from app.core.db import get_async_session
from app.core.formatting import format_relative_time, page_number
from app.core.time import short_date, today
from app.services import change_queue
from app.services.system.models import ComponentStatus
from app.services.tracker.service import (
    CLOSE_ITEM,
    COMMENT,
    EDIT_MILESTONE,
    MOVE_ITEM,
    NEW_ITEM,
    NEW_MILESTONE,
    SYNCED,
    State,
    TrackerItem,
    TrackerMilestone,
    TrackerService,
    TrackerSource,
)

from .overseer_live import followed
from .overseer_nav import SectionRequest, page_url
from .rendering import drawer_state, fragment, status_cell, with_query

SECTIONS = (
    (None, {"overview": "Overview"}),
    ("Work", {"milestones": "Milestones", "items": "Items"}),
)

PAGE = page_url("services", "tracker")
PARTIALS = "/partials/overseer/tracker"
SOURCES = f"{PARTIALS}/sources"
CHANGES = f"{PARTIALS}/changes"
PAGE_SIZE = 50
# What each section keeps up while it is open, by the event it comes as.
LIVE = {
    "overview": {
        "tracker-figures": "_figures.html",
        "tracker-sources": "_sources.html",
    },
    "milestones": {"tracker-milestones": "_milestones_table.html"},
    "items": {"tracker-items": "_items_table.html"},
}
LIVE_SECONDS = 2.0  # at most this often
# Which item is open in the drawer, as ``<source>-<number>``.
DRAWER_PARAM = "item"
STATES = tuple((state, state.title()) for state in get_args(State))


def items_url(source_id: int, milestone: str | None = None) -> str:
    """A source's items, or one of its milestones': a milestone's key means
    nothing without its source."""
    return with_query(f"{PAGE}/items", source=str(source_id), milestone=milestone)


def change_url(change_type: str, source_id: int, **about: str | None) -> str:
    """The form that proposes a change at one source; ``about`` names its
    ``item`` or ``milestone``."""
    return with_query(f"{CHANGES}/{source_id}/{change_type}", **about)


def _state(state: str) -> dict[str, str]:
    return status_cell(state.title(), "ok" if state == "open" else "muted")


def _source_row(source: TrackerSource) -> dict[str, Any]:
    if source.error:
        status = status_cell("Failed", "error", source.error)
    elif source.synced_at is None:
        status = status_cell("Not synced yet", "muted")
    else:
        status = status_cell("Up to date", "ok")
    return {
        "source": {"label": source.location, "url": items_url(source.id or 0)},
        "status": status,
        "synced": format_relative_time(source.synced_at) if source.synced_at else None,
        "sync_url": f"{SOURCES}/{source.id}/sync",
        "remove_url": f"{SOURCES}/{source.id}/confirm-remove",
    }


async def overview(service: TrackerService) -> dict[str, Any]:
    """The Overview, which adding or syncing a source draws again."""
    sources = await service.sources()
    counts = await service.counts(sources)
    return {
        "overview_url": PAGE,
        "events": f"{PARTIALS}/overview/events",
        "waiting_url": waiting_url("tracker"),
        "add_url": SOURCES,
        "sources": [_source_row(source) for source in sources],
        "figures": [
            {"label": "Sources", "value": counts.sources},
            {"label": "Milestones", "value": counts.milestones},
            {"label": "Open items", "value": f"{counts.open_items:,}"},
            {"label": "Closed items", "value": f"{counts.closed_items:,}"},
        ],
    }


def _along(milestone: TrackerMilestone) -> dict[str, Any]:
    """How far along it is, by its provider's own counts, and when it is due."""
    total = milestone.open_items + milestone.closed_items
    due = None
    if milestone.due_on:
        late = milestone.state == "open" and milestone.due_on < today()
        said = short_date(milestone.due_on)
        due = status_cell(f"{said}, overdue", "warn") if late else status_cell(said, "")
    return {
        "progress": {
            "ratio": milestone.closed_items / total if total else 0,
            "said": f"{milestone.closed_items:,} of {total:,}",
        },
        "due": due,
    }


def _milestone(milestone: TrackerMilestone, places: dict[int, str]) -> dict[str, Any]:
    return _along(milestone) | {
        "title": {
            "label": milestone.title,
            "url": items_url(milestone.source_id, milestone.key),
        },
        "source": places[milestone.source_id],
        "state": _state(milestone.state),
        "facets": {"state": milestone.state, "source": str(milestone.source_id)},
    }


def _places(sources: list[TrackerSource]) -> dict[int, str]:
    return {source.id: source.location for source in sources if source.id is not None}


def _only(places: dict[int, str]) -> int | None:
    """Where something new goes unless a source is picked: the only one."""
    return next(iter(places)) if len(places) == 1 else None


async def _milestones(service: TrackerService, query: Any, path: str) -> dict[str, Any]:
    places = _places(await service.sources())
    found = await service.milestones()
    ticked = query.getlist("source")
    new_at = _only({k: p for k, p in places.items() if str(k) in ticked} or places)
    return {
        # The soonest due first, as they come, those still open before the rest.
        "rows": [
            _milestone(m, places)
            for m in sorted(found, key=lambda m: m.state != "open")
        ],
        "states": STATES,
        "ticked": query.getlist("state"),
        "new_url": change_url(NEW_MILESTONE, new_at) if new_at else None,
        "here": with_query(path, state=query.getlist("state"), source=ticked),
        "source_options": [
            {"value": str(key), "label": place, "checked": str(key) in ticked}
            for key, place in places.items()
        ],
    }


def _item_row(
    item: TrackerItem,
    places: dict[int, str],
    names: dict[tuple[int, str], str],
    here: str,
) -> dict[str, Any]:
    """``here`` is the list as it is shown, which opening an item keeps."""
    key = item.milestone_key
    about = (f"#{item.key}", places[item.source_id], ", ".join(item.labels))
    return {
        "title": {
            "label": item.title,
            "sub": " · ".join(filter(None, about)),
            "url": with_query(here, **{DRAWER_PARAM: f"{item.source_id}-{item.key}"}),
        },
        "state": _state(item.state),
        "assignees": ", ".join(item.assignees),
        "milestone": {
            "label": names.get((item.source_id, key), f"#{key}"),
            "url": items_url(item.source_id, key),
        }
        if key
        else None,
        "updated": format_relative_time(item.updated_at, coarse=True)
        if item.updated_at
        else None,
    }


def _drawer_url(wanted: str, places: dict[int, str]) -> str | None:
    """The drawer of the item the address names, if it could be one."""
    place, _, number = wanted.partition("-")
    if not number.isdecimal() or place not in map(str, places):
        return None
    return f"{PARTIALS}/items/{place}/{number}/drawer"


def _page_links(
    path: str, page: int, shown: int, more: bool, filters: dict[str, str | None]
) -> dict[str, Any] | None:
    """The ``pager`` macro's links, for a list read a page at a time and
    never counted: ``more`` says whether another follows."""
    if page == 1 and not more:
        return None
    start = (page - 1) * PAGE_SIZE
    return {
        "summary": f"{start + 1:,}-{start + shown:,}" if shown else "Nothing here",
        "prev": with_query(path, **filters, page=str(page - 1)) if page > 1 else None,
        "next": with_query(path, **filters, page=str(page + 1)) if more else None,
    }


async def _items(service: TrackerService, query: Any, path: str) -> dict[str, Any]:
    places = _places(await service.sources())
    milestones = {(m.source_id, m.key): m for m in await service.milestones()}
    source = next((i for i in places if str(i) == query.get("source")), None)
    milestone = milestones.get((source or 0, query.get("milestone") or ""))
    state = next((s for s in get_args(State) if s == query.get("state")), None)
    text = (query.get("q") or "").strip() or None
    pull_requests = query.get("pull_requests") == "1"
    page = page_number(query.get("page"))
    found = await service.items(
        source_id=source,
        state=state,
        milestone=milestone.key if milestone else None,
        text=text,
        pull_requests=pull_requests,
        # One more than shown says whether another page follows.
        limit=PAGE_SIZE + 1,
        offset=(page - 1) * PAGE_SIZE,
        bodies=False,
    )
    rows = found[:PAGE_SIZE]
    filters = {
        "source": str(source) if source else None,
        "milestone": milestone.key if milestone else None,
        "state": state,
        "q": text,
        "pull_requests": "1" if pull_requests else None,
    }
    names = {at: m.title for at, m in milestones.items()}
    here = with_query(path, **filters, page=str(page) if page > 1 else None)
    wanted = query.get(DRAWER_PARAM) or ""
    new_at = source or _only(places)
    context = drawer_state(DRAWER_PARAM, _drawer_url(wanted, places)) | {
        "path": path,
        "rows": [_item_row(item, places, names, here) for item in rows],
        "pager": _page_links(path, page, len(rows), len(found) > PAGE_SIZE, filters),
        "states": (("", "All"), *STATES),
        "state": state or "",
        "source": source,
        "source_options": [{"id": i, "name": place} for i, place in places.items()],
        "q": text,
        "pull_requests": pull_requests,
        "milestone": milestone,
        "clear_url": with_query(path, **filters | {"milestone": None}),
        "here": here,
        "new_url": change_url(NEW_ITEM, new_at, milestone=filters["milestone"])
        if new_at
        else None,
        "edit_url": change_url(
            EDIT_MILESTONE, milestone.source_id, milestone=milestone.key
        )
        if milestone
        else None,
    }
    return context | _along(milestone) if milestone else context


async def item_context(
    service: TrackerService, source_id: int, number: int
) -> dict[str, Any] | None:
    """The drawer's context for one item, or None when it is not kept."""
    place = _places(await service.sources()).get(source_id)
    item = await service.item(source_id, number) if place else None
    if item is None:
        return None
    key = item.milestone_key
    under = await service.milestones(source_id) if key else []
    kind = "Pull request" if item.pull_request else "Issue"
    return {
        "item": item,
        "about": f"{kind} #{item.key} in {place}",
        "comment_url": change_url(COMMENT, source_id, item=item.key),
        "move_url": change_url(MOVE_ITEM, source_id, item=item.key),
        "close_url": change_url(CLOSE_ITEM, source_id, item=item.key)
        if item.state == "open" and not item.pull_request
        else None,
        "state": _state(item.state),
        "facts": [
            ("Author", item.author),
            ("Assignees", item.assignees),
            ("Labels", item.labels),
            ("Milestone", next((m.title for m in under if m.key == key), None)),
            ("Part of", f"#{item.parent_key}" if item.parent_key else None),
            ("Opened", short_date(item.opened_at)),
            ("Changed", short_date(item.updated_at)),
            ("Closed", short_date(item.closed_at)),
        ],
    }


MILESTONE_FIELDS = {
    "title": ("Title", "text"),
    "due_on": ("Due", "date"),
    "description": ("Description", "long"),
}
# The fields typed or picked in each change's form, as their labels and how
# they are drawn (``partials/changes/edit.html``).
FORMS: dict[str, dict[str, tuple[str, str]]] = {
    NEW_MILESTONE: MILESTONE_FIELDS,
    CLOSE_ITEM: {},  # nothing to fill in: its button goes straight to the card
    NEW_ITEM: {
        "title": ("Title", "text"),
        "milestone": ("Milestone", "select"),
        "body": ("Description, in Markdown", "long"),
    },
    MOVE_ITEM: {"milestone": ("Milestone", "select")},
    EDIT_MILESTONE: MILESTONE_FIELDS,
    COMMENT: {"body": ("Comment, in Markdown", "long")},
}


def _plain(text: str | None) -> str:
    """Text as a browser's form sends it back, so what was left alone is told
    from what was edited."""
    return (text or "").replace("\r\n", "\n").strip()


async def _as_it_is(
    service: TrackerService,
    change_type: str,
    source_id: int,
    item: str | None,
    milestone: TrackerMilestone | None,
) -> dict[str, str] | None:
    """What a change's form starts from, or None where what it would change is
    not kept here."""
    if change_type == EDIT_MILESTONE:
        return milestone and {
            "title": milestone.title,
            "description": _plain(milestone.description),
            "due_on": milestone.due_on.isoformat() if milestone.due_on else "",
        }
    if change_type == NEW_MILESTONE:
        return {}
    if change_type == NEW_ITEM:
        return {"milestone": milestone.key if milestone else ""}
    number = int(item) if item and item.isdecimal() else 0
    found = await service.item(source_id, number)
    return found and {"milestone": found.milestone_key or ""}


async def change_form(
    service: TrackerService,
    source_id: int,
    change_type: str,
    *,
    item: str | None,
    milestone: str | None,
    typed: dict[str, str] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """A change's form, as it is or as ``typed``, and the payload it comes
    to. None where there is no such form, or what it would change is not
    kept here."""
    place = _places(await service.sources()).get(source_id)
    fields = FORMS.get(change_type)
    if place is None or fields is None:
        return None
    asks = "milestone" in fields or change_type == EDIT_MILESTONE
    found = await service.milestones(source_id) if asks else []
    about = next((m for m in found if m.key == milestone), None)
    was = await _as_it_is(service, change_type, source_id, item, about)
    if was is None:
        return None
    values = was if typed is None else {n: _plain(typed.get(n)) for n in fields}
    kind = change_queue.executor_for(change_type)
    form = {
        "title": kind.title,
        "about": f"#{item} in {place}" if item else place,
        "button": "Review",
        "post": change_url(change_type, source_id, item=item, milestone=milestone),
        "fields": [
            {
                "name": name,
                "label": label,
                "drawn": drawn,
                "value": values.get(name),
                "required": kind.payload_model.model_fields[name].is_required(),
                "blank": "No milestone",
                "options": [
                    {"id": m.key, "name": m.title}
                    for m in found
                    if m.state == "open" or m.key == values.get("milestone")
                ],
            }
            for name, (label, drawn) in fields.items()
        ],
    }
    named = {"source": place} | ({"item": item} if item else {})
    if change_type == EDIT_MILESTONE:  # only what was changed of it
        edits = {name: value for name, value in values.items() if value != was[name]}
        return form, named | {"milestone": milestone} | edits
    if change_type == NEW_MILESTONE:  # what was left empty is not said of it
        return form, named | {name: value for name, value in values.items() if value}
    picked = {"milestone": values["milestone"] or None} if "milestone" in fields else {}
    return form, named | values | picked


async def confirm_context(
    service: TrackerService, source_id: int
) -> dict[str, Any] | None:
    """What removing a source asks first, or None when there is none."""
    place = _places(await service.sources()).get(source_id)
    if place is None:
        return None
    return {
        "title": f"Remove {place}?",
        "body": "Its milestones and items kept here go. "
        "Nothing changes on GitHub, and adding it again reads it all back.",
        "url": f"{SOURCES}/{source_id}",
        "label": "Remove",
        "method": "delete",
        "done": f"Removed {place}",
    }


async def section_context(
    section: str, tracker: ComponentStatus, req: SectionRequest
) -> dict[str, Any]:
    return await _shown(TrackerService(req.db), section, req.query)


async def _shown(service: TrackerService, section: str, query: Any) -> dict[str, Any]:
    path = f"{PAGE}/{section}"
    if section == "milestones":
        context = await _milestones(service, query, path)
    elif section == "items":
        context = await _items(service, query, path)
    else:
        return await overview(service)
    events = context["here"].replace(path, f"{PARTIALS}/{section}/events", 1)
    return context | {"events": events}


def events(
    section: str, query: Any, max_frames: int | None = None
) -> AsyncIterator[str]:
    """What ``section`` shows, filtered as ``query`` has it, over SSE: read
    again once a source has been, and sent when it changed."""

    async def render() -> dict[str, str]:
        async with get_async_session(read_only=True) as db:
            shown = await _shown(TrackerService(db), section, query)
        return {
            event: fragment(f"pages/overseer/tracker/{name}", **shown)
            for event, name in LIVE[section].items()
        }

    return followed(render, {SYNCED}, max_frames, rest=LIVE_SECONDS)
