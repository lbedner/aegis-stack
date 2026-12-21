"""A card she drew, as a picture on her tile (``bot.tile``): drawn by the
app's own card template in a window of the bot's browser, at her panel's
size. The picture half runs in the browser container, so it is skipped
where none is up."""

import asyncio
import base64
import struct
from types import SimpleNamespace
from typing import Any

import pytest

from app.services.meetings.domains.bot import card, tile
from app.services.meetings.domains.bot.meet import BROWSER_ARGS, MeetPage
from tests._browser import live_browser

CARD_PAGE = (
    '<html><body style="margin:0;background:#0f172a">'
    '<div data-card style="width:100%;height:120px;background:#17CCBF"></div>'
    "</body></html>"
)


async def test_a_card_is_pictured_as_its_page_draws_it_at_her_panels_size(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pictured on a page twice her panel's width at half her tile's
    scale, her card's text was half its size: it is laid out as wide as
    her panel, at its scale."""

    async def page_of(card_id: str) -> str | None:
        return CARD_PAGE if card_id == "card-1" else None

    monkeypatch.setattr(tile, "card_page", page_of)
    async with live_browser(BROWSER_ARGS) as browser:
        pictured = await tile.picture(browser, "card-1", 300, 2)
        gone = await tile.picture(browser, "card-2", 300, 2)
        left = len(browser.contexts)

    assert pictured is not None and _width(pictured) == 600
    assert gone is None
    assert left == 0  # each picture's own window closed behind it


async def test_the_bot_hands_her_card_its_picture_once_and_aside(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Taken in the call's own turn, a picture held up the look (captions,
    her mic) for a second or two; sent with each focus, it crossed to the
    page again on every step. It is taken once, aside, at the size the page
    asks, and handed over once."""
    pictured: list[tuple[str, int, float]] = []
    shown: list[dict[str, Any]] = []

    async def picture(_browser: Any, card_id: str, width: int, scale: float) -> str:
        pictured.append((card_id, width, scale))
        return f"data:{card_id}"

    async def show(_page: Any, **update: Any) -> None:
        shown.append(update)

    monkeypatch.setattr(tile, "picture", picture)
    monkeypatch.setattr(card, "show", show)
    call = MeetPage(_Page())  # type: ignore[arg-type]
    focus = card.Focus(question="Top three?", status=card.SAYING, card="card-1")

    await call.show(focus=focus.model_dump())
    await call.show(focus=focus.model_dump() | {"steps": 2})
    await asyncio.sleep(0.01)  # the picture, aside

    assert pictured == [("card-1", 394, 2)]
    assert [u for u in shown if "drawn" in u] == [
        {"drawn": {"id": "card-1", "picture": "data:card-1"}}
    ]
    assert all("picture" not in (u.get("focus") or {}) for u in shown)


def _width(data_url: str) -> int:
    png = base64.b64decode(data_url.split(",", 1)[1])
    return struct.unpack(">I", png[16:20])[0]


class _Page:
    context = SimpleNamespace(browser=object())

    async def evaluate(self, _script: str) -> dict[str, Any]:
        return {"width": 394, "scale": 2}
