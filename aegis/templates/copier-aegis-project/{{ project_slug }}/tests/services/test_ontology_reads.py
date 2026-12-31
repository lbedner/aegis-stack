"""``ontology``: what the app is (``app.core.ontology``), in small pieces an
agent can read, and how much of it each reader may."""

from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
import json
from pathlib import Path
from typing import Any

import pytest

from app.core import graph as core_graph
from app.core.config import settings
from app.core.ontology.model import (
    AppNode,
    ChangeNode,
    Edge,
    EdgeKind,
    ExternalNode,
    FunctionNode,
    JobNode,
    Kind,
    Node,
    ObjectNode,
    PartNode,
    RouteNode,
    SystemModel,
    TableNode,
    TaskNode,
)
from app.core.parts import Category
from app.core.tools import acting_as, current_user_id, get_tool, result_data
from app.core.visitor import guest_visitor
from app.services.system import (
    cuts,
    ontology_reads,
    ontology_view,
    pattern_findings,
    testing_patterns,
    testing_reads,
    tool_models,
)
from app.services.system.pattern_findings import Finding
from app.services.system.testing_reads import PartTests
from tests._health import STUCK, status_of, use_status
from tests._ontology import edge_of, model_of, use_model
from tests._suites import SOUND, serve


async def read(**asked: Any) -> dict[str, Any]:
    """The tool's answer, as an agent gets it."""
    return result_data(await ontology_reads.ontology(**asked))


@contextmanager
def as_guest() -> Iterator[None]:
    """Asked in a guest's turn."""
    token = current_user_id.set(guest_visitor("s"))
    try:
        yield
    finally:
        current_user_id.reset(token)


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> SystemModel:
    """A payment service whose route reaches the database through it, and
    many routes besides, as ``current`` answers."""
    parts = [
        PartNode(kind=Kind.COMPONENT, name="backend", category=Category.COMPUTE),
        PartNode(kind=Kind.COMPONENT, name="database", category=Category.DATA),
        PartNode(kind=Kind.SERVICE, name="payment", category=Category.APP),
    ]
    routes = [
        RouteNode(
            name=f"GET /api/v1/r{i}",
            method="GET",
            path=f"/r{i}",
            owner="component:backend",
        )
        for i in range(150)
    ]
    charge = RouteNode(
        name="POST /api/v1/charge",
        method="POST",
        path="/charge",
        owner="service:payment",
    )
    edges = [
        edge_of("service:payment", "component:database"),
        edge_of("component:backend", "component:database", EdgeKind.DEPENDS_ON),
        edge_of("service:payment", charge.id, EdgeKind.CONTAINS),
    ]
    table = ObjectNode(
        name="payment_charge",
        class_name="Charge",
        owner="service:payment",
        module="app.services.payment.models",
    )
    customer = ObjectNode(
        name="payment_customer", class_name="Customer", owner="service:payment"
    )
    refund = ChangeNode(
        name="payment.refund",
        title="Refund a charge",
        object=table.id,
        owner="service:payment",
    )
    edges += [
        Edge(
            source=table.id, target=customer.id, kind=EdgeKind.LINK, via="customer_id"
        ),
        edge_of(refund.id, table.id, EdgeKind.CHANGES),
    ]
    found = model_of([*parts, *routes, charge, table, customer, refund], edges)
    use_model(monkeypatch, found)

    # Traffic other tests sent in this process is not this model's.
    async def nothing_seen() -> dict[Any, Any]:
        return {}

    monkeypatch.setattr("app.core.edges.observed", nothing_seen)
    # The patterns' reports are built once a process: never from this model.
    monkeypatch.setattr(ontology_reads.patterns, "own_reports", dict)
    monkeypatch.setattr(pattern_findings, "findings", lambda report: [])
    # Nor this project's tests, but where a test serves its own.
    monkeypatch.setattr(testing_patterns, "_read", lambda root: iter(()))
    # Nor does it read this machine's health.
    use_status(monkeypatch, status_of())
    # Read as an admin unless a test binds otherwise: sign-in off.
    monkeypatch.setattr(settings, "AUTH_ENABLED", False)
    return found


