"""Overseer's map of the stack: each process a node in its tier, the lines
between them, and the Server opened up into its services; how it is laid out
(``overseer_map.layout``) and what each node says."""

import asyncio
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.components.web_frontend import (
    overseer_code,
    overseer_conformance,
    overseer_heat,
    overseer_map,
)
from app.core import edges, secrets
from app.core.config import settings
from app.core.ontology import calls
from app.services.system import topology
from app.services.system.models import (
    ComponentStatus,
    LoadCosts,
)
from app.services.system.staged_paths import registry_of
from tests._fake_runtime import (
    REDIS,
    FakeRuntime,
    use_load_costs,
    use_runtime,
)
from tests._secret_settings import secret_settings, use_store
from tests.web import zoomed
from tests.web.dom import checked, none, one, select, text
from tests.web.overseer import (
    CACHE,
    page_html,
    reported_only,
    sign_in,
    status_with,
)
from tests.web.zoomed import AUTH, failing, finding_of, zoomable

client, sampled = zoomed.client, zoomed.sampled


@pytest.mark.usefixtures("sampled")
def test_the_home_page_also_reads_as_a_map(
    app: FastAPI, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its other view: the stack's shape (``topology``), each process a node
    in its tier linking to its page, the connections between them drawn,
    and what runs inside the webserver as chips in the Server's node."""
    server = ComponentStatus(name="backend", message="FastAPI", metadata={})
    sign_in(app, monkeypatch, status_with(server, CACHE, services=[AUTH]))
    html = page_html(client, "/overseer?view=map")
    assert one(html, '[data-node="backend"] [data-chip="auth"]') is not None
    assert checked(html, '#overview-view input[name="view"]') == ["map"]
    stack = one(html, "#overview-stack")
    cache = one(stack, '[data-node="cache"]')
    assert one(cache, "[data-title]").get("href") == "/overseer/components/cache"
    assert "12.5%" in text(cache)
    paths = select(stack, "svg path[data-link]")
    shape = topology.shape(
        [n.get("data-node") for n in select(stack, "[data-node]")]
        + [c.get("data-chip") for c in select(stack, "[data-chip]")]
    )
    assert len(paths) == len(shape.links)
    assert one(stack, '[data-chip="auth"]').get("href") == "/overseer/services/auth"


def test_a_line_takes_the_tone_of_what_it_leads_to(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A call fails when what it calls does: the line into the Database is
    red, the failing Server's line into the healthy Cache is not."""
    html = page_html(failing(app, monkeypatch), "/overseer?view=map")
    tones = {
        (p.get("data-from"), p.get("data-to")): p.get("data-tone")
        for p in select(html, "svg path[data-link]")
    }
    assert tones[("backend", "database")] == "error"
    assert tones[("backend", "cache")] == "ok"


def _entry(key: str) -> dict[str, Any]:
    return {"key": key, "title": key, "tone": "ok"}


def _nodes(entries: str, shape: Any = None, **drawn: Any) -> dict[str, Any]:
    """The nodes of a map of ``entries``, by key."""
    stack = [_entry(key) for key in entries.split()]
    found = overseer_map.layout(stack, shape, **drawn)
    return {node["key"]: node for node in found["map_nodes"]}


def _widths(found: dict[str, Any]) -> dict[str, float]:
    return {node["key"]: node["width"] for node in found["map_nodes"]}


def test_each_row_sizes_its_own_nodes() -> None:
    """A row shares the map's width among its own nodes: four data stores
    are slimmer, and the tiers above them, with more room, stay wider; a
    small stack's nodes stop at a node's size. Each row spreads across the
    whole width."""
    installed = ["ingress", "backend", "worker", "scheduler"]
    data = ["database", "cache", "storage", "inference"]
    found = overseer_map.layout([_entry(key) for key in installed + data])
    bottom = max(n["top"] for n in found["map_nodes"])
    row = [n for n in found["map_nodes"] if n["top"] == bottom]
    assert len(row) == len(data)
    widths = _widths(found)
    assert [widths[n["key"]] for n in row] == pytest.approx(
        [overseer_map.FILL * 100 / len(data)] * len(row)
    )
    assert widths["worker"] == pytest.approx(overseer_map.FILL * 100 / 3)
    assert widths["ingress"] == pytest.approx(overseer_map.MAX_NODE_WIDTH)
    gap = 100 / len(row)  # each node centred in an equal share of the width
    lefts = [n["left"] for n in row]
    assert lefts == pytest.approx([gap * (i + 0.5) for i in range(len(row))])
    small = overseer_map.layout([_entry("backend"), _entry("database")])
    assert set(_widths(small).values()) == {overseer_map.MAX_NODE_WIDTH}


def test_the_servers_services_sit_two_to_a_row() -> None:
    """Room for each name in full, and its cost to load."""
    server = _nodes("backend auth ai blog")["backend"]
    two_rows = overseer_map.NODE_HEIGHT + 2 * overseer_map.CHIP_ROW
    assert server["height"] == two_rows


def test_a_service_chip_says_what_it_costs_to_load(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = ComponentStatus(name="backend", message="FastAPI", metadata={})
    sign_in(app, monkeypatch, status_with(server, services=[AUTH]))
    use_runtime(monkeypatch, FakeRuntime(REDIS))
    use_load_costs(monkeypatch, LoadCosts(core=1, parts={"service_auth": 50 * 2**20}))
    html = page_html(TestClient(app), "/overseer?view=map")
    chip = one(html, '[data-chip="auth"]')
    assert text(one(chip, "[data-load]")) == "50.0 MB"


def test_a_tier_wider_than_a_row_wraps() -> None:
    """Six services side by side would each be a sliver: rows of five."""
    shape = topology.Shape(tiers=[[f"s{n}" for n in range(6)]], links=[], hosted=[])
    found = overseer_map.layout([_entry(f"s{n}") for n in range(6)], shape)
    assert len({node["top"] for node in found["map_nodes"]}) == 2
    assert _widths(found)["s0"] == pytest.approx(overseer_map.FILL * 100 / 5)


@pytest.mark.parametrize(
    ("side", "across", "tiers", "turned"),
    [
        # The last row's would show below the map: above instead.
        ("hint_above", False, [["a"], ["b"]], {"b"}),
        # Across, a column's last (a table's keys, Database > Tables).
        ("hint_above", True, [["a", "b"], ["c"]], {"b", "c"}),
        # In the right half: from its own right edge, leftward.
        ("hint_end", False, [["a", "b"]], {"b"}),
        ("hint_end", True, [["a"], ["b"]], {"b"}),
    ],
)
def test_a_hint_opens_where_the_map_does_not_clip_it(
    side: str, across: bool, tiers: list[list[str]], turned: set[str]
) -> None:
    """The map scrolls sideways, so it clips what runs past its foot and
    its right edge."""
    shape = topology.Shape(tiers=tiers, links=[], hosted=[])
    keys = " ".join(key for tier in tiers for key in tier)
    nodes = _nodes(keys, shape, compact=True, across=across)
    assert {key for key, node in nodes.items() if node[side]} == turned


def test_the_servers_node_zooms_in(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    html = page_html(zoomable(app, monkeypatch), "/overseer?view=map")
    zoom = one(html, '[data-node="backend"] [data-zoom]')
    assert zoom.get("href") == "/overseer?view=map&zoom=backend"


def test_zoomed_in_the_servers_services_are_its_map(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each service a node, what it talks to below it, in the same lines,
    and the way back out."""
    html = page_html(zoomable(app, monkeypatch), "/overseer?view=map&zoom=backend")
    for key in ("service_auth", "database", "outside:Stripe"):
        one(html, f'[data-node="{key}"]')
    lines = {
        (p.get("data-from"), p.get("data-to"))
        for p in select(html, "svg path[data-link]")
    }
    assert lines == {("service_auth", "database"), ("service_auth", "outside:Stripe")}
    back = one(html, "[data-breadcrumb] [data-back]")
    assert back.get("href") == "/overseer?view=map"
    assert "zoom=backend" in one(html, "#overview-stack").get("sse-connect")


def test_what_a_service_should_fix_is_marked_on_it(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Opened up, a service that breaks the service standard says so on its
    node, always (no overlay to find): how many places to fix, in the rule's
    tone, and on hover what to do and where, each place a link to its line.
    Its own tone stays its health."""
    client = zoomable(app, monkeypatch)
    finding = finding_of(
        "parts.has-health", "Has a health check", ("app/services/auth/__init__.py:1",)
    )
    found = overseer_conformance.Conformance(
        {"service_auth": [finding]}, {"service_auth": ["Health"]}
    )
    monkeypatch.setattr(overseer_conformance, "conformance", lambda: found)
    html = page_html(client, "/overseer?view=map&zoom=backend")
    none(html, '[data-overlay="conformance"]')
    auth = one(html, '[data-node="service_auth"]')
    assert auth.get("data-tone") != "error"
    marker = one(auth, "[data-to-fix]")
    assert text(marker) == "1 to fix" and marker.get("data-tone") == "error"
    hint = one(auth, "[data-hint]")
    assert "Fix it." in text(hint) and "Lacks: Health" in text(hint)
    place = one(hint, "[data-todo] a").get("href")
    assert place == overseer_code.line_url("app/services/auth/__init__.py", 1)


def test_the_traffic_heat_tones_each_node_by_what_ran_through_it(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The busiest the hottest, each saying how much: from the edges the
    running app counted, the map's one heat. A query is one call, though
    it is counted to the database and to its table; a part a call passes
    through (served once, querying nine times) made nine, not ten, its
    own sub-part's calls (its users) its own, not more of them."""
    client = zoomable(app, monkeypatch)
    counted = {
        (edges.SERVER, "service:auth"): edges.Seen(count=1),
        ("service:auth", "service:auth.users"): edges.Seen(count=9),
        ("service:auth.users", "component:database"): edges.Seen(count=9),
        ("service:auth.users", "object:user"): edges.Seen(count=9),
    }

    async def observed() -> dict[edges.Key, edges.Seen]:
        return counted

    monkeypatch.setattr(edges, "observed", observed)
    monkeypatch.setattr(overseer_heat, "_read", (0.0, {}))  # another test's
    html = page_html(client, "/overseer?view=map&overlay=traffic")
    database = one(html, '[data-node="database"]')
    assert database.get("data-tone") == "error"
    assert database.get("data-heat") is not None  # filled in its tone
    assert text(one(database, "[data-heat-value]")) == "9 calls"
    chips = select(html, "[data-overlays] [data-overlay]")
    assert [chip.get("data-overlay") for chip in chips] == ["traffic"]
    assert chips[0].get("aria-current") == "page"
    values = asyncio.run(overseer_heat._traffic())
    assert values[registry_of("service:auth")] == 9
    assert max(values.values()) == 9


def test_the_server_opened_up_fits_a_tier_to_a_row() -> None:
    """Opened up, a tier is one row of eight, so the map fits a screen:
    its small nodes, and its cards."""
    shape = topology.Shape(tiers=[[f"s{n}" for n in range(8)]], links=[], hosted=[])
    entries = [_entry(f"s{n}") for n in range(8)]
    small = overseer_map.layout(entries, shape, compact=True, opened=True)
    assert len({node["top"] for node in small["map_nodes"]}) == 1
    assert {node["height"] for node in small["map_nodes"]} == {
        overseer_map.COMPACT_HEIGHT
    }
    cards = overseer_map.layout(entries, shape, opened=True)
    assert len({node["top"] for node in cards["map_nodes"]}) == 1


def test_zoomed_in_nodes_are_small_and_outside_ones_are_pills(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    html = page_html(zoomable(app, monkeypatch), "/overseer?view=map&zoom=backend")
    one(html, "[data-map][data-compact]")
    stripe = one(html, '[data-node="outside:Stripe"]')
    assert stripe.get("data-role") == topology.Role.OUTSIDE
    assert one(html, '[data-node="service_auth"]').get("data-role") is None


def test_an_outside_provider_without_its_key_is_amber(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Payment needs Stripe's key and it is not set: the connection cannot
    be used, so the pill and the line into it say so."""
    client = _stripe_keyed(app, monkeypatch)
    with secret_settings("STRIPE_SECRET_KEY"):
        html = page_html(client, "/overseer?view=map&zoom=backend")
    stripe = one(html, '[data-node="outside:Stripe"]')
    assert stripe.get("data-tone") == "warn"
    assert "STRIPE_SECRET_KEY" in text(one(stripe, "[data-hint]"))
    line = one(html, 'svg path[data-from="service_auth"][data-to="outside:Stripe"]')
    assert line.get("data-tone") == "warn"
    # Where the missing key lives: a line from Secrets, the core of it.
    key = one(html, 'svg path[data-from="secrets"][data-to="outside:Stripe"]')
    assert key.get("data-key") is not None and key.get("data-tone") == "warn"
    # The fix, one click away: the key's set dialog, right on the map.
    fix = one(stripe, "[data-hint] button[data-fix]")
    assert fix.get("hx-get") == "/partials/overseer/secrets/STRIPE_SECRET_KEY"
    assert "STRIPE_SECRET_KEY" in text(fix)


def _stripe_keyed(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """``zoomable``, with Stripe called with a declared key."""
    client = zoomable(app, monkeypatch)
    entry = secrets.Secret("STRIPE_SECRET_KEY", owner="Payment (Stripe)")
    monkeypatch.setattr(secrets, "declared", lambda: (entry,))
    monkeypatch.setattr(calls, "provider_keys", lambda: {"Stripe": [entry.name]})
    return client


def test_telling_a_key_is_set_never_reads_it(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The map asks only whether each key is set, every frame: nothing is
    decrypted (a key that cannot be is still set), so one bad key cannot
    take the map down."""
    client = _stripe_keyed(app, monkeypatch)
    store = use_store(monkeypatch)
    store.values["STRIPE_SECRET_KEY"] = "sk_test_kept"

    async def unreadable(names: list[str]) -> dict[str, str | None]:
        raise secrets.SecretUnreadableError("STRIPE_SECRET_KEY")

    monkeypatch.setattr(store, "get_many", unreadable)
    monkeypatch.setitem(settings.__dict__, "STRIPE_SECRET_KEY", None)
    html = page_html(client, "/overseer?view=map&zoom=backend")
    assert one(html, '[data-node="outside:Stripe"]').get("data-tone") != "warn"


def test_a_line_into_the_queue_is_queued_work() -> None:
    """Documents enqueues; it does not wait on the worker: drawn dashed."""
    shape = topology.Shape(
        tiers=[["service_documents"], [topology.QUEUE, "database"]],
        links=[
            ("service_documents", topology.QUEUE),
            ("service_documents", "database"),
        ],
        hosted=[],
    )
    stack = [_entry(k) for k in ("service_documents", topology.QUEUE, "database")]
    lines = {
        line["end"]: line["queued"]
        for line in overseer_map.layout(stack, shape)["map_links"]
    }
    assert lines == {topology.QUEUE: True, "database": False}


def test_without_a_worker_there_is_no_queue(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    reported_only(monkeypatch)
    none(page_html(client, "/overseer?view=map"), f'[data-node="{topology.QUEUE}"]')


def test_data_takes_its_shape_on_the_map(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Compute stays a box; a store, the queue and an outside provider
    each take their own shape, the same size, so the layout holds. On the
    main map a glyph in the card's header; opened up, the node's outline."""
    html = page_html(zoomable(app, monkeypatch), "/overseer?view=map")
    store = topology.Role.STORE
    database = one(html, '[data-node="database"]')
    assert database.get("data-role") == store
    assert one(database, "header svg use").get("href") == f"#i-{store}"
    assert one(html, '[data-node="backend"]').get("data-role") is None
    opened = page_html(zoomable(app, monkeypatch), "/overseer?view=map&zoom=backend")
    outline = one(opened, '[data-node="database"] svg[data-shape]')
    assert one(outline, "use").get("href") == f"#shape-{store}"
    stripe = one(opened, '[data-node="outside:Stripe"]')
    assert stripe.get("data-role") == topology.Role.OUTSIDE
    defined = {s.get("id") for s in select(opened, "svg symbol")}
    for role in set(topology.ROLES.values()):
        assert {f"i-{role}", f"shape-{role}"} <= defined


def test_a_store_stands_taller_than_a_line_of_compute() -> None:
    """A cylinder or a bucket squeezed small reads as a slab: data stands
    taller, and its row makes room."""
    store, queue = topology.Role.STORE, topology.Role.QUEUE
    shape = topology.Shape(
        tiers=[["service_auth"], ["database", topology.QUEUE]], links=[], hosted=[]
    )
    stack = [
        _entry("service_auth"),
        _entry("database") | {"role": store},
        _entry(topology.QUEUE) | {"role": queue},
    ]
    found = overseer_map.layout(stack, shape, compact=True)
    nodes = {node["key"]: node for node in found["map_nodes"]}
    assert nodes["database"]["height"] == overseer_map.SHAPE_HEIGHT
    assert nodes[topology.QUEUE]["height"] == overseer_map.COMPACT_HEIGHT
    assert nodes["database"]["tall"] and not nodes[topology.QUEUE]["tall"]
    assert nodes["service_auth"]["height"] == overseer_map.COMPACT_HEIGHT


def test_across_each_tier_is_a_column_and_lines_run_left_to_right() -> None:
    shape = topology.Shape(
        tiers=[["backend"], [topology.QUEUE], ["worker"]],
        links=[("backend", topology.QUEUE), (topology.QUEUE, "worker")],
        hosted=[],
    )
    stack = [_entry(k) for k in ("backend", topology.QUEUE, "worker")]
    found = overseer_map.layout(stack, shape, compact=True, across=True)
    lefts = [n["left"] for n in found["map_nodes"]]
    assert lefts == sorted(lefts) and len(set(lefts)) == 3
    assert {n["top"] for n in found["map_nodes"]} == {0}
    out = {line["end"]: line["queued"] for line in found["map_links"]}
    assert out == {topology.QUEUE: True, "worker": True}  # either side of it
