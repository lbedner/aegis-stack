"""The ``ontology`` tool: what this app is, read from its code (the twin),
and the outside systems it reads, for an agent, an MCP client or the CLI.
Registered as it is imported (``tools``), as ``aggregate_reads`` is."""

import asyncio
from collections import Counter

from app.core.formatting import row_matches
from app.core.ontology import PartNode, graph
from app.core.ontology.model import (
    STRUCTURE_KINDS,
    Edge,
    EdgeKind,
    Kind,
    Node,
    SystemModel,
    app_calls,
    kind_named,
    listed_under,
)
from app.core.ontology.observed import running
from app.core.ontology.summary import summary
from app.core.parts import Category
from app.core.tools import register_tool
from app.services.system import (
    cuts,
    pattern_findings,
    patterns,
    source_read,
    testing_reads,
)
from app.services.system.node_now import NodeNow, now_of
from app.services.system.ontology_view import hidden, view_of
from app.services.system.testing_patterns import Held, by_owner
from app.services.system.tool_models import (
    AppSummary,
    BriefNode,
    Matches,
    NodeAnswer,
    NodeAnswers,
    Paths,
    RouteWalk,
    SourceRead,
)

# A model's index (``graph.index``): each node by id, each node's edges.
Built = tuple[dict[str, Node], dict[str, list[Edge]]]


# Said with routes found: a match names a route, the walk is how it is
# handled (one was answered from its match, 2026-12-14).
WALK_A_ROUTE = 'How one is handled: ontology(route="GET /path/"), its every hop.'


def _findings(node: PartNode) -> list[pattern_findings.Finding]:
    """What every pattern finds in a part's code, as the map shows it
    (read from source once a process, so off the event loop)."""
    return [
        f
        for report in patterns.own_reports().values()
        for f in pattern_findings.findings(report)
        if f.subject == node.id
    ]


async def _node(
    model: SystemModel,
    node_id: str,
    depth: int,
    note: str | None,
    live: bool,
    limit: int,
    built: Built | None = None,
    suites: Held | None = None,
) -> NodeAnswer:
    """One node's answer (``ontology``'s ``node``): with what is true of it
    now, what its code breaks and its tests only where ``live``. ``built`` is the
    model's index and ``suites`` the app's tests, where several nodes are
    answered from them."""
    here, near, edges = graph.neighbors(model, node_id, depth, built)

    # What it holds goes last: an outside system's thousands of tables cut
    # the one edge into it, and a reader took none for no reader.
    def holds(e: Edge) -> bool:
        return e.kind is EdgeKind.CONTAINS and e.source == node_id

    held = {e.target for e in edges if holds(e)}
    edges = sorted(edges, key=holds)
    near = sorted(near, key=lambda n: n.id in held)
    # Only a part has code to find anything in: every function of a system
    # read at once started a thread each to find nothing.
    now: NodeNow | None = None
    findings: list[pattern_findings.Finding] = []
    tests: testing_reads.PartTests | None = None
    if live and isinstance(here, PartNode):
        now, findings, tests = await asyncio.gather(
            now_of(here),
            asyncio.to_thread(_findings, here),
            asyncio.to_thread(testing_reads.of_part, here, suites),
        )
    elif live:
        now = await now_of(here)
    return NodeAnswer(
        node=here,
        now=now,
        findings=findings,
        tests=tests,
        edges=edges[:limit],
        neighbors=[BriefNode.of(n) for n in near[:limit]],
        total={
            "edges": len(edges),
            "neighbors": len(near),
            **Counter(e.kind.value for e in edges),
        },
        note=cuts.cut(note, len(edges), limit, cuts.HELD_LAST),
    )


