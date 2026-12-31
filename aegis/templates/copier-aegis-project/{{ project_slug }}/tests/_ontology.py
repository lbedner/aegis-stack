"""A system model for a test, from its nodes and edges alone; a node or an
edge from its ids; a route's dry path, walked by hand."""

from collections.abc import Iterable
from types import ModuleType

from fastapi import FastAPI
import pytest

from app.core.ontology import system as ontology_system
from app.core.ontology import system_model
from app.core.ontology.model import (
    AppNode,
    Edge,
    EdgeKind,
    ExternalNode,
    FunctionNode,
    Kind,
    Mode,
    Node,
    ObjectNode,
    PartNode,
    Stack,
    SystemModel,
    TableNode,
    parse_node_id,
)
from app.core.parts import Category
from app.services.system import health
from app.services.system.dry_path import DryPath, Step
from app.services.system.dry_walk import Hop, HopKind

_built: list[SystemModel] = []


def built(app: FastAPI, request: pytest.FixtureRequest) -> SystemModel:
    """``app``'s model, built once, while it runs (``client``): startup has
    registered every health check, as in the webserver."""
    if not _built:
        request.getfixturevalue("client")
        _built.append(system_model(app))
    return _built[0]


def model_of(nodes: Iterable[Node] = (), edges: Iterable[Edge] = ()) -> SystemModel:
    return SystemModel(
        partial=False,
        stack=Stack(name="app", env="dev", build="dev", aegis_version="dev"),
        nodes=tuple(nodes),
        edges=tuple(edges),
    )


def registered(monkeypatch: pytest.MonkeyPatch, *, webserver: bool) -> None:
    """This process a webserver (its parts registered) or a worker (none)."""
    names = ("backend",) if webserver else ()
    monkeypatch.setattr(
        health, "registered_health_names", lambda: {"components": names, "services": ()}
    )


def node_of(key: str) -> Node:
    """The node ``key`` names: a table, an outside provider or a part."""
    kind, name = parse_node_id(key)
    if kind is Kind.OBJECT:
        return ObjectNode(name=name)
    if kind is Kind.EXTERNAL:
        return ExternalNode(name=name)
    return PartNode(kind=kind, name=name, category=Category.APP)


def edge_of(source: str, target: str, kind: EdgeKind = EdgeKind.CALLS) -> Edge:
    return Edge(source=source, target=target, kind=kind)


def serve(
    monkeypatch: pytest.MonkeyPatch, module: ModuleType, model: SystemModel
) -> None:
    """``model`` as the running one ``module`` reads."""

    async def running() -> SystemModel:
        return model

    monkeypatch.setattr(module, "running", running)


def use_model(monkeypatch: pytest.MonkeyPatch, model: SystemModel) -> None:
    """``model`` as the one this process answers with (``current``)."""
    monkeypatch.setattr(ontology_system, "current", lambda _=None: model)


def dry_walk(route: str, entry: str, *edges: tuple[str, str]) -> DryPath:
    """``route``'s dry path, its handler in ``entry``, through ``edges``."""
    handler = Hop(
        id=0,
        parent=None,
        kind=HopKind.HANDLER,
        symbol="handler",
        node=entry,
        path="handler.py",
        line=1,
        text="",
    )
    steps = tuple(
        Step(source=a, target=b, kind=HopKind.CALLS, mode=Mode.SYNC) for a, b in edges
    )
    return DryPath(route=route, hops=(handler,), edges=steps, stops=())


def an_outside_system() -> SystemModel:
    """An outside system as it is read in: an app calling one of its
    functions, tables linking to each other (one to itself, two both
    ways), and a cron nothing calls."""
    system = "external:hq"
    tables = [TableNode(name=f"public.{n}") for n in "abc"]
    a, b, c = (t.id for t in tables)
    held = ("function:send-sms", "function:nightly", "app:coach", a, b, c)
    return model_of(
        [
            node_of(system),
            FunctionNode(name="send-sms", type="edge-function"),
            FunctionNode(name="nightly", type="cron"),
            AppNode(name="coach"),
            *tables,
        ],
        [
            *(edge_of(system, part, EdgeKind.CONTAINS) for part in held),
            edge_of("app:coach", "function:send-sms"),
            edge_of(a, b, EdgeKind.LINK),
            edge_of(b, a, EdgeKind.LINK),
            edge_of(c, b, EdgeKind.LINK),
            edge_of(c, c, EdgeKind.LINK),
        ],
    )
