"""What the app is, in brief (``summary``): the ``ontology`` tool's answer
with no arguments. The app, its nodes counted by kind, its parts where the
reader may see them, and its data: the tables by the part owning them, each
with the tables it links to, and the changes that can be made to them.
Read from the model alone, so the same model answers the same; ``text``
writes it as an agent always has it (``app_map``, a context module)."""

from collections import Counter

from pydantic import BaseModel, ConfigDict

from app.core.ontology.model import (
    CRON_IS,
    ChangeNode,
    EdgeKind,
    JobNode,
    ObjectNode,
    PartNode,
    PartOption,
    QueueNode,
    Stack,
    SystemModel,
    TaskNode,
    counts_as,
    parse_node_id,
)

# The owner a table no part owns is listed under.
UNOWNED = "unowned"
# Where the map ends, its first line: with it in hand an agent answers
# from it and fills in the rest from general knowledge, unless told what
# it lacks and what has it. Anyone but an admin has no route walk.
EDGE = (
    "This app, read from its code. This map has no routes, functions, "
    "files, what depends on what, or how a request moves between parts: for "
    "any of those, call the ontology tool before answering (a part's "
    "neighbours say what it uses and what uses it; a route's walk gives each "
    "step's file and line). Never fill them in from general knowledge; where "
    "neither says, say you don't know."
)
DATA_EDGE = (
    "This app's data, read from its code. For more than this map has, call "
    "the ontology tool before answering. Never fill it in from general "
    "knowledge; where neither says, say you don't know."
)


# The most a list gives a caller who asks for more than its first hundred
# (``ontology``'s ``limit``, held in ``app.services.system.cuts``).
MAX_LIMIT = 2000


def outside_reads(system: str) -> str:
    """How an outside system is read, its worked calls naming ``system``:
    said in the map, and by the system's own node (``outside.laid``)."""
    return (
        "Read from the system, not this code. How many is one call, no look"
        ' first: found = (await aggregate(name="system.outside"))'
        f'.get("systems", {{}}).get("{system}", {{}}) is this system\'s own'
        ' figures, each a count by its label: found.get("calls_by_app", {})'
        " is each app with how many functions it uses,"
        ' found.get("by_kind", {}) how many of each kind.'
        # Typed, though the aggregate's own line lists them: without them
        # here she printed the whole answer first, then drew no card.
        " The other figures, read the same way: tables_by_schema, views (one"
        " number), functions_by_auth (a type, then each auth), retired and"
        " uncalled (each by type), crons_by_type and crons_by_schedule"
        f" ({CRON_IS})."
        " Which ones: each kind"
        " counted is a list,"
        ' ontology(kind="cron") names every cron with its schedule,'
        ' ontology(kind="edge-function", text="words of a name") each match'
        " with its auth, and `active: false` on a retired one (said of no"
        " other, so nothing is left to check)."
        ' One: ontology(node="function:<name>") says which apps'
        " use it (their `calls` edges), a table's node what it links to (`link`)."
        " Which ones by name across all of a kind (the functions no app uses,"
        " the ones only one app uses; how many is a figure above): one script,"
        f' one read. ontology(kind="edge-function", limit={MAX_LIMIT})'
        '.get("nodes", []) is every one, each with `app_count`, how many apps'
        " call it (0: no app uses it); filter, and print only the names."
        " `limit` is for this"
        " alone. What reads a system in, and when:"
        ' ontology(node="external:<name>") gives the job that `calls` it first,'
        " that job's node its schedule. The system's node is read for nothing"
        " else: it says what it contains, never who uses what."
    )


class ChangeBrief(BaseModel):
    """A change an agent may propose: what it does, the table it changes."""

    model_config = ConfigDict(frozen=True)

    title: str
    table: str | None


class Summary(BaseModel):
    """What the app is, in brief: ``parts`` empty where the reader may see
    only the app's data (``SystemModel.domain``)."""

    model_config = ConfigDict(frozen=True)

    app: Stack
    counts: dict[str, int]  # nodes by kind: an ``object`` is a table
    parts: tuple[PartNode, ...] = ()
    jobs: tuple[JobNode, ...] = ()  # an admin's, as parts are
    queues: dict[str, list[str]] = {}  # the worker's: queue id -> its tasks
    tables: dict[str, dict[str, list[str]]]  # owner -> table -> tables it links to
    changes: dict[str, ChangeBrief]
    outside: dict[str, dict[str, int]] = {}  # system -> kind -> count


def _name(found: str) -> str:
    return parse_node_id(found)[1]