async def ontology(
    kind: str | None = None,
    category: str | None = None,
    text: str | None = None,
    node: str | list[str] | None = None,
    to: str | None = None,
    depth: int = 1,
    route: str | None = None,
    source: str | None = None,
    limit: int = cuts.MAX_NODES,
) -> AppSummary | Matches | NodeAnswer | NodeAnswers | Paths | RouteWalk | SourceRead:
    """What this app is, read from its code (the twin), and the outside
    systems it reads. One call per question; ask by argument:

    - No arguments: a summary. Counts by kind, the tables by owner with
      their links, the changes to them, an admin's parts and scheduled
      jobs, and each outside system with what it holds.
    - ``kind``, ``category``, ``text`` (any together): a list of matching
      nodes, each with what it is about. ``text`` is matched in the id and
      the description, each word on its own: ``text="security"`` finds
      what checks it, ``text="eleven labs"`` finds ``elevenlabs-tts``. A
      function comes with its ``auth``, how many apps call it (``app_count``:
      0 is one no app calls), a cron with its ``schedule``, and
      ``active: false`` where it no longer runs. The first 100; ``note``
      says when there were more.
      Kinds: ``component``, ``service``, ``route``, ``job``, ``queue``,
      ``task``, ``tool``, ``object`` (this app's table), ``keys`` (its
      Redis key families), ``container``, ``external``, and an outside
      system's ``table``, ``function`` and ``app``.
      ``category``: a part's (``data``, ``ai``...), or a function's type:
      ``edge-function``, ``rpc``, ``cron``.
      ``kind="function", category="edge-function", text="scan"``: the edge
      functions that scan.
    - ``limit`` (at most 2000) raises that 100, for a list and for a
      node's edges alike: in a script that filters what it gets and prints
      only its answer (the functions no app calls), never to print a list.
    - ``node`` (an id: ``object:user``, ``queue:system``,
      ``function:send-sms``): it whole, its edges and neighbours ``depth``
      steps out. For a part, also what is true of it now (its health, the
      errors it owns, its containers' memory against their limits, CPU and
      restarts, the AI service's spend), what its code breaks of the
      service standard (``findings``: rule, why, file:line, what to do),
      its tests (``tests``: how many, how many are weak, and those by
      ``faults``: why, what to do, their lines by file; every part's
      counts are ``aggregate(name="system.tests")``), and what else it
      could be built as (``options``; ``chosen`` is what the stack was
      generated with).
      The first 100 edges, what the node holds last, so what reads or
      calls it comes first; ``total`` counts every edge by its kind
      (``calls``, ``contains``, ``link``), and ``note`` says when there
      were more.
      A list of ids: each one's answer under ``answers``, in one call.
    - ``node`` and ``to``: the paths between the two.
    - ``route`` (``GET /api/v1/...``, an admin's): every hop it can take,
      read from the code without sending it, each at its file and line.
    - ``source`` (an admin's: a node's ``module``, or it and a name in it,
      ``app.x.jobs.JOBS``): that name's definition as the code says it now,
      or what the module defines.

    Outside systems (another team's database) are each an
    ``external:<name>`` node containing what was read from that system:
    its tables, the functions its registry lists (with what each does and
    the apps that call it). What is inside a function (its code, the
    tables it reads) is not read.

    A guest sees only the components and services and how they connect;
    anyone else but an admin, only this app's tables and the changes to
    them. An edge's ``mode`` is whether the caller waits on it (``sync``)
    or hands it to the queue (``async``); only a hand-off carries one."""
    limit = cuts.held(limit, cuts.MAX_LIMIT)
    if source:
        return await source_read.of(source)
    if route:
        return await source_read.route_walk(route, limit)
    whole = await running()
    model, kinds, only = await view_of(whole)
    live = kinds != STRUCTURE_KINDS
    note = "Partial: built outside the webserver." if whole.partial else None
    if kinds is not None:
        asked = [
            *([node] if isinstance(node, str) else node or []),
            *filter(None, [to]),
        ]
        if refused := hidden(asked, kinds):
            raise ValueError(f"{', '.join(refused)}: {only}")
        note = cuts.said(note, only)
    if isinstance(node, list):
        if to:
            raise ValueError("Paths run from one node: name one with `to`.")
        built = graph.index(model)
        parts = live and any(testing_reads.told_of(n) for n in node)
        suites = await asyncio.to_thread(by_owner) if parts else None
        read = (_node(model, n, depth, note, live, limit, built, suites) for n in node)
        answers = list(await asyncio.gather(*read))
        cut = sum(a.total["edges"] > limit for a in answers)
        return NodeAnswers(
            answers=answers, note=f"{cut} {cuts.SOME_CUT}" if cut else None
        )
    if node and to:
        return Paths(paths=graph.paths(model, node, to), note=note)
    if node:
        return await _node(model, node, depth, note, live, limit)
    if kind is not None or category is not None:
        categories = {c for n in model.nodes for c in listed_under(n)} | set(Category)
        # A function's type asked for as a kind, as the summary counts it
        # ("748 edge-function"): the functions of that type.
        if category is None and kind not in set(Kind) and kind in categories:
            kind, category = Kind.FUNCTION, kind
        if kind is not None:
            kind = kind_named(kind)
        if category is not None and category not in categories:
            raise ValueError(
                f"No category {category!r}; known: {', '.join(sorted(categories))} "
                "(a kind goes in `kind`)"
            )
    if kind or category or text:
        # Word by word: a name arrives as it is said ("eleven labs").
        words = (text or "").split()
        matches = [
            n
            for n in model.nodes
            if (kind is None or n.kind == kind)
            and (category is None or category in listed_under(n))
            and all(
                row_matches(word, (n.id, getattr(n, "description", None)))
                for word in words
            )
        ]
        called = Counter(target for _, target in app_calls(model.edges))
        more = ("category", "description", "auth", "active", "schedule")
        listed = [
            BriefNode.of(n, *more, words=words, called=called) for n in matches[:limit]
        ]
        if kind == Kind.ROUTE and matches:
            note = cuts.said(note, WALK_A_ROUTE)
        return Matches(
            nodes=listed,
            total=len(matches),
            note=cuts.cut(note, len(matches), limit),
        )
    found = summary(model)
    # A reader who may not see parts (``domain``) is not told of them.
    named = {
        "parts": tuple(BriefNode.of(p, "category") for p in found.parts) or None,
        "jobs": tuple(BriefNode.of(j, "schedule") for j in found.jobs) or None,
    }
    return AppSummary.model_validate({**dict(found), **named, "note": note})


register_tool(
    "ontology",
    ontology,
    description=(
        "What the app is: its tables and the changes to them; for an admin "
        "also its parts, routes, jobs and tools, how they connect, and their source"
    ),
    effect="read",
    doing="Looking up how the parts connect",
)
