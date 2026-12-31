"""The server a project has: its card and what can be done to it (deploy, back
up, roll back, destroy), what is live there, its stored files and its
history; each action asked of ``aegis deploy-agent`` on the developer's
machine (``overseer_deploy_actions``)."""

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
import pytest

from app.components.deploy import agent
from app.components.deploy.protocol import PROTOCOL, is_kept
from app.components.web_frontend import overseer_deploy_actions as actions
from app.components.web_frontend import overseer_deploy_form as deploy_form
from app.core.config import settings
from app.services.system import hosting
from tests._fake_redis import FakeRedis
from tests._secret_settings import FakeStore
from tests.web import deploy_page
from tests.web.deploy_page import (
    BOX,
    CARD,
    NEW,
    PAGE,
    PORKBUN,
    READY,
    deploy_card,
    deployed,
    keep,
    queued,
    ran_job,
)
from tests.web.dom import (
    none,
    one,
    select,
    text,
    triggers,
)
from tests.web.overseer import (
    page_html,
)

store = deploy_page.store
redis = deploy_page.redis
client = deploy_page.client
server = deploy_page.server


BACKUPS = [
    {"name": "2026-10-15_014324", "size": "172M", "database": True},
    {"name": "2026-10-14_233051", "size": "27M", "database": False},
]


DEPLOYS = [
    {
        "build_id": "1c956eef",
        "started_at": "2026-10-15T03:16:40",
        "deployed_by": "Ada <ada@example.org>",
        "deployed_from": "ada-laptop",
        "health": "passed",
        "backup": "2026-10-15_031418",
        "rolled_back_to": None,
    }
]


GONE = ["sha256/aa/aa/" + "a" * 64, "sha256/bb/bb/" + "b" * 64]


def test_the_overview_is_what_is_deployed_the_steps_their_own_page(
    client: TestClient,
) -> None:
    """Without a server the overview says so and leads to the steps,
    which are their own page (and in the sub-menu)."""
    html = page_html(client, PAGE)
    none(html, "[data-steps]")
    none_yet = one(one(html, CARD), '[data-deploy-state="no-server"]')
    one(none_yet, f'a[href="{NEW}"]')
    one(deploy_card(client), "[data-steps]")


