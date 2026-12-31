"""The new-server form: what the provider sells, whether the stack fits it,
what the account already runs, and what Create server asks the deploy agent
for. Each panel waits on the agent and says why when it cannot."""

import asyncio
import json
from typing import Any

from fastapi.testclient import TestClient
from httpx import Response
import pytest

from app.components.deploy import agent
from app.components.web_frontend import overseer_deploy_actions as actions
from app.components.web_frontend import overseer_deploy_form as deploy_form
from app.components.web_frontend.overseer_live import CHANGED, frame
from app.core.config import settings
from app.services.system import hosting
from app.services.system.job_store import RedisJobStore
from tests._audit import recording
from tests._fake_redis import FakeRedis
from tests._secret_settings import FakeStore
from tests.web import deploy_page
from tests.web.deploy_page import (
    CATALOG_URL,
    NEW,
    PAGE,
    PORKBUN,
    TOKEN,
    deploy_card,
    heartbeat,
    keep,
    queued,
)
from tests.web.dom import (
    chosen,
    location,
    none,
    one,
    select,
    table_rows,
    text,
    triggers,
)
from tests.web.overseer import (
    page_html,
    sent_events,
)

store = deploy_page.store
redis = deploy_page.redis
client = deploy_page.client


ACCOUNTS = f"{PAGE}/accounts"  # what the cloud accounts run


# What DigitalOcean sells where, as the agent caches it. The provider's
# default (s-1vcpu-2gb in nyc3) is not offered: nyc3 does not have it.
SOLD = {
    "currency": "USD",
    "regions": [
        {"slug": "tor1", "name": "Toronto 1"},
        {"slug": "fra1", "name": "Frankfurt 1"},
        {"slug": "nyc3", "name": "New York 3"},
    ],
    "sizes": [
        {
            "slug": "s-2vcpu-4gb",
            "group": "Basic",
            "memory_mb": 4096,
            "vcpus": 2,
            "disk_gb": 80,
            "prices": {"fra1": "24.00", "nyc3": "24.00"},
        },
        {
            "slug": "g-2vcpu-8gb",
            "group": "General Purpose",
            "memory_mb": 8192,
            "vcpus": 2,
            "disk_gb": 25,
            "prices": {"nyc3": "63.00"},
        },
        {
            "slug": "s-1vcpu-2gb",
            "group": "Basic",
            "memory_mb": 2048,
            "vcpus": 1,
            "disk_gb": 50,
            "prices": {"fra1": "12.00", "tor1": "12.00"},
        },
        {
            "slug": "s-1vcpu-1gb",
            "group": "Basic",
            "memory_mb": 1024,
            "vcpus": 1,
            "disk_gb": 25,
            "prices": {"fra1": "6.00", "nyc3": "6.00"},
        },
    ],
}


PICKED = {"provider": "digitalocean", "size": "s-1vcpu-2gb", "region": "fra1"}
MIB = 1024**2


# What the stack takes (``aegis.core.footprint``), steward-shaped: about
# 0.7 GB in use, 2.3 GB of limits, traefik not running here.
FOOTPRINT: dict[str, Any] = {
    "services": [
        {"name": "webserver", "memory": 768 * MIB, "cpus": 1.0, "used": 400 * MIB},
        {"name": "worker-system", "memory": 1024 * MIB, "cpus": 1.0, "used": 130 * MIB},
        {"name": "scheduler", "memory": 256 * MIB, "cpus": 0.5, "used": 130 * MIB},
        {"name": "redis", "memory": 128 * MIB, "cpus": 0.25, "used": 20 * MIB},
        {"name": "traefik", "memory": 128 * MIB, "cpus": 0.25, "used": None},
        {"name": "socket-proxy", "memory": 64 * MIB, "cpus": 0.1, "used": 10 * MIB},
    ],
    "data": 1200 * MIB,
    "images": 480 * MIB,
}


FIT_URL = deploy_form.panel_path("fit", "digitalocean")


