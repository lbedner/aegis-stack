"""An operator's change (restart a container, set a secret, end a
connection) goes through ``get_admin_actor``, or its page-side twin
``overseer_actor``, and every other Overseer write through Overseer's gate.
With auth that is admins only. Without it, only the undeployed dev build,
asked at a loopback address (``operator_refusal``): anyone else is refused,
with the line the UI shows where it hides the controls.

The walk below covers every route behind either dependency and every
Overseer route that is not a read, so a write added later is refused
without remembering to be."""

from collections.abc import Callable
from importlib.util import find_spec
from pathlib import Path
import re
from typing import Any

from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
import pytest

from app.core.app_routes import api_routes
from app.core.config import settings
from app.core.route_auth import route_uses_dependency
from app.services.shared.deps import (
    NO_AUTH_REFUSAL,
    get_admin_actor,
    get_admin_reader,
    refusal_at,
)
from tests._conformance import CONFORMANCE
from tests._routes import filled_path

NO_AUTH = find_spec("app.services.auth") is None
without_auth = pytest.mark.skipif(not NO_AUTH, reason="with auth: admins only")


def _operator_deps() -> set[Callable[..., Any]]:
    """The dependencies that make a change an operator's."""
    found: set[Callable[..., Any]] = {get_admin_actor}
    if find_spec("app.components.web_frontend") is not None:
        from app.components.web_frontend.overseer_access import overseer_actor

        found.add(overseer_actor)
    return found


OVERSEER = ("/overseer", "/partials/overseer")
READS = {"GET", "HEAD", "OPTIONS"}


def _writes(route: APIRoute, wanted: set[Callable[..., Any]]) -> set[str]:
    """``route``'s methods that make a change: all of them behind an
    operator dependency, any but a read under Overseer."""
    if any(route_uses_dependency(route, dep) for dep in wanted):
        return set(route.methods)
    if not route.path.startswith(OVERSEER) or route.path in _public():
        return set()
    return set(route.methods) - READS


def _public() -> frozenset[str]:
    """Overseer's way in (with auth, its sign-in form), open to anyone."""
    from app.components.web_frontend import overseer_access

    return getattr(overseer_access, "PUBLIC", frozenset())


def operator_calls(app: FastAPI) -> list[tuple[str, str]]:
    """Every (method, path) that makes an operator's change, path
    parameters filled in."""
    wanted = _operator_deps()
    found = []
    for route in api_routes(app.routes):
        if not (methods := _writes(route, wanted)):
            continue
        path = filled_path(route)
        found.extend((method, path) for method in sorted(methods))
    return found


def test_the_walk_finds_the_write_actions(app: FastAPI) -> None:
    calls = operator_calls(app)
    if find_spec("app.components.deploy") is not None:
        assert ("POST", "/api/v1/runtime/containers/1/restart") in calls
    if find_spec("app.components.web_frontend") is not None:
        assert any(path.startswith(OVERSEER) for _, path in calls)


# Its own gate: who writes the blog, a moderator too.
BLOG = "/api/v1/blog/"


@CONFORMANCE
def test_every_admin_route_is_behind_the_admins_gate(app: FastAPI) -> None:
    """By its path, so a route that lost its gate is found: the walk above
    looks for the gate, and no longer sees it."""
    routes = [
        route
        for route in api_routes(app.routes)
        if "/admin" in route.path and not route.path.startswith(BLOG)
    ]
    ungated = [
        (sorted(route.methods), route.path)
        for route in routes
        if not route_uses_dependency(route, get_admin_actor)
        and (
            set(route.methods) - READS
            or not route_uses_dependency(route, get_admin_reader)
        )
    ]
    assert not ungated


def test_anonymous_on_another_host_is_refused_every_action(app: FastAPI) -> None:
    """``testserver`` is not a loopback address: refused, each one (with
    auth, signed out: 401 or 403 before the change is looked at)."""
    client = TestClient(app, raise_server_exceptions=False)
    let_through = [
        (method, path, response.status_code)
        for method, path in operator_calls(app)
        if (
            response := client.request(method, path, follow_redirects=False)
        ).status_code
        not in ((403,) if NO_AUTH else (401, 403))
    ]
    assert not let_through, f"an operator's change let through: {let_through}"


