"""A stack card (``stack_card``): the stack a selection builds, on the
map as Overseer draws one. She passes the selection; the check stages its
parts, and the card keeps them, so it redraws without checking again."""

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.components.web_frontend import chat_stack_card
from app.core.ownership import HOST, by_cli
from app.core.tools import result_data
from app.services.ai.domains.chat import cards, stack_card
from app.services.ai.domains.chat.cards import card_stage, draw_card
from app.services.ai.domains.chat.stack_card import StackAsk
from app.services.ai.domains.chat.user_memory import memory_user
from tests._session import opens
from tests.web.cards import CARDS, opened, stored
from tests.web.dom import none, one, select, text
from tests.web.overseer import AI, sign_in, status_with

ASK = StackAsk(title="A booking site", services="auth[org],ai[anthropic,rag]")
CORE = (HOST, "frontend")
MARKS = "[data-node], [data-chip]"


@pytest.fixture
def client(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    sign_in(app, monkeypatch, status_with(services=[AI]))
    return TestClient(app)


async def test_a_selection_is_staged_as_the_parts_it_builds() -> None:
    card = await stack_card.prepare(ASK)
    parts = {part.key: part for part in card.parts}
    assert parts["auth"].options == ["org"] and not parts["auth"].brought
    assert parts["ai"].options == ["anthropic", "rag"]
    assert parts["database"].brought
    assert parts["inference"].brought
    assert parts["inference"].options == ["no_chat", "embeddings"]
    assert card.command.startswith("uvx aegis-stack init ")


async def test_a_part_named_as_the_cli_names_it_lands_on_its_map_node() -> None:
    """``redis`` is the Cache; the queue a worker stands on is drawn with
    it, and never as brought."""
    card = await stack_card.prepare(StackAsk(title="Queued", components="redis,worker"))
    assert {"cache", "worker"} <= {part.key for part in card.parts}
    html = str(chat_stack_card.drawn(card)["stack_map"])
    assert chat_stack_card.BROUGHT not in text(one(html, "[data-node=queue]"))


async def test_no_queue_is_drawn_where_nothing_takes_from_one() -> None:
    """As Overseer's own map: the queue is the worker's, not the cache's."""
    card = await stack_card.prepare(StackAsk(title="Cached", components="redis"))
    none(str(chat_stack_card.drawn(card)["stack_map"]), "[data-node=queue]")


@pytest.mark.parametrize("components", ["htmx", "worker", "mcp,secrets"])
async def test_every_stack_has_its_server_and_frontend(components: str) -> None:
    """What every stack is built on is on every card, asked for or not,
    and never as brought: the Server is where the rest is drawn."""
    card = await stack_card.prepare(StackAsk(title="Any", components=components))
    core = {part.key: part.brought for part in card.parts if part.key in CORE}
    assert core == {HOST: False, "frontend": False}
    html = str(chat_stack_card.drawn(card)["stack_map"])
    drawn = {el.get("data-node") or el.get("data-chip") for el in select(html, MARKS)}
    assert {part.key for part in card.parts} <= drawn


async def test_a_service_is_its_own_small_card_wired_to_what_it_needs() -> None:
    """A service is drawn apart from the Server, smaller than a component,
    with a line from the Server and one to each part it needs; what
    else runs in the Server stays its chip."""
    card = await stack_card.prepare(
        StackAsk(title="Login", components="database,htmx", services="auth")
    )
    html = str(chat_stack_card.drawn(card)["stack_map"])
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


REFUSED = StackAsk(title="No", components="redis", services="auth")


async def test_a_refused_selection_is_drawn_with_its_rule_and_its_fix() -> None:
    """What she asked for, the rule it breaks in its own sentence, and what
    would satisfy it: no command, as ``init`` would build nothing."""
    card = await stack_card.prepare(REFUSED)
    assert not card.command
    assert any("database" in rule for rule in card.rules)
    assert card.missing == ["database"]
    assert {by_cli("redis"), "auth"} <= {part.key for part in card.parts}


async def test_a_refused_blueprint_is_drawn_as_the_parts_it_stands_for() -> None:
    card = await stack_card.prepare(
        StackAsk(title="Old", blueprint="finance", python_version="2.7")
    )
    assert card.rules and not card.command
    assert "finance" in {part.key for part in card.parts}
    # One the menu does not list stands for nothing but its rule.
    unknown = await stack_card.prepare(StackAsk(title="?", blueprint="nope"))
    assert unknown.rules and {p.key for p in unknown.parts} == set(CORE)


async def test_opened_larger_a_refused_one_says_its_rule_not_a_command(
    client: TestClient,
) -> None:
    large = opened(client, await stored("stack", await stack_card.prepare(REFUSED)))
    none(large, "[data-command]")
    assert "database" in text(one(large, "[data-refused]"))


async def test_drawn_it_answers_what_the_check_found(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One call, not a ``stack_check`` and then the draw: the draw
    hands back the card it kept, its command or the rules it breaks."""
    monkeypatch.setattr(cards, "get_async_session", opens(async_db_session))
    with memory_user("0", conversation_id="conv-1"), card_stage():
        built = result_data(await draw_card("stack", ASK.model_dump()))
        refused = result_data(await draw_card("stack", REFUSED.model_dump()))
    assert built["card"]["command"].startswith("uvx aegis-stack init ")
    assert refused["card"]["missing"] == ["database"]
    assert not refused["card"]["command"]


@pytest.mark.parametrize("ask", [{}, {"components": ""}])
async def test_no_selection_is_nothing_to_draw(ask: dict[str, str]) -> None:
    with pytest.raises(ValueError, match="selection"):
        await stack_card.prepare(StackAsk(title="Empty", **ask))


async def test_a_stray_comma_is_not_a_part() -> None:
    card = await stack_card.prepare(StackAsk(title="Comma", services="auth,"))
    assert "auth" in {part.key for part in card.parts}


async def test_the_card_is_the_map_of_what_is_kept(client: TestClient) -> None:
    card_id = await stored("stack", await stack_card.prepare(ASK))
    card = one(client.get(f"{CARDS}/{card_id}").text, "[data-card=stack]")
    assert {HOST, "database", "inference"} <= {
        node.get("data-node") for node in select(card, "[data-node]")
    }
    assert "Server" in text(one(card, f"[data-node={HOST}]"))  # as Overseer names it
    assert "org" in text(one(card, "[data-node=auth]"))
    assert chat_stack_card.BROUGHT in text(one(card, "[data-node=database]"))
    assert select(card, "[data-link]")  # the Server's line to its database
    none(card, "[data-command]")  # the thumbnail: the map alone


async def test_opened_larger_it_is_the_whole_map_and_its_command(
    client: TestClient,
) -> None:
    """A map is wider than a dialog: the one that holds a card marked to
    show whole is the wide one, so nothing is cut off."""
    dialog = one(client.get("/overseer").text, "dialog#dialog")
    assert "has-[[data-fit-whole]]:max-w-" in (dialog.get("class") or "")
    large = opened(client, await stored("stack", await stack_card.prepare(ASK)))
    assert text(one(large, "[data-command] code")).startswith("uvx aegis-stack init")
    one(one(large, "[data-fit-whole]"), "[data-node=database]")


@pytest.mark.parametrize(
    ("key", "title"),
    [("auth", "Authentication"), ("comms", "Communications"), ("mcp", "MCP")],
)
def test_a_part_is_named_as_the_stack_it_builds_will_name_it(
    key: str, title: str
) -> None:
    """One name for a part, whether or not the stack drawing it has it."""
    assert chat_stack_card._title(key) == title
