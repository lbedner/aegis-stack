"""Outside systems laid over the app's own model: a system the app reads
but is not (another team's database, its functions, the apps calling
them), each kept as its last read (``components.database.outside``) by
whatever reads it (``services.system.supabase_twin``). Laid on as the model
is read (``observed.running``), so a new read shows on the next ask, with
nothing rebuilt; each system is its own ``external:<name>`` node, containing its
nodes."""

from app.core.discovery import optional
from app.core.log import logger
from app.core.ontology.model import (
    Edge,
    EdgeKind,
    ExternalNode,
    Kind,
    Node,
    SystemModel,
    node_id,
)
from app.core.ontology.summary import outside_reads


def owner(system: str) -> str:
    """The node id an outside system's nodes belong to."""
    return node_id(Kind.EXTERNAL, system)


async def laid(model: SystemModel) -> SystemModel:
    """``model`` with every kept outside system on it; as it is when none
    is kept, or the store cannot be read (said in the log)."""
    read = optional("app.components.database.outside", "read")
    if read is None:  # no database: none is kept
        return model
    try:
        systems = await read()
    # Any failure: the app's own model never waits on an outside one (a CLI
    # with no database reachable fails at connect, as a TypeError on one).
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "Outside systems unread: the database did not answer", error=str(exc)
        )
        return model
    if not systems:
        return model
    # A node the model has already (a provider of the same name) stays its own.
    nodes: dict[str, Node] = {n.id: n for n in model.nodes}
    edges = list(model.edges)
    for name, (theirs, their_edges) in systems.items():
        for n in (ExternalNode(name=name, description=outside_reads(name)), *theirs):
            nodes.setdefault(n.id, n)
        edges += [
            Edge(source=owner(name), target=n.id, kind=EdgeKind.CONTAINS)
            for n in theirs
        ]
        edges += their_edges
    return model.model_copy(
        update={"nodes": tuple(nodes.values()), "edges": tuple(dict.fromkeys(edges))}
    )
