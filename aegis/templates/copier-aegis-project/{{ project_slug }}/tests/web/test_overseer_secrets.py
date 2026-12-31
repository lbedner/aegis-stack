"""The Overseer Secrets page: every credential the app declares, where it
is set and its last four characters, never the value; for one that is
missing, the ``.env`` line to add. Read-only until a writable store is
installed (the secrets component)."""

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.components.web_frontend import overseer_secrets
from app.core import secrets
from app.core.config import settings
from app.core.secrets import Secret
from app.services.system.models import ComponentStatus
from tests._secret_settings import FakeStore, use_store
from tests.web.dom import location, none, one, row_text, select, text
from tests.web.overseer import page_html, sign_in, status_with

KEY = "sk-test-0123456789wxyz"
# The component's health entry: with the component installed its page under
# Components is where the Secrets page lives.
SECRETS_ENTRY = ComponentStatus(name="secrets", message="")
DECLARED = (
    Secret("OPENAI_API_KEY", owner="AI"),
    Secret("ANTHROPIC_API_KEY", owner="AI"),
    Secret("RESEND_FROM_EMAIL", owner="Email", label="From address", secret=False),
)


PARTIALS = "/partials/overseer/secrets"


def _declare(monkeypatch: pytest.MonkeyPatch, *found: Secret) -> None:
    monkeypatch.setattr(secrets, "declared", lambda: found)


