"""The Overseer Settings page: every ``Configurable`` setting, grouped by
what reads it, with its value, where it comes from and its default. With a
writable store (the secrets component) one not set in ``.env`` is saved
here, through the Secrets page's own dialog, and applies on restart."""

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.components.web_frontend import overseer_settings
from app.core import saved_settings, secrets
from app.services.system.models import ComponentStatus
from tests._secret_settings import FakeStore, settings_at_default, use_store
from tests.web.dom import location, one, row_text, select, text, triggers
from tests.web.overseer import page_html, sign_in, status_with

NAME = "MEMORY_THRESHOLD_PERCENT"
PARTIALS = "/partials/overseer/secrets"


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> FakeStore:
    settings_at_default(monkeypatch)
    return use_store(monkeypatch)


@pytest.fixture
def client(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch, store: FakeStore
) -> TestClient:
    """Signed in, with a store to save a setting in."""
    kept = ComponentStatus(name="secrets", message="")  # its page, where it has one
    sign_in(app, monkeypatch, status_with(kept))
    return TestClient(app)


def _page(client: TestClient) -> str:
    return page_html(client, "/overseer/settings")


def _row(html: str, name: str = NAME) -> str:
    return row_text(html, "#settings tbody tr", name)


def test_the_sidebar_links_to_it(client: TestClient) -> None:
    link = one(_page(client), '#overseer-sidebar a[href="/overseer/settings"]')
    assert link.get("aria-current") == "page"


def test_settings_stay_off_the_secrets_page(client: TestClient) -> None:
    assert NAME not in text(one(page_html(client, "/overseer/secrets"), "#secrets"))


def test_saving_one_says_it_applies_on_restart(
    client: TestClient, store: FakeStore
) -> None:
    one(_page(client), f'#settings button[hx-get="{PARTIALS}/{NAME}"]')
    response = client.post(f"{PARTIALS}/{NAME}", data={"value": "75"})
    assert store.values[NAME] == "75.0"  # one spelling: the float's
    assert location(response) == "/overseer/settings"
    assert "restart" in str(triggers(response)).lower()


def test_a_value_that_does_not_fit_is_refused(
    client: TestClient, store: FakeStore
) -> None:
    response = client.post(f"{PARTIALS}/{NAME}", data={"value": "lots"})
    assert response.status_code == 422 and NAME not in store.values


def test_one_set_in_env_is_changed_there(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(saved_settings, "IN_ENV", frozenset({NAME}))
    html = _page(client)
    assert not select(html, f'#settings button[hx-get="{PARTIALS}/{NAME}"]')
    assert "change it in .env" in _row(html).lower()


def test_without_a_store_it_says_values_come_from_env(
    client: TestClient,
) -> None:
    secrets.set_store(None)
    html = _page(client)
    assert not select(html, f'#settings button[hx-get^="{PARTIALS}/"]')
    assert ".env" in text(one(html, "#settings-backend"))


def test_a_setting_with_choices_is_picked_from_a_list(
    client: TestClient,
) -> None:
    """A closed set of values (a bool here) is a select, not a text field,
    with the value in effect already chosen."""
    html = client.get(f"{PARTIALS}/TRAFFIC_MONITOR_ENABLED").text
    picker = one(html, 'select[name="value"]')
    assert [o.get("value") for o in picker.findall(".//option")] == ["True", "False"]
    assert one(html, "option[selected]").get("value") == "True"


def test_a_row_is_its_name_and_what_then_its_value_and_where(
    client: TestClient,
) -> None:
    """Three columns, so nothing is pushed out of the card: the name with
    what it is beneath, the value with where it comes from beneath, and
    the row's Change. No column of dashes."""
    html = _page(client)
    assert "Health" in [text(h) for h in select(html, "#settings [data-owner]")]
    table = next(t for t in select(html, "#settings table") if NAME in text(t))
    headings = [text(th) for th in select(table, "thead th")]
    assert headings == ["Name", "Value", "Actions"]
    row = next(r for r in select(table, "tbody tr") if NAME in text(r))
    assert text(one(row, "[data-name]")) == NAME
    assert text(one(row, "[data-what]"))  # what it is, under the name
    assert "90.0" in text(row)
    assert text(one(row, "[data-source]")) == "Default"
    one(row, f'button[hx-get="{PARTIALS}/{NAME}"]')


def test_a_page_of_one_section_has_no_sub_menu(
    client: TestClient,
) -> None:
    """A sub-menu holding a lone "Overview" is a column of nothing: the page
    goes without, and heads its content with its own name."""
    html = _page(client)
    assert not select(html, "#overseer-subnav")
    assert text(one(html, "#overseer-main h1")) == "Settings"


def test_a_page_has_its_own_settings_too(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch, client: TestClient
) -> None:
    """A page whose code reads a settings group has a Settings section with
    just that group, the same rows and Change; Overseer > Settings keeps
    every group."""
    # The Server page: every stack has it, and its traffic settings.
    server = ComponentStatus(name="backend", message="ok", metadata={})
    sign_in(app, monkeypatch, status_with(server))
    page = page_html(client, "/overseer/components/backend")
    links = [text(a) for a in select(page, "#overseer-subnav nav a")]
    assert links[-1] == "Settings"
    html = page_html(client, "/overseer/components/backend", "settings")
    owners = [text(h) for h in select(html, "#settings [data-owner]")]
    assert owners == ["Server"]
    assert "Health" in [
        text(h) for h in select(_page(client), "#settings [data-owner]")
    ]


def test_a_page_of_its_own_is_not_needed_for_its_settings(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch, client: TestClient
) -> None:
    """A service with settings but no page of its own (a plugin's, say) still
    gets them on its page: its status as the Overview, then Settings."""
    widgets = ComponentStatus(name="widgets", message="ok", metadata={})
    sign_in(app, monkeypatch, status_with(services=[widgets]))
    monkeypatch.setattr(overseer_settings, "owns", lambda key: key == "service_widgets")
    page = page_html(client, "/overseer/services/widgets")
    links = [text(a) for a in select(page, "#overseer-subnav nav a")]
    assert links == ["Overview", "Settings"]
    page_html(client, "/overseer/services/widgets", "settings")
