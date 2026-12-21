"""Signing an agent in to /mcp the way a person connects an app: the
client is given the URL alone, finds how to sign in (discovery), registers
itself, sends the person to the app's own sign-in and an Allow page, and
trades the code it gets back for an MCP token, the same kind a person
makes by hand (``tokens``)."""

import base64
import hashlib
from typing import Any
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient
from mcp.shared.auth import OAuthClientInformationFull
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.components.mcp import http, oauth, tokens
from app.components.mcp.models.tokens import McpToken
from app.components.web_frontend.routes.mcp_connect import APPS
from app.core.config import settings
from tests._session import opens
from tests.web.dom import none, one, select

# A sign-in is several HTTP requests (register, authorize, the Allow page,
# the token), and each looks up its client: one per request, not a loop.
pytestmark = pytest.mark.queryspy(threshold=5)

CALLBACK = "http://localhost:33418/callback"
VERIFIER = "a-verifier-long-enough-to-meet-the-pkce-minimum-of-43-chars"
CHALLENGE = (
    base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest())
    .decode()
    .rstrip("=")
)


@pytest.fixture
def client(
    async_client_with_db: TestClient,
    async_db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> TestClient:
    """The app, its MCP sign-in reading the test's session, never following
    a redirect: where each step sends the browser is the assertion."""

    for module in (http, oauth):
        monkeypatch.setattr(module, "get_async_session", opens(async_db_session))
    async_client_with_db.follow_redirects = False
    return async_client_with_db


def _register(client: TestClient) -> str:
    response = client.post(
        f"{http.PATH}/register",
        json={
            "redirect_uris": [CALLBACK],
            "client_name": "Claude Code",
            "token_endpoint_auth_method": "none",
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            # What clients register for: the scopes the server advertises.
            "scope": " ".join(tokens.SCOPES),
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["client_id"]


def _ask(client: TestClient, client_id: str, scope: str = "read propose") -> str:
    """Where the client's authorize request sends the browser."""
    response = client.get(
        f"{http.PATH}/authorize",
        params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": CALLBACK,
            "code_challenge": CHALLENGE,
            "code_challenge_method": "S256",
            "state": "kept",
            "scope": scope,
        },
    )
    assert response.status_code == 302, response.text
    location = response.headers["location"]
    assert location.startswith(f"{oauth.CONNECT}/"), location
    return location


def _allowed(client: TestClient, client_id: str, headers: dict[str, str]) -> str:
    """The code a person's Allow (read) hands the client."""
    allowed = client.post(
        _ask(client, client_id), data={"scope": "read"}, headers=headers
    )
    return _code(allowed.headers["location"])["code"][0]


def _exchange(client: TestClient, client_id: str, code: str) -> Any:
    return client.post(
        f"{http.PATH}/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": CALLBACK,
            "client_id": client_id,
            "code_verifier": VERIFIER,
        },
    )


def _token(client: TestClient, client_id: str, code: str) -> str:
    exchanged = _exchange(client, client_id, code)
    assert exchanged.status_code == 200, exchanged.text
    return exchanged.json()["access_token"]


def _offered(html: str) -> list[str | None]:
    """The scopes the Allow page offers, in order."""
    return [b.get("value") for b in select(html, "button[name=scope]")]


def _code(location: str) -> dict[str, list[str]]:
    assert location.startswith(CALLBACK)
    return parse_qs(urlsplit(location).query)


def test_the_url_alone_says_how_to_sign_in(client: TestClient) -> None:
    refused = client.post(f"{http.PATH}/", json={})
    assert refused.status_code == 401
    challenge = refused.headers["www-authenticate"]
    metadata_url = challenge.split('resource_metadata="')[1].split('"')[0]

    resource = client.get(urlsplit(metadata_url).path)
    assert resource.status_code == 200
    (issuer,) = resource.json()["authorization_servers"]
    found = client.get(
        f"/.well-known/oauth-authorization-server{urlsplit(issuer).path.rstrip('/')}"
    )

    assert found.status_code == 200
    assert found.json()["authorization_endpoint"].endswith(f"{http.PATH}/authorize")
    assert found.json()["registration_endpoint"].endswith(f"{http.PATH}/register")
    assert set(found.json()["scopes_supported"]) == set(tokens.SCOPES)


def test_signed_out_the_allow_page_goes_to_sign_in_first(client: TestClient) -> None:
    page = _ask(client, _register(client))

    response = client.get(page, headers={"accept": "text/html"})

    assert response.status_code == 303
    assert response.headers["location"].startswith("/login?next=")


async def test_allowed_the_client_gets_a_token_of_the_persons(
    client: TestClient,
    acting_owner_user_id: int | None,
    auth_headers: dict[str, str],
    async_db_session: AsyncSession,
) -> None:
    client_id = _register(client)
    page = _ask(client, client_id)

    html = client.get(page, headers=auth_headers).text
    assert "Claude Code" in one(html, "[data-connect-client]").text
    # Its callback is on this computer: said so, not as an address.
    one(html, "[data-connect-local]")
    none(html, "[data-connect-back]")
    # Plain for a person who never opened Overseer: nothing beside the
    # question, and where to stop it is a page they use.
    none(html, "[data-theme-toggle]")
    one(html, f"a[href='{APPS}']")
    assert _offered(html) == ["read", "propose"]

    allowed = client.post(page, data={"scope": "read"}, headers=auth_headers)
    assert allowed.status_code == 303
    sent = _code(allowed.headers["location"])
    assert sent["state"] == ["kept"]

    value = _token(client, client_id, sent["code"][0])

    row = await tokens.resolve(async_db_session, value)
    assert row is not None
    assert (row.user_id, row.scope, row.name) == (acting_owner_user_id, "read", "Claude Code")
    access = await oauth.McpAuth().verify_token(value)
    assert access is not None
    assert access.claims and access.claims["user_id"] == acting_owner_user_id
    # Its calls act for whom a signed-in person's requests do.
    assert access.claims["acts_for"] == acting_owner_user_id


def test_a_callback_elsewhere_is_named(
    client: TestClient, auth_headers: dict[str, str]
) -> None:
    """Sent somewhere off this computer, the page names where, to deny a
    sign-in the person did not start."""
    far = "https://agent.example.com/callback"
    response = client.post(
        f"{http.PATH}/register",
        json={
            "redirect_uris": [far],
            "client_name": "Far",
            "token_endpoint_auth_method": "none",
        },
    )
    page = client.get(
        f"{http.PATH}/authorize",
        params={
            "response_type": "code",
            "client_id": response.json()["client_id"],
            "redirect_uri": far,
            "code_challenge": CHALLENGE,
            "code_challenge_method": "S256",
        },
    ).headers["location"]

    html = client.get(page, headers=auth_headers).text

    assert one(html, "[data-connect-back]").text == "agent.example.com"
    none(html, "[data-connect-local]")


def test_no_other_site_may_frame_the_allow_page(
    client: TestClient, auth_headers: dict[str, str]
) -> None:
    """Framed, its Allow could be clicked by someone who never saw it."""
    page = _ask(client, _register(client))

    headers = client.get(page, headers=auth_headers).headers

    assert "frame-ancestors 'none'" in headers["content-security-policy"]


def test_signed_out_nobody_answers_the_allow_page(client: TestClient) -> None:
    page = _ask(client, _register(client))

    assert client.post(page, data={"scope": "read"}).status_code == 401


@pytest.mark.parametrize(
    ("setting", "value"),
    [("PUBLIC_BASE_URL", "http://192.168.1.5:8000"), ("AUTH_ENABLED", False)],
)
def test_where_nobody_can_sign_in_a_token_still_does(
    setting: str, value: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The standard refuses plain http off this computer, and with sign-in
    off there is no person: the app still starts, taking tokens alone."""
    monkeypatch.setattr(settings, setting, value)

    assert isinstance(http.auth(), http.McpTokens)
    assert http.discovery_routes() == []


def test_a_deployed_app_never_told_its_address_takes_tokens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Left at localhost it would send every client to sign in on the
    client's own computer."""
    assert http.sign_in() is not None

    monkeypatch.setattr(settings, "BUILD_ID", "abc123")

    assert http.sign_in() is None


def test_a_long_client_name_is_kept_to_what_a_token_holds() -> None:
    """The name is the client's own say, and Postgres refuses a longer one."""
    info = OAuthClientInformationFull(
        client_id="a1", client_name="x" * 500, redirect_uris=None
    )

    assert len(oauth.name_of(info)) == McpToken.__table__.c.name.type.length  # type: ignore[attr-defined]


def test_a_code_is_good_once(client: TestClient, auth_headers: dict[str, str]) -> None:
    client_id = _register(client)
    code = _allowed(client, client_id, auth_headers)
    _token(client, client_id, code)

    again = _exchange(client, client_id, code)

    assert again.json()["error"] == "invalid_grant", again.text


async def test_signing_in_again_retires_the_last_token(
    client: TestClient, auth_headers: dict[str, str], async_db_session: AsyncSession
) -> None:
    """A client signed in again (a reconnect) leaves one live token, not one
    per sign-in."""
    client_id = _register(client)
    first = _token(client, client_id, _allowed(client, client_id, auth_headers))

    second = _token(client, client_id, _allowed(client, client_id, auth_headers))

    assert await tokens.resolve(async_db_session, first) is None
    assert await tokens.resolve(async_db_session, second) is not None


async def test_the_client_can_revoke_its_token(
    client: TestClient, auth_headers: dict[str, str], async_db_session: AsyncSession
) -> None:
    """Signing out of a client (the standard revoke) ends its token."""
    client_id = _register(client)
    value = _token(client, client_id, _allowed(client, client_id, auth_headers))

    revoked = client.post(
        f"{http.PATH}/revoke",
        # The SDK's form needs the secret field, empty for a public client.
        data={"token": value, "client_id": client_id, "client_secret": ""},
    )

    assert revoked.status_code == 200, revoked.text
    assert await tokens.resolve(async_db_session, value) is None


async def test_denied_the_client_is_told_and_gets_nothing(
    client: TestClient,
    acting_owner_user_id: int | None,
    auth_headers: dict[str, str],
    async_db_session: AsyncSession,
) -> None:
    page = _ask(client, _register(client))

    denied = client.post(page, data={}, headers=auth_headers)

    assert _code(denied.headers["location"])["error"] == ["access_denied"]
    assert await tokens.live(async_db_session, acting_owner_user_id) == []


def test_only_what_the_client_asked_for_is_offered(
    client: TestClient, auth_headers: dict[str, str]
) -> None:
    page = _ask(client, _register(client), scope="read")

    html = client.get(page, headers=auth_headers).text

    assert _offered(html) == ["read"]
    refused = client.post(page, data={"scope": "propose"}, headers=auth_headers)
    assert refused.status_code == 400
