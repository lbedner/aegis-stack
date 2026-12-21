"""Outside systems laid over the model (``ontology.outside``): each kept
system's last read, its nodes under the system's own node."""

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.components.database import outside as kept_outside
from app.core.ontology import outside
from app.components.database.models.outside import OutsideSystem
from app.core.ontology.model import (
    AppNode,
    Edge,
    EdgeKind,
    FunctionNode,
    Kind,
    PartNode,
    TableNode,
)
from app.core.parts import Category
from tests._ontology import model_of
from tests._session import rows_of

OWN = PartNode(kind=Kind.SERVICE, name="ai", category=Category.AI)
USERS = TableNode(name="public.users", owner="external:shop")
ORDERS = TableNode(name="public.orders", owner="external:shop")
SEND = FunctionNode(name="send-sms", type="edge-function")
COACH = AppNode(name="coach")
LINK = Edge(
    source="table:public.orders",
    target="table:public.users",
    kind=EdgeKind.LINK,
    via="user_id",
    to="id",
)
USES = Edge(source="app:coach", target="function:send-sms", kind=EdgeKind.CALLS)


async def test_with_nothing_kept_the_model_is_unchanged(
    outside_db: AsyncSession,
) -> None:
    model = model_of([OWN])

    assert await outside.laid(model) == model


async def test_a_kept_system_lays_its_nodes_and_edges_under_its_own_node(
    outside_db: AsyncSession,
) -> None:
    await kept_outside.keep("shop", [USERS, ORDERS, SEND, COACH], [LINK, USES])

    found = await outside.laid(model_of([OWN]))

    ids = [n.id for n in found.nodes]
    assert ids == [
        "service:ai",
        "external:shop",
        "table:public.users",
        "table:public.orders",
        "function:send-sms",
        "app:coach",
    ]
    assert found.nodes[2] == USERS
    edges = {(e.source, e.target, e.kind) for e in found.edges}
    assert ("table:public.orders", "table:public.users", EdgeKind.LINK) in edges
    assert ("app:coach", "function:send-sms", EdgeKind.CALLS) in edges
    assert ("external:shop", "function:send-sms", EdgeKind.CONTAINS) in edges
    assert next(e for e in found.edges if e.kind is EdgeKind.LINK).via == "user_id"


@pytest.mark.queryspy(allow_n_plus_one=True)  # kept twice in turn, by design
async def test_keeping_again_replaces_the_last_read(outside_db: AsyncSession) -> None:
    await kept_outside.keep("shop", [USERS, ORDERS], [LINK])
    await kept_outside.keep("shop", [USERS], [])

    found = await outside.laid(model_of())

    assert [n.id for n in found.nodes] == ["external:shop", "table:public.users"]
    assert len(await rows_of(outside_db, OutsideSystem)) == 1


@pytest.mark.queryspy(allow_n_plus_one=True)  # read three times, by design
async def test_a_system_is_parsed_again_only_once_it_is_kept_anew(
    outside_db: AsyncSession,
) -> None:
    await kept_outside.keep("shop", [USERS], [])
    first = (await kept_outside.kept(outside_db))["shop"]
    assert (await kept_outside.kept(outside_db))["shop"] is first

    await kept_outside.keep("shop", [USERS, ORDERS], [LINK])

    assert len((await kept_outside.kept(outside_db))["shop"][0]) == 2


async def test_an_unreadable_store_leaves_the_model_as_it_is(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken(read_only: bool = False) -> None:
        raise OSError("database down")

    monkeypatch.setattr(kept_outside, "get_async_session", broken)
    model = model_of([OWN])

    assert await outside.laid(model) == model


async def test_a_kept_system_says_where_its_figures_are(
    outside_db: AsyncSession,
) -> None:
    """Asked for first, the system's own node points at the one call that
    counts it, rather than leave a reader to walk its nodes."""
    await kept_outside.keep("shop", [USERS], [])

    found = await outside.laid(model_of([OWN]))

    shop = next(n for n in found.nodes if n.id == "external:shop")
    assert 'aggregate(name="system.outside")' in shop.description
    # Asked who calls a function, she said the map could not say: it can.
    assert "`calls`" in shop.description