@without_auth
def test_the_refusal_says_why(app: FastAPI) -> None:
    calls = operator_calls(app)
    if not calls:
        pytest.skip("this stack has no operator's change to refuse")
    method, path = calls[0]
    response = TestClient(app).request(method, path)
    assert response.status_code == 403
    assert response.json()["detail"] == NO_AUTH_REFUSAL


LOCALHOST = "http://localhost:8000/x"


@without_auth
@pytest.mark.parametrize(
    ("url", "origin", "build", "may"),
    [
        (LOCALHOST, None, None, True),
        ("http://127.0.0.1:8000/x", None, None, True),
        ("http://[::1]:8000/x", None, None, True),
        (LOCALHOST, "http://localhost:8000", None, True),  # the app's own page
        # Any other address: the laptop's from the LAN, or a name, which may
        # resolve anywhere.
        ("http://192.168.1.20:8000/x", None, None, False),
        ("http://app.example.com/x", None, None, False),
        ("http://localhost.example.com/x", None, None, False),
        ("http://testserver/x", None, None, False),
        # A page elsewhere posting to localhost from the developer's browser.
        (LOCALHOST, "https://evil.example", None, False),
        (LOCALHOST, "null", None, False),
        # ``aegis deploy`` stamps BUILD_ID; an SSH tunnel to the server's
        # localhost is still the server.
        (LOCALHOST, None, "abc1234", False),
    ],
)
def test_only_the_local_dev_build_asked_at_a_loopback_address_may(
    monkeypatch: pytest.MonkeyPatch,
    url: str,
    origin: str | None,
    build: str | None,
    may: bool,
) -> None:
    if build:
        monkeypatch.setattr(settings, "BUILD_ID", build)
    assert refusal_at(url, origin) == (None if may else NO_AUTH_REFUSAL)


def test_with_auth_nothing_is_refused_here() -> None:
    """With auth the admin check is ``require_admin``'s, wherever they are."""
    if NO_AUTH:
        pytest.skip("without auth: the rule above")
    assert refusal_at("http://app.example.com/x") is None


PAGES = Path("app/components/web_frontend/templates/pages/overseer")
WRITES = re.compile(r'hx-(?:post|put|delete|patch)=|hx_\w*post\w*\(|method="post"')
FORMS = re.compile(r"<form\b.*?</form>", re.S)


def unmarked_writes(source: str) -> list[str]:
    """The write controls in a template's ``source`` that do not carry
    ``data-write``: a form counts once (on the form, or on its submit, so
    an editor stays readable), anything else line by line."""
    found = [
        form.split("\n", 1)[0]
        for form in FORMS.findall(source)
        if WRITES.search(form) and "data-write" not in form
    ]
    rest = FORMS.sub("", source)
    found += [
        line
        for line in rest.splitlines()
        if WRITES.search(line) and "data-write" not in line
    ]
    return found


@pytest.mark.skipif(not PAGES.is_dir(), reason="no htmx Overseer in this stack")
def test_every_overseer_write_control_hides_where_writes_are_refused() -> None:
    """The shell hides ``data-write`` where ``operator_refusal`` refuses."""
    unmarked = {
        str(path.relative_to(PAGES)): found
        for path in sorted(PAGES.rglob("*.html"))
        if path.name != "login.html"  # the way in
        and (found := unmarked_writes(path.read_text()))
    }
    assert not unmarked, f"write controls without data-write: {unmarked}"


def test_the_scan_sees_an_unmarked_control() -> None:
    assert unmarked_writes('<button hx-post="/x">Go</button>')
    assert unmarked_writes('<form hx-post="/x"><button>Go</button></form>')
    assert not unmarked_writes(
        '<form hx-post="/x"><button data-write>Go</button></form>'
    )
    # Written by the hx helpers that post, whichever.
    assert unmarked_writes("<form {{ hx_drawer_post(url) }}><button>Go</button></form>")
    assert unmarked_writes('{{ action("Go", hx_post_swap(url, "#row")) }}')
