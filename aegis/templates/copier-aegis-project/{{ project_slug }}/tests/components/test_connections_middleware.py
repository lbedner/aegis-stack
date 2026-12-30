"""Every WebSocket and event stream, for the Overseer's Server >
Connections section: listed while open, counted while it talks, and
remembered after with a timeline. An event stream is told its record's id
and is the same connection only when the browser's retry names it
(``Last-Event-ID``); a new page opening the same stream is a new one. A
WebSocket that comes back within the grace window is the same connection
reconnecting. Plain requests are never listed."""

from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from app.components.backend.middleware import connections
from app.components.backend.middleware.connections import (
    ConnectionsMiddleware,
    history,
    open_connections,
)
from app.core.cache import CacheService


@pytest.fixture(autouse=True)
def cache(monkeypatch: pytest.MonkeyPatch) -> CacheService:
    """A private in-memory cache per test."""
    fresh = CacheService()
    monkeypatch.setattr(connections, "get_cache", lambda: fresh)
    return fresh


async def _drive(
    app: Any,
    scope: dict[str, Any],
    incoming: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """``app`` behind the middleware: what reached the client."""
    queue, sent = list(incoming), []

    async def receive() -> dict[str, Any]:
        return queue.pop(0) if queue else {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    await ConnectionsMiddleware(app)(scope, receive, send)
    return sent


def _http(path: str, last_id: str | None = None, method: str = "GET") -> dict[str, Any]:
    headers = [(b"user-agent", b"Firefox")]
    if last_id is not None:
        headers.append((b"last-event-id", last_id.encode()))
    return {
        "type": "http",
        "method": method,
        "path": path,
        "query_string": b"token=secret",
        "client": ("10.0.0.5", 51000),
        "headers": headers,
    }


def _websocket() -> dict[str, Any]:
    return {
        "type": "websocket",
        "path": "/dashboard/ws",
        "client": ("127.0.0.1", 1),
        "headers": [],
    }


async def _nothing() -> None:
    return None


async def _sse(
    path: str = "/overseer/events",
    *,
    last_id: str | None = None,
    method: str = "GET",
    events: int = 1,
    inside: Callable[[], Awaitable[None]] = _nothing,
    finishes: bool = False,
) -> list[dict[str, Any]]:
    """An event stream that says ``events`` things and stays open until its
    client leaves, or ``finishes`` itself; ``inside`` runs while it is open.
    What reached the client."""

    async def stream(scope: Any, receive: Any, send: Any) -> None:
        kind = (b"content-type", b"text/event-stream; charset=utf-8")
        await send({"type": "http.response.start", "status": 200, "headers": [kind]})
        said = {"type": "http.response.body", "more_body": True}
        await send({**said, "body": b""})  # says nothing: not counted
        for _ in range(events):
            await send({**said, "body": b"data: 1\n\n"})
        await inside()
        if not finishes:
            await receive()  # the client goes away

    return await _drive(stream, _http(path, last_id, method), [])


async def _ws(
    *, inside: Callable[[], Awaitable[None]] = _nothing, closes: bool = False
) -> None:
    """A WebSocket with one message each way, until its client leaves or the
    app ``closes`` it; ``inside`` runs while it is open."""

    async def socket(scope: Any, receive: Any, send: Any) -> None:
        await receive()  # websocket.connect
        await send({"type": "websocket.accept"})
        await receive()
        await send({"type": "websocket.send", "text": "hello"})
        await inside()
        if closes:
            await send({"type": "websocket.close"})
        else:
            await receive()  # the client goes away

    says = {"type": "websocket.receive", "text": "hi"}
    gone = {"type": "websocket.disconnect"}
    await _drive(socket, _websocket(), [{"type": "websocket.connect"}, says, gone])


@pytest.mark.parametrize(
    ("connect", "shown"),
    [
        (_sse, ("sse", "/overseer/events", "10.0.0.5", 1, 0)),
        (_ws, ("websocket", "/dashboard/ws", "127.0.0.1", 1, 1)),
    ],
    ids=["event stream", "websocket"],
)
async def test_a_connection_is_listed_while_it_is_open(
    connect: Callable[..., Awaitable[Any]], shown: tuple[Any, ...]
) -> None:
    seen: list[Any] = []

    async def look() -> None:
        seen.extend(open_connections())

    await connect(inside=look)

    (live,) = seen
    assert (live.kind, live.path, live.client, live.sent, live.received) == shown
    assert "secret" not in repr(live)
    assert open_connections() == []


async def test_a_plain_response_is_never_listed() -> None:
    seen: list[list[Any]] = []

    async def page(scope: Any, receive: Any, send: Any) -> None:
        kind = (b"content-type", b"text/html")
        await send({"type": "http.response.start", "status": 200, "headers": [kind]})
        seen.append(open_connections())
        await send({"type": "http.response.body", "body": b"<p>hi</p>"})

    await _drive(page, _http("/"), [])
    assert seen == [[]]


@pytest.mark.parametrize(
    ("connect", "ended"),
    [
        (_sse, "client went away"),
        (lambda: _sse(finishes=True), "server finished"),
        (_ws, "client went away"),
        (lambda: _ws(closes=True), "closed by server"),
    ],
    ids=["stream left", "stream finished", "socket left", "socket closed"],
)
async def test_a_connection_is_remembered_with_how_it_ended(
    connect: Callable[[], Awaitable[Any]], ended: str
) -> None:
    await connect()
    [record] = await history()
    assert record["ended"] == ended and record["sent"] == 1
    assert [what for _, what, _ in record["events"]] == ["connected", "dropped"]


async def test_a_crash_is_recorded_as_an_error_and_leaves_the_list() -> None:
    async def dies() -> None:
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        await _sse(inside=dies)

    [record] = await history()
    assert record["ended"] == "error: RuntimeError"
    assert open_connections() == []


async def test_a_stream_is_told_its_record_id_first() -> None:
    """The id lets the browser's own retry name the connection it lost; a
    posted stream (the chat's, read by fetch) is left as it is."""
    sent = await _sse()
    [record] = await history()
    assert sent[1]["body"] == f"id: {record['id']}\n\n".encode()
    posted = await _sse("/api/v1/ai/chat/stream", method="POST")
    assert not posted[1]["body"].startswith(b"id:")


async def test_a_stream_whose_retry_names_its_id_is_the_same_connection() -> None:
    await _sse()
    [first] = await history()
    assert first["state"] == "closed"  # no grace: its retry says so itself
    await _sse(last_id=first["id"])
    [record] = await history()
    assert record["reconnects"] == 1 and record["sent"] == 2
    assert [what for _, what, _ in record["events"]] == [
        "connected",
        "dropped",
        "reconnected",
        "dropped",
    ]


@pytest.mark.parametrize("last_id", [None, "long-gone"])
async def test_a_new_page_opening_the_same_stream_is_a_new_connection(
    last_id: str | None,
) -> None:
    """So is one whose retry names a record no longer kept."""
    await _sse()
    await _sse(last_id=last_id)
    records = await history()
    assert len(records) == 2 and {r["reconnects"] for r in records} == {0}


async def test_a_retry_naming_another_paths_record_is_a_new_connection() -> None:
    await _sse("/overseer/logs")
    [other] = await history()
    await _sse(last_id=other["id"])
    records = await history()
    assert len(records) == 2 and {r["reconnects"] for r in records} == {0}


async def test_a_websocket_back_inside_the_grace_window_is_the_same_one() -> None:
    await _ws()
    [closed] = await history()
    assert closed["state"] == "reconnecting"  # inside the grace window
    await _ws()
    [record] = await history()
    assert record["reconnects"] == 1


async def test_after_the_grace_window_a_websocket_is_closed_and_a_return_is_new(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(connections, "GRACE_SECONDS", 0)
    await _ws()
    await _ws()
    records = await history()
    assert len(records) == 2 and {r["state"] for r in records} == {"closed"}


async def test_an_open_connection_reads_up_with_live_counts() -> None:
    seen: list[dict[str, Any]] = []

    async def look() -> None:
        seen.extend(await history())

    await _sse(events=2, inside=look)
    [record] = seen
    assert record["state"] == "up" and record["sent"] == 2


async def test_a_cache_failure_never_breaks_the_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Down(CacheService):
        async def get(self, key: str) -> Any:
            raise ConnectionError("redis is down")

        async def set(self, key: str, value: Any, ttl: int | None = None) -> None:
            raise ConnectionError("redis is down")

    monkeypatch.setattr(connections, "get_cache", lambda: Down())
    await _sse()  # no exception reaches the app or the client
    assert open_connections() == []


async def test_a_file_response_passes_through_untouched() -> None:
    """Granian sends a file as ``http.response.pathsend``; it goes on as is."""
    start = {"type": "http.response.start", "status": 200, "headers": []}
    pathsend = {"type": "http.response.pathsend", "path": "/static/app.js"}

    async def files(scope: Any, receive: Any, send: Any) -> None:
        await send(start)
        await send(pathsend)

    assert await _drive(files, _http("/static/app.js"), []) == [start, pathsend]


async def _left_up(
    cache: CacheService, owner: str | None, connect: Callable[..., Any] = _sse
) -> str:
    """The id of a connection's record as the server process ``owner`` left
    it, dying without closing it (None: from before records had one)."""
    await connect()
    (record,) = (await cache.values_with_prefix(connections.RECORD)).values()
    record |= {"state": "up", "closed_at": None, "ended": None, "owner": owner}
    record["events"] = record["events"][:1]
    if owner is None:
        del record["owner"]
    await cache.set(connections.RECORD + record["id"], record, ttl=60)
    await cache.invalidate(connections.RECENT + record["identity"])
    return record["id"]


@pytest.mark.parametrize(
    ("owner", "read"),
    [
        ("gone", ("closed", "server went away")),
        (None, ("closed", "server went away")),
        ("elsewhere", ("up", None)),
    ],
    ids=["its server died", "from before owners", "its server lives"],
)
async def test_a_record_left_up_is_only_as_alive_as_its_server(
    cache: CacheService, owner: str | None, read: tuple[str, str | None]
) -> None:
    await _left_up(cache, owner)
    await cache.set(connections.ALIVE + "elsewhere", True, ttl=60)
    [record] = await history()
    assert (record["state"], record["ended"]) == read


@pytest.mark.parametrize("kind", ["sse", "websocket"])
async def test_returning_after_a_server_restart_is_the_same_connection(
    cache: CacheService, kind: str
) -> None:
    """An event stream's retry names it; a WebSocket is known by who it is."""
    left = await _left_up(cache, "gone", _sse if kind == "sse" else _ws)

    await (_sse(last_id=left) if kind == "sse" else _ws())

    [record] = await history()
    assert record["id"] == left and record["reconnects"] == 1
    assert [(w, d) for _, w, d in record["events"][1:3]] == [
        ("dropped", "server went away"),
        ("reconnected", "after a server restart"),
    ]


async def test_the_heartbeat_marks_this_process_alive(cache: CacheService) -> None:
    await connections.heartbeat()
    assert await cache.get(connections.ALIVE + connections.BOOT) is True
