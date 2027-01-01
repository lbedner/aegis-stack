"""The steps to a new server, each read from what is true: the deploy agent,
a domain's DNS keys, the cloud and its token; and the Settings page, where
the same keys are set."""

from collections.abc import Callable
from typing import Any

from fastapi.testclient import TestClient
import pytest

from app.components.deploy import agent
from app.components.web_frontend import overseer_secrets
from app.core import secrets
from app.core.config import settings
from app.services.system import hosting
from tests._fake_redis import FakeRedis
from tests._secret_settings import FakeStore
from tests.web import deploy_page
from tests.web.deploy_page import (
    BOX,
    CATALOG_URL,
    NEW,
    PAGE,
    PORKBUN,
    READY,
    TOKEN,
    deploy_card,
    deployed,
    heartbeat,
)
from tests.web.dom import (
    none,
    one,
    select,
    text,
)
from tests.web.overseer import (
    page_html,
)

store = deploy_page.store
redis = deploy_page.redis
client = deploy_page.client
server = deploy_page.server


SETTINGS = f"{PAGE}/settings"  # the keys and settings deploying uses


def _sets_here(row: Any, name: str, back: str) -> None:
    """``name`` is set from its ``row``, through the Secrets dialog, back to
    ``back``; where the app keeps no secrets, a missing one is named for
    ``.env`` instead."""
    if secrets.writable():
        url = overseer_secrets.set_url(name, back)
        assert url in [b.get("hx-get") for b in select(row, "button")]
    else:
        none(row, "button")
        assert ".env" in text(row) or "not set" not in text(row)


def _steps(card: Any) -> list[tuple[str, str]]:
    return [
        (s.get("data-step"), s.get("data-status")) for s in select(card, "[data-step]")
    ]


def _step(card: Any, key: str) -> Any:
    return one(card, f'[data-step="{key}"]')


def _agent_holds(redis: FakeRedis, *providers: str) -> None:
    heartbeat(redis, lambda beat: beat.update(providers=providers))


def _by_hand(step: Any, way: str, body: bool = True) -> Any:
    """A step's terminal way (``way``), folded away until opened."""
    inside = "[data-step-body] " if body else ""
    folded = one(step, f'{inside}details[data-by-hand="{way}"]')
    assert folded.get("open") is None
    return folded


def _picker_offers(scope: Any, model: str) -> list[str | None]:
    """What a provider picker (its Alpine field, ``model``) offers."""
    return [
        i.get("data-value")
        for i in select(scope, f'[data-picker="{model}"] [data-value]')
    ]


def _picker_on(scope: Any, model: str) -> str | None:
    """What a provider picker opens on."""
    (item,) = select(
        scope, f'[data-picker="{model}"] [data-value][aria-current="true"]'
    )
    return item.get("data-value")


