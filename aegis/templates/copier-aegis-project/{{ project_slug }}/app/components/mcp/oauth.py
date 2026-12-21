"""Signing a client in over MCP the way the protocol's clients do (OAuth):
given the URL alone, a client registers itself, sends the person to the
app's own sign-in and an Allow page, and trades the code that page hands
back for a token.

This module keeps what that takes: the clients that registered
(``McpClient``), the sign-ins waiting on a person's answer (``ask``), and
the one-time codes an Allow hands back (``answer``). An allowed sign-in
ends as an ordinary MCP token (``tokens``), so it is revoked, listed and
recorded like one made by hand, and like one it never expires: no refresh
tokens. ``McpAuth`` is the OAuth server these back; the Allow page is
``web_frontend/routes/mcp_connect.py`` (at ``CONNECT``).

Here only where a person can sign in and answer: with auth, the pages and
a database. ``http`` serves it where it is, and takes tokens alone elsewhere.
"""

from dataclasses import dataclass
import secrets
import time
from urllib.parse import urlsplit

from fastmcp.server.auth import AccessToken, OAuthProvider
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.cache import get_cache
from app.core.constants import LOOPBACK
from app.core.db import get_async_session
from mcp.server.auth.provider import (
    AuthorizationCode,
    AuthorizationParams,
    RefreshToken,
    TokenError,
    construct_redirect_uri,
)
from mcp.server.auth.settings import ClientRegistrationOptions, RevocationOptions
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

from . import tokens
from .http import McpTokens, public_url
from .models.clients import McpClient
from .models.tokens import DEFAULT_SCOPE
from .tokens import SCOPES

# Where the Allow page is, in the webserver (``routes/mcp_connect.py``).
CONNECT = "/connect"

# A person has this long to answer the Allow page, and the client this long
# to trade the code it is handed.
ASK_TTL = 600
CODE_TTL = 300
_ASK = "mcp:ask:"
_CODE = "mcp:code:"
_SPENT = "mcp:spent:"
# The longest name a token holds (``McpToken.name``); a client's is its own say.
NAME_CAP = 128


@dataclass(frozen=True)
class Ask:
    """A sign-in waiting on a person: which client, the scopes it may be
    given (those it asked for, or the default), and where it sends them back."""

    id: str
    client_id: str
    client_name: str
    scopes: list[str]
    params: AuthorizationParams

    @property
    def back(self) -> str:
        """The host Allow sends the browser to, as its registration named
        it: a person can tell a stranger by it."""
        return urlsplit(str(self.params.redirect_uri)).netloc

    @property
    def local(self) -> bool:
        """Whether Allow sends the browser to this computer (an agent's own
        listener, the usual case), so the page need not show an address."""
        return urlsplit(str(self.params.redirect_uri)).hostname in LOOPBACK


def name_of(info: OAuthClientInformationFull) -> str:
    """What a client is called, to a person: its name (as much as a token
    keeps), else its id."""
    return (info.client_name or info.client_id or "MCP client")[:NAME_CAP]


async def ask(info: OAuthClientInformationFull, params: AuthorizationParams) -> str:
    """Hold a client's sign-in for a person's answer; its id. The SDK has
    kept the scopes to those the client registered, out of ``SCOPES``."""
    held = {
        "client_id": info.client_id,
        "client_name": name_of(info),
        # In SCOPES' order: the first is the page's primary button.
        "scopes": [s for s in SCOPES if s in (params.scopes or [DEFAULT_SCOPE])],
        "params": params.model_dump(mode="json"),
    }
    ask_id = secrets.token_urlsafe(24)
    await get_cache().set(_ASK + ask_id, held, ttl=ASK_TTL)
    return ask_id


async def asked(ask_id: str) -> Ask | None:
    """The sign-in ``ask_id`` holds, or None once answered or expired."""
    held = await get_cache().get(_ASK + ask_id)
    if held is None:
        return None
    return Ask(
        id=ask_id,
        client_id=held["client_id"],
        client_name=held["client_name"],
        scopes=held["scopes"],
        params=AuthorizationParams.model_validate(held["params"]),
    )


