"""The Container section: every Overseer page with a container behind it
(Redis here) gets one; its table of instances from ``app.core.runtime`` arrives and
refreshes over SSE, so opening it never waits on Docker. A page with no container has none."""

import asyncio

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.components.web_frontend import (
    overseer_container,
    overseer_nav,
)
from app.components.web_frontend.overseer_nav import NavItem
from app.components.web_frontend.rendering import PAGE_LOADING
from app.core import runtime, series
from app.core.config import settings
from app.core.runtime import Instance
from app.services.system import ui_runtime
from app.services.system.models import (
    ComponentStatus,
    ComponentStatusType,
)
from tests._fake_runtime import (
    REDIS,
    SERVER,
    WORKER,
    FakeRuntime,
    use_runtime,
)
from tests.web import zoomed
from tests.web.dom import chart_json, checked, none, one, select, text
from tests.web.overseer import (
    CACHE,
    frame_html,
    page_html,
    sent_events,
    sent_html,
    sign_in,
    status_with,
)
from tests.web.zoomed import failing

client, sampled = zoomed.client, zoomed.sampled


def test_a_page_with_a_container_gets_the_section(client: TestClient) -> None:
    links = [
        text(a)
        for a in select(
            page_html(client, "/overseer/components/cache"), "#overseer-subnav nav a"
        )
    ]
    assert links[-2:] == ["Container", "Logs"]


