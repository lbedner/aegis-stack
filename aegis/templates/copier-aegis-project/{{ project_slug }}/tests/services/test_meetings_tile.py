"""A card she drew, as a picture on her tile (``bot.tile``): drawn by the
app's own card template in a window of the bot's browser, at her panel's
size. The picture half runs in the browser container, so it is skipped
where none is up."""

import asyncio
import base64
import re
import struct
from types import SimpleNamespace
from typing import Any

import pytest

from app.services.meetings.domains.bot import card, tile
from app.services.meetings.domains.bot.meet import BROWSER_ARGS, MeetPage
from tests._browser import live_browser

CARD_PAGE = (
    '<html><body style="margin:0;background:#0f172a">'
    '<div data-card style="width:100%;height:100vh;background:#17CCBF"></div>'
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
        pictured = await tile.picture(browser, "card-1", 300, 200, 2)
        gone = await tile.picture(browser, "card-2", 300, 200, 2)
        left = len(browser.contexts)

    assert pictured is not None and _size(pictured) == (600, 400)
    assert gone is None
    assert left == 0  # each picture's own window closed behind it


async def test_the_bot_hands_her_card_its_picture_once_and_aside(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Taken in the call's own turn, a picture held up the look (captions,
    her mic) for a second or two; sent with each focus, it crossed to the
    page again on every step. It is taken once, aside, at the size the page
    asks, and handed over once."""
    pictured: list[tuple[str, int, int, float]] = []
    shown: list[dict[str, Any]] = []

    async def picture(
        _browser: Any, card_id: str, width: int, height: int, scale: float
    ) -> str:
        pictured.append((card_id, width, height, scale))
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

    assert pictured == [("card-1", 512, 288, 2.5)]
    assert [u for u in shown if "drawn" in u] == [
        {"drawn": {"id": "card-1", "picture": "data:card-1"}}
    ]
    assert all("picture" not in (u.get("focus") or {}) for u in shown)


async def _card_page(
    monkeypatch: pytest.MonkeyPatch, kind: str, payload: dict[str, Any]
) -> str:
    """The page her tile pictures for a kept card of ``kind``."""
    chat_cards = pytest.importorskip(tile.CARDS)

    async def stored_card(card_id: str) -> Any:
        return SimpleNamespace(id=card_id, kind=kind, payload=payload)

    monkeypatch.setattr(chat_cards.cards, "stored_card", stored_card)
    return await chat_cards.card_page("card-1")


async def test_a_long_table_is_cut_to_what_her_tile_can_show(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Thirteen issues shrunk into her tile were unreadable: it shows the
    first few, says how many are left, and leaves out columns of words that
    say the same on every row or only repeat the label. A column of figures
    stays, the same or not. A title too long for its line is cut: wrapped,
    it pushes the last row off."""
    page = await _card_page(
        monkeypatch,
        "table",
        {
            "title": "Left to do " + "before the release " * 6,
            "columns": ["", "Milestone", "Open", "State"],
            "figures": [False, True, False],
            "rows": [
                {"label": f"Item {n}", "values": [f"Item {n}", 3, "open"]}
                for n in range(13)
            ],
        },
    )

    title = re.search(r"Left to do [^<]*", page)
    assert title is not None and title[0].strip().endswith("\u2026 (+5 more)")
    assert len(title[0].strip()) <= 72
    assert "Item 7" in page and "Item 8" not in page
    assert "Open" in page
    assert "State" not in page and "Milestone" not in page


async def test_a_tables_title_keeps_to_one_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Short enough to be let be, a title in wide letters still wrapped."""
    title = "WWWW " * 11
    payload = {"title": title, "columns": ["", "Open"], "figures": [True]}
    rows = [{"label": "One", "values": [1]}]
    html = await _card_page(monkeypatch, "table", payload | {"rows": rows})

    async with live_browser(BROWSER_ARGS) as browser:
        page = await browser.new_page(viewport={"width": 576, "height": 288})
        await page.set_content(html, wait_until="domcontentloaded")
        line = page.get_by_text(title.strip(), exact=True)
        lines = await line.evaluate(
            "(el) => { const r = document.createRange(); r.selectNodeContents(el);"
            " return new Set([...r.getClientRects()].map((b) => b.top)).size; }"
        )
    assert lines == 1


async def test_a_pie_says_what_each_slice_is(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Her tile cannot be hovered: the legend names each slice, its figure
    and its share, and the picture is not taken mid-animation."""
    page = await _card_page(
        monkeypatch,
        "pie",
        {
            "title": "Bugs",
            "measure": "Count",
            "unit": "count",
            "rows": [{"label": "Open", "value": 1}, {"label": "Other", "value": 3}],
        },
    )

    assert "Open: 1 (25%)" in page and "Other: 3 (75%)" in page
    assert "data-still" in page


async def test_bars_lie_flat_under_short_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ten long milestone names under upright bars piled onto each other:
    on her tile the bars lie flat, each named without its repository, cut
    short, with its figure."""
    name = "acme/widgets 82 Meetings (meetings service + browser component)"
    page = await _card_page(
        monkeypatch,
        "bar",
        {
            "title": "Open by milestone",
            "measure": "items",
            "unit": "count",
            "rows": [{"label": name, "value": 13}],
        },
    )

    assert "82 Meetings (meetings service" in page
    assert "acme/widgets" not in page and "browser component" not in page
    assert '"horizontal": true' in page


def _size(data_url: str) -> tuple[int, int]:
    png = base64.b64decode(data_url.split(",", 1)[1])
    width, height = struct.unpack(">II", png[16:24])
    return width, height


class _Page:
    context = SimpleNamespace(browser=object())

    async def evaluate(self, _script: str) -> dict[str, Any]:
        return {"width": 512, "height": 288, "scale": 2.5}
