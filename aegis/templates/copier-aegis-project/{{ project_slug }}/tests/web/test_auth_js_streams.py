"""A session that ran out (static/js/auth.js, run in node): renewed once,
however many requests found out together, and signed in again only when it
cannot be.

An EventSource cannot refresh a session: once the 15-minute access token
expires, every reconnect is refused and a live page silently stops
updating. auth.js answers a stream error by probing the session through
the refresh-on-401 wrapper, so the SSE extension's next retry connects.
"""

import json
from pathlib import Path
from typing import Any

import pytest

from tests.web.node import EVENTS, STORAGE, run

AUTH_JS = Path("app/components/web_frontend/static/js/auth.js")
ME = "/api/v1/auth/me"
REFRESH = "/api/v1/auth/refresh"

# A page whose session ran out: ``DO`` happens on it, and what it asked the
# server, where it ended up and what it told itself come back.
PAGE = (
    EVENTS
    + STORAGE
    + """
const page = PAGE_IS;
const calls = [], told = [], components = {};
let signedIn = false;
class CustomEvent { constructor(type) { this.type = type; } }
global.CustomEvent = CustomEvent;
global.window = {
  location: { pathname: page.path, search: page.search, reload: () => told.push('reloaded') },
  dispatchEvent: (event) => told.push(event.type),
};
global.document = {
  addEventListener: on,
  // The page's hidden ``next``: the server has already kept it on the site.
  querySelector: (sel) => (sel === 'input[name=next]' && page.next ? { value: page.next } : null),
};
global.sessionStorage = storage(page.stored);
global.Alpine = { data: (name, make) => { components[name] = make; } };
global.fetch = async (path) => {
  calls.push(path);
  if (path === '/api/v1/auth/refresh') signedIn = page.renews;
  return { ok: signedIn, status: signedIn ? 200 : 401 };
};
const refused = (xhr, elt) => fire('htmx:responseError', { detail: { xhr, elt } });
require(AUTH_JS);
(async () => {
  DO
  await new Promise((r) => setTimeout(r, 0));
  const where = typeof window.location === 'string' ? window.location : 'stayed';
  console.log(JSON.stringify({ where, calls, told }));
})();
"""
)
SIGN_IN = "fire('alpine:init'); components.loginForm().init();"
EXPIRED = "refused({ status: 401 });"


def _page(
    do: str,
    path: str = "/notes",
    search: str = "",
    next_: str = "",
    renews: bool = True,
    stored: dict[str, str] | None = None,
) -> dict[str, Any]:
    page = {
        "path": path,
        "search": search,
        "next": next_,
        "renews": renews,
        "stored": stored or {},
    }
    script = PAGE.replace("PAGE_IS", json.dumps(page)).replace("DO", do)
    return run(script, AUTH_JS=AUTH_JS)


@pytest.mark.parametrize("errors", [1, 5])
def test_stream_errors_renew_an_expired_session_once(errors: int) -> None:
    """Every retry fires an error; one probe covers the burst."""
    assert _page("fire('htmx:sseError', {});" * errors)["calls"] == [ME, REFRESH, ME]


def test_requests_refused_together_share_one_renewal() -> None:
    """The server drops the whole session when a used refresh token comes
    back, so a second refresh beside the first would sign the viewer out."""
    found = _page(
        EXPIRED * 3 + "await Promise.all([1, 2].map(() => window.fetchAuth('/x')));"
    )
    assert found["calls"].count(REFRESH) == 1
    assert found["where"] == "stayed"
    assert "reloaded" in found["told"]


@pytest.mark.parametrize(
    ("path", "to"),
    [
        (
            "/overseer/components/worker",
            "/overseer/login?next=%2Foverseer%2Fcomponents%2Fworker",
        ),
        ("/notes", "/login?next=%2Fnotes"),
    ],
)
@pytest.mark.parametrize("do", [EXPIRED, "await window.fetchAuth('/x');"])
def test_a_session_past_renewing_signs_in_where_the_page_does(
    do: str, path: str, to: str
) -> None:
    """Refused for a dead session (no refresh to be had): the sign-in its
    page uses, Overseer's own or the app's, and back to the page after."""
    assert _page(do, path=path, renews=False)["where"] == to


def test_a_chat_with_its_own_way_in_opens_that() -> None:
    """Its visitor may be on a host the app's sign-in is not."""
    drawer = "{ closest: (css) => (css === '[data-signed-out]' ? {} : null) }"
    found = _page(f"refused({{ status: 401 }}, {drawer});", renews=False)
    assert (found["where"], found["told"]) == ("stayed", ["chat:signed-out"])


UNVERIFIED = json.dumps({"detail": "email_not_verified"})
FORBIDDEN = json.dumps({"detail": "Admins only"})


@pytest.mark.parametrize(
    ("body", "where"),
    [(UNVERIFIED, "/verify-pending"), (FORBIDDEN, "stayed"), ("<p>No</p>", "stayed")],
)
def test_only_an_unverified_email_goes_to_be_verified(body: str, where: str) -> None:
    said = json.dumps(body)
    asked = f"global.fetch = async () => new Response({said}, {{ status: 403 }});"
    assert _page(f"{asked} await window.fetchAuth('/x');")["where"] == where
    assert _page(f"refused({{ status: 403, responseText: {said} }});")["where"] == where


@pytest.mark.parametrize(
    ("path", "next_", "lands"),
    [
        (
            "/overseer/login",
            "/overseer/components/worker",
            "/overseer/components/worker",
        ),
        ("/overseer/login", "", "/overseer"),
        ("/login", "/notes", "/notes"),
        ("/login", "", "/"),
    ],
)
def test_a_returning_viewer_whose_session_ran_out_is_renewed_not_asked(
    path: str, next_: str, lands: str
) -> None:
    """A full page load with an expired session lands on sign-in: it renews
    the session from the refresh cookie first and goes back to the page
    asked for (the form's ``next``, which the server keeps on the site), so
    only a dead refresh shows the form."""
    found = _page(SIGN_IN, path=path, next_=next_)
    assert (found["where"], found["calls"]) == (lands, [REFRESH])


@pytest.mark.parametrize(
    ("page", "calls"),
    [
        ({"renews": False}, [REFRESH]),
        # The form came back with why it refused: nothing to renew.
        ({"search": "?error=invalid"}, []),
        # Renewed a moment ago and sent here again (a session the pages
        # still refuse): the form, not a loop.
        ({"stored": {"aegis.renewedAt": "9999999999999"}}, []),
    ],
    ids=["dead", "refused", "renewed-just-now"],
)
def test_the_form_stays_when_there_is_nothing_to_renew(
    page: dict[str, Any], calls: list[str]
) -> None:
    found = _page(SIGN_IN, path="/login", **page)
    assert (found["where"], found["calls"]) == ("stayed", calls)