def test_the_section_opens_without_waiting_on_the_runtime(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The page asks the runtime nothing: it renders from the sampler's last
    reading (pending before the first), and the stream keeps it fresh."""
    fake = use_runtime(monkeypatch, FakeRuntime(REDIS))
    html = page_html(client, "/overseer/components/cache/container")
    assert (fake.listed, fake.asked) == (0, [])
    assert "Reading" in text(one(html, f"#container [{PAGE_LOADING}]"))
    assert (
        one(html, "#container").get("sse-connect")
        == "/overseer/events/container/redis?window=900"
    )


async def test_the_stream_sends_the_table_and_the_charts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_runtime(monkeypatch, FakeRuntime(REDIS))
    sent = await sent_html(overseer_container.events("redis", max_frames=1))
    assert "app-redis-1" in sent["container"]
    assert "chart-container-cpu-data" in sent["container-cpu"]
    assert "chart-container-memory-data" in sent["container-memory"]


async def test_a_stream_can_send_just_some_charts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A page's Overview draws a few charts and no cards: its stream sends
    those alone."""
    use_runtime(monkeypatch, FakeRuntime(REDIS))
    stream = overseer_container.events("redis", max_frames=1, charts=("cpu",))
    assert list(await sent_html(stream)) == ["container-cpu"]


def test_the_charts_draw_what_was_sampled_without_asking_the_runtime(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """History is in the cache already, so the charts open full."""
    fake = use_runtime(monkeypatch, FakeRuntime(REDIS))
    asyncio.run(
        series.record(
            {f"{ui_runtime.SAMPLER}:redis:app-redis-1:{ui_runtime.CPU}": 12.5}
        )
    )
    html = page_html(client, "/overseer/components/cache/container")
    data = chart_json(html, "chart-container-cpu-data")
    assert data["series"] == [{"label": "app-redis-1", "values": [12.5]}]
    assert (fake.listed, fake.asked) == (0, [])


async def test_without_a_deploy_target_it_says_what_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_runtime(monkeypatch, FakeRuntime(REDIS, backend_name="none"))
    sent = await sent_html(overseer_container.events("redis", max_frames=1))
    assert list(sent) == [overseer_container.EVENT]  # no charts of nothing
    assert "aegis add deploy" in sent[overseer_container.EVENT]


def test_the_range_chips_pick_the_window_and_the_stream_follows(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_runtime(monkeypatch, FakeRuntime(REDIS))
    html = page_html(client, "/overseer/components/cache/container?window=1800")
    assert checked(html, '#container input[name="window"]') == ["1800"]
    assert one(html, "#container").get("sse-connect") == (
        "/overseer/events/container/redis?window=1800"
    )
    assert "Last 30 minutes" in text(one(html, "#chart-container-cpu"))


async def test_the_stream_charts_the_window_it_was_opened_with(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_runtime(monkeypatch, FakeRuntime(REDIS))
    sent = await sent_html(
        overseer_container.events("redis", window=3600, max_frames=1)
    )
    start, end = chart_json(sent["container-cpu"], "chart-container-cpu-data")["window"]
    assert end - start == 3600 * 1000


async def test_after_its_first_frame_a_chart_sends_only_its_new_points(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The page's chart holds what it was sent, so a tick carries a few
    points, not the whole window again; a new line sends it all."""
    readings = iter([["a"], ["a"], ["a", "b"]])

    async def section(*_: object, **__: object) -> tuple:
        names = next(readings)
        data = series.chart(
            {name: [(1.0, 1.0), (2.0, 2.0), (3.0, 3.0)] for name in names}, str
        )
        return {"rows": []}, [{"key": "cpu", "data": data}]

    monkeypatch.setattr(ui_runtime, "section", section)
    monkeypatch.setattr(overseer_container, "render", lambda view: "")
    monkeypatch.setattr(series, "TICK_SECONDS", 0)
    sent = [
        chart_json(frame_html(f), "chart-container-cpu-data")
        for f in await sent_events(overseer_container.events("redis", max_frames=3))
        if f.startswith("event: container-cpu")
    ]
    first, tick, new_line = sent
    assert first["labels"] == [1000, 2000, 3000]
    assert tick["labels"] == [3000] and tick["points"] == 3
    assert new_line["labels"] == [1000, 2000, 3000]


def test_a_page_with_no_container_has_no_section(client: TestClient) -> None:
    links = [
        text(a)
        for a in select(
            page_html(client, "/overseer/services/auth"), "#overseer-subnav nav a"
        )
    ]
    assert "Container" not in links


@pytest.mark.usefixtures("sampled")
def test_each_container_restarts_after_a_confirm(client: TestClient) -> None:
    """A Restart on each row opens a confirm whose button posts to
    the restart API (which audits it); a container that is not
    this app's has no confirm to open."""
    html = page_html(client, "/overseer/components/cache/container")
    opener = one(html, f'#container [data-container="{REDIS.name}"] [hx-get]')
    assert text(opener) == "Restart"
    assert opener.get("hx-get") == overseer_container.RESTART.format(name=REDIS.name)
    # Hidden where the operator's changes are refused (``operator_refusal``).
    assert opener.get("data-write") is not None
    dialog = page_html(client, opener.get("hx-get"))
    button = one(dialog, "[hx-post]")
    assert button.get("hx-post") == f"/api/v1/runtime/containers/{REDIS.name}/restart"
    assert f"Restart {REDIS.name}?" in dialog
    assert (
        client.get(
            overseer_container.RESTART.format(name="someone-elses-db-1")
        ).status_code
        == 404
    )


@pytest.mark.usefixtures("sampled")
def test_each_container_is_a_card_of_steady_figures(client: TestClient) -> None:
    """One card per instance: its name, state and restart in the header, and
    its live figures as a fixed strip, so a value changing width never moves
    the others (a table re-sized its columns on every frame)."""
    html = page_html(client, "/overseer/components/cache/container")
    none(html, "#container table")
    card = one(html, f'#container [data-container="{REDIS.name}"]')
    assert text(one(card, "[data-state]")) == "running"
    figures = {text(dt): text(dt.getnext()) for dt in select(card, "dl dt")}
    assert figures == {
        "CPU": "12.5%",
        "Memory": "128.0 MB",
        "Network": "2.0 KB in",
        "Disk I/O": "4.0 KB read",
    }
    captions = [text(c) for c in select(card, "dl dd + dd")]
    assert captions == ["of 512.0 MB · 25.0%", "1.0 KB out", "0 B write"]


@pytest.mark.usefixtures("sampled")
def test_the_overview_opens_with_a_glance_at_its_containers(client: TestClient) -> None:
    """The Scheduler's and Cache's Overview answers "is it okay"
    before anything else: each container's state, uptime, CPU, and memory as
    a share of its limit, its Restart, and the way to its Container and Logs
    sections; kept live by its own stream."""
    html = page_html(client, "/overseer/components/cache")
    glance = one(html, "#runtime-glance")
    assert glance.get("sse-connect") == "/overseer/events/glance/redis"
    row = one(glance, f'[data-glance="{REDIS.name}"]')
    assert text(one(row, "[data-state]")) == "running"
    assert "12.5%" in text(row)
    assert text(one(row, "[data-memory]")).endswith("25.0%")
    links = {a.get("href") for a in select(row, "a")}
    assert links == {
        "/overseer/components/cache/container",
        "/overseer/components/cache/logs",
    }
    assert one(row, "button[hx-get]").get(
        "hx-get"
    ) == overseer_container.RESTART.format(name=REDIS.name)


async def test_the_stream_keeps_the_glance_live(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_runtime(monkeypatch, FakeRuntime(REDIS))
    sent = await sent_html(overseer_container.glance_events("redis", max_frames=1))
    assert REDIS.name in sent[overseer_container.GLANCE_EVENT]


@pytest.mark.parametrize(
    "path", ["/overseer", "/overseer?view=list", "/overseer?view=cards"]
)
@pytest.mark.usefixtures("sampled")
def test_the_home_page_opens_as_cards(client: TestClient, path: str) -> None:
    """Overseer's Overview: everything in the sidebar as a card, in its
    order, the name first and linking to its page; an old link to the list
    it once had lands here too. Kept live by one stream for the whole
    stack."""
    html = page_html(client, path)
    assert checked(html, '#overview-view input[name="view"]') == ["cards"]
    stack = one(html, "#overview-stack")
    assert (
        stack.get("sse-connect") == f"{overseer_container.OVERVIEW_EVENTS}?view=cards"
    )
    title = one(stack, '[data-card="cache"] [data-title]')
    assert (text(title), title.get("href")) == ("Cache", "/overseer/components/cache")
    keys = [card.get("data-card") for card in select(stack, "[data-card]")]
    assert keys.index("cache") < keys.index("auth")  # components, then services


async def test_the_home_stream_sends_every_glance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snapshot = status_with(CACHE, ComponentStatus(name="worker", message="Up"))
    monkeypatch.setattr(overseer_nav, "last_system_status", lambda: snapshot)
    use_runtime(monkeypatch, FakeRuntime(REDIS, WORKER))
    sent = await sent_html(overseer_container.overview_events(max_frames=1))
    (stack,) = sent.values()
    assert REDIS.name in stack and WORKER.name in stack


@pytest.mark.usefixtures("sampled")
def test_a_card_draws_its_containers_or_says_its_status(client: TestClient) -> None:
    """With containers, its CPU and memory and their lines over the last 15
    minutes; without, its health line."""
    html = page_html(client, "/overseer?view=cards")
    cache = one(html, '[data-card="cache"]')
    assert len(select(cache, "svg polyline")) == 2  # CPU and memory
    assert "12.5%" in text(cache)
    assert "Ready" in text(one(html, '[data-card="auth"]'))


def test_a_cards_figures_are_its_health_checks_own() -> None:
    """The figures the generic page shows (``NavItem.details``), the first
    few: never the ``type`` every check sets, nothing nested, nothing that
    names a place or a credential."""
    check = ComponentStatus(
        name="database",
        message="ok",
        metadata={
            "type": "component_check",
            "engine": "sqlite",
            "tables": 44,
            "size_bytes": 6_900_000,
            "url": "sqlite:///data/app.db",
            "api_key": "sk-123",
            "nested": {"a": 1},
            "pool_size": 5,
        },
    )
    entry = NavItem(
        group="components",
        name="database",
        title="Database",
        url="",
        status="",
        component=check,
    )
    assert overseer_container.facts(entry.details) == [
        ("Engine", "sqlite"),
        ("Tables", "44"),
        ("Size bytes", "6900000"),
    ]


@pytest.mark.parametrize(
    ("view", "entry"), [("map", "data-node"), ("cards", "data-card")]
)
def test_only_an_entry_in_trouble_says_what_it_is(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch, view: str, entry: str
) -> None:
    """Healthy is only its dot. One in trouble says so and is outlined in
    its tone; one failing with what it depends on names it."""
    html = page_html(failing(app, monkeypatch), f"/overseer?view={view}")
    one(html, f'[{entry}="cache"] [data-healthy]')
    database = one(html, f'[{entry}="database"]')
    none(database, "[data-healthy]")
    assert "unhealthy" in text(database)
    assert database.get("data-tone") == "error"
    assert "tone-border" in database.get("class").split()
    none(database, "[data-cause]")
    cause = one(html, f'[{entry}="backend"] [data-cause]')
    assert text(cause) == "Likely cause: Database"


@pytest.mark.parametrize(
    "path",
    [
        "/overseer/components/cache",
        "/overseer/components/cache/container",
        "/overseer?view=cards",
        "/overseer?view=map",
    ],
)
def test_a_stopped_container_draws_everywhere(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    """A stopped container has no stats to read, and still draws as stopped."""
    stopped = Instance(id="r1", name=REDIS.name, service="redis", state="exited")
    use_runtime(monkeypatch, FakeRuntime(stopped))
    asyncio.run(ui_runtime.containers("redis"))
    assert "exited" in page_html(client, path)


def test_a_figure_past_its_threshold_takes_its_tone(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The live figure (not its label) in the warning's amber, on the
    Container card and the home page's card, sparkline included."""
    monkeypatch.setattr(settings, "MEMORY_THRESHOLD_PERCENT", 30.0)  # 25% warns
    asyncio.run(ui_runtime.containers("redis"))  # judged as it is read
    card = one(page_html(client, "/overseer/components/cache/container"), "#container")
    figures = {text(dt): dt.getnext() for dt in select(card, "dl dt")}
    assert figures["Memory"].get("data-tone") == "warn"
    assert not figures["CPU"].get("data-tone")  # a fine figure stays plain
    home = one(page_html(client, "/overseer?view=cards"), '[data-card="cache"]')
    assert one(home, "[data-spark=memory] svg").get("data-tone") == "warn"
    assert one(home, "[data-spark=cpu] svg").get("data-tone") == "ok"


def test_restarting_the_server_overseer_runs_on_says_the_page_drops(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_runtime(monkeypatch, FakeRuntime(SERVER, REDIS))
    monkeypatch.setattr(runtime.socket, "gethostname", lambda: SERVER.id)
    own = page_html(client, overseer_container.RESTART.format(name=SERVER.name))
    assert "this page drops" in own
    assert "this page drops" not in page_html(
        client, overseer_container.RESTART.format(name=REDIS.name)
    )


def test_a_runtime_that_does_not_answer_is_a_503_not_a_crash(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Any route that reaches the runtime: the app maps its errors once (an
    unknown container 404, no answer 503), so none of them is a 500."""
    use_runtime(monkeypatch, FakeRuntime(REDIS, fail=True))
    response = client.get(overseer_container.RESTART.format(name=REDIS.name))
    assert response.status_code == 503


def test_a_healthy_pages_heading_is_only_its_dot(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A component with no page of its own gets the generic one: its
    heading, its current status and its checks say healthy by the dot
    alone, anything else in words."""
    probe = ComponentStatus(
        name="probe", status=ComponentStatusType.WARNING, message="Slow"
    )
    plain = ComponentStatus(
        name="observability",
        message="Exporting",
        metadata={},
        sub_components={"probe": probe},
    )
    sign_in(app, monkeypatch, status_with(plain))
    html = page_html(TestClient(app), "/overseer/components/observability")
    one(html, "header [data-healthy]")
    one(html, "#card-current-status [data-healthy]")
    warning = one(html, "#card-checks [data-tone]")
    assert (text(warning), warning.get("data-tone")) == ("warning", "warn")


def test_cards_put_trouble_first_and_can_show_only_it(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Client side, so a live frame keeps the choice: the stack carries it
    (CSS orders and hides the cards by their tone), trouble first at the
    start."""
    html = page_html(failing(app, monkeypatch), "/overseer?view=cards")
    stack = one(html, "#overview-stack")
    assert (stack.get("data-order"), stack.get("data-only")) == ("trouble", "false")
    one(html, "[data-toggle=trouble-first]")
    one(html, "[data-toggle=only-trouble]")
    none(page_html(failing(app, monkeypatch), "/overseer?view=map"), "[data-toggle]")


@pytest.mark.parametrize(
    ("chips", "labels"),
    [
        ("#overview-view label", [label for _, label, _ in overseer_container.VIEWS]),
        ("[data-toggle]", ["Trouble first", "Only trouble"]),
    ],
)
def test_an_icon_still_says_which(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch, chips: str, labels: list[str]
) -> None:
    """The views and the trouble toggles are an icon each, named for a
    reader and on hover; every icon they point at is drawn on the page."""
    html = page_html(failing(app, monkeypatch), "/overseer?view=cards")
    shown = select(html, chips)
    assert [c.get("title") for c in shown] == labels
    assert [text(one(c, ".sr-only:not(input)")) for c in shown] == labels
    used = {one(c, "svg use").get("href") for c in shown}
    defined = {f"#{s.get('id')}" for s in select(html, "svg[data-icons] symbol")}
    assert len(used) == len(labels) and used <= defined


@pytest.mark.usefixtures("sampled")
def test_the_cards_name_their_charts_window_once(client: TestClient) -> None:
    """Every card's lines cover the same window, so the stack says it once
    and each chart is named by what it draws."""
    html = page_html(client, "/overseer?view=cards")
    labels = [text(p) for p in select(html, "[data-spark] p")]
    short = dict(series.WINDOWS)[series.DEFAULT_WINDOW]
    assert labels and not [label for label in labels if short in label]
    # In the words the charts use for a window.
    phrase = series.phrase(series.DEFAULT_WINDOW)
    assert text(one(html, "[data-charts-window]")) == f"Charts, {phrase}"
