"""The Overseer is operator access: every page, stream and action needs an
admin, not merely a signed-in user. With registration open by default, a
sign-in check alone handed the deployment (its routes, source, live Redis
values, user administration) to anyone who made an account.

Admin means the ``ADMIN_USER_EMAILS`` allowlist, or the admin role where
RBAC is installed; ``AUTH_ENABLED=False`` (dev) passes. The walk below
covers every route the app registers under the Overseer, so a page or
partial added later is gated without remembering to be.
"""

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from starlette.requests import Request
from starlette.status import WS_1008_POLICY_VIOLATION
from starlette.websockets import WebSocketDisconnect

from app.components.web_frontend import overseer_access, overseer_container
from app.components.web_frontend.overseer_access import PUBLIC
from app.core.config import settings
from app.models.user import User
from app.services.auth.deps import get_optional_user, is_admin
from tests.web.conftest import HX
from tests.web.overseer import overseer_calls, sign_in, status_with

SERVER = "/overseer/components/backend"
RESTART = overseer_container.RESTART.format(name="app-redis-1")


def _overseer_calls(app: FastAPI) -> list[tuple[str, str]]:
    """Every gated (method, path): all but the way in."""
    return [(m, p) for m, p in overseer_calls(app) if p not in PUBLIC]


@pytest.fixture
def member(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    sign_in(app, monkeypatch, status_with(), admin=False)
    return TestClient(app)


def test_the_walk_finds_the_overseer(app: FastAPI) -> None:
    paths = {path for _, path in _overseer_calls(app)}
    assert "/overseer" in paths
    assert any(p.startswith("/partials/overseer") for p in paths)


def test_a_member_is_refused_everywhere(app: FastAPI, member: TestClient) -> None:
    allowed = [
        (method, path, response.status_code)
        for method, path in _overseer_calls(app)
        if (
            response := member.request(method, path, follow_redirects=False)
        ).status_code
        != 403
    ]
    assert not allowed, f"reachable by a non-admin: {allowed}"


def test_the_refusal_page_says_how_to_get_in(member: TestClient) -> None:
    response = member.get("/overseer")
    assert response.status_code == 403
    assert "ADMIN_USER_EMAILS" in response.text


def test_an_admin_gets_in(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    sign_in(app, monkeypatch, status_with())
    assert TestClient(app).get("/overseer").status_code == 200


@pytest.mark.parametrize(
    ("path", "dest", "page"),
    [
        ("/overseer/components/backend", None, True),
        ("/overseer/events", "document", False),
        ("/partials/overseer/ai/chat/drawer", "empty", False),
        # A whole page served beside its fragments (the call's stage).
        ("/partials/overseer/ai/chat/stage", "document", True),
    ],
)
def test_a_page_is_what_the_browser_navigates_to(
    path: str, dest: str | None, page: bool
) -> None:
    headers = [(b"sec-fetch-dest", dest.encode())] if dest else []
    request = Request(
        {"type": "http", "method": "GET", "path": path, "headers": headers}
    )
    assert overseer_access._is_page(request) is page


@pytest.mark.parametrize(
    ("path", "headers", "status", "to"),
    [
        # Back to the page asked for, once signed in (or renewed).
        (SERVER, {}, 303, f"/overseer/login?next={SERVER}"),
        ("/overseer/events", {}, 401, None),
        # A dialog's fragment, never the login page swapped into it.
        (RESTART, {}, 401, None),
        # htmx would follow a redirect itself and swap the login page's
        # (missing) main area into the shell, leaving it blank: a plain 401,
        # which auth.js answers by renewing the session or signing in whole.
        (SERVER, HX, 401, None),
        (RESTART, HX, 401, None),
    ],
)
def test_signed_out_a_page_goes_to_the_login_and_the_rest_is_401(
    app: FastAPI, path: str, headers: dict[str, str], status: int, to: str | None
) -> None:
    app.dependency_overrides[get_optional_user] = lambda: None
    response = TestClient(app).get(path, headers=headers, follow_redirects=False)
    assert (response.status_code, response.headers.get("location")) == (status, to)
    assert "hx-redirect" not in response.headers


@pytest.mark.parametrize("signed_in", [True, False])
def test_a_live_call_is_an_admins_too(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch, signed_in: bool
) -> None:
    """A socket is no route the walk above finds, and has its own gate."""
    pytest.importorskip("app.components.web_frontend.routes.partials.chat_live")
    sign_in(app, monkeypatch, status_with(), admin=False)
    if not signed_in:
        app.dependency_overrides[get_optional_user] = lambda: None
    with (
        pytest.raises(WebSocketDisconnect) as refused,
        TestClient(app).websocket_connect("/partials/overseer/ai/chat/live/ws"),
    ):
        pass
    assert refused.value.code == WS_1008_POLICY_VIOLATION


def test_dev_mode_opens_the_overseer_without_signing_in(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``AUTH_ENABLED=false`` stands a dev user in for a request with no
    session at all, so the Overseer opens with nothing overridden."""
    sign_in(app, monkeypatch, status_with())
    app.dependency_overrides.pop(get_optional_user)
    monkeypatch.setattr(settings, "AUTH_ENABLED", False)
    assert TestClient(app).get("/overseer", follow_redirects=False).status_code == 200


def test_login_stays_open(app: FastAPI) -> None:
    app.dependency_overrides[get_optional_user] = lambda: None
    assert TestClient(app).get("/overseer/login").status_code == 200


class TestWhoIsAdmin:
    def _user(self, **fields: object) -> User:
        known = {"email": "ops@example.com", "is_verified": True}
        return User(id=2, hashed_password="x", **known | fields)

    def test_the_allowlist(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(settings, "AUTH_ENABLED", True)
        monkeypatch.setattr(settings, "ADMIN_USER_EMAILS", ["ops@example.com"])
        assert is_admin(self._user())
        monkeypatch.setattr(settings, "ADMIN_USER_EMAILS", [])
        if "role" not in User.model_fields:
            assert not is_admin(self._user())

    def test_an_address_on_the_list_counts_once_it_is_verified(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Or whoever signs up with it first is the admin."""
        monkeypatch.setattr(settings, "AUTH_ENABLED", True)
        monkeypatch.setattr(settings, "ADMIN_USER_EMAILS", ["ops@example.com"])
        assert not is_admin(self._user(is_verified=False))

    def test_dev_mode_without_auth(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(settings, "AUTH_ENABLED", False)
        monkeypatch.setattr(settings, "ADMIN_USER_EMAILS", [])
        assert is_admin(self._user())

    def test_the_rbac_admin_role(self, monkeypatch: pytest.MonkeyPatch) -> None:
        if "role" not in User.model_fields:
            pytest.skip("no roles without RBAC")
        monkeypatch.setattr(settings, "AUTH_ENABLED", True)
        monkeypatch.setattr(settings, "ADMIN_USER_EMAILS", [])
        assert is_admin(self._user(role="admin"))
        assert not is_admin(self._user(role="user"))
