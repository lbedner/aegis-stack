"""One door for what outside systems send: checked before it is read, taken
once, and handed to whoever listens, whose work is never done in the request.

``demo`` is a source a plugin would bring, declared in its ``event_hooks.py``.
"""

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
import pytest

from app.components.backend.api import webhooks as door
from app.core import schedule, secrets, webhooks
from tests._secret_settings import use_store
from tests._webhooks import SECRET, signature

DEMO = "/api/v1/webhooks/demo"
BODY = b'{"place": "here"}'
HOOKS = """
import json
from app.core.secrets import Secret
from app.core.webhooks import Event, Listener, Source, signed

DONE = []

def read(headers, body):
    return Event(headers["x-id"], headers["x-event"], json.loads(body)["place"])

async def find(event):
    if event.place == "broken":
        raise RuntimeError("could not look")
    return [1, 2] if event.place == "here" else []

async def demo_each(item):
    DONE.append(item)

SECRETS = (Secret("DEMO_WEBHOOK_SECRET", owner="Demo"),)
DEMO = Source("demo", "DEMO_WEBHOOK_SECRET", signed("x-signature"), read)
LISTENERS = (Listener(DEMO, frozenset({"changed"}), find, demo_each),)
"""


@pytest.fixture(autouse=True)
def demo(
    fake_service: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> Iterator[dict[str, str]]:
    """A part that listens to ``demo``, and the secrets kept, its own set."""
    webhooks.listeners.cache_clear()
    fake_service("demo_part", event_hooks=HOOKS)
    store = use_store(monkeypatch)
    store.values["DEMO_WEBHOOK_SECRET"] = SECRET
    yield store.values
    webhooks.listeners.cache_clear()


def _sent(client: TestClient, body: bytes = BODY, **headers: str) -> Any:
    said = {"x-id": "1", "x-event": "changed", "x-signature": signature(body)}
    return client.post(
        DEMO,
        content=body,
        headers=said | {k.replace("_", "-"): v for k, v in headers.items()},
    )


def test_an_event_is_handed_to_who_listens_for_it(
    client: TestClient, handed: list[Any]
) -> None:
    answer = _sent(client)

    assert (answer.status_code, answer.json()) == (202, {"handed": 2})
    assert handed == [("demo_each", 1), ("demo_each", 2)]


def test_one_nobody_listens_for_is_taken_and_does_nothing(
    client: TestClient, handed: list[Any]
) -> None:
    elsewhere = b'{"place": "elsewhere"}'
    assert _sent(client, x_event="ping").json() == {"handed": 0}
    assert _sent(client, elsewhere, x_id="2").json() == {"handed": 0}
    assert handed == []


@pytest.mark.parametrize(
    "said", ["", "sha256=0", "sha256=\xe9", signature(BODY, "a guess")]
)
def test_a_wrong_signature_is_refused_before_it_is_read(
    client: TestClient,
    handed: list[Any],
    monkeypatch: pytest.MonkeyPatch,
    said: str,
) -> None:
    def unread(*_: object) -> None:
        raise AssertionError("read before it was checked")

    monkeypatch.setattr(webhooks, "take", unread)
    answer = client.post(
        DEMO,
        content=BODY,
        headers={
            "x-id": "1",
            "x-event": "changed",
            "x-signature": said.encode("latin-1"),
        },
    )
    assert answer.status_code == 401
    assert handed == []


def test_with_no_secret_set_every_event_is_refused(
    client: TestClient, handed: list[Any], demo: dict[str, str]
) -> None:
    demo.clear()
    unset = client.post(
        DEMO, content=BODY, headers={"x-signature": signature(BODY, "")}
    )
    assert unset.status_code == 401
    assert "DEMO_WEBHOOK_SECRET" in unset.json()["detail"]
    assert handed == []


def test_an_unknown_source_is_not_found(client: TestClient) -> None:
    assert client.post("/api/v1/webhooks/nowhere", content=BODY).status_code == 404


def test_a_body_that_says_it_is_too_big_is_refused(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(door, "MOST_BYTES", len(BODY) - 1)
    assert _sent(client).status_code == 413


def test_a_body_that_never_says_how_big_it_is_is_refused_too(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sent in chunks, it has no length."""
    monkeypatch.setattr(door, "MOST_BYTES", 10)
    answer = client.post(DEMO, content=(b"12345" for _ in range(100)))
    assert answer.status_code == 413


def test_a_repeat_is_dropped(client: TestClient, handed: list[Any]) -> None:
    _sent(client)
    again = _sent(client)

    assert (again.status_code, again.json()) == (202, {"handed": 0})
    assert len(handed) == 2


def test_one_that_could_not_be_handed_on_can_be_sent_again(
    client: TestClient, handed: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sender is told it failed, and its next try is no repeat."""
    works = webhooks._hand

    async def down(*_: object) -> None:
        raise ConnectionError("the queue is down")

    monkeypatch.setattr(webhooks, "_hand", down)
    with pytest.raises(ConnectionError):
        _sent(client)
    monkeypatch.setattr(webhooks, "_hand", works)
    assert _sent(client).json() == {"handed": 2}


def test_one_that_does_not_read_is_refused(client: TestClient) -> None:
    assert _sent(client, b"payload=form").status_code == 400


async def test_a_cache_that_is_down_costs_a_repeat_never_the_event(
    monkeypatch: pytest.MonkeyPatch, handed: list[Any]
) -> None:
    class Down:
        async def claim(self, key: str, ttl: int) -> bool:
            raise ConnectionError("no cache")

    monkeypatch.setattr(webhooks, "get_cache", Down)
    source = webhooks.source_named("demo")
    assert source is not None
    assert await webhooks.take(source, webhooks.Event("1", "changed", "here")) == 2


def test_what_a_source_signs_with_is_a_secret_like_any_other() -> None:
    """Declared where the source is, so it can be kept in the store."""
    names = {entry.name for entry in secrets.collect()}
    assert "DEMO_WEBHOOK_SECRET" in names
    assert {x.source.secret for x in webhooks.listeners()} <= names


async def test_with_no_worker_the_work_is_done_here_after_the_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.core import concurrency

    monkeypatch.setattr(schedule, "QUEUED", False)
    (listener,) = [x for x in webhooks.listeners() if x.app_service == "demo_part"]
    done = listener.each.__globals__["DONE"]

    await webhooks._hand(listener, 7)
    assert done == []
    for task in list(concurrency._background):
        if task.get_name() == "demo_each":
            await task
    assert done == [7]


async def test_with_a_worker_it_is_a_task_of_the_system_queue(
    queued: list[tuple[object, ...]],
) -> None:
    (listener,) = [x for x in webhooks.listeners() if x.app_service == "demo_part"]
    await webhooks._hand(listener, 7)
    assert queued == [("demo_each", "system", 7)]


def test_what_listens_here_is_a_task_the_worker_has() -> None:
    """A name the worker does not register would be queued and run never."""
    registry = pytest.importorskip("app.components.worker.registry")
    names = {x.handed_to for x in webhooks.listeners() if x.app_service != "demo_part"}
    assert names <= set(registry.queue_tasks("system"))
