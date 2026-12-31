"""The sign-in form says why it refused, as far as it safely can."""

from typing import Any

from fastapi import HTTPException
from fastapi.testclient import TestClient
import pytest
from starlette.requests import Request

from app.components.backend.security.rate_limit import login_limiter
from app.components.web_frontend.routes import pages
from app.core.config import settings
from tests.web.dom import one


@pytest.fixture(autouse=True)
def _fresh_login_limit() -> None:
    """The sign-in limiter counts per client address, and every test here
    signs in from the same one: start each test with a clean count."""
    login_limiter.reset()


WORKER = "/overseer/components/worker"


def _answers(
    monkeypatch: pytest.MonkeyPatch, handler: str, status_code: int | None = None
) -> None:
    """The API's own ``handler`` refuses with ``status_code``, or accepts."""

    async def answer(**_: Any) -> None:
        if status_code is not None:
            raise HTTPException(status_code=status_code, detail="refused")

    monkeypatch.setattr(pages, handler, answer)


def _sent_to(client: TestClient, path: str, next_: str = "") -> str:
    """Where posting the form at ``path`` leads."""
    form = {"email": "a@example.com", "password": "whatever-long", "next": next_}
    return client.post(path, data=form, follow_redirects=False).headers["location"]


@pytest.mark.parametrize(
    ("path", "status_code", "next_", "to"),
    [
        # A 403 comes only after a correct password (a disabled account);
        # every other refusal stays one generic message.
        ("/login", 403, "", "/login?error=disabled"),
        ("/login", 401, "", "/login?error=invalid"),
        # One wrong password must not lose where the viewer was going.
        (
            "/overseer/login",
            401,
            WORKER,
            "/overseer/login?error=invalid&next=%2Foverseer%2Fcomponents%2Fworker",
        ),
        # Let in: the page asked for, else Overseer's home; never off the site.
        ("/overseer/login", None, WORKER, WORKER),
        ("/overseer/login", None, "", "/overseer"),
        ("/overseer/login", None, "//evil.example", "/overseer"),
    ],
)
def test_where_signing_in_leads(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    path: str,
    status_code: int | None,
    next_: str,
    to: str,
) -> None:
    _answers(monkeypatch, "api_login", status_code)
    assert _sent_to(client, path, next_) == to


@pytest.mark.parametrize(
    ("open_", "says"), [(True, "Create an account"), (False, "closed")]
)
def test_the_sign_in_page_reads_whether_signups_are_open_as_it_renders(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, open_: bool, says: str
) -> None:
    """``REGISTRATION_ENABLED`` saved in the Overseer applies once the process
    has booted, so the page reads it each time, not at import."""
    monkeypatch.setattr(settings, "REGISTRATION_ENABLED", open_)
    assert says in client.get("/login").text


def test_signing_up_instead_still_goes_where_they_were_headed(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An agent's Allow page, say, asked of someone with no account yet."""
    monkeypatch.setattr(settings, "REGISTRATION_ENABLED", True)

    page = client.get("/login?next=/connect/a1").text

    one(page, "a[href='/register?next=/connect/a1']")


def test_a_refused_sign_up_still_goes_where_they_were_headed(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An email that has an account is told to sign in, not made to start
    over from the agent."""
    _answers(monkeypatch, "api_register", 400)

    refused = _sent_to(client, "/register", "/connect/a1")
    assert refused.startswith("/register?error=exists")

    one(client.get(refused).text, "a[href='/login?next=/connect/a1']")


def _asking(htmx: bool) -> Request:
    headers = [(b"hx-request", b"true")] if htmx else []
    return Request(
        {"type": "http", "method": "GET", "path": "/notes", "headers": headers}
    )


def test_a_page_signed_out_takes_the_whole_page_to_login() -> None:
    """A page that needs a user bounces a signed-out visitor to sign in;
    asked by htmx (a session that ran out mid-page), a plain 401, which
    auth.js renews the session on, or htmx swaps the login page into the
    shell."""
    plain = pages._current_user_or_redirect(_asking(htmx=False), None)
    assert plain is not None and plain.status_code == 303
    assert plain.headers["location"] == "/login?next=/notes"
    swapped = pages._current_user_or_redirect(_asking(htmx=True), None)
    assert swapped is not None and swapped.status_code == 401
    assert "hx-redirect" not in swapped.headers


def test_overseer_sign_in_carries_the_page_asked_for(client: TestClient) -> None:
    """Into its own form, and to creating an account instead."""
    page = client.get(f"/overseer/login?next={WORKER}").text
    assert one(page, "input[name='next']").get("value") == WORKER
    one(page, f"a[href='/register?next={WORKER}']")
