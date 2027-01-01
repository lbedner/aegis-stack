"""The card a reply drew, on any mount of the chat surface.

A drawn card rides its answer's trace as a ``chat_card`` marker; the
settled message places a loader for it (``card_loader``), and this draws
the kind's template from the card's kept payload (one up while its subject
changes is drawn, and kept, again: ``cards.CardKind.again``). A card that is gone,
whose kind is gone, or that belongs to another user's conversation says so
(``changes.card_missing``, an approval card's own "gone").

``add_card_routes(router, mount)`` adds it to a mount's router; the chat
router does, where there is a database to keep cards in.
"""

import re
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, Response

from app.components.web_frontend import chat_stack_card, overseer_replay
from app.components.web_frontend import chat_surface as chat
from app.components.web_frontend.chat_surface import ChatSurface
from app.components.web_frontend.filters import figure, pct, short_date
from app.components.web_frontend.rendering import dialog, fragment, templates
from app.components.web_frontend.routes.partials.changes import card_missing
from app.core.db import get_async_session
from app.core.graph import UnknownNodeError
from app.services.ai.service import PathCard, StackCard, cards

ALONE = "partials/chat/card_alone.html"
TABLE = "partials/chat/cards/table.html"
BAR = "partials/chat/cards/bar.html"
PIE = "partials/chat/cards/pie.html"
# A name on her tile: without the repository it is in, and no longer than this.
REPO = re.compile(r"^[\w.-]+/[\w.-]+ ")
NAME_LENGTH = 36
# The rows of a table her tile has room to show at a size that reads.
TILE_ROWS = 8
# A table's title is one line of it: a second would push the last row off.
TITLE_LENGTH = 60


def add_card_routes(router: APIRouter, mount: ChatSurface) -> None:
    """A drawn card under ``mount.path``/cards, small or opened larger."""

    # The mount this request is served (``ChatSurface.bind``).
    Mount = Annotated[ChatSurface, Depends(chat.resolver(mount))]  # noqa: N806

    @router.get("/cards/{card_id}", response_class=HTMLResponse)
    async def card(
        request: Request, bound: Mount, card_id: str, size: str = ""
    ) -> Response:
        return await _shown(request, bound, card_id, size)

    @router.post("/cards/{card_id}/again", response_class=HTMLResponse)
    async def again(
        request: Request, bound: Mount, card_id: str, size: str = ""
    ) -> Response:
        """The card as things stand now, for one that is up (``card_frame``)."""
        return await _shown(request, bound, card_id, size, again=True)

    async def _shown(
        request: Request,
        bound: ChatSurface,
        card_id: str,
        size: str,
        again: bool = False,
    ) -> Response:
        row = await cards.stored_card(card_id)
        if (
            row is None
            or await chat.find_conversation(bound, row.conversation_id) is None
        ):
            return card_missing(request)
        was = None
        # Read before the session that keeps it opens: it reads in its own.
        if again and (now := await cards.as_it_stands(row)):
            was = cards.kept(row)
            if was and was[1] != now:
                async with get_async_session() as session:
                    row = await cards.redrawn(session, row.id, now)
        large = size == "large"
        found = await drawn(row, f"{mount.path}/cards/{row.id}", large)
        if found is None:
            return card_missing(request)
        template, context = found
        if was:  # what it said a moment ago, to move from
            context["was"] = was[1].model_dump()
        if large and not again:
            return dialog(request, template, **context)
        return templates.TemplateResponse(
            request=request, name=template, context=context
        )