# What the DigitalOcean account runs now, as the agent keeps it.
ACCOUNT = {
    "servers": [
        {
            "name": "old-box",
            "size": "s-1vcpu-1gb",
            "region": "nyc1",
            "price": "6.00",
            "created": "2025-01-05T08:00:00Z",
            "project": None,
        },
        {
            "name": "my-app",
            "size": "s-1vcpu-2gb",
            "region": "tor1",
            "price": "12.00",
            "created": "2026-09-01T10:00:00Z",
            "project": "my-app",
        },
    ],
    "month_to_date": "23.17",
    "missing": [],
    "currency": "USD",
}


def _sold(redis: FakeRedis, catalog: dict[str, Any] = SOLD) -> None:
    keep(redis, "catalog", catalog, provider="digitalocean")


@pytest.fixture
def sold(redis: FakeRedis) -> None:
    """DigitalOcean's catalog, as the agent keeps it."""
    _sold(redis)


def _form(client: TestClient, **picked: str) -> Any:
    """The DigitalOcean new-server form, as the card loads it."""
    response = client.get(CATALOG_URL, params=picked)
    assert response.status_code == 200
    return one(response.text, '[data-provision="digitalocean"]')


def _measured(redis: FakeRedis, found: dict[str, Any] = FOOTPRINT) -> None:
    keep(redis, "footprint", found)


def _accounted(redis: FakeRedis, found: dict[str, Any] = ACCOUNT) -> None:
    keep(redis, "account", found, provider="digitalocean")


def _fit(client: TestClient, size: str, **asked: str) -> Any:
    response = client.get(FIT_URL, params={"size": size, **asked})
    assert response.status_code == 200
    return one(response.text, "[data-fit]")


def _row(fit: Any, key: str) -> Any:
    return one(fit, f'[data-fit-row="{key}"]')


def _tone(row: Any) -> str:
    return one(row, "[data-why]").get("data-tone")


def _verdict(fit: Any) -> str:
    return one(fit, "[data-verdict] [data-tone]").get("data-tone")


def _options(form: Any, name: str) -> list[tuple[str, str]]:
    return [
        (o.get("value"), text(o)) for o in select(form, f"select[name={name}] option")
    ]


def _provision(client: TestClient, **asked: str) -> Response:
    """Create server pressed on the size ``PICKED``, its price typed."""
    form = PICKED | {"typed": "12.00"} | asked
    return client.post(f"{actions.PARTIALS}/provision", data=form)


def test_without_a_catalog_it_asks_the_agent_and_waits(
    redis: FakeRedis, client: TestClient
) -> None:
    """In the background: the job panel keeps the job it was showing."""
    form = _form(client)
    (request,) = queued(redis)
    assert (request["action"], request["args"]) == (
        "catalog",
        {"provider": "digitalocean"},
    )
    assert agent.LAST not in redis.strings
    one(form, "[data-waiting] progress:not([value])")  # a bar, moving
    assert form.get("hx-get") == f"{CATALOG_URL}?job={request['job_id']}"
    assert form.get("hx-trigger") == "sse:changed"
    assert form.get("sse-connect") == f"{actions.ANSWER}?job={request['job_id']}"


