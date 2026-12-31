"""``APIClient`` and the SSE reader over it, against a server that is only a
function: httpx's own transport carries each request to it, so what is
asserted is the request that left and what came back for its answer."""

import asyncio
from collections.abc import AsyncIterator, Callable
from http.cookies import SimpleCookie
from typing import Any

import httpx
import pytest

import app.core.client as client_module
from app.core.client import APIClient
from app.core.client_session import REFRESH_COOKIE, SESSION_COOKIE, cookie_name
from app.core.config import settings
from app.core.constants import ComponentName
from app.core.sse import stream_sse_post
from app.services.system.ui import get_component_title

REFRESH = "/api/v1/auth/refresh"
OK = (200, {"data": "ok"})
EXPIRED = (401, {"detail": "expired"})
TIMEOUT = httpx.TimeoutException("timeout")
REFUSED = httpx.ConnectError("refused")
WAV = {"file": ("audio.wav", b"\x00\x01", "audio/wav")}

# (status, json body), or the error the network raised.
Answer = tuple[int, Any] | Exception


class Server:
    """Gives ``answers`` in turn, the last one from then on, and keeps every
    request it was sent."""

    def __init__(self, *answers: Answer) -> None:
        self.answers = list(answers)
        self.asked: list[httpx.Request] = []

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.asked.append(request)
        await asyncio.sleep(0)  # as a network does: others get their turn
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        status, body = answer
        if isinstance(body, str):
            return httpx.Response(status, text=body)
        return httpx.Response(status, json=body) if body else httpx.Response(status)


Wire = Callable[..., tuple[APIClient, Server]]


@pytest.fixture
async def wire() -> AsyncIterator[Wire]:
    """``wire(*answers, **client_options)``: a client and the server that
    answers it, its connections closed after the test."""
    clients: list[APIClient] = []

    def build(*answers: Answer, **options: Any) -> tuple[APIClient, Server]:
        server = Server(*answers)
        transport = httpx.MockTransport(server)
        clients.append(APIClient("http://test", transport=transport, **options))
        return clients[-1], server

    yield build

    for client in clients:
        await client.aclose()


@pytest.fixture
def signed_out() -> list[bool]:
    """Marked each time the client says it is no longer signed in."""
    return []


def test_the_default_base_url_is_the_configured_one() -> None:
    """Not a literal port: the published one moves when ``make serve`` finds
    8000 taken."""
    assert APIClient().base_url == settings.API_BASE_URL


