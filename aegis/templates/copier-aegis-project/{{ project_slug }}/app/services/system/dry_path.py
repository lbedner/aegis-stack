"""A route's dry path: every hop it can take, read from the code without
sending a request (``walk``). Anchored at runtime on the route FastAPI
built (``anchor``: its handler, and the dependencies it injects, each
typing the parameter it fills), then static (``trace``, ``dry_walk``):
each body's calls, followed through names, modules, typed locals and
``self`` (``dry_names``), project code only, each function once.

Where the walk cannot see further it stops at that line and says why
(``Reason``); what no static walk sees is ``UNSEEN``. The hops also
collapse to the nodes they join (``edges``), for a reader of the model."""

import asyncio
from collections.abc import Callable, Iterable, Mapping
from functools import cache
from typing import Any

from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute
from starlette.routing import BaseRoute

from app.core import exposure, secrets, source_index
from app.core.app_routes import api_routes
from app.core.ontology import calls
from app.core.ontology.model import Mode
from app.core.source_index import Index, within

from .dry_names import symbol_of
from .dry_walk import REASONS, UNSEEN, Entry, Frozen, Hop, HopKind, Need, Stop, Walker
from .patterns import API_PACKAGE, COMPONENT_PACKAGE, SERVICE_PACKAGE, label, returns

# What callers read from here, defined beside the walk.
__all__ = [
    "REASONS",
    "UNSEEN",
    "DryPath",
    "Entry",
    "Need",
    "anchor",
    "edges_of",
    "entry_of",
    "find",
    "hands_off",
    "reaches_service",
    "trace",
    "walk",
]


class Step(Frozen):
    """Hops collapsed to the nodes they join, as the map draws them."""

    source: str
    target: str
    kind: HopKind
    mode: Mode
    # Made only by hops a loop over a registry reached (or what they did):
    # what is registered when it runs decides it, not this route's code.
    fanned: bool = False


class DryPath(Frozen):
    route: str
    hops: tuple[Hop, ...]
    edges: tuple[Step, ...]
    stops: tuple[Stop, ...]


def find(routes: Iterable[BaseRoute], key: str) -> APIRoute | None:
    """The route behind a ``"<METHOD> <path>"`` key, or None."""
    method, _, path = key.partition(" ")
    return next(
        (
            r
            for r in api_routes(routes)
            if r.path == path and method in r.methods
        ),
        None,
    )


def anchor(route: APIRoute) -> Entry:
    """The route as FastAPI resolved it: its handler and its dependencies."""
    handler = symbol_of(route.endpoint)
    if handler is None:
        raise ValueError(f"{label(route)} has no handler the walk can find")
    return Entry(label(route), handler, _needs(route.dependant))


def entry_of(func: Any, name: str) -> Entry | None:
    """``func`` as a walk's start (a task, a job), or None where the walk
    cannot find its source."""
    handler = symbol_of(func)
    return Entry(name, handler) if handler else None


@cache
def reaches_service(entry: Entry | None, index: Index | None = None) -> bool:
    """Whether ``entry``'s walk (through ``index``, the project's) reaches
    ``app.services`` past its own handler: a function, class or table of
    one, however far down. What the patterns' Service step reads, once an
    entry (its rows ask too)."""
    return _reaches(entry, index, _in_service)


@cache
def hands_off(entry: Entry | None, index: Index | None = None) -> bool:
    """Whether ``entry``'s walk reaches a service or a component's own
    module outside the API (``app.components.runner.tokens``): where a
    component's CLI and its routes share their work. What the thin rule
    reads."""
    return _reaches(entry, index, _in_service_or_component)


def _in_service(symbol: str) -> bool:
    return within(symbol, SERVICE_PACKAGE)


def _in_service_or_component(symbol: str) -> bool:
    return _in_service(symbol) or (
        within(symbol, COMPONENT_PACKAGE) and not within(symbol, API_PACKAGE)
    )


@cache
def hops(entry: Entry, index: Index | None = None) -> tuple[Hop, ...]:
    """``entry``'s walk through ``index`` (the project's), once an entry:
    the patterns' steps and rules each read it."""
    return tuple(trace(entry, index, set()).hops)


def _reaches(
    entry: Entry | None, index: Index | None, where: Callable[[str], bool]
) -> bool:
    return entry is not None and any(
        hop.kind != HopKind.HANDLER and where(hop.symbol) for hop in hops(entry, index)
    )


def _needs(dependant: Dependant) -> tuple[Need, ...]:
    found = []
    for d in dependant.dependencies:
        if (symbol := symbol_of(d.call)) is None:
            continue
        given = returns(d.call)
        typed = symbol_of(given) if isinstance(given, type) else None
        found.append(Need(symbol, d.name, typed, _needs(d)))
    return tuple(found)


async def of(key: str) -> DryPath:
    """The running app's route behind ``key`` (``"GET /api/v1/..."``),
    walked off the event loop (it reads the source); ValueError naming the
    form when there is none."""
    from app.components.backend.main import app_or_built

    app = await asyncio.to_thread(app_or_built)
    found = find(app.routes, key)
    if found is None:
        raise ValueError(f"No route {key!r}; name one as 'METHOD /path'.")
    return await asyncio.to_thread(walk, found)


def require_code_shown() -> None:
    """ValueError, saying why, where the app's source is hidden
    (``exposure.refusal``): a dry path and a read of the code are its lines."""
    if off := exposure.refusal(exposure.CODE):
        raise ValueError(f"The source is hidden here: {off}")


def walk(route: APIRoute) -> DryPath:
    """``route``'s dry path, its hops on the running app's model nodes.
    Raises ValueError while the source is hidden (``exposure.shown``):
    every hop is a line of it."""
    from app.core.ontology import current

    require_code_shown()
    return trace(anchor(route), ids={n.id for n in current().nodes})


def trace(
    entry: Entry,
    index: Index | None = None,
    ids: set[str] | None = None,
    providers: Mapping[str, list[str]] | None = None,
) -> DryPath:
    """``entry`` walked through ``index`` (the project's): hops on the
    nodes of ``ids`` (a part's own, given none), outside providers by the
    package holding their keys (``calls.by_package``, given none)."""
    walker = Walker(
        index or source_index.project(),
        ids,
        calls.by_package(secrets.declared()) if providers is None else providers,
    )
    walker.start(entry)
    return DryPath(
        route=entry.route,
        hops=tuple(walker.hops),
        edges=edges_of(walker.hops),
        stops=tuple(walker.stops),
    )


def edges_of(hops: list[Hop]) -> tuple[Step, ...]:
    """``hops`` collapsed to the nodes they join, each once; a step only
    hops under a registry's loop make is ``fanned``."""
    by_id = {h.id: h for h in hops}
    fanned: set[int] = set()
    found: dict[tuple[str, str, HopKind], Step] = {}
    for hop in hops:  # a hop's parent comes before it
        if hop.through or hop.parent in fanned:
            fanned.add(hop.id)
        parent = by_id.get(hop.parent) if hop.parent else None
        source = parent.node if parent else None
        if source and hop.node and source != hop.node:
            key = (source, hop.node, hop.kind)
            step = Step(
                source=source,
                target=hop.node,
                kind=hop.kind,
                mode=hop.mode,
                fanned=hop.id in fanned,
            )
            if key not in found or found[key].fanned and not step.fanned:
                found[key] = step
    return tuple(found.values())