async def test_a_part_is_rung_once_the_agent_answers(
    redis: FakeRedis, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """While it works nothing is sent; once its answer is kept (or its job
    is gone, which the part then says) the part loads again."""
    _form(client)
    (request,) = queued(redis)

    monkeypatch.setattr(actions, "INTERVAL_SECONDS", 0.0)
    working = actions.answer_events(request["job_id"], max_frames=1)
    assert await sent_events(working) == []

    gone = await sent_events(actions.answer_events("0" * 32, max_frames=1))
    assert gone == [frame(CHANGED, CHANGED)]


def test_a_poll_while_the_agent_works_leaves_the_bar_running(
    redis: FakeRedis, client: TestClient
) -> None:
    """No content, so htmx swaps nothing: the bar keeps moving instead of
    starting over each second, and the panel polls again."""
    _form(client)
    (request,) = queued(redis)
    waiting = client.get(CATALOG_URL, params={"job": request["job_id"]})
    assert (waiting.status_code, waiting.text) == (204, "")
    _sold(redis)
    fit = one(client.get(FIT_URL, params={"size": "s-1vcpu-2gb"}).text, "[data-fit]")
    one(fit, "[data-waiting] progress:not([value])")
    (_, measuring) = queued(redis)
    polled = client.get(
        FIT_URL, params={"size": "s-1vcpu-2gb", "job": measuring["job_id"]}
    )
    assert polled.status_code == 204


def test_a_poll_for_a_request_that_is_gone_stops_and_offers_to_ask_again(
    redis: FakeRedis, client: TestClient
) -> None:
    """Its job expired or was never picked up: said, with a way to ask
    again, never a bar that moves forever."""
    form = _form(client, job="c" * 32)
    assert "ask again" in text(one(form, "[data-error]"))
    assert one(form, "[data-retry]").get("hx-get") == CATALOG_URL
    _sold(redis)
    fit = _fit(client, "s-1vcpu-2gb", job="c" * 32)
    assert "ask again" in text(one(fit, "[data-error]"))
    assert one(fit, "[data-retry]").get("hx-get") == f"{FIT_URL}?size=s-1vcpu-2gb"


def test_a_poll_after_the_agent_stopped_says_so(
    redis: FakeRedis, client: TestClient
) -> None:
    _form(client)
    (request,) = queued(redis)
    del redis.strings[agent.HEARTBEAT]
    form = _form(client, job=request["job_id"])
    assert "No deploy agent is listening" in text(one(form, "[data-error]"))


@pytest.mark.usefixtures("sold")
def test_an_action_the_agent_is_too_old_for_is_refused_saying_so(
    redis: FakeRedis, client: TestClient
) -> None:
    """Never "not an action": it is one, once the agent is restarted."""
    heartbeat(redis, lambda beat: beat["actions"].remove("account"))
    url = deploy_form.panel_url(
        "account", "digitalocean", size="s-1vcpu-2gb", region="tor1"
    )
    said = text(one(client.get(url).text, "[data-account] [data-error]"))
    assert "older than this app" in said
    assert queued(redis) == []


def test_a_stack_without_redis_is_said_not_a_server_error(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No Redis to reach the agent through: a refusal saying so, like Redis
    not answering, wherever the agent is asked (never a 500)."""
    monkeypatch.setattr(agent, "has_redis", lambda: False)

    def no_client() -> None:
        raise AssertionError("no Redis to make a client for")

    monkeypatch.setattr(agent, "_client", no_client)
    response = client.get(deploy_form.ROLLBACK)
    assert response.status_code == 200
    assert "no Redis" in text(one(response.text, "[data-rollback] [data-error]"))


def test_redis_not_answering_is_said_not_a_server_error(
    redis: FakeRedis, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A panel says so (htmx swaps nothing on a 500, so its bar would just
    keep moving), and so does the card."""
    refused = pytest.importorskip("redis.exceptions").ConnectionError

    class Down:
        async def get(self, *_args: Any) -> None:
            raise refused("Connection refused")

        async def aclose(self) -> None:
            pass

    monkeypatch.setattr(agent, "_client", lambda: Down())
    response = client.get(FIT_URL, params={"size": "s-1vcpu-2gb"})
    assert response.status_code == 200
    said = text(one(response.text, "[data-fit] [data-error]"))
    assert "Redis is not answering" in said
    card = deploy_card(client)
    assert "Redis is not answering" in text(
        one(card, '[data-deploy-state="unreachable"]')
    )


def test_once_the_agent_answers_the_form_fills_in(
    redis: FakeRedis, client: TestClient
) -> None:
    _form(client)
    (request,) = queued(redis)
    _sold(redis)
    form = _form(client, job=request["job_id"])
    none(form, ":scope > [data-waiting]")  # its panels may still wait
    one(form, "select[name=size]")
    assert len(queued(redis)) == 1  # asked once


def test_a_catalog_the_provider_refused_says_why(
    redis: FakeRedis, client: TestClient
) -> None:
    store = RedisJobStore(redis)
    asyncio.run(store.create("c" * 32, "deploy:catalog", "Waiting"))
    asyncio.run(
        store.fail("c" * 32, "GET /sizes: HTTP 401: Unable to authenticate you")
    )
    form = _form(client, job="c" * 32)
    assert "Unable to authenticate you" in text(one(form, "[data-error]"))
    assert one(form, "[data-retry]").get("hx-get") == CATALOG_URL


@pytest.mark.usefixtures("sold")
def test_the_form_offers_what_the_provider_sells(client: TestClient) -> None:
    """Sizes by group, cheapest first (the price is its own line); the
    provider's default size, in its default region, which offers it."""
    form = _form(client)
    groups = [g.get("label") for g in select(form, "select[name=size] optgroup")]
    assert groups == ["Basic", "General Purpose"]
    assert _options(form, "size")[:3] == [
        ("s-1vcpu-1gb", "1.0 GB · 1 vCPU · 25 GB"),
        ("s-1vcpu-2gb", "2.0 GB · 1 vCPU · 50 GB"),
        ("s-2vcpu-4gb", "4.0 GB · 2 vCPU · 80 GB"),
    ]
    assert chosen(form, "select[name=size]") == "s-1vcpu-2gb"
    assert _options(form, "region") == [
        ("fra1", "Frankfurt 1 (fra1)"),
        ("tor1", "Toronto 1 (tor1)"),
    ]
    assert chosen(form, "select[name=region]") == "tor1"
    assert "$12.00 a month" in text(one(form, "[data-price]"))
    assert form.get("data-write") is not None
    none(form, "img")  # the cloud's picker wears the logos


@pytest.mark.usefixtures("sold")
def test_a_size_reloads_the_form_with_the_regions_that_offer_it(
    client: TestClient,
) -> None:
    form = _form(client, size="s-1vcpu-1gb", region="tor1")
    assert "change" in form.get("hx-trigger") and form.get("hx-get") == CATALOG_URL
    assert [slug for slug, _ in _options(form, "region")] == ["fra1", "nyc3"]
    # Neither tor1 (asked, and the default) offers it: the first by name.
    assert chosen(form, "select[name=region]") == "fra1"
    assert "$6.00 a month" in text(one(form, "[data-price]"))


def test_a_provider_selling_nothing_says_so(
    redis: FakeRedis, client: TestClient
) -> None:
    _sold(redis, SOLD | {"sizes": []})
    form = _form(client)
    assert "DigitalOcean offers no server" in text(one(form, "[data-error]"))


def test_without_the_default_size_the_cheapest_with_2_gb_is_offered(
    redis: FakeRedis, client: TestClient
) -> None:
    sizes = [s for s in SOLD["sizes"] if s["slug"] != "s-1vcpu-2gb"]
    _sold(redis, SOLD | {"sizes": sizes})
    assert chosen(_form(client), "select[name=size]") == "s-2vcpu-4gb"


@pytest.mark.usefixtures("sold")
def test_the_form_keeps_to_what_most_fill_in(client: TestClient) -> None:
    """Size, region, a name; the email and who reaches the Overseer folded
    under More options, which most leave as they are."""
    form = _form(client)
    more = one(form, "details[data-more]")
    for name in ("email", "allowlist"):
        one(more, f"input[name={name}]")
    for name in ("size", "region", "domain"):
        none(more, f"[name={name}]")
        one(form, f"[name={name}]")


@pytest.mark.usefixtures("sold")
def test_the_form_loads_whether_its_size_fits(client: TestClient) -> None:
    fit = one(_form(client), "[data-fit]")
    assert fit.get("hx-get") == deploy_form.panel_url(
        "fit", "digitalocean", size="s-1vcpu-2gb"
    )
    assert fit.get("hx-trigger") == "load"


@pytest.mark.usefixtures("sold")
def test_with_the_stack_measured_the_form_says_at_once(
    redis: FakeRedis, client: TestClient
) -> None:
    """No second request, and nothing to wait on while sizes change."""
    _measured(redis)
    fit = one(_form(client), "[data-fit]")
    assert fit.get("hx-get") is None
    one(fit, '[data-fit-row="memory"]')


@pytest.mark.usefixtures("sold")
def test_without_a_footprint_the_agent_measures_the_stack(
    redis: FakeRedis, client: TestClient
) -> None:
    """In the background, like the catalog; the fit waits on it."""
    fit = _fit(client, "s-1vcpu-2gb")
    (request,) = queued(redis)
    assert (request["action"], request["args"]) == ("footprint", {})
    assert agent.LAST not in redis.strings
    one(fit, "[data-waiting]")
    assert fit.get("hx-get") == f"{FIT_URL}?size=s-1vcpu-2gb&job={request['job_id']}"


@pytest.mark.parametrize(
    ("size", "tone", "why"),
    [
        ("s-2vcpu-4gb", "ok", ""),
        ("s-1vcpu-2gb", "warn", "If every service grew to its limit"),
        ("s-1vcpu-1gb", "error", "now"),
    ],
    ids=["has room", "fits today, not at the limits", "too small for today"],
)
@pytest.mark.usefixtures("sold")
def test_the_verdict_on_a_size_is_its_memorys(
    redis: FakeRedis, client: TestClient, size: str, tone: str, why: str
) -> None:
    """It shows; the bars are folded under it."""
    _measured(redis)
    folded = one(_fit(client, size), "details[data-fit-details]")
    memory = _row(folded, "memory")
    assert _tone(memory) == _verdict(one(folded, "summary")) == tone
    assert why in text(one(memory, "[data-why]"))


@pytest.mark.usefixtures("sold")
def test_a_size_too_small_at_the_limits_says_whose(
    redis: FakeRedis, client: TestClient
) -> None:
    """Which limits push it over. CPU limits past its cores are said, not
    counted: busy services share them, nothing runs out."""
    _measured(redis)
    fit = _fit(client, "s-1vcpu-2gb")
    why = text(one(_row(fit, "memory"), "[data-why]"))
    assert "worker-system (1.0 GB)" in why and "webserver (768.0 MB)" in why
    assert _tone(_row(fit, "cpu")) == "muted"
    assert _tone(_row(fit, "disk")) == "ok"


@pytest.mark.usefixtures("sold")
def test_one_service_limited_past_the_servers_cpus_does_not_fit(
    redis: FakeRedis, client: TestClient
) -> None:
    """Docker refuses to start a container limited to more CPUs than the
    machine has: not slower, not started at all."""
    services = [dict(s) for s in FOOTPRINT["services"]]
    services[0]["cpus"] = 2.0  # the webserver
    _measured(redis, FOOTPRINT | {"services": services})
    fit = _fit(client, "s-1vcpu-2gb")
    cpu = _row(fit, "cpu")
    assert _tone(cpu) == "error"
    assert "webserver (2 CPUs)" in text(one(cpu, "[data-why]"))
    assert _verdict(fit) == "error"


@pytest.mark.usefixtures("sold")
def test_the_limits_are_drawn_service_by_service(
    redis: FakeRedis, client: TestClient
) -> None:
    """One dashed segment per service, biggest first, each named with its
    limit: the total is the services' together, none of them alone."""
    _measured(redis)
    memory = _row(_fit(client, "s-1vcpu-2gb"), "memory")
    segments = select(memory, "[data-segment]")
    assert [s.get("data-segment") for s in segments] == [
        "worker-system",
        "webserver",
        "scheduler",
        "redis",
        "traefik",
        "socket-proxy",
    ]
    assert text(one(segments[0], "title")) == "worker-system: up to 1.0 GB"


def test_cloud_accounts_show_every_server_in_each_connected_account(
    redis: FakeRedis, client: TestClient
) -> None:
    """Their own page, the Overview left to this project's server. From
    what the agent last found (kept a few minutes), so opening the page
    asks the cloud nothing; nothing is being bought, so no total with a
    new one. Which account is its logo, not a sentence naming it."""
    _accounted(redis)
    none(page_html(client, PAGE), "[data-account]")
    account = one(page_html(client, ACCOUNTS), "[data-account]")
    mark = hosting.mark(hosting.BY_KEY["digitalocean"].domain)
    assert one(account, "p img").get("src") == mark
    assert "DigitalOcean: 2 servers, $18.00 a month" in text(account)
    assert "Already in" not in text(account)
    assert "With this one" not in text(account)
    assert not queued(redis)
    rows = select(account, "tbody tr")  # dearest first, aegis's own marked
    assert [text(r).split()[0] for r in rows] == ["my-app", "old-box"]
    assert [text(r["A month"]) for r in table_rows(account)] == ["$12.00", "$6.00"]
    assert one(rows[0], "[data-aegis-project]") is not None
    none(rows[1], "[data-aegis-project]")


@pytest.mark.usefixtures("sold")
def test_the_form_shows_what_the_account_runs_and_the_total_with_this_one(
    redis: FakeRedis, client: TestClient
) -> None:
    """What the account's servers cost a month, with the server being
    bought, and what it has spent this month: every amount money, whole
    units as the provider says them (never cents). The servers themselves
    are the Overview's to list."""
    _accounted(redis)
    account = one(_form(client), "[data-account]")
    said = text(account)
    assert "Already in your account: 2 servers, $18.00 a month" in said
    assert "With this one: $30.00 a month" in said
    assert "$23.17" in text(one(account, "[data-month-to-date]"))
    none(account, "table, img")  # the cloud picker wears the logo here


@pytest.mark.usefixtures("sold")
def test_without_billing_read_the_account_says_which_scope(
    redis: FakeRedis, client: TestClient
) -> None:
    _accounted(redis, ACCOUNT | {"month_to_date": None, "missing": ["billing:read"]})
    account = one(_form(client), "[data-account]")
    none(account, "[data-month-to-date]")
    assert "billing:read" in text(one(account, "[data-missing-scope]"))


@pytest.mark.usefixtures("sold")
def test_an_empty_account_says_so(redis: FakeRedis, client: TestClient) -> None:
    _accounted(redis, ACCOUNT | {"servers": []})
    said = text(one(_form(client), "[data-account]"))
    assert "nothing running" in said and "With this one: $12.00 a month" in said


@pytest.mark.usefixtures("sold")
def test_without_the_account_the_agent_is_asked(
    redis: FakeRedis, client: TestClient
) -> None:
    """In the background, for the size and region picked (the total
    includes this one)."""
    placeholder = one(_form(client), "[data-account]")
    url = deploy_form.panel_url(
        "account", "digitalocean", size="s-1vcpu-2gb", region="tor1"
    )
    assert placeholder.get("hx-get") == url
    response = client.get(url)
    (request,) = queued(redis)
    assert (request["action"], request["args"]) == (
        "account",
        {"provider": "digitalocean"},
    )
    assert agent.LAST not in redis.strings
    one(response.text, "[data-account] [data-waiting]")


@pytest.mark.usefixtures("sold")
def test_create_server_is_off_until_the_price_is_typed(client: TestClient) -> None:
    """The browser holds the form (and dims its button) until the typed
    price is the one shown; the server checks again."""
    typed = one(_form(client), "form input[name=typed]")
    assert (typed.get("pattern"), typed.get("required")) == (r"12\.00", "")


@pytest.mark.usefixtures("sold")
def test_the_price_shown_must_be_typed_to_provision(
    redis: FakeRedis, client: TestClient
) -> None:
    audit = recording(client)
    response = _provision(client, typed="12")
    assert triggers(response)["toast"]["tone"] == "error"
    assert not queued(redis)
    response = _provision(client, domain="")
    (request,) = queued(redis)
    assert request["action"] == "provision"
    assert request["args"] == PICKED | {"price": "12.00"}
    assert location(response) == NEW  # where it shows, whole
    assert [e["outcome"] for e in audit.events] == ["refused", "requested"]


@pytest.mark.parametrize(
    "picked",
    [
        {"region": "nyc3"},  # not offered there
        {"size": "s-64vcpu-512gb"},  # not sold
        {"allowlist": "my house"},  # checked as the agent checks it
    ],
)
@pytest.mark.usefixtures("sold")
def test_what_cannot_be_made_is_refused(
    redis: FakeRedis, client: TestClient, picked: dict[str, str]
) -> None:
    response = _provision(client, **picked)
    assert triggers(response)["toast"]["tone"] == "error"
    assert not queued(redis)


def test_once_the_catalog_has_expired_provisioning_says_to_reload(
    redis: FakeRedis, client: TestClient
) -> None:
    response = _provision(client)
    assert "reload" in triggers(response)["toast"]["text"].lower()
    assert not queued(redis)


@pytest.mark.usefixtures("sold")
def test_provisioning_sends_the_apps_token_outside_the_args_and_audit(
    redis: FakeRedis, store: FakeStore, client: TestClient
) -> None:
    store.values["DIGITALOCEAN_TOKEN"] = TOKEN
    audit = recording(client)
    _provision(client)
    (request,) = queued(redis)
    assert request["token"] == TOKEN and request["args"] == PICKED | {"price": "12.00"}
    assert TOKEN not in json.dumps(audit.events, default=str)
    assert TOKEN not in json.dumps(redis.hashes)


def test_a_provider_without_a_token_here_is_refused(
    redis: FakeRedis, client: TestClient
) -> None:
    audit = recording(client)
    response = _provision(
        client, provider="hetzner", size="cx23", region="nbg1", typed="4.15"
    )
    assert triggers(response)["toast"]["tone"] == "error"
    assert not queued(redis)
    assert audit.events[0]["outcome"] == "refused"


@pytest.mark.usefixtures("sold")
def test_a_new_server_on_a_domain_carries_its_dns_providers_keys(
    redis: FakeRedis, store: FakeStore, client: TestClient
) -> None:
    """The Domain step's picker is the one choice: the form carries it (no
    second select of its own); the keys travel with the request, outside
    its audited arguments."""
    store.values |= PORKBUN
    form = _form(client)
    none(form, "select[name=dns]")
    assert one(form, "input[type=hidden][name=dns]").get("x-bind:value") == "dns"
    _provision(client, domain="app.example.com", dns="porkbun")
    (request,) = queued(redis)
    assert request["args"]["dns"] == "porkbun"
    assert request["dns_keys"] == PORKBUN
    assert not set(PORKBUN.values()) & set(request["args"].values())


@pytest.mark.usefixtures("sold")
def test_without_a_domain_no_dns_keys_travel(
    redis: FakeRedis, store: FakeStore, client: TestClient
) -> None:
    """A provider picked but no name to give: nothing uses the keys."""
    store.values |= PORKBUN
    _provision(client, dns="porkbun")
    (request,) = queued(redis)
    assert "dns_keys" not in request


@pytest.mark.usefixtures("sold")
def test_who_may_reach_the_overseer_is_asked_on_the_form(
    redis: FakeRedis, client: TestClient
) -> None:
    """Networks, stamped on the server's .env at each deploy, so the
    Overseer there answers you."""
    one(_form(client), "input[name=allowlist]")
    _provision(client, allowlist="203.0.113.9/32")
    (request,) = queued(redis)
    assert request["args"]["allowlist"] == "203.0.113.9/32"


# A stack without a database has no DATABASE_URL, and nothing to bring.
WITH_A_DATABASE = pytest.mark.skipif(
    not hasattr(settings, "DATABASE_URL"), reason="no database in this stack"
)


@WITH_A_DATABASE
@pytest.mark.usefixtures("sold")
def test_bringing_this_machines_data_is_a_box_on_the_form(
    redis: FakeRedis, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Off by default: ticked, the agent copies the SQLite database over
    after the first deploy (``aegis deploy-upload-db``); the box stays
    ticked when a size or region reloads the form."""
    monkeypatch.setattr(settings, "DATABASE_URL", "sqlite:///./data/app.db")
    box = one(_form(client), "input[type=checkbox][name=data]")
    assert box.get("value") == "local" and box.get("checked") is None
    assert (
        one(_form(client, data="local"), "input[name=data]").get("checked") is not None
    )
    _provision(client, data="local")
    (request,) = queued(redis)
    assert request["args"]["data"] == "local"


@WITH_A_DATABASE
@pytest.mark.usefixtures("sold")
def test_without_sqlite_there_is_no_data_to_bring(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "DATABASE_URL", "postgresql://db/app")
    none(_form(client), "input[name=data]")