@pytest.fixture
def also(model: SystemModel, monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    """``model`` with more nodes and edges on it, as ``current`` answers."""

    def serve(nodes: Sequence[Node] = (), edges: Sequence[Edge] = ()) -> None:
        found = model_of([*model.nodes, *nodes], [*model.edges, *edges])
        use_model(monkeypatch, found)

    return serve


@pytest.fixture
def coach(also: Callable[..., None]) -> tuple[AppNode, list[FunctionNode]]:
    """An app on the model, and the three functions it calls."""
    app = AppNode(name="coach")
    functions = [FunctionNode(name=f"f{i}", type="rpc") for i in range(3)]
    also([app, *functions], [edge_of(app.id, f.id) for f in functions])
    return app, functions


@pytest.mark.usefixtures("model")
async def test_the_ontology_summary_fits_one_call_record() -> None:
    """The app, counts by kind, every part, and the app's data (its tables
    by owner with what each links to, and the changes to them): whole under
    the MCP call record's cap, so nothing a reader saw is clipped."""
    cap = pytest.importorskip("app.components.mcp.server").TEXT_CAP
    result = await read()

    assert result["app"]["name"] == "app" and "stack" not in result
    assert result["counts"]["route"] == 151
    assert {p["id"] for p in result["parts"]} == {
        "component:backend",
        "component:database",
        "service:payment",
    }
    assert result["tables"] == {
        "service:payment": {
            "payment_charge": ["payment_customer"],
            "payment_customer": [],
        }
    }
    assert result["changes"] == {
        "payment.refund": {"title": "Refund a charge", "table": "payment_charge"}
    }
    assert len(json.dumps(result)) < cap


@pytest.mark.usefixtures("model")
async def test_a_filter_lists_the_first_hundred_and_says_how_many() -> None:
    result = await read(kind="route")

    assert len(result["nodes"]) == 100
    assert result["total"] == 151
    # Cut with nothing said, a reader took the hundred for all of them.
    assert "100 of 151" in result["note"] and "`text`" in result["note"]
    # Asked how ``GET /health/`` is handled, she searched the routes and
    # answered from the match, never walking it (2026-12-14).
    assert "route=" in result["note"]


@pytest.mark.usefixtures("model")
async def test_a_kind_asked_for_in_the_plural_is_its_kind() -> None:
    """Asked for ``routes``, she was refused, then searched a category that
    matched nothing (2026-12-07)."""
    result = await read(kind="routes")

    assert result["total"] == 151


@pytest.mark.usefixtures("model")
async def test_a_category_there_is_none_of_is_refused_with_the_ones_there_are() -> None:
    """``category="route"`` matched nothing, and nothing said it was the
    wrong word: none read as there being none (2026-12-07)."""
    with pytest.raises(ValueError, match="No category 'route'") as refused:
        await read(category="route")

    assert "stack" in str(refused.value) and "kind" in str(refused.value)


async def test_a_task_is_listed_on_its_queue(
    also: Callable[..., None],
) -> None:
    """Asked what a queue runs, she reads it off the listing."""
    task = TaskNode(name="sync_catalog", queue="system", owner="component:backend")
    also([task])

    result = await read(kind="task")

    assert [(n["id"], n["queue"]) for n in result["nodes"]] == [
        ("task:sync_catalog", "system")
    ]


@pytest.mark.usefixtures("model")
async def test_a_node_comes_with_its_edges_and_neighbours() -> None:
    result = await read(node="service:payment")

    assert result["node"]["name"] == "payment"
    assert {n["id"] for n in result["neighbors"]} >= {
        "component:database",
        "route:POST /api/v1/charge",
    }
    assert {e["kind"] for e in result["edges"]} >= {"calls", "contains"}
    ids = [n["id"] for n in result["neighbors"]]
    assert ids == sorted(ids)  # the same answer every call
    # A call that waits is every call: only a hand-off says its mode.
    assert all("mode" not in e for e in result["edges"])


@pytest.mark.queryspy(allow_n_plus_one=True)  # calls in turn, one read each
@pytest.mark.usefixtures("model")
async def test_several_nodes_are_one_call_each_answered_as_alone() -> None:
    """A part and its neighbours asked at once read as one call, not one a
    part (2026-10-23: nine calls to say how AI was wired)."""
    asked = ["service:payment", "component:database"]
    result = await read(node=asked)

    alone = [await read(node=n) for n in asked]
    same = ("node", "edges", "neighbors", "findings")
    assert [{k: a[k] for k in same} for a in result["answers"]] == [
        {k: a[k] for k in same} for a in alone
    ]
    with pytest.raises(ValueError, match="one node"):
        await read(node=asked, to="component:database")


@pytest.mark.queryspy(allow_n_plus_one=True)  # calls in turn, one read each
@pytest.mark.usefixtures("model")
async def test_a_part_comes_with_its_tests_an_admins(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """How many, and the weak ones: what a reader of its health and its
    findings asks next. A guest is told how the parts fit, and no more."""
    mine = PartTests(files=1, tests=4, weak=0, faults=())
    monkeypatch.setattr(testing_reads, "of_part", lambda node, held=None: mine)

    told = await read(node="service:payment")
    assert told["tests"] == mine.model_dump(mode="json")
    with as_guest():
        guest = await read(node="service:payment")
    assert "tests" not in guest


@pytest.mark.queryspy(allow_n_plus_one=True)  # calls in turn, one read each
@pytest.mark.usefixtures("model")
async def test_parts_asked_together_read_the_tests_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Not once a part: five asked after a start each parsed them all. What
    is no part reads none."""
    serve(monkeypatch, tmp_path, {"tests/test_any.py": SOUND})
    reads: list[Path] = []

    def suites(root: Path) -> list[Any]:
        reads.append(root)
        return []

    monkeypatch.setattr(testing_patterns, "_read", suites)
    await read(node=["service:payment", "component:database"])
    assert len(reads) == 1

    await read(node=["object:payment_charge"])
    assert len(reads) == 1


@pytest.mark.usefixtures("model", "found")
async def test_a_table_is_only_what_its_code_says(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """What is live, and what the patterns find, is a part's."""
    use_status(monkeypatch, STUCK)

    result = await read(node="object:payment_charge")

    assert (result["now"], result["findings"]) == (None, [])


def _finding(subject: str) -> Finding:
    return Finding(
        check="parts.through-facade",
        subject=subject,
        severity="warn",
        title="Other services through their facade",
        why="It depends on how the other is organised.",
        evidence=("app/services/payment/service.py:3",),
        action="Call it through its service.py.",
        fingerprint=subject,
    )


@pytest.fixture
def found(monkeypatch: pytest.MonkeyPatch) -> None:
    """What the patterns find (one report): one about payment, one about blog."""
    monkeypatch.setattr(ontology_reads.patterns, "own_reports", lambda: {"parts": None})
    monkeypatch.setattr(
        pattern_findings,
        "findings",
        lambda report: [_finding("service:payment"), _finding("service:blog")],
    )


@pytest.mark.usefixtures("model", "found")
async def test_a_part_says_what_its_code_breaks_and_how_it_is_doing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The findings the map shows on a part, on its node, beside its live
    state (``node_now``)."""
    use_status(monkeypatch, STUCK)

    result = await read(node=["service:payment", "component:backend"])

    payment, backend = result["answers"]
    findings = [Finding.model_validate(f) for f in payment["findings"]]
    assert [f.subject for f in findings] == ["service:payment"]
    assert findings[0].evidence == ("app/services/payment/service.py:3",)
    assert backend["now"]["health"]["name"] == "backend"


@pytest.mark.usefixtures("model")
async def test_the_path_between_two_nodes_names_each_edge() -> None:
    """Where does the charge route touch the database? Through Payment."""
    result = await read(node="route:POST /api/v1/charge", to="component:database")

    (path,) = result["paths"]
    assert [step["kind"] for step in path] == ["contains", "calls"]
    assert path[0]["source"] == "service:payment"


@pytest.mark.usefixtures("model")
async def test_an_unknown_node_names_the_close_ones() -> None:
    with pytest.raises(ValueError, match="service:payment"):
        await read(node="service:paymnt")


@pytest.mark.queryspy(allow_n_plus_one=True)  # calls in turn, one read each
@pytest.mark.usefixtures("model")
async def test_anyone_but_an_admin_reads_only_the_apps_data() -> None:
    """The tables and the changes to them are anyone's to ask about; the
    routes, containers and providers behind them an admin's."""
    with acting_as(None, "assistant", admin=False):
        summary = await read()
        routes = await read(kind="route")
        table = await read(node="object:payment_charge")
    assert summary["counts"] == {"object": 2, "change": 1}
    assert "parts" not in summary
    assert summary["tables"]["service:payment"]["payment_charge"] == [
        "payment_customer"
    ]
    assert list(summary["changes"]) == ["payment.refund"]
    assert routes["total"] == 0
    assert table["node"]["class_name"] == "Charge"
    assert table["node"]["module"] is None  # where the code lives: an admin's
    with acting_as(None, "assistant", admin=False), pytest.raises(ValueError):
        await read(node="service:payment")

    with acting_as(None, "assistant", admin=True):
        assert (await read(kind="route"))["total"] == 151


@pytest.mark.queryspy(allow_n_plus_one=True)  # calls in turn, one read each
@pytest.mark.usefixtures("model")
async def test_anyone_but_an_admin_is_told_what_is_an_admins() -> None:
    """Every answer says what it leaves out, and a part asked for by name
    is refused as an admin's, not as unknown: the model tells the user,
    where an empty list had it look further."""
    with acting_as(None, "assistant", admin=False):
        answers = [
            await read(),
            await read(kind="route"),
            await read(node="object:payment_charge"),
        ]
        for hidden in ("service:payment", ["object:payment_charge", "route:x"]):
            with pytest.raises(ValueError, match="an admin's"):
                await read(node=hidden)
    assert [a["note"] for a in answers] == [ontology_view.DOMAIN_ONLY] * 3

    with acting_as(None, "assistant", admin=True):
        seen = await read(kind="route")
    assert ontology_view.DOMAIN_ONLY not in (seen["note"] or "")


@pytest.mark.queryspy(allow_n_plus_one=True)  # calls in turn, one read each
@pytest.mark.usefixtures("model")
async def test_a_guest_reads_only_how_the_parts_fit() -> None:
    """The parts and the edges between them, what each could be built as:
    the app's structure, with nothing true of it now, nothing its code
    breaks, and none of its data, routes or containers. Bound as a guest's
    turn is (``memory_user``): by its visitor, with no owner (a guest is no
    user)."""
    with as_guest(), acting_as(None, "assistant", admin=False):
        summary = await read()
        part = await read(node="service:payment")
        for hidden in ("object:payment_charge", "route:GET /api/v1/r1"):
            with pytest.raises(ValueError, match="structure"):
                await read(node=hidden)
        with pytest.raises(ValueError, match="an admin's"):
            await read(route="GET /health/detailed")
    assert summary["counts"] == {"component": 2, "service": 1}
    assert summary["note"] == ontology_view.STRUCTURE_ONLY
    assert summary["app"]["build"] == summary["app"]["env"] == ""
    assert part["now"] is None and part["findings"] == []
    assert {e["target"] for e in part["edges"]} == {"component:database"}
    assert all(e.get("observed") is None for e in part["edges"])


async def test_a_routes_dry_path_is_an_admins(app: object) -> None:
    """Every hop it can take, each at its line: the code's, so an admin's."""
    with acting_as(None, "assistant", admin=True):
        result = await read(route="GET /health/detailed")
        with pytest.raises(ValueError, match="No route"):
            await read(route="GET /nowhere")
    hops = result["dry_path"]["hops"]
    assert hops[0]["kind"] == "handler" and hops[0]["path"].startswith("app/")
    with (
        acting_as(None, "assistant", admin=False),
        pytest.raises(ValueError, match="an admin's"),
    ):
        await read(route="GET /health/detailed")


async def test_a_routes_dry_path_is_hidden_with_the_code(
    app: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Outside dev the source is off until an admin turns it on: the dry
    path is its lines, so an admin's token does not get them either."""
    monkeypatch.setattr(settings, "APP_ENV", "production")
    if hasattr(settings, "OVERSEER_CODE_ENABLED"):  # a stack with the Overseer
        monkeypatch.setattr(settings, "OVERSEER_CODE_ENABLED", False)
    with (
        acting_as(None, "assistant", admin=True),
        pytest.raises(ValueError, match="hidden here"),
    ):
        await read(route="GET /health/detailed")


@pytest.mark.queryspy(allow_n_plus_one=True)  # calls in turn, one read each
@pytest.mark.parametrize(
    "asked",
    [{"kind": "function", "category": "edge-function"}, {"kind": "edge-function"}],
)
async def test_a_function_type_is_a_category_of_functions(
    also: Callable[..., None], asked: dict[str, str]
) -> None:
    """Asked about edge functions, the AI searched every function's id for
    words: a function's type (an edge function, an RPC, a cron) was in no
    filter. And her map counts "748 edge-function" among a system's kinds,
    so she asked for it as a kind: refused, which read in her script as no
    matches, three scripts spent elsewhere (2026-12-16)."""
    functions = [
        FunctionNode(name="send-sms", type="edge-function"),
        FunctionNode(name="claim_ritual", type="rpc"),
    ]
    also(functions)

    result = await read(**asked)

    assert [n["id"] for n in result["nodes"]] == ["function:send-sms"]
    with pytest.raises(ValueError, match="edge-function") as refused:
        await read(category="edge-functions")
    assert "rpc" in str(refused.value)


async def test_a_search_reads_what_each_node_is_about(
    also: Callable[..., None],
) -> None:
    """Asked which functions scan for security problems, the AI searched
    "security", "scan" and more: matched in the ids alone, most found
    nothing, and a list said nothing of what each one does, so it opened
    them one by one (2026-12-16)."""
    scans = FunctionNode(
        name="bulk-scan-login-health",
        type="edge-function",
        description="Checks every member's login for security problems. " + "x" * 300,
    )
    other = FunctionNode(name="claim_ritual", type="rpc", description="Claims a day.")
    also([scans, other])

    result = await read(kind="function", text="Security")

    [item] = result["nodes"]
    assert item["id"] == scans.id
    assert item["category"] == "edge-function"
    assert item["description"].startswith("Checks every member's login")
    assert len(item["description"]) <= tool_models.ABOUT


async def test_a_nodes_few_links_are_not_cut_behind_what_it_holds(
    also: Callable[..., None],
) -> None:
    """Asked what reads an outside system, the AI asked its node for the
    edges into it: the one edge was cut behind the first 100 of the 2966
    tables the system holds, with no word of a cut, so it read every job
    in turn to find it, sixty lookups (2026-12-16)."""
    shop = ExternalNode(name="shop")
    tables = [TableNode(name=f"public.t{i}") for i in range(150)]
    reader = JobNode(name="supabase_twin", module="app.x", schedule="cron")
    holds = [edge_of(shop.id, t.id, EdgeKind.CONTAINS) for t in tables]
    reads = edge_of(reader.id, shop.id)
    also([shop, *tables, reader], [*holds, reads])

    result = await read(node="external:shop")

    assert result["edges"][0]["source"] == "job:supabase_twin"
    assert result["neighbors"][0]["id"] == "job:supabase_twin"
    assert result["total"] == {
        "edges": 151,
        "neighbors": 151,
        "contains": 150,
        "calls": 1,
    }
    assert "100 of 151 edges" in result["note"]


async def test_a_list_says_which_functions_no_longer_run_and_each_ones_auth(
    also: Callable[..., None],
) -> None:
    """Asked which of a provider's functions was retired, the AI found all
    eighteen in one search, then spent four more scripts working out which
    no longer ran: the list did not say (2026-12-16)."""
    runs = FunctionNode(name="elevenlabs-tts", type="edge-function", auth="none")
    gone = FunctionNode(
        name="voice-onboarding", type="edge-function", active=False, auth="required"
    )
    also([runs, gone])

    result = await read(kind="function")

    by_id = {n["id"]: n for n in result["nodes"]}
    assert by_id[gone.id]["active"] is False
    assert "active" not in by_id[runs.id]  # said only of one that does not run
    assert by_id[runs.id]["auth"] == "none"


@pytest.mark.queryspy(allow_n_plus_one=True)  # calls in turn, one read each
async def test_a_listed_function_says_how_many_apps_call_it(
    also: Callable[..., None],
) -> None:
    """Asked on a call to name the edge functions no app calls, the AI had
    a two-read recipe to follow (every function, then each one's edges)
    and searched for words she guessed instead, sixty-seven lookups, then
    said the tool could not name them (2026-12-19). The list says it of
    each: the job that reads the system in calls them too, and is no app."""
    used = FunctionNode(name="send-sms", type="edge-function")
    idle = FunctionNode(name="old-export", type="edge-function")
    coach, hub = AppNode(name="coach"), AppNode(name="hub")
    reader = JobNode(name="supabase_twin", module="app.x", schedule="cron")
    calls = [
        edge_of(source.id, target.id)
        for source, target in ((coach, used), (hub, used), (reader, idle))
    ]
    also([used, idle, coach, hub, reader], calls)

    result = await read(kind="edge-function")

    assert {n["name"]: n["app_count"] for n in result["nodes"]} == {
        "send-sms": 2,
        "old-export": 0,
    }
    listed = await read(kind="app")
    assert all("app_count" not in n for n in listed["nodes"])  # a function's alone


async def test_a_routes_dry_path_says_when_its_hops_are_cut(app: object) -> None:
    """A walk longer than is shown says so, as every cut list does."""
    with acting_as(None, "assistant", admin=True):
        result = await read(route="GET /health/detailed", limit=1)

    assert len(result["dry_path"]["hops"]) == 1 < result["total"]["hops"]
    assert f"1 of {result['total']['hops']} hops" in result["note"]


@pytest.mark.parametrize(
    ("said", "found"),
    [
        ("eleven labs", ["function:elevenlabs-tts"]),
        ("send push", ["function:comms-send-push"]),
        ("push eleven", []),
    ],
)
async def test_a_phrase_is_matched_word_by_word(
    also: Callable[..., None], said: str, found: list[str]
) -> None:
    """On a call a name arrives as it is spoken: "eleven labs" matched no
    ``elevenlabs-tts`` and "send push" no ``comms-send-push``, so she said
    there was none, then tried five spellings (2026-12-16). Every word is
    looked for on its own; all of them must be there."""
    also(
        [
            FunctionNode(name="elevenlabs-tts", type="edge-function"),
            FunctionNode(name="comms-send-push", type="edge-function"),
        ]
    )

    result = await read(kind="function", text=said)

    assert [n["id"] for n in result["nodes"]] == found


async def test_a_listed_cron_says_when_it_runs(also: Callable[..., None]) -> None:
    """Asked which functions run every minute, she had each schedule's
    count and no list that said whose it was: eight lookups guessing at
    words in descriptions (2026-12-16)."""
    also(
        [
            FunctionNode(name="runner-tick", type="cron", schedule="* * * * *"),
            # One too: it runs on a schedule of its own.
            FunctionNode(name="sync", type="edge-function", schedule="0 * * * *"),
            FunctionNode(name="send-sms", type="edge-function"),
        ]
    )

    result = await read(kind="cron")

    assert [(n["id"], n["category"], n["schedule"]) for n in result["nodes"]] == [
        ("function:runner-tick", "cron", "* * * * *"),
        ("function:sync", "edge-function", "0 * * * *"),
    ]


async def test_a_system_with_no_cron_of_its_own_still_lists_its_crons(
    also: Callable[..., None],
) -> None:
    """The map counts a function with a schedule as a cron and says to ask
    for ``kind="cron"``: with none of the cron type read, that was refused
    as no kind at all."""
    also([FunctionNode(name="sync", type="edge-function", schedule="0 * * * *")])

    result = await read(kind="cron")

    assert [n["id"] for n in result["nodes"]] == ["function:sync"]


@pytest.mark.queryspy(allow_n_plus_one=True)  # calls in turn, one read each
async def test_several_nodes_say_when_any_ones_edges_are_cut(
    coach: tuple[AppNode, list[FunctionNode]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Asked which app uses the most functions, she read every app at once,
    saw no note on the answer and counted edges: 99 each for the top five,
    whose notes were one level down (2026-12-16)."""
    app, functions = coach
    built: list[object] = []
    touching = core_graph.touching
    monkeypatch.setattr(
        core_graph, "touching", lambda m: built.append(m) or touching(m)
    )

    both = [app.id, functions[0].id]
    result = await read(node=both, limit=2)

    # Every function of a system read at once walked every edge once for
    # each: the edges are indexed once for the call.
    assert len(built) == 1

    assert "1 of these" in result["note"] and "`total`" in result["note"]
    whole = await read(node=[functions[0].id])
    assert "note" not in whole
    # Under a key of their own: a list's matches are ``nodes`` too, and a
    # script that read one's ``["id"]`` was refused by the type check, the
    # two being one union to it. A move lost on every such script.
    assert [a["node"]["id"] for a in result["answers"]] == both
    assert "nodes" not in result


@pytest.mark.queryspy(allow_n_plus_one=True)  # calls in turn, one read each
async def test_a_script_raises_how_many_a_list_gives(
    coach: tuple[AppNode, list[FunctionNode]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Asked which functions no app calls, she could count them and not
    name them: every list stopped at a hundred, the functions' and each
    app's calls (2026-12-16). A script that filters a list asks for all of
    it with ``limit``, up to ``cuts.MAX_LIMIT``."""
    app, functions = coach
    some = await read(kind="function", limit=2)
    every = await read(kind="function", limit=3)
    calls = await read(node=app.id, limit=2)
    whole = await read(node=app.id, limit=3)

    assert len(some["nodes"]) == 2 and "2 of 3" in some["note"]
    # Told to raise what is already at its most, a reader asks again.
    assert f"`limit` (at most {cuts.MAX_LIMIT})" in some["note"]
    assert len(every["nodes"]) == 3 and not every.get("note")
    assert len(calls["edges"]) == 2 and "2 of 3 edges" in calls["note"]
    assert len(whole["edges"]) == 3 and not whole.get("note")

    monkeypatch.setattr(cuts, "MAX_LIMIT", 1)
    held = await read(kind="function", limit=50)
    assert len(held["nodes"]) == 1


def test_the_limit_she_is_told_is_the_one_held() -> None:
    """The tool's docstring is what a script is handed to call it by."""
    tool = get_tool("ontology")

    assert tool is not None
    assert f"at most {cuts.MAX_LIMIT}" in (tool.served.__doc__ or "")


@pytest.mark.parametrize(("asked", "held"), [(-1, 1), (7, 7), (10**6, 500)])
def test_a_callers_count_is_held_between_one_and_the_most(
    asked: int, held: int
) -> None:
    """``logs(limit=-1)`` sliced from the end, past its 500."""
    assert cuts.held(asked, 500) == held


@pytest.mark.parametrize(
    ("description", "shown"),
    [
        # Nothing cut before the word: no mark saying there was.
        ("Sends SMS. Uses Twilio to send.", "Sends SMS. Uses Twilio to send."),
        ("Uses Twilio. Then waits.", "Uses Twilio."),
    ],
)
def test_what_a_search_shows_is_marked_only_where_it_is_cut(
    description: str, shown: str
) -> None:
    assert tool_models.about(description, ["twilio"]) == shown


@pytest.mark.queryspy(allow_n_plus_one=True)  # calls in turn, one read each
async def test_a_search_shows_where_the_word_was_found(
    also: Callable[..., None],
) -> None:
    """Asked which functions talk to a provider, she found all eighteen in
    one search and read every one again: four showed a first sentence cut
    before the word they matched on, so nothing said why they were there
    (2026-12-16). A search shows the stretch that has the word."""
    late = FunctionNode(
        name="send-voicedrop",
        type="edge-function",
        description=(
            "Sends ringless voicemail drops to one or more recipients using"
            " VoiceDrop, optionally generating personalized audio for each of"
            " them first with the ElevenLabs API. Retries twice."
        ),
    )
    also([late])

    found = await read(kind="function", text="eleven")
    listed = await read(kind="function")

    assert "ElevenLabs" in found["nodes"][0]["description"]
    assert len(found["nodes"][0]["description"]) <= tool_models.ABOUT + 3
    assert listed["nodes"][0]["description"].startswith("Sends ringless")
