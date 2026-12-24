"""What a frontend uses of a service that the API does not, for the parts
pattern (``api-parity``): a frontend may call a service directly, but one
that replaced it would have only the API. Read from what modules name
(``source_index``), never imported."""

from collections.abc import Iterator
from functools import cache

from app.core.source_index import Index, Module, Symbol, meaning, within
from app.core.source_members import Source
from app.services.system.patterns import API_PACKAGE, SERVICE_PACKAGE

FRONTENDS = ("app.components.web_frontend", "app.components.frontend")
# FastAPI's wiring, which hands a route the service: nothing to offer.
WIRING = "deps"


def _named(source: Source, module: Module) -> Iterator[Symbol]:
    """Each function and class ``module`` names, directly or through its
    module, and each method of a class it names, its own or a base's, it
    calls. ponytail: by the method's name, whatever it is called on."""
    called = {name for f in module.functions for name in f.calls}
    for chain in module.uses:
        found = meaning(source.index, module.name, chain)
        if found is None or not within(found[0], SERVICE_PACKAGE):
            continue
        yield found
        if source.is_class(found):
            yield from (m for name in called if (m := source.method(found, name)))


def _used(source: Source, packages: tuple[str, ...]) -> set[Symbol]:
    return {
        symbol
        for module in source.index.naming(f"{SERVICE_PACKAGE}.", tests=False)
        if any(within(module.name, package) for package in packages)
        for symbol in _named(source, module)
    }


@cache
def _missing(index: Index) -> frozenset[Symbol]:
    """What the frontends use and no API route does: one read of the
    project, not one a service. ponytail: kept for the index's life, as
    the parts report is."""
    source = Source(index)
    return frozenset(_used(source, FRONTENDS) - _used(source, (API_PACKAGE,)))


def unoffered(index: Index, modules: list[Module]) -> list[str]:
    """Each function in ``modules`` (a service's) a frontend uses and the
    API does not, where it is defined. Only async ones: they read or
    change something, where a plain one words or shapes what was read."""
    missing = _missing(index)
    return [
        f"{m.path}:{f.start}"
        for m in modules
        if m.name.rpartition(".")[2] != WIRING
        for f in m.functions
        if f.is_async and (m.name, f.qualname) in missing
    ]