async def drawn(
    row: Any, url: str, large: bool = False
) -> tuple[str, dict[str, Any]] | None:
    """A kept card (``cards.stored_card``) as its kind draws it: the template
    and what it is drawn with, at ``url`` (where it opens larger, unless
    drawn ``large`` already); None for a card whose kind is gone, or whose
    payload an old version kept in another shape."""
    found = cards.kept(row)
    if found is None:
        return None
    kind, kept = found
    context = {
        "card": kept.model_dump(),
        "card_id": row.id,
        "card_url": url,
        "large": large,
    }
    # A path card's map and steps, played as the Replay page plays them:
    # drawn from its hops, not kept with them.
    if isinstance(kept, PathCard) and kept.node:
        try:
            context |= await overseer_replay.wiring(kept.node)
        except UnknownNodeError:  # it has left the model since
            return None
    elif isinstance(kept, PathCard) and kept.inside:
        context |= await overseer_replay.inside(kept.inside)
    elif isinstance(kept, PathCard) and kept.path:
        context |= await overseer_replay.card(kept.path, large)
    elif isinstance(kept, StackCard):
        context |= chat_stack_card.drawn(kept)
    return kind.template, context


async def drawn_full(card_id: str) -> dict[str, Any]:
    """The card ``card_id``, drawn full size (``card``), and where the part
    it draws lives in Overseer (``part``); nothing for a card that is gone."""
    from app.components.web_frontend.overseer_database_browser import owner_link

    found = await _drawn_large(card_id)
    if found is None:
        return {}
    template, context = found
    node = context["card"].get("node")
    return {"card": fragment(template, **context), "part": owner_link(node)}


async def _drawn_large(card_id: str) -> tuple[str, dict[str, Any]] | None:
    """The card ``card_id`` drawn full size: its template and context."""
    row = await cards.stored_card(card_id)
    return await drawn(row, "", large=True) if row else None


async def card_page(card_id: str) -> str | None:
    """The card ``card_id`` on a page of its own (``card_alone.html``), for
    a browser with no session: the meeting bot's picture of the card she
    drew; None for a card that is gone."""
    found = await _drawn_large(card_id)
    if found is None:
        return None
    template, context = found
    if template == TABLE:
        context["card"] = _tile_table(context["card"])
    elif template in (BAR, PIE):
        context["card"] = _tile_labels(context["card"], share=template == PIE)
    return fragment(ALONE, card=fragment(template, **context))


def _cut(text: str, length: int) -> str:
    """``text``, ended with an ellipsis where it is longer than ``length``."""
    return text if len(text) <= length else text[: length - 1].rstrip() + "\u2026"


def _tile_labels(card: dict[str, Any], share: bool) -> dict[str, Any]:
    """A chart's labels carrying their figures (a pie's their share too):
    her tile cannot be hovered to read them."""
    total = sum(row["value"] for row in card["rows"]) if share else 0
    rows = []
    for row in card["rows"]:
        name = _cut(REPO.sub("", short_date(row["label"])), NAME_LENGTH)
        said = f"{name}: {figure(row['value'], card['unit'])}"
        if total:
            said += f" ({pct(row['value'] / total)})"
        rows.append(row | {"label": said})
    # Bars lie flat (a pie has no bars to lay): names read along them.
    return card | {"rows": rows, "horizontal": not share}


def _tile_table(card: dict[str, Any]) -> dict[str, Any]:
    """A table cut to what her tile shows: its first rows, how many are
    left, and no column of words that only repeats the labels or says the
    same on every row."""
    rows = card["rows"]
    labels = [row["label"] for row in rows]
    kept = []
    for i, is_figure in enumerate(card["figures"]):
        said = [row["values"][i] for row in rows]
        if is_figure or (said != labels and (len(rows) < 2 or len(set(said)) > 1)):
            kept.append(i)
    more = len(rows) - TILE_ROWS
    return card | {
        "title": _cut(card["title"], TITLE_LENGTH)
        + (f" (+{more} more)" if more > 0 else ""),
        "columns": [card["columns"][0], *(card["columns"][i + 1] for i in kept)],
        "figures": [card["figures"][i] for i in kept],
        "rows": [
            row | {"values": [row["values"][i] for i in kept]}
            for row in rows[:TILE_ROWS]
        ],
    }