@pytest.fixture
def client(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """Signed in, ``DECLARED`` the app's keys: OpenAI's and the from address
    set in ``.env``, Anthropic's nowhere."""
    sign_in(app, monkeypatch, status_with(SECRETS_ENTRY))
    _declare(monkeypatch, *DECLARED)
    monkeypatch.setitem(settings.__dict__, "OPENAI_API_KEY", KEY)
    monkeypatch.setitem(settings.__dict__, "ANTHROPIC_API_KEY", None)
    monkeypatch.setitem(settings.__dict__, "RESEND_FROM_EMAIL", "hi@example.com")
    return TestClient(app)


@pytest.fixture
def store(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> FakeStore:
    """A store to set them in."""
    return use_store(monkeypatch)


@pytest.fixture
def page(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> str:
    """The page with no store to write to."""
    monkeypatch.setattr(secrets, "_store", None)
    monkeypatch.setattr(secrets, "_discovered", True)
    return page_html(client, "/overseer/secrets")


def _row(html: str, name: str) -> str:
    return row_text(html, "#secrets tbody tr", name)


def test_the_sidebar_links_to_it(page: str) -> None:
    link = one(page, f'#overseer-sidebar a[href="{overseer_secrets.url()}"]')
    assert link.get("aria-current") == "page"


def test_with_the_component_secrets_live_on_its_page(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One home: the component's page under Components, not a second
    top-level page beside it. The old address forwards there."""
    monkeypatch.setattr(overseer_secrets, "has_component", lambda: True)
    moved = client.get("/overseer/secrets", follow_redirects=False)
    assert moved.status_code == 303
    assert moved.headers["location"] == "/overseer/components/secrets"
    html = page_html(client, "/overseer/components/secrets")
    one(html, "#secrets")
    none(html, '#overseer-sidebar a[href="/overseer/secrets"]')


def test_without_the_component_the_page_stays_at_the_top(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(overseer_secrets, "has_component", lambda: False)
    html = page_html(client, "/overseer/secrets")
    one(html, '#overseer-sidebar a[href="/overseer/secrets"]')


def test_secrets_are_grouped_by_who_reads_them(page: str) -> None:
    groups = [text(h) for h in select(page, "#secrets [data-owner]")]
    assert groups == ["AI", "Email"]


def test_a_set_secret_shows_its_source_and_last_four_never_the_value(
    page: str,
) -> None:
    row = _row(page, "OPENAI_API_KEY")
    assert ".env" in row and "wxyz" in row
    assert KEY not in page
    # Provider config is no secret: whole.
    assert "hi@example.com" in _row(page, "RESEND_FROM_EMAIL")


def test_a_missing_secret_says_what_to_add(page: str) -> None:
    row = _row(page, "ANTHROPIC_API_KEY")
    assert "Not used" in row and "ANTHROPIC_API_KEY=" in row


def test_without_a_store_it_says_how_values_change_and_how_to_get_one(
    page: str,
) -> None:
    """Read-only on the env backend: a restart is what changes a value."""
    backend = one(page, "#secrets-backend")
    assert "restart" in text(backend).lower()
    line = text(one(backend, "[data-add-store]"))
    assert line == "Add the secrets component to set them here instead."


@pytest.mark.parametrize(
    ("secret", "says", "settable"),
    [
        (Secret("OPENAI_API_KEY", owner="AI"), "change it in .env", False),
        (Secret("ANTHROPIC_API_KEY", owner="AI", needed=True), "missing", True),
        (Secret("ANTHROPIC_API_KEY", owner="AI"), "not used", True),
        # Read once, through settings, at the start.
        (
            Secret("ANTHROPIC_API_KEY", owner="App", live=False),
            "set it in .env",
            False,
        ),
    ],
    ids=["in .env", "needed", "optional", "not live"],
)
@pytest.mark.usefixtures("store")
def test_a_row_says_where_a_secret_stands_and_whether_it_is_set_here(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    secret: Secret,
    says: str,
    settable: bool,
) -> None:
    _declare(monkeypatch, secret)
    html = page_html(client, "/overseer/secrets")
    assert says in _row(html, secret.name).lower()
    setters = select(html, f'#secrets button[hx-get="{PARTIALS}/{secret.name}"]')
    # Each one marked as a write (``operator_refusal``).
    assert [s.get("data-write") is not None for s in setters] == [True] * settable


def test_the_dialog_never_shows_the_value(
    client: TestClient,
    store: FakeStore,
) -> None:
    store.values["ANTHROPIC_API_KEY"] = "sk-ant-stored-0000wxyz"
    html = client.get(f"{PARTIALS}/ANTHROPIC_API_KEY").text
    field = one(html, 'input[name="value"]')
    assert field.get("type") == "password" and not field.get("value")
    assert "sk-ant-stored" not in html


def test_saving_stores_it_and_echoes_nothing(
    client: TestClient,
    store: FakeStore,
) -> None:
    response = client.post(
        f"{PARTIALS}/ANTHROPIC_API_KEY", data={"value": "sk-ant-new-0000abcd"}
    )
    assert response.status_code == 200
    assert store.values["ANTHROPIC_API_KEY"] == "sk-ant-new-0000abcd"
    assert "sk-ant-new" not in response.text + str(response.headers)


@pytest.mark.usefixtures("store")
def test_a_dialog_opened_elsewhere_returns_there(
    client: TestClient,
) -> None:
    """Deployments' domain step opens a key's dialog and is where saving
    lands; somewhere off the site, never."""
    back = "/overseer/deployments/new"
    html = client.get(overseer_secrets.set_url("ANTHROPIC_API_KEY", back)).text
    assert one(html, 'input[name="next"]').get("value") == back
    for asked, lands in (
        (back, back),
        ("https://evil.example", overseer_secrets.url()),
    ):
        data = {"value": "sk-ant-new-0000abcd", "next": asked}
        response = client.post(f"{PARTIALS}/ANTHROPIC_API_KEY", data=data)
        assert location(response) == lands


def test_remove_clears_a_stored_value(client: TestClient, store: FakeStore) -> None:
    store.values["ANTHROPIC_API_KEY"] = "sk-ant-stored-0000wxyz"
    assert client.post(f"{PARTIALS}/ANTHROPIC_API_KEY/remove").status_code == 200
    assert "ANTHROPIC_API_KEY" not in store.values


@pytest.mark.usefixtures("store")
def test_a_refused_write_says_why(client: TestClient) -> None:
    response = client.post(
        f"{PARTIALS}/OPENAI_API_KEY", data={"value": "sk-other-000000"}
    )
    assert response.status_code == 422 and ".env" in response.text


def test_a_read_only_backend_names_where_to_change_it(
    client: TestClient, store: FakeStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store, "name", "vault")
    monkeypatch.setattr(store, "writable", False)
    html = page_html(client, "/overseer/secrets")
    assert not select(html, f'#secrets button[hx-get^="{PARTIALS}/"]')
    assert "vault" in text(one(html, "#secrets-backend")).lower()


async def _accepts(value: str) -> None:
    return None


async def _refuses(value: str) -> None:
    raise secrets.SecretRejectedError("api.example.com refused it (401).")


def _checked(monkeypatch: pytest.MonkeyPatch, verify: object) -> None:
    _declare(
        monkeypatch,
        Secret("OPENAI_API_KEY", owner="AI", needed=True, verify=verify),
        Secret("ANTHROPIC_API_KEY", owner="AI", needed=True, verify=verify),
        Secret("RESEND_FROM_EMAIL", owner="Email", secret=False),
    )


@pytest.mark.usefixtures("store")
def test_the_summary_counts_what_is_needed_and_set(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _checked(monkeypatch, _accepts)
    html = page_html(client, "/overseer/secrets")
    assert "1 of 2 needed" in text(one(html, "#secrets-summary"))


@pytest.mark.usefixtures("store")
def test_a_key_with_a_check_offers_test_wherever_it_is_set(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _checked(monkeypatch, _accepts)
    html = page_html(client, "/overseer/secrets")
    one(html, f'#secrets button[hx-post="{PARTIALS}/OPENAI_API_KEY/test"]')
    none(html, f'#secrets button[hx-post="{PARTIALS}/ANTHROPIC_API_KEY/test"]')
    response = client.post(f"{PARTIALS}/OPENAI_API_KEY/test")
    assert response.status_code == 200
    assert "works" in response.headers["HX-Trigger"]
    assert KEY not in str(response.headers)


def test_a_key_the_provider_refuses_is_not_saved(
    client: TestClient, store: FakeStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    _checked(monkeypatch, _refuses)
    response = client.post(
        f"{PARTIALS}/ANTHROPIC_API_KEY", data={"value": "sk-ant-typo-000000"}
    )
    assert response.status_code == 422 and "refused" in response.text
    assert store.values == {}


@pytest.mark.usefixtures("store")
def test_a_saved_key_says_it_was_verified(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _checked(monkeypatch, _accepts)
    response = client.post(
        f"{PARTIALS}/ANTHROPIC_API_KEY", data={"value": "sk-ant-good-000000"}
    )
    assert "verified" in response.headers["HX-Trigger"]


async def _domains() -> list[tuple[str, str]]:
    return [("hello@mail.example.com", "mail.example.com (verified in Resend)")]


@pytest.mark.usefixtures("store")
def test_a_field_with_choices_offers_them_and_still_takes_typing(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(settings.__dict__, "RESEND_FROM_EMAIL", None)
    _declare(
        monkeypatch,
        Secret("RESEND_FROM_EMAIL", owner="Email", secret=False, choices=_domains),
    )
    html = client.get(f"{PARTIALS}/RESEND_FROM_EMAIL").text
    field = one(html, 'input[name="value"]')
    options = select(html, f"datalist#{field.get('list')} option")
    assert [o.get("value") for o in options] == ["hello@mail.example.com"]
    assert "verified in Resend" in (options[0].get("label") or "")