def test_while_a_server_is_being_made_the_overview_points_to_it(
    redis: FakeRedis, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its first deploy is one of its steps: shown on New server, not as a
    server to deploy to, back up or destroy."""
    stopped = READY | {"status": "provisioning"}
    deployed(monkeypatch, {"server": BOX, "provision": stopped})
    ran_job(redis, "provision", {"lines": ["Failed to start services"]}, error="exit 1")
    card = one(page_html(client, PAGE), CARD)
    one(one(card, '[data-deploy-state="creating"]'), f'a[href="{NEW}"]')
    none(card, "[data-deploy-job]")
    none(card, "[data-ask]")


def test_the_steps_page_points_at_the_server_a_project_has(
    client: TestClient, server: None
) -> None:
    card = deploy_card(client)
    assert one(card, '[data-deploy-state="has-server"] a').get("href") == PAGE
    none(card, "[data-provision]")


@pytest.mark.parametrize("page", [PAGE, NEW])
def test_a_deployed_server_points_at_the_dev_overseer_or_ci(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, page: str
) -> None:
    monkeypatch.setattr(settings, "BUILD_ID", "abc1234")
    card = deploy_card(client, page)
    said = text(one(card, '[data-deploy-state="deployed"]'))
    assert "aegis deploy-cd-setup" in said
    none(card, "[data-write]")


def test_the_listening_agent_names_the_checkout_it_deploys_from(
    client: TestClient, server: None
) -> None:
    """Every checkout of a project (a worktree, a copy) runs its own agent:
    the server card says whose deploys are about to run."""
    card = deploy_card(client, PAGE)
    assert "/home/ada/my-app" in text(one(card, '[data-deploy-state="ready"]'))
    one(card, '[data-ask="deploy"]')


def test_a_project_with_a_server_shows_it_and_its_actions(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, server: None
) -> None:
    """No steps once there is a server: the server, what can be done to
    it, rolling back and destroying folded into More."""
    monkeypatch.setattr(
        hosting,
        "deploys_to",
        lambda *_: {
            "name": "DigitalOcean",
            "logo": None,
            "facts": [("IP", "203.0.113.7")],
            "console": None,
            "key": "digitalocean",
        },
    )
    html = page_html(client, PAGE)
    card = one(html, CARD)
    assert "Your server" in text(one(card, "h2"))
    assert "203.0.113.7" in text(card)
    none(card, "[data-step]")
    for verb in ("deploy", "backup", *(["restore-drill"] if actions.DRILLS else [])):
        assert one(card, f'[data-ask="{verb}"]').get("data-write") is not None
    # The backups a rollback picks from load on their own (no list to
    # ask), once More opens.
    rollback = one(card, "details [data-rollback]")
    assert rollback.get("hx-get") == deploy_form.ROLLBACK
    assert rollback.get("hx-trigger").startswith("toggle once")
    none(card, '[data-ask="backups"]')
    none(card, "[data-provision]")  # it has its server
    destroy = one(card, 'details [data-destroy] [data-ask="destroy"]')
    assert destroy.get("data-write") is not None
    none(html, "#card-destroy")


@pytest.mark.usefixtures("server")
def test_the_row_is_a_deploy_menu_back_up_and_more(client: TestClient) -> None:
    """Five buttons were clutter: both deploys sit behind one
    Deploy menu, each saying what it costs; a restore rehearsal is rare,
    so it is in More with rolling back and destroying."""
    row = one(deploy_card(client, PAGE), "[data-idle]")
    menus = select(row, ":scope > details[data-dropdown]")
    assert [text(one(m, "summary")) for m in menus] == ["Deploy", "More"]
    deploys = menus[0]
    assert [b.get("data-ask") for b in select(deploys, "[data-ask]")] == [
        "deploy",
        "deploy-rolling",
    ]
    assert all(text(one(b, "[data-hint]")) for b in select(deploys, "[data-ask]"))
    assert [b.get("data-ask") for b in select(row, ":scope > [data-ask]")] == ["backup"]
    if actions.DRILLS:
        one(menus[1], '[data-ask="restore-drill"]')


@pytest.mark.usefixtures("server")
def test_a_deploy_can_keep_the_site_up(redis: FakeRedis, client: TestClient) -> None:
    """Beside Deploy, a deploy without downtime: the
    webserver is swapped for a healthy new one, so nobody is signed out."""
    card = deploy_card(client, PAGE)
    rolling = one(card, '[data-ask="deploy-rolling"]')
    assert rolling.get("hx-post") == f"{actions.PARTIALS}/deploy-rolling"
    client.post(f"{actions.PARTIALS}/deploy-rolling")
    assert queued(redis)[-1]["action"] == "deploy-rolling"
    assert PROTOCOL["actions"]["deploy-rolling"]["command"] == ["deploy", "--rolling"]


def test_every_action_the_card_asks_is_titled() -> None:
    """``TITLES`` is the card's actions: the protocol's that are not kept."""
    asked = {a for a in PROTOCOL["actions"] if not is_kept(a)}
    assert set(actions.TITLES) == asked


@pytest.mark.parametrize("action", ["catalog", "footprint", "history", "rm"])
@pytest.mark.usefixtures("server")
def test_only_what_the_card_asks_may_be_posted(
    redis: FakeRedis, client: TestClient, action: str
) -> None:
    """What the page reads through the agent is asked by its panels, and
    nothing else is an action."""
    assert client.post(f"{actions.PARTIALS}/{action}").status_code == 404
    assert queued(redis) == []


@pytest.mark.usefixtures("server")
def test_while_a_job_runs_the_card_asks_for_nothing_else(
    redis: FakeRedis, client: TestClient
) -> None:
    """Its every control sits under the lock (``data-locks``: what is idle
    hidden while the streamed job says it runs, back when it ends), and a
    request sent anyway is refused: the agent would only run it after."""
    keep(redis, "backups", {"backups": BACKUPS})
    ran_job(redis, "deploy", {"lines": []}, running=True)
    page = page_html(client, PAGE)
    lock = one(page, "[data-locks]")
    one(lock, '[data-deploy-job="deploy"][data-status="running"]')
    idle = select(lock, "[data-idle]")
    writes = sum(len(select(i, "[data-write]")) for i in idle)
    assert writes == len(select(page, "[data-write]")) > 2
    none(lock, "[data-idle] [data-deploy-job]")  # the job stays in sight
    client.post(f"{actions.PARTIALS}/backup")
    client.post(f"{actions.PARTIALS}/rollback", data={"backup": BACKUPS[0]["name"]})
    assert queued(redis) == []


def test_the_server_card_says_what_is_live_there(
    redis: FakeRedis, client: TestClient, server: None
) -> None:
    """The server's newest deploy (its own history, read by the agent):
    the build, when it went live, who deployed it, and its health; asked
    for as the card loads, waiting until the agent has looked."""
    card = one(page_html(client, PAGE), CARD)
    assert one(card, "[data-live]").get("hx-get") == deploy_form.LIVE
    one(client.get(deploy_form.LIVE).text, "[data-live] [data-waiting]")
    keep(redis, "history", {"deploys": DEPLOYS})
    live = one(client.get(deploy_form.LIVE).text, "[data-live]")
    said = text(live)
    assert "1c956eef" in said and "Ada <ada@example.org>" in said
    assert "passed" in said and "Went live" in said


def test_the_server_card_says_which_stored_files_the_server_lacks(
    redis: FakeRedis, client: TestClient, server: None
) -> None:
    """Rows on the server naming files it does not have (its database
    copied without its store): counted as the card loads,
    and brought from this machine's store with one press."""
    card = one(page_html(client, PAGE), CARD)
    assert one(card, "[data-storage]").get("hx-get") == deploy_form.STORAGE
    one(client.get(deploy_form.STORAGE).text, "[data-storage] [data-waiting]")
    keep(redis, "storage", {"missing": GONE})
    part = one(client.get(deploy_form.STORAGE).text, "[data-storage]")
    assert "2 stored files" in text(part)
    bring = one(part, '[data-ask="upload-storage"]')
    assert bring.get("hx-post") == f"{actions.PARTIALS}/upload-storage"
    client.post(f"{actions.PARTIALS}/upload-storage")
    asked = [r["action"] for r in queued(redis)]
    assert asked == ["storage", "upload-storage"]  # the check, then the press


@pytest.mark.usefixtures("server")
def test_with_every_stored_file_there_nothing_is_offered(
    redis: FakeRedis, client: TestClient
) -> None:
    keep(redis, "storage", {"missing": []})
    part = one(client.get(deploy_form.STORAGE).text, "[data-storage]")
    assert "Every stored file" in text(part)
    none(part, '[data-ask="upload-storage"]')


def test_what_the_agent_read_says_when_and_a_refresh_asks_again(
    redis: FakeRedis, client: TestClient, server: None
) -> None:
    """Kept a day: the part shows it at once, when it was read, and a
    refresh that forgets it and asks the server again."""
    an_hour_ago = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    keep(redis, "storage", {"missing": [], "checked_at": an_hour_ago})
    part = one(client.get(deploy_form.STORAGE).text, "[data-storage]")
    assert text(one(part, "[data-checked]")) == "Checked 1 hour ago"
    refresh = one(part, "[data-checked] [data-refresh]")
    assert refresh.get("hx-get") == f"{deploy_form.STORAGE}?refresh=1"
    assert queued(redis) == []  # nothing asked while it is kept
    asked = one(client.get(refresh.get("hx-get")).text, "[data-storage]")
    one(asked, "[data-waiting]")
    assert [r["action"] for r in queued(redis)] == ["storage"]


@pytest.mark.usefixtures("server")
def test_a_refresh_with_no_agent_keeps_what_it_was_told(
    redis: FakeRedis, client: TestClient
) -> None:
    """The kept answer is the page's only one while nothing can ask again:
    a refresh then says why, and forgets nothing."""
    keep(redis, "storage", {"missing": []})
    del redis.strings[agent.HEARTBEAT]
    refused = one(client.get(f"{deploy_form.STORAGE}?refresh=1").text, "[data-storage]")
    assert "No deploy agent is listening" in text(one(refused, "[data-error]"))
    part = one(client.get(deploy_form.STORAGE).text, "[data-storage]")
    one(part, "[data-checked]")


@pytest.mark.usefixtures("server")
def test_while_the_backups_are_looked_up_the_panel_waits(
    redis: FakeRedis, client: TestClient
) -> None:
    panel = one(client.get(deploy_form.ROLLBACK).text, "[data-rollback]")
    one(panel, "[data-waiting]")
    (request,) = queued(redis)
    assert (request["action"], request["args"]) == ("backups", {})


@pytest.mark.usefixtures("server")
def test_a_server_without_backups_says_so(redis: FakeRedis, client: TestClient) -> None:
    keep(redis, "backups", {"backups": []})
    panel = one(client.get(deploy_form.ROLLBACK).text, "[data-rollback]")
    none(panel, '[data-ask="rollback"]')
    assert "Back up now" in text(panel)


def test_a_rollback_is_picked_from_the_servers_backups(
    redis: FakeRedis, client: TestClient, server: None
) -> None:
    """Only backups the server has, newest first, each saying whether it
    holds the database: nothing to type."""
    keep(redis, "backups", {"backups": BACKUPS})
    form = one(client.get(deploy_form.ROLLBACK).text, '[data-ask="rollback"]')
    picked = one(form, "select[name=backup]")
    options = select(picked, "option")
    assert [o.get("value") for o in options] == [b["name"] for b in BACKUPS]
    assert "no database" in text(options[1]) and "no database" not in text(options[0])
    none(form, "input[name=backup]")


@pytest.mark.parametrize("backup", ["2020-01-01_000000", ""])
@pytest.mark.usefixtures("server")
def test_a_rollback_to_a_backup_the_server_has_not_is_refused(
    redis: FakeRedis, client: TestClient, backup: str
) -> None:
    """Asked by hand or from a stale page, a name not in the list never
    reaches the agent; one in it does."""
    keep(redis, "backups", {"backups": BACKUPS})
    client.post(f"{actions.PARTIALS}/rollback", data={"backup": backup})
    assert queued(redis) == []
    client.post(f"{actions.PARTIALS}/rollback", data={"backup": BACKUPS[1]["name"]})
    (request,) = queued(redis)
    assert request["args"] == {"backup": BACKUPS[1]["name"]}


@pytest.mark.usefixtures("server")
def test_destroy_needs_the_server_name_typed(
    redis: FakeRedis, client: TestClient
) -> None:
    url = f"{actions.PARTIALS}/destroy"
    response = client.post(url, data={"confirm": "other-app"})
    assert triggers(response)["toast"]["tone"] == "error"
    assert not queued(redis)
    client.post(url, data={"confirm": "my-app"})
    (request,) = queued(redis)
    assert request["args"] == {"confirm": "my-app"}


@pytest.mark.parametrize(
    ("keys", "dns"),
    [
        (PORKBUN, {"provider": "porkbun", "zone_id": "example.com"}),
        # Before a record named its provider it was Cloudflare's: the CLI
        # reads it so too.
        (
            {"CLOUDFLARE_API_TOKEN": "cf-token-from-the-app-0000"},
            {"zone_id": "zone1", "record_id": "rec1"},
        ),
    ],
    ids=["porkbun", "cloudflare, unnamed"],
)
def test_a_destroy_carries_the_keys_its_record_was_made_with(
    redis: FakeRedis,
    store: FakeStore,
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    keys: dict[str, str],
    dns: dict[str, str],
) -> None:
    store.values |= keys
    deployed(monkeypatch, {"server": BOX, "provision": READY | {"dns": dns}})
    client.post(f"{actions.PARTIALS}/destroy", data={"confirm": "my-app"})
    (request,) = queued(redis)
    assert request["dns_keys"] == keys


@pytest.mark.usefixtures("server")
def test_on_this_machine_the_history_is_the_servers(
    redis: FakeRedis, client: TestClient
) -> None:
    """The protocol's ``history``: asked of the agent, waiting meanwhile."""
    section = one(page_html(client, f"{PAGE}/history"), "[data-history]")
    assert section.get("hx-get") == deploy_form.HISTORY
    one(client.get(deploy_form.HISTORY).text, "[data-history] [data-waiting]")
    (request,) = queued(redis)
    assert request["action"] == "history"

    drill = {
        "kind": "restore-drill",
        "outcome": "ok",
        "summary": "Restored 20261017_020000: 3 checks passed",
        "finished_at": "2026-10-17T02:40:00",
        "actor": "Ada",
        "origin": "ada-laptop",
    }
    keep(redis, "history", {"deploys": DEPLOYS, "events": [drill]})
    html = client.get(deploy_form.HISTORY).text
    (row,) = select(html, "#deployments-history tbody tr")
    assert "1c956eef" in text(row) and "Ada" in text(row) and "passed" in text(row)
    (done,) = select(html, "#deployments-events tbody tr")
    cells = [text(td) for td in select(done, "td")]
    assert cells[0] == "Restore drill"
    assert cells[4:] == ["Done", "Restored 20261017_020000: 3 checks passed"]
