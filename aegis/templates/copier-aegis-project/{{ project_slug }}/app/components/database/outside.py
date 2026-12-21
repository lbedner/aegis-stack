"""Outside systems, kept: each one's last read (``OutsideSystem``), written
by whatever reads it (``services.system.supabase_twin``) and laid over the
app's own model as that is read (``app.core.ontology.outside``)."""

from collections.abc import Iterable
from datetime import datetime
from typing import Any

from pydantic import TypeAdapter
from sqlmodel import col, select

from app.core.db import get_async_session
from app.core.ontology.model import Edge, Node

from .models.outside import OutsideSystem

Read = tuple[tuple[Node, ...], tuple[Edge, ...]]
_NODES = TypeAdapter(tuple[Node, ...])
_EDGES = TypeAdapter(tuple[Edge, ...])
# Each system as last parsed, by when it was read: the model is read on
# every ask, and a system (thousands of nodes) is parsed once per read of it.
_parsed: dict[str, tuple[datetime, Read]] = {}


async def keep(system: str, nodes: Iterable[Node], edges: Iterable[Edge]) -> None:
    """Keep ``system``'s read, in place of the one before."""
    row = OutsideSystem(
        name=system,
        nodes=list(_NODES.dump_python(tuple(nodes), mode="json")),
        edges=list(_EDGES.dump_python(tuple(edges), mode="json")),
    )
    async with get_async_session() as session:
        await session.merge(row)


async def kept(session: Any) -> dict[str, Read]:
    """Each kept system's nodes and edges, by its name."""
    stamps = dict(
        (await session.exec(select(OutsideSystem.name, OutsideSystem.read_at))).all()
    )
    stale = [n for n, at in stamps.items() if _parsed.get(n, (None,))[0] != at]
    if stale:
        anew = select(OutsideSystem).where(col(OutsideSystem.name).in_(stale))
        for row in (await session.exec(anew)).all():
            read = _NODES.validate_python(row.nodes), _EDGES.validate_python(row.edges)
            _parsed[row.name] = (row.read_at, read)
    return {name: _parsed[name][1] for name in stamps if name in _parsed}


async def read() -> dict[str, Read]:
    """``kept``, in a session of its own."""
    async with get_async_session(read_only=True) as session:
        return await kept(session)