class TestRequests:
    async def test_a_get_answers_its_json_and_clears_the_last_error(
        self, wire: Wire
    ) -> None:
        """It names itself, so its sessions list as the frontend that made
        them (Overseer > Sessions), not as a bare ``python-httpx``. Cookies
        carry its sign-in: it adds no Authorization header of its own."""
        client, server = wire(OK)
        client.last_error = "stale failure from a previous call"

        assert await client.get("/api/test") == {"data": "ok"}
        assert client.last_error is None
        (request,) = server.asked
        assert str(request.url) == "http://test/api/test"
        assert request.headers["user-agent"] == get_component_title(
            ComponentName.FRONTEND
        )
        assert "authorization" not in request.headers
        assert request.extensions["timeout"]["read"] == client.timeout == 10.0

    # ``last_error`` is the log line's detail for a caller that just got None:
    # without it the UI cannot say WHAT failed.
    @pytest.mark.parametrize(
        ("answer", "said"),
        [
            pytest.param((204, None), None, id="no_content"),
            pytest.param(TIMEOUT, "POST /api/x timed out after 10s", id="timeout"),
            pytest.param(
                REFUSED, "Could not connect to the API (POST /api/x)", id="refused"
            ),
            pytest.param(
                (422, {"detail": "QIF import requires a target account_id."}),
                "POST /api/x failed with HTTP 422: "
                "QIF import requires a target account_id.",
                id="an_error_with_its_detail",
            ),
        ],
    )
    async def test_no_answer_is_none_and_says_why(
        self, wire: Wire, answer: Answer, said: str | None
    ) -> None:
        client, _ = wire(answer)
        assert await client.post("/api/x") is None
        assert client.last_error == said

    async def test_a_form_is_sent_form_encoded(self, wire: Wire) -> None:
        client, server = wire(OK)
        form = {"username": "u@x.com", "password": "pw"}
        assert await client.post_form("/api/v1/auth/token", form) == {"data": "ok"}
        (request,) = server.asked
        assert request.content == b"username=u%40x.com&password=pw"
        assert request.headers["content-type"] == "application/x-www-form-urlencoded"

    async def test_an_upload_can_take_longer_than_the_client_allows(
        self, wire: Wire
    ) -> None:
        """An endpoint that works before it answers (the finance file import)
        needs more than the client-wide 10s without loosening every other
        call's budget; one that still runs out reports the budget it had."""
        client, server = wire(OK, TIMEOUT)
        for answered in ({"data": "ok"}, None):
            body = await client.post_multipart("/api/x", files=WAV, timeout=300.0)
            assert body == answered
        assert client.last_error == "POST /api/x timed out after 300s"
        request = server.asked[0]
        assert request.extensions["timeout"]["read"] == 300.0
        # httpx names the boundary: a Content-Type set by hand would lose it.
        assert "boundary=" in request.headers["content-type"]
        assert b"\x00\x01" in request.content

    def test_a_file_import_is_given_a_longer_budget(self) -> None:
        """A 10s default silently killed real imports."""
        imports_flow = pytest.importorskip(
            "app.components.frontend.dashboard.modals.finance_modal"
            ".transactions_panel.imports_flow",
            reason="finance UI not part of this stack",
        )
        assert imports_flow._IMPORT_TIMEOUT_SECONDS > APIClient().timeout

    @pytest.mark.parametrize(
        ("answer", "status", "body"),
        [
            ((200, {"ok": True}), 200, {"ok": True}),
            ((204, None), 204, None),
            ((403, {"detail": "forbidden"}), 403, {"detail": "forbidden"}),
            (REFUSED, 0, None),
        ],
        ids=["ok", "no_content", "refused", "unreachable"],
    )
    async def test_request_with_status_hides_neither_code_nor_body(
        self, wire: Wire, answer: Answer, status: int, body: Any
    ) -> None:
        client, _ = wire(answer)
        got = await client.request_with_status("DELETE", "/api/orgs/1")
        assert got == (status, body)

    @pytest.mark.parametrize(
        "ask",
        [
            pytest.param(lambda c: c.get("/api/x"), id="request"),
            pytest.param(
                lambda c: c.request_with_status("GET", "/api/x"),
                id="request_with_status",
            ),
        ],
    )
    @pytest.mark.parametrize(
        ("answer", "kind"),
        [
            pytest.param(httpx.ReadTimeout(""), "ReadTimeout", id="timeout"),
            pytest.param(httpx.ReadError(""), "ReadError", id="read_error"),
        ],
    )
    async def test_a_silent_httpx_error_logs_its_type(
        self,
        wire: Wire,
        monkeypatch: pytest.MonkeyPatch,
        ask: Callable[[APIClient], Any],
        answer: Exception,
        kind: str,
    ) -> None:
        """``str(ReadTimeout(''))`` is empty: logging only the message leaves
        ``error=`` and says neither the type nor what failed."""
        logged: list[dict[str, Any]] = []

        def record(event: str, **fields: Any) -> None:
            logged.append({"event": event, **fields})

        monkeypatch.setattr(client_module.logger, "error", record)
        client, _ = wire(answer)
        await ask(client)
        assert any(kind in str(entry.get("error", "")) for entry in logged)


class TestSignedOut:
    """A 401 is answered with one refresh and a retry; only when that fails
    does the client say it is signed out."""

    async def test_a_401_refreshes_and_the_caller_sees_the_retry(
        self, wire: Wire, signed_out: list[bool]
    ) -> None:
        client, server = wire(
            EXPIRED,
            (200, {"access_token": "new"}),
            OK,
            on_unauthorized=lambda: signed_out.append(True),
        )
        assert await client.get("/api/test") == {"data": "ok"}
        assert [r.url.path for r in server.asked] == ["/api/test", REFRESH, "/api/test"]
        assert signed_out == []

    @pytest.mark.parametrize(
        "ask",
        [
            pytest.param(lambda c: c.get("/api/x"), id="get"),
            pytest.param(lambda c: c.post_form("/api/x", {"x": "y"}), id="form"),
            pytest.param(lambda c: c.post_multipart("/api/x", files=WAV), id="upload"),
        ],
    )
    async def test_a_refresh_refused_too_says_so_once(
        self, wire: Wire, signed_out: list[bool], ask: Callable[[APIClient], Any]
    ) -> None:
        client, server = wire(EXPIRED, on_unauthorized=lambda: signed_out.append(True))
        assert await ask(client) is None
        assert signed_out == [True]
        assert [r.url.path for r in server.asked] == ["/api/x", REFRESH]

    async def test_a_status_aware_request_and_a_stream_say_so_too(
        self, wire: Wire, signed_out: list[bool]
    ) -> None:
        client, _ = wire(EXPIRED, on_unauthorized=lambda: signed_out.append(True))
        assert await client.request_with_status("GET", "/api/x") == EXPIRED
        assert signed_out == [True]
        async with client.stream("GET", "/events/stream") as response:
            assert response.status_code == 401
        assert signed_out == [True, True]

    async def test_a_handler_that_draws_another_401_runs_once(self, wire: Wire) -> None:
        """``sign_out`` calls ``/auth/logout``, which 401s on a stale cookie:
        without the guard the handler would call itself forever."""
        calls: list[str] = []

        async def sign_out() -> None:
            calls.append("sign_out")
            await client.post("/api/v1/auth/logout")

        client, _ = wire(EXPIRED, on_unauthorized=sign_out)
        await client.get("/api/test")
        assert calls == ["sign_out"]

    async def test_a_refused_refresh_does_not_refresh_itself(self, wire: Wire) -> None:
        client, server = wire(EXPIRED)
        assert await client.post(REFRESH) is None
        assert len(server.asked) == 1


