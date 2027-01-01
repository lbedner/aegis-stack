"""A card she drew, as a picture for her tile (``card.Focus.card``): drawn
by the app's own card template (``chat_cards.card_page``, where the stack
has her cards) in a window of the bot's own browser, and its picture taken.

The window loads nothing from the webserver: the bot's browser has no
session there. The page is handed over as it is, under an address of its
own (``ORIGIN``), and the app's static files it links to (its CSS, its
charts) are read from disk (``assets.static_file``)."""

import base64

from playwright.async_api import Browser, Route

from app.core.discovery import optional
from app.core.log import logger

ORIGIN = "http://card.tile"
# Where the stack draws her cards and keeps its static files; without
# them, she has none to picture.
CARDS = "app.components.web_frontend.routes.partials.chat_cards"
ASSETS = "app.components.web_frontend.assets"


async def card_page(card_id: str) -> str | None:
    """The card's own page, where the stack has her cards."""
    # Here, not at the top: her cards load the AI service, whose tools
    # reach back into the meetings service this is part of.
    drawn = optional(CARDS, "card_page")
    return await drawn(card_id) if drawn is not None else None


async def picture(
    browser: Browser, card_id: str, width: int, height: int, scale: float
) -> str | None:
    """The card ``card_id`` as a PNG data URL, as its page draws it laid
    out ``width`` by ``height`` at ``scale`` (``card.js``'s ``panel``): in
    the shape of its place there, so it fills it, its text drawn at its
    size, not shrunk to fit. None for a card that is gone, or a stack
    without her cards."""
    page = await card_page(card_id)
    if page is None:
        return None
    window = await browser.new_context(
        viewport={"width": width, "height": height}, device_scale_factor=scale
    )
    try:
        tab = await window.new_page()
        await tab.route(f"{ORIGIN}/**", lambda route: _serve(route, page))
        await tab.goto(f"{ORIGIN}/", wait_until="networkidle")
        shot = await tab.locator("[data-card]").first.screenshot(animations="disabled")
    except Exception:
        logger.exception("Her card could not be pictured", card_id=card_id)
        return None
    finally:
        await window.close()
    return "data:image/png;base64," + base64.b64encode(shot).decode()


async def _serve(route: Route, page: str) -> None:
    """The page itself, or a static file it links to; nothing else."""
    path = route.request.url.removeprefix(ORIGIN)
    static_file = optional(ASSETS, "static_file")
    if path in ("", "/"):
        await route.fulfill(body=page, content_type="text/html")
    elif static_file is not None and (found := static_file(path)) is not None:
        await route.fulfill(path=found)
    else:
        await route.abort()
