"""An engine's model library on its Models tab (``inference.library``): the
models on its machine, each to use or remove, and the ones to get: its own
suggestions, or a search of the Hugging Face Hub. Downloads and removals are
the inference API's; using one is the AI service's selection.
"""

from collections import Counter
from collections.abc import Mapping
import time
from typing import Any

from starlette.datastructures import QueryParams

from app.components.inference import library
from app.components.inference.engine import BaseInferenceEngine
from app.components.inference.library import LibraryError, Offer, Shelf
from app.core import discovery
from app.core.formatting import format_bytes, format_date
from app.core.hearing_server import progress
from app.core.log import logger

from .rendering import status_cell

API = "/api/v1/inference/models/{action}/{model}"
CONFIRM = "/library/confirm"  # its removal's dialog, under the page's partials

# Whether a model to get is one for this machine, as its filter says it.
FITS = {
    "fits": "Fits",
    "short": "Too big",
    "here": "On this machine",
    "gated": "Needs its owner's approval",
    "unknown": "Size unknown",
}


LOGO_SECONDS = 60.0  # before the catalog is asked for a lab's logo again
_logos: dict[str, tuple[float, str | None]] = {}  # by lab: until when, its URL


async def mark(rows: list[dict[str, Any]]) -> None:
    """Give each row its model's lab's logo, where the AI catalog holds one:
    all of a page's rows at once, so it is one read, and kept a while, a
    table being sent every second. None while it cannot be read."""
    surface = discovery.optional("app.components.web_frontend.chat_surface")
    if surface is None or not surface.PERSISTED:
        return
    from sqlalchemy.exc import SQLAlchemyError

    made_by = await library.labs(row["model"] for row in rows)
    now = time.monotonic()
    labs = {lab for lab in made_by.values() if _logos.get(lab, (now,))[0] <= now}
    if labs:
        urls: dict[str, str] = {}
        try:
            urls = await surface.marks({lab: (lab,) for lab in labs})
        except (SQLAlchemyError, OSError) as exc:
            logger.warning(f"No logos for the models: {exc!r}")
        _logos.update({lab: (now + LOGO_SECONDS, urls.get(lab)) for lab in labs})
    for row in rows:
        lab = made_by.get(row["model"])
        row["icon_url"] = _logos[lab][1] if lab else None


def held_rows(shelf: Shelf, served: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The models on the machine, the one being served as the Models table
    has it (``served``; starting, where the engine does not answer), and one
    still arriving with how far it is."""
    rows = [
        {
            "model": m.model,
            "size": format_bytes(m.size),
            "bytes": m.size,
            "serving": m.model == shelf.serving,
            "in_use": shelf.in_use(m.model),
            "state": status_cell("On disk", "muted"),
        }
        for m in shelf.held
    ]
    now = served[0] if served else {"state": status_cell("Starting...", "accent")}
    for row in rows:
        if row["serving"]:
            row |= {k: now[k] for k in ("state", "loaded", "moving") if k in now}
    if fetch := shelf.fetching:
        cancel = API.format(action="cancel", model=fetch.model)
        said = status_cell(f"Downloading: {progress(fetch)}", "warn")
        row = {"model": fetch.model, "size": "-", "state": said, "cancel": cancel}
        rows.append(row)
    return rows


def errors(shelf: Shelf) -> list[str]:
    found = [shelf.unavailable] if shelf.unavailable else []
    if failed := shelf.failed:
        verb = "remove" if failed.action == "remove" else "download"
        found.append(f"Could not {verb} {failed.model}: {failed.why}")
    return found


def _offer(offer: Offer, shelf: Shelf) -> dict[str, Any]:
    """An offer, whether it fits this machine, and its download."""
    have, by = shelf.has(offer.model), offer.model.partition("/")[0]
    if have:
        kind, fits = "here", status_cell(FITS["here"], "ok")
    elif short := shelf.short_of(offer):
        kind, fits = "short", status_cell(short, "warn")
    elif offer.gated:
        kind, fits = "gated", status_cell(FITS["gated"], "warn")
    else:
        kind = "fits" if offer.size else "unknown"
        fits = status_cell(FITS[kind], "ok")
    return {
        "facets": {"by": by, "fits": kind},
        "name": offer.name,
        "model": offer.model,
        "by": by,
        "about": offer.about,
        "size": format_bytes(offer.size) if offer.size else None,
        "bytes": offer.size,
        "downloads": offer.downloads,
        "released": format_date(offer.released),
        "released_at": offer.released,
        "updated": format_date(offer.updated),
        "updated_at": offer.updated,
        "fits": fits,
        "download": None if have else API.format(action="fetch", model=offer.model),
    }


def _options(
    rows: list[dict[str, Any]], name: str, labels: Mapping[str, str], ticked: list[str]
) -> list[dict[str, Any]]:
    """A filter over ``rows`` (``checklist``): each value they have, how many
    have it, ticked as the URL left it."""
    counts = Counter(row["facets"][name] for row in rows)
    return [
        {"value": v, "label": labels.get(v, v), "count": n, "checked": v in ticked}
        for v, n in sorted(counts.items())
    ]


async def offers_view(
    engine: type[BaseInferenceEngine], shelf: Shelf, query: str, asked: QueryParams
) -> dict[str, Any]:
    """The models to get: a search's for ``query``, else the suggested, and
    what the page filters them by (``asked`` as the URL has it)."""
    found, failed = shelf.suggested, []
    if query:
        try:
            found = await library.search(engine, query)
        except LibraryError as exc:
            found, failed = [], [str(exc)]
    rows = [_offer(o, shelf) for o in found]
    return {
        "offers": rows,
        "by_options": _options(rows, "by", {}, asked.getlist("by")),
        "fits_options": _options(rows, "fits", FITS, asked.getlist("fits")),
        "q_id": query.encode().hex(),
        "offer_errors": failed,
        "q": query,
    }
