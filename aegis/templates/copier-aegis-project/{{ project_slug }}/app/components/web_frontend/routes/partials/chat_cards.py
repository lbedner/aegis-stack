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

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, Response

from app.components.web_frontend import chat_stack_card, overseer_replay
from app.components.web_frontend import chat_surface as chat
from app.components.web_frontend.chat_surface import ChatSurface
from app.components.web_frontend.rendering import dialog, fragment, templates
from app.components.web_frontend.routes.partials.changes import card_missing
from app.core.db import get_async_session
from app.core.graph import UnknownNodeError
from app.services.ai.service import PathCard, StackCard, cards

ALONE = "partials/chat/card_alone.html"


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
    return fragment(ALONE, card=fragment(template, **context))
