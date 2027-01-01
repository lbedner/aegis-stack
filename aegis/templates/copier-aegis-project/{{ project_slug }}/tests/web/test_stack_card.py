"""A stack card (``stack_card``): the stack a selection builds, on the
map as Overseer draws one. She passes the selection; the check stages its
parts, and the card keeps them, so it redraws without checking again."""

from fastapi.testclient import TestClient
import pytest

from app.components.web_frontend import chat_stack_card
from app.core.ownership import HOST
from app.services.ai.domains.chat import stack_card
from app.services.ai.domains.chat.stack_card import StackAsk, StackCard
from tests.services.ai._cards import ASK, REFUSED
from tests.web import cards
from tests.web.cards import CARDS, opened, stored
from tests.web.dom import none, one, select, text
from tests.web.zoomed import nodes

CORE = (HOST, "frontend")


MARKS = "[data-node], [data-chip]"
client = cards.client


async def _drawn(**ask: str) -> tuple[StackCard, str]:
    """The card a selection builds, and its map."""
    card = await stack_card.prepare(StackAsk(title="Any", **ask))
    return card, str(chat_stack_card.drawn(card)["stack_map"])


async def test_a_part_named_as_the_cli_names_it_lands_on_its_map_node() -> None:
    """``redis`` is the Cache; the queue a worker stands on is drawn with
    it, and never as brought."""
    card, html = await _drawn(components="redis,worker")
    assert {"cache", "worker"} <= {part.key for part in card.parts}
    assert chat_stack_card.BROUGHT not in text(one(html, "[data-node=queue]"))


async def test_no_queue_is_drawn_where_nothing_takes_from_one() -> None:
    """As Overseer's own map: the queue is the worker's, not the cache's."""
    _, html = await _drawn(components="redis")
    none(html, "[data-node=queue]")


@pytest.mark.parametrize("components", ["htmx", "worker", "mcp,secrets"])
async def test_every_stack_has_its_server_and_frontend(components: str) -> None:
    """What every stack is built on is on every card, asked for or not,
    and never as brought: the Server is where the rest is drawn."""
    card, html = await _drawn(components=components)
    core = {part.key: part.brought for part in card.parts if part.key in CORE}
    assert core == {HOST: False, "frontend": False}
    drawn = {el.get("data-node") or el.get("data-chip") for el in select(html, MARKS)}
    assert {part.key for part in card.parts} <= drawn


async def test_a_service_is_its_own_small_card_wired_to_what_it_needs() -> None:
    """A service is drawn apart from the Server, smaller than a component,
    with a line from the Server and one to each part it needs; what
    else runs in the Server stays its chip."""
    _, html = await _drawn(components="database,htmx", services="auth")
    none(html, "[data-chip=auth]")
    # named by its title, as a node is, so her words light it (mentions.js)
    assert text(one(html, "[data-chip=web_frontend] [data-title]")) == "Web Frontend"
    small = one(html, "[data-node=auth]").get("style") or ""
    big = one(html, "[data-node=database]").get("style") or ""
    assert _height(small) < _height(big)
    lines = {
        (el.get("data-from"), el.get("data-to")) for el in select(html, "[data-link]")
    }
    assert {(HOST, "auth"), ("auth", "database")} <= lines


def _height(style: str) -> float:
    return float(style.split("height:")[1].split("%")[0])


async def test_opened_larger_a_refused_one_says_its_rule_not_a_command(
    client: TestClient,
) -> None:
    large = opened(client, await stored("stack", await stack_card.prepare(REFUSED)))
    none(large, "[data-command]")
    assert "database" in text(one(large, "[data-refused]"))


async def test_the_card_is_the_map_of_what_is_kept(client: TestClient) -> None:
    card_id = await stored("stack", await stack_card.prepare(ASK))
    card = one(client.get(f"{CARDS}/{card_id}").text, "[data-card=stack]")
    assert {HOST, "database", "inference"} <= nodes(card)
    assert "Server" in text(one(card, f"[data-node={HOST}]"))  # as Overseer names it
    assert "org" in text(one(card, "[data-node=auth]"))
    assert chat_stack_card.BROUGHT in text(one(card, "[data-node=database]"))
    assert select(card, "[data-link]")  # the Server's line to its database
    none(card, "[data-command]")  # the thumbnail: the map alone


async def test_opened_larger_it_is_the_whole_map_and_its_command(
    client: TestClient,
) -> None:
    """Marked to show whole: a map is wider than a dialog, and the one that
    holds it widens to it."""
    large = opened(client, await stored("stack", await stack_card.prepare(ASK)))
    assert text(one(large, "[data-command] code")).startswith("uvx aegis-stack init")
    one(one(large, "[data-fit-whole]"), "[data-node=database]")


async def test_a_part_is_named_as_the_stack_it_builds_will_name_it() -> None:
    """One name for a part, whether or not the stack drawing it has it."""
    _, html = await _drawn(components="mcp", services="auth,comms")
    names = {
        key: text(
            one(html, f"[data-node={key}] [data-title], [data-chip={key}] [data-title]")
        )
        for key in ("auth", "comms", "mcp")
    }
    assert names == {"auth": "Authentication", "comms": "Communications", "mcp": "MCP"}
