"""The cards drawn earlier in this conversation (a call is one), listed, or
one put back up as it was saved: nothing looked up, nothing drawn again. It
goes up as a copy, since a thread and a tile know a card by its id."""

from datetime import datetime
import json

from pydantic import BaseModel

from app.core.db import get_async_session
from app.core.figures import FIGURES
from app.core.tools import Refused, current_conversation_id, register_tool
from app.services.ai.domains.chat.cards import Drawn, keep, on_stage, put_up
from app.services.ai.models.chat_card import ChatCard
from app.services.ai.queries import cards_drawn


class CardBrief(BaseModel):
    model_config = FIGURES

    id: str
    kind: str
    title: str
    drawn_at: datetime


class CardsDrawn(BaseModel):
    model_config = FIGURES

    cards: list[CardBrief]


async def drawn_cards(show: str = "") -> CardsDrawn | Drawn | Refused:
    """The cards drawn earlier in this conversation (in a meeting: this
    call), newest first. Asked to see one again ("put that pie back up",
    "show the bugs chart again"), pass words of its title or kind, or its
    id, as ``show``: the saved card goes back up as it was, its figures not
    looked up again, so do not draw it anew. For figures as they are now,
    look them up and draw a new card instead. With no ``show``, lists them.
    """
    conversation_id = current_conversation_id.get()
    if not conversation_id:
        return Refused(error="No conversation turn is active; nothing to show.")
    saved: dict[str, ChatCard] = {}  # one of each, its copies left out
    async with get_async_session() as session:
        for card in await cards_drawn(session, conversation_id):
            saved.setdefault(f"{card.kind} {json.dumps(card.payload)}", card)
        kept = [
            CardBrief(
                id=card.id,
                kind=card.kind,
                title=card.payload.get("title") or card.kind,
                drawn_at=card.created_at,
            )
            for card in saved.values()
        ]
        if not show.strip():
            return CardsDrawn(cards=kept)
        if not on_stage():
            return Refused(error="No one can see a card from here; nothing was shown.")
        words = show.lower().split()
        row = next(
            (
                row
                for card, row in zip(kept, saved.values(), strict=True)
                if card.id == show
                or all(w in f"{card.title} {card.kind}".lower() for w in words)
            ),
            None,
        )
        copy = keep(session, conversation_id, row.kind, row.payload) if row else None
    if copy:
        return put_up(copy.kind, copy.id)
    titles = "; ".join(f"{card.title} ({card.kind})" for card in kept)
    return Refused(error=f"No card matches {show!r}. Drawn: {titles or 'none'}.")


register_tool(
    "drawn_cards",
    drawn_cards,
    description="List the cards drawn in this conversation, or put one back up",
    effect="read",
    doing="Finding that card",
)