class TestCookies:
    def test_they_carry_the_projects_name(self) -> None:
        """Browsers share cookies across a host's ports: two apps on
        localhost (:8000, :8002) named theirs alike and signed each other
        out, each refusing the other's refresh token."""
        assert SESSION_COOKIE.startswith(settings.PROJECT_NAME)
        assert REFRESH_COOKIE.startswith(settings.PROJECT_NAME)
        assert SESSION_COOKIE != REFRESH_COOKIE

    def test_a_cookie_name_is_one_a_browser_takes(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``PROJECT_NAME`` can be overridden with anything; a cookie's name
        is ASCII letters, digits, ``_`` and ``-`` (Python's ``\\w`` is not)."""
        monkeypatch.setattr(settings, "PROJECT_NAME", "Café app.v2")
        SimpleCookie()[cookie_name("session")] = "x"  # CookieError otherwise

    async def test_clear_cookies_leaves_none_to_replay(self, wire: Wire) -> None:
        """``logout`` calls this so a stale cookie cannot be replayed."""
        client, server = wire(OK)
        client.set_cookie(SESSION_COOKIE, "tok-abc")
        await client.get("/api/test")
        client.clear_cookies()
        await client.get("/api/test")
        sent = [r.headers.get("cookie") for r in server.asked]
        assert sent == [f"{SESSION_COOKIE}=tok-abc", None]

    async def test_aclose_releases_the_connection_pool(self, wire: Wire) -> None:
        client, _ = wire(OK)
        await client.aclose()
        assert client._client.is_closed


class TestGetCache:
    """Opt-in GET caching: one fetch serves a whole burst of readers.

    A dashboard opening every tab fires the same reference reads many
    times at once (observed live: /accounts x8 in one open). Callers that
    pass ``cache_ttl`` share one request in flight and one cached result;
    any write through the client drops the cache, so a caller can never
    read its own write stale.
    """

    async def test_a_burst_and_a_later_read_share_one_request(self, wire: Wire) -> None:
        client, server = wire(OK)
        burst = [client.get("/api/x", cache_ttl=30) for _ in range(8)]
        assert await asyncio.gather(*burst) == [{"data": "ok"}] * 8
        assert await client.get("/api/x", cache_ttl=30) == {"data": "ok"}
        assert len(server.asked) == 1

    @pytest.mark.parametrize(
        ("first", "second"),
        [
            pytest.param(
                {"params": {"days": 30}, "cache_ttl": 30},
                {"params": {"days": 90}, "cache_ttl": 30},
                id="other_params",
            ),
            pytest.param({}, {}, id="nobody_asked_for_the_cache"),
        ],
    )
    async def test_every_other_read_is_its_own_request(
        self, wire: Wire, first: dict[str, Any], second: dict[str, Any]
    ) -> None:
        client, server = wire(OK)
        await client.get("/api/x", **first)
        await client.get("/api/x", **second)
        assert len(server.asked) == 2

    async def test_a_write_drops_what_was_kept(self, wire: Wire) -> None:
        client, server = wire(OK)
        await client.get("/api/x", cache_ttl=30)
        await client.post("/api/x", json={"name": "New"})
        await client.get("/api/x", cache_ttl=30)
        assert [r.method for r in server.asked] == ["GET", "POST", "GET"]

    async def test_a_failed_read_is_not_kept(self, wire: Wire) -> None:
        client, _ = wire(REFUSED, OK)
        read = [await client.get("/api/x", cache_ttl=30) for _ in range(2)]
        assert read == [None, {"data": "ok"}]


class TestStreamSsePost:
    """SSE parsing: event/data line pairs become (event, payload) tuples."""

    async def test_each_event_comes_with_its_payload(self, wire: Wire) -> None:
        """A line that is not JSON is skipped, not the end of the turn."""
        client, server = wire(
            (
                200,
                "event: connect\n"
                'data: {"status": "connected"}\n\n'
                "event: chunk\n"
                "data: {not json\n\n"
                "event: chunk\n"
                'data: {"content": "Hello", "is_final": false}\n\n'
                "event: final\n"
                'data: {"content": "Hello", "is_final": true}\n\n',
            )
        )
        events = [e async for e in stream_sse_post(client, "/x", {"message": "hi"})]
        assert events == [
            ("connect", {"status": "connected"}),
            ("chunk", {"content": "Hello", "is_final": False}),
            ("final", {"content": "Hello", "is_final": True}),
        ]
        (request,) = server.asked
        assert (str(request.url), request.method) == ("http://test/x", "POST")
        # A chat turn is open-ended: only the server ends it.
        assert request.extensions["timeout"]["read"] is None

    async def test_an_error_status_ends_it_and_says_which(self, wire: Wire) -> None:
        client, _ = wire((500, None))
        assert [e async for e in stream_sse_post(client, "/x", {})] == []
        assert client.last_error == "HTTP 500"