def tables(model: SystemModel) -> dict[str, dict[str, list[str]]]:
    """Each table by the part owning it, with the tables it links to."""
    links: dict[str, dict[str, None]] = {}  # each linked table once, in order
    for edge in model.edges:
        if edge.kind is EdgeKind.LINK:
            links.setdefault(edge.source, {})[_name(edge.target)] = None
    grouped: dict[str, dict[str, list[str]]] = {}
    for node in model.nodes:
        if isinstance(node, ObjectNode):
            owned = grouped.setdefault(node.owner or UNOWNED, {})
            owned[node.name] = list(links.get(node.id, {}))
    return grouped


def summary(model: SystemModel) -> Summary:
    return Summary(
        app=model.stack,
        counts=Counter(n.kind.value for n in model.nodes),
        parts=tuple(n for n in model.nodes if isinstance(n, PartNode)),
        jobs=tuple(n for n in model.nodes if isinstance(n, JobNode)),
        queues={
            q.id: [
                t.name
                for t in model.nodes
                if isinstance(t, TaskNode) and t.queue == q.name
            ]
            for q in model.nodes
            if isinstance(q, QueueNode)
        },
        tables=tables(model),
        changes={
            n.name: ChangeBrief(
                title=n.title, table=_name(n.object) if n.object else None
            )
            for n in model.nodes
            if isinstance(n, ChangeNode)
        },
        outside=outside(model),
    )


def outside(model: SystemModel) -> dict[str, dict[str, int]]:
    """Each outside system's nodes (what its ``external`` node contains),
    counted by kind, a function by its type (an edge function, an RPC),
    and with the crons when it runs on a schedule (``counts_as``)."""
    kinds = {n.id: counts_as(n) for n in model.nodes}
    counted: dict[str, Counter[str]] = {}
    for e in model.edges:
        if e.kind is EdgeKind.CONTAINS and e.source.startswith("external:"):
            counted.setdefault(_name(e.source), Counter()).update(kinds[e.target])
    return {system: dict(found) for system, found in counted.items()}


def text(found: Summary) -> str:
    """``found`` as a short map for a prompt: each part with what it is
    for and how it is built (its sub-parts left to the tool, as its routes
    are), the scheduled jobs, the worker's queues with their tasks, the
    tables by owner with what each links to, the changes, and the outside
    systems read, each counted by kind. Nothing live (no traffic, health or rows), so its bytes stay the same
    turn to turn and a provider's prompt cache serves them."""
    lines = [EDGE if found.parts else DATA_EDGE]
    if found.parts:
        lines += ["", "Parts (as built here, and what else each could be):"] + [
            _part_line(p) for p in found.parts if p.owner is None
        ]
    if found.jobs:
        lines += ["", "Scheduled jobs (whose, and when):"] + [
            f"- {job.name} ({job.owner}): {job.schedule}" for job in found.jobs
        ]
    if found.queues:
        lines += ["", "Worker queues (the tasks each runs):"] + [
            f"- {queue}: {', '.join(tasks)}" for queue, tasks in found.queues.items()
        ]
    if found.tables:
        lines += ["", "Tables, by owner (a table's links in brackets):"] + [
            f"- {owner}: " + ", ".join(_linked(t, links) for t, links in owned.items())
            for owner, owned in found.tables.items()
        ]
    if found.changes:
        lines += ["", "Changes that can be proposed:"] + [
            f"- {name}: {change.title} (on {change.table})"
            if change.table
            else f"- {name}: {change.title}"
            for name, change in found.changes.items()
        ]
    if found.outside:
        lines += [
            "",
            f"Outside systems the app reads. {outside_reads(next(iter(found.outside)))}",
        ] + [
            f"- external:{system}: "
            + ", ".join(f"{n} {kind}" for kind, n in kinds.items())
            for system, kinds in found.outside.items()
        ]
    return "\n".join(lines)


def _part_line(part: PartNode) -> str:
    """A part, what it is for, and each option as built: ``backend taskiq
    (of arq, taskiq, dramatiq)``, ``rag on``; one with no recorded choice
    is left to the tool."""
    line = f"- {part.id}: {part.description}" if part.description else f"- {part.id}"
    built = "; ".join(_built(o) for o in part.options if o.chosen is not None)
    return f"{line} [{built}]" if built else line


def _built(option: PartOption) -> str:
    chosen = option.chosen
    if option.mode == "flag":
        return f"{option.name} {'on' if chosen else 'off'}"
    said = ", ".join(chosen) if isinstance(chosen, tuple) else str(chosen)
    return f"{option.name} {said} (of {', '.join(option.choices)})"


def _linked(table: str, links: list[str]) -> str:
    return f"{table} ({', '.join(links)})" if links else table