def test_without_redis_it_says_the_actions_need_it(
    redis: FakeRedis, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(agent, "has_redis", lambda: False)
    card = deploy_card(client)
    assert "aegis add redis" in text(one(card, '[data-deploy-state="no-redis"]'))
    none(card, "[data-ask], [data-provision]")  # keys may still be set


def test_without_an_agent_it_shows_how_to_start_one(
    redis: FakeRedis, client: TestClient
) -> None:
    """One sentence with the command; what the agent is for folded away."""
    del redis.strings[agent.HEARTBEAT]
    card = deploy_card(client)
    note = one(card, '[data-deploy-state="no-agent"]')
    (said,) = select(note, ":scope > p")
    assert "aegis deploy-agent" in text(said) and "make serve" in text(said)
    why = one(note, "details[data-agent-why]")
    assert why.get("open") is None
    assert "SSH key" in text(why)
    none(card, "[data-ask], [data-provision]")  # keys may still be set


@pytest.mark.parametrize(
    "older",
    [
        lambda beat: beat["actions"].remove("account"),
        lambda beat: beat.pop("revision"),  # before it was sent DNS keys
    ],
    ids=["without an action", "without a revision"],
)
def test_an_agent_older_than_the_app_is_named_stale(
    redis: FakeRedis, client: TestClient, older: Callable[[dict[str, Any]], Any]
) -> None:
    """Started before the CLI learned something the page counts on: the
    card says restart it, and which one to stop."""
    heartbeat(redis, older)
    card = deploy_card(client)
    stale = one(card, '[data-deploy-state="stale"]')
    assert "make serve" in text(stale)
    assert "pid 4242" in text(one(stale, "[data-agent-said]"))
    assert _steps(card)[0] == ("agent", "current")


def test_the_steps_are_read_from_what_is_true(client: TestClient) -> None:
    """An agent listening: it is done, said in a line; a domain is
    optional; the server (its cloud, keys and form) is the step at hand."""
    card = deploy_card(client)
    assert _steps(card) == [
        ("agent", "done"),
        ("domain", "optional"),
        ("server", "current"),
    ]
    assert "/home/ada/my-app" in text(one(_step(card, "agent"), "[data-summary]"))
    one(_step(card, "server"), "[data-step-body] [data-provision]")


def test_the_domain_step_asks_each_dns_providers_keys(client: TestClient) -> None:
    """Optional: without one the server gets an sslip.io name. Each key
    opens the Secrets dialog (saved where .env values are read), which
    comes back here."""
    step = _step(deploy_card(client), "domain")
    assert step.get("data-status") == "optional"
    assert _picker_offers(step, "dns") == ["", "porkbun", "cloudflare"]
    assert _picker_on(step, "dns") == ""  # none until a provider's keys are set
    for provider, keys in (
        ("porkbun", ("PORKBUN_API_KEY", "PORKBUN_SECRET_KEY")),
        ("cloudflare", ("CLOUDFLARE_API_TOKEN",)),
    ):
        dns = one(step, f'[data-dns="{provider}"]')
        for key in keys:
            _sets_here(one(dns, f'[data-key="{key}"]'), key, NEW)
    none_picked = one(step, '[data-picker="dns"] [data-value=""]')
    assert text(none_picked) == "None (an sslip.io name)"


def test_with_a_dns_providers_keys_the_domain_step_is_done(
    store: FakeStore, client: TestClient
) -> None:
    store.values |= PORKBUN
    step = _step(deploy_card(client), "domain")
    assert step.get("data-status") == "done"
    assert _picker_on(step, "dns") == "porkbun"
    assert "Porkbun" in text(one(step, "[data-summary]"))


def test_with_one_of_a_pair_of_keys_the_picker_stays_on_its_provider(
    store: FakeStore, client: TestClient
) -> None:
    """Saving a key comes back to the page: half way through Porkbun's
    pair it opens on Porkbun still, the other key's row at hand."""
    store.values |= {"PORKBUN_API_KEY": "pk1_" + "a" * 20}
    step = _step(deploy_card(client), "domain")
    assert step.get("data-status") == "optional"
    assert _picker_on(step, "dns") == "porkbun"


def test_without_an_agent_the_steps_after_it_wait(
    redis: FakeRedis, store: FakeStore, client: TestClient
) -> None:
    del redis.strings[agent.HEARTBEAT]
    store.values["DIGITALOCEAN_TOKEN"] = TOKEN
    card = deploy_card(client)
    assert _steps(card) == [
        ("agent", "current"),
        ("domain", "optional"),
        ("server", "todo"),
    ]
    none(card, "[data-provision]")


def test_each_step_has_its_terminal_way_folded_under_it(
    redis: FakeRedis, client: TestClient
) -> None:
    """The agent's command, in its note; under each picker, only the picked
    provider's command, with the keys it reads; and, apart, a server of
    your own."""
    beat = redis.strings.pop(agent.HEARTBEAT)  # no agent: its step is open
    started = _step(deploy_card(client), "agent")
    assert text(started).count("aegis deploy-agent") == 1  # its note's, once
    redis.strings[agent.HEARTBEAT] = beat
    card = deploy_card(client)
    assert _steps(card)[1:] == [("domain", "optional"), ("server", "current")]
    for step, model, providers in (
        ("domain", "dns", hosting.DNS),
        ("server", "cloud", hosting.PROVISIONABLE),
    ):
        box = _by_hand(_step(card, step), model)
        for p in providers:
            said = text(one(box, f"[x-show=\"{model} === '{p.key}'\"]"))
            assert p.command in said and all(name in said for name in p.secrets)
    # A server of your own: under the new-server form's heading.
    form = one(_step(card, "server"), '[data-provision="digitalocean"]')
    heading = one(form, "[data-provision-heading]")
    own = _by_hand(form, "own", body=False)
    assert own.getprevious() is heading
    assert "aegis deploy-init --host" in text(own) and "aegis deploy" in text(own)


def test_the_server_step_picks_the_cloud_its_keys_and_its_form_follow(
    store: FakeStore, client: TestClient
) -> None:
    """One cloud at a time, as DNS is: it opens on the first whose token is
    set (here both are: Hetzner's the app's, DigitalOcean's the agent's);
    the picked one's keys, then its new-server form."""
    store.values["HCLOUD_TOKEN"] = "hetzner-token-from-the-app"
    card = deploy_card(client)
    server = _step(card, "server")
    one(card, '[data-picker="cloud"]')  # one place to pick it
    assert _picker_offers(server, "cloud") == [p.key for p in hosting.PROVISIONABLE]
    assert _picker_on(server, "cloud") == "hetzner"
    for p in hosting.PROVISIONABLE:
        cloud = one(server, f'[data-for="{p.key}"]')
        assert cloud.get("x-show") == f"cloud === '{p.key}'"
        one(cloud, f'[data-cloud="{p.key}"] [data-key="{p.token}"]')
        shown = one(cloud, "[data-provision]")
        assert shown.get("data-provision") == p.key
        # Loaded only once its cloud is picked and it shows, not on opening
        # the page for every cloud at once.
        assert shown.get("hx-trigger") == "intersect once"


def test_a_cloud_without_its_token_says_so_on_the_server_step(
    client: TestClient,
) -> None:
    """The agent holds DigitalOcean's only: Hetzner's form would fail, so
    its key is asked for in its place."""
    server = _step(deploy_card(client), "server")
    hetzner = one(server, '[data-for="hetzner"]')
    none(hetzner, "[data-provision]")
    assert "not set" in text(one(hetzner, '[data-key="HCLOUD_TOKEN"]'))


def test_a_new_server_on_each_provider_the_agent_has_a_token_for(
    client: TestClient,
) -> None:
    """Each loads its form from the provider's catalog (``CATALOG_URL``)."""
    card = deploy_card(client)
    (form,) = select(card, "[data-provision]")
    assert form.get("data-provision") == "digitalocean"
    assert form.get("data-write") is not None
    assert (form.get("hx-get"), form.get("hx-trigger")) == (
        CATALOG_URL,
        "intersect once",
    )
    none(card, '[data-ask="deploy"]')  # nothing to redeploy yet


def test_the_cloud_picker_wears_its_providers_logos(
    redis: FakeRedis, client: TestClient
) -> None:
    """So it is plain which account the server is bought on: the logos are
    the pickers', each offered provider and the one picked."""
    server = _step(deploy_card(client), "server")
    for p in hosting.PROVISIONABLE:
        item = one(server, f'[data-picker="cloud"] [data-value="{p.key}"]')
        assert one(item, "img").get("src") == hosting.mark(p.domain)
        # The mark follows a pick, not just the one the page opened on.
        assert f"cloud === '{p.key}'" in item.get("x-bind:aria-current")


def test_a_provider_is_offered_when_only_the_app_has_its_token(
    redis: FakeRedis, store: FakeStore, client: TestClient
) -> None:
    _agent_holds(redis)
    store.values["HCLOUD_TOKEN"] = "hetzner-token-from-the-app"
    card = deploy_card(client)
    (form,) = select(card, "[data-provision]")
    assert form.get("data-provision") == "hetzner"
    assert _picker_on(card, "cloud") == "hetzner"
    held = one(card, '[data-cloud="hetzner"] [data-key="HCLOUD_TOKEN"]')
    assert "not set" not in text(held)


def test_with_no_token_anywhere_it_says_where_to_set_it(
    redis: FakeRedis, client: TestClient
) -> None:
    """Each provider's token, set from here (the Secrets dialog, which comes
    back) where the app keeps secrets, else named for .env."""
    _agent_holds(redis)
    card = deploy_card(client)
    none(card, "[data-provision]")
    for p in hosting.PROVISIONABLE:
        missing = one(card, f'[data-cloud="{p.key}"] [data-key="{p.token}"]')
        assert "not set" in text(missing)
        _sets_here(missing, p.token, NEW)


def test_a_key_set_in_env_is_changed_there_not_replaced_here(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Secrets page's own rule: a saved value never beats .env."""
    if not secrets.writable():
        pytest.skip("no secrets store to replace into")
    monkeypatch.setitem(settings.__dict__, "HCLOUD_TOKEN", "hetzner-token-in-env")
    row = one(deploy_card(client), '[data-cloud="hetzner"] [data-key="HCLOUD_TOKEN"]')
    assert "Change it in .env" in text(row)
    none(row, "button[hx-get]")


def test_settings_has_every_key_deploying_uses_this_projects_first(
    store: FakeStore, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each set (or replaced) from here, back to Settings, beside where the
    provider makes them and what one needs; the providers this project
    deploys with first; and what its deploy record says."""
    store.values["DIGITALOCEAN_TOKEN"] = "dop_v1_held-by-the-app"
    record = READY | {"dns_provider": "porkbun"}
    deployed(
        monkeypatch, {"server": BOX, "provision": record, "domain": "app.example.com"}
    )
    page = page_html(client, SETTINGS)
    order = [p.get("data-provider") for p in select(page, "[data-provider]")]
    assert order[:2] == ["digitalocean", "porkbun"]
    assert set(order) == {p.key for p in (*hosting.PROVISIONABLE, *hosting.DNS)}
    ocean = one(page, '[data-provider="digitalocean"]')
    one(ocean, "[data-used]")
    none(one(page, '[data-provider="hetzner"]'), "[data-used]")
    token = one(ocean, '[data-key="DIGITALOCEAN_TOKEN"]')
    _sets_here(token, "DIGITALOCEAN_TOKEN", SETTINGS)
    made = hosting.BY_KEY["digitalocean"].tokens
    assert one(ocean, "a[data-tokens]").get("href") == made
    assert "billing:read" in [text(s) for s in select(ocean, "[data-scope]")]
    said = text(one(page, "[data-deploy-settings]"))
    for shown in ("app.example.com", "root@203.0.113.7:/opt/my-app"):
        assert shown in said


def test_settings_read_the_dns_provider_a_name_was_made_at(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A record whose name was made (``dns``) is that provider's, an older
    one's Cloudflare, as the CLI reads it."""
    record = READY | {"dns": {"name": "app.example.com"}}
    deployed(monkeypatch, {"server": BOX, "provision": record})
    page = page_html(client, SETTINGS)
    one(page, '[data-provider="cloudflare"] [data-used]')
    assert "Cloudflare" in text(one(page, "[data-deploy-settings]"))


@pytest.mark.usefixtures("server")
def test_a_token_the_agent_holds_can_still_be_set_here(client: TestClient) -> None:
    """Where the agent runs, and the app's own (which wins) set beside it."""
    page = page_html(client, SETTINGS)
    token = one(page, '[data-provider="digitalocean"] [data-key="DIGITALOCEAN_TOKEN"]')
    assert "where the deploy agent runs" in text(token)
    _sets_here(token, "DIGITALOCEAN_TOKEN", SETTINGS)