async def answer(held: Ask, user_id: int, scope: str | None) -> str:
    """Where the browser goes once ``user_id`` answered: back to the client
    with a one-time code for ``scope``, or told it was denied (None)."""
    await get_cache().invalidate(_ASK + held.id)
    params = held.params
    back = str(params.redirect_uri)
    if scope is None:
        return construct_redirect_uri(back, error="access_denied", state=params.state)
    code = AuthorizationCode(
        code=secrets.token_urlsafe(32),
        scopes=[scope],
        expires_at=time.time() + CODE_TTL,
        client_id=held.client_id,
        code_challenge=params.code_challenge,
        redirect_uri=params.redirect_uri,
        redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
        resource=params.resource,
        subject=str(user_id),
    )
    await get_cache().set(_CODE + code.code, code.model_dump(mode="json"), ttl=CODE_TTL)
    return construct_redirect_uri(back, code=code.code, state=params.state)


async def spend(value: str) -> bool:
    """Take code ``value`` for a token, False if it was already taken: one
    step, so two trades of one code at once mint one token."""
    return await get_cache().claim(_SPENT + value, CODE_TTL)


class McpAuth(OAuthProvider):
    """The app as its own OAuth server for MCP clients. A request's token is
    checked as one made by hand is (``http.McpTokens``)."""

    def __init__(self) -> None:
        super().__init__(
            base_url=public_url(),
            client_registration_options=ClientRegistrationOptions(
                enabled=True,
                valid_scopes=list(SCOPES),
                default_scopes=[DEFAULT_SCOPE],
            ),
            revocation_options=RevocationOptions(enabled=True),
        )

    async def load_access_token(self, token: str) -> AccessToken | None:
        return await McpTokens().verify_token(token)

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        async with get_async_session(read_only=True) as db:
            row = await db.get(McpClient, client_id)
        return OAuthClientInformationFull.model_validate_json(row.info) if row else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        # ponytail: registration is open (the standard's way) and a client is
        # kept for good; prune ones never signed in for if the table grows.
        assert client_info.client_id is not None  # the SDK's handler gives it one
        info = client_info.model_dump_json()
        async with get_async_session() as db:
            db.add(McpClient(client_id=client_info.client_id, info=info))

    async def authorize(
        self, client: OAuthClientInformationFull, params: AuthorizationParams
    ) -> str:
        return f"{CONNECT}/{await ask(client, params)}"

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        held = await get_cache().get(_CODE + authorization_code)
        if held is None or held["client_id"] != client.client_id:
            return None
        return AuthorizationCode.model_validate(held)

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        if not await spend(authorization_code.code):
            raise TokenError("invalid_grant", "That code was already used")
        (scope,) = authorization_code.scopes
        assert authorization_code.subject is not None  # ``answer`` sets it
        async with get_async_session() as db:
            _, value = await tokens.create(
                db,
                int(authorization_code.subject),
                name_of(client),
                scope,
                client_id=client.client_id,
            )
        return OAuthToken(access_token=value, scope=scope)

    # ponytail: no refresh tokens (above); short-lived tokens add them here.
    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> RefreshToken | None:
        return None

    async def exchange_refresh_token(
        self,
        client: OAuthClientInformationFull,
        refresh_token: RefreshToken,
        scopes: list[str],
    ) -> OAuthToken:
        raise TokenError("invalid_grant", "Sign in again: tokens are not refreshed")

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        assert isinstance(token, AccessToken)  # there are no refresh tokens
        async with get_async_session() as db:
            await tokens.revoke(db, token.claims["id"], token.claims["user_id"])


class _Served:
    """An SDK route's app, unchanged, served as this module's: the twin
    places a route by its endpoint's module, and the SDK's is no part."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self.app(scope, receive, send)


def discovery_routes() -> list[Route]:
    """How a client given the URL finds where to sign in: served at the
    root, where the standard says it looks."""
    return [
        Route(route.path, _Served(route.app), methods=route.methods)
        for route in McpAuth().get_well_known_routes("/")
    ]
