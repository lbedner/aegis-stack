"""The inference API (``api/inference.py``): each server as it answers, a
line said in a voice, a model loaded or unloaded, and the text engine's own
library and metrics. Its Overseer page plays and moves through it; the
``inference`` CLI calls the same clients. They are faked here; their own
requests are ``tests/core/test_speech_server.py``'s."""

from collections.abc import Callable
from types import ModuleType
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.core import hearing_server, speech_server
from tests import _fake_ollama, _fake_splash
from tests._audit import as_admin
from tests._fake_ollama import (
    HEARING_READY,
    PARAKEET,
    RUNNING,
    SHELF,
    SPEECH_READY,
    FakeClient,
    hearing,
    metered,
    serve,
    shelved,
    speaking,
)

API = "/api/v1/inference"
MODELS = f"{API}/models"

# A fake of what the route calls: given ``monkeypatch``, the asks made of it.
Fake = Callable[[pytest.MonkeyPatch], list[tuple[str, ...]]]


def library(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
    return shelved(monkeypatch, SHELF)


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    """The app without its startup: the servers it reads are faked."""
    return TestClient(app)


@pytest.fixture
def admin(client: TestClient) -> TestClient:
    return as_admin(client)


@pytest.mark.parametrize(
    ("fake", "server", "said"),
    [
        (speaking, "speech", {"voices": SPEECH_READY.voices}),
        (hearing, "hearing", {"loaded": HEARING_READY.loaded}),
    ],
)
def test_the_reading_is_the_servers(
    admin: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    fake: Fake,
    server: str,
    said: dict[str, Any],
) -> None:
    fake(monkeypatch)

    answer = admin.get(f"{API}/{server}")

    assert answer.status_code == 200
    assert said.items() <= answer.json().items()


@pytest.mark.parametrize(
    ("server", "setting"),
    [("speech", "SPEECH_BASE_URL"), ("hearing", "HEARING_BASE_URL")],
)
def test_without_a_server_it_says_how_to_set_one(
    admin: TestClient, server: str, setting: str
) -> None:
    answer = admin.get(f"{API}/{server}")

    assert answer.status_code == 404
    assert setting in answer.json()["detail"]


@pytest.mark.parametrize(
    ("asked", "line"), [({"text": "Hi."}, "Hi."), ({}, speech_server.LINE)]
)
def test_a_line_is_said_as_an_mp3(
    admin: TestClient, monkeypatch: pytest.MonkeyPatch, asked: dict[str, str], line: str
) -> None:
    """A voice played alone says the sample line."""
    said = speaking(monkeypatch)

    answer = admin.get(f"{API}/speech/say", params={"voice": "af_heart", **asked})

    assert answer.status_code == 200
    assert (answer.headers["content-type"], answer.content) == ("audio/mpeg", b"ID3")
    assert said == [("say", line, "af_heart")]


MOVES: list[tuple[Fake, str, tuple[str, ...]]] = [
    *[(speaking, f"speech/{to}", ("move", to)) for to in speech_server.ACTIONS],
    *[
        (hearing, f"hearing/{to}/{PARAKEET}", ("move", to, PARAKEET))
        for to in ("load", "unload")
    ],
    # Warmed before a call needs it, or freed: as Overseer > Models does.
    *[
        (serve, f"model/{to}/{RUNNING.name}", (to, RUNNING.name))
        for to in ("load", "unload")
    ],
]


@pytest.mark.parametrize(("fake", "path", "call"), MOVES)
def test_a_model_is_moved(
    admin: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    fake: Fake,
    path: str,
    call: tuple[str, ...],
) -> None:
    asked = fake(monkeypatch)

    assert admin.post(f"{API}/{path}").status_code == 204
    assert asked == [call]


@pytest.mark.parametrize(
    ("fake", "path"),
    [
        *[(fake, path) for fake, path, _ in MOVES],
        (library, "models/fetch/owner/Next:Q4"),
        (library, "models/remove/owner/Here-4bit"),
    ],
)
def test_a_change_is_an_operators(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, fake: Fake, path: str
) -> None:
    """This client is none (``get_admin_actor``): signed out where there is
    auth, not on loopback where there is none."""
    asked = fake(monkeypatch)

    assert client.post(f"{API}/{path}").status_code in (401, 403)
    assert asked == []


@pytest.mark.parametrize(
    ("fake", "path", "status"),
    [
        (speaking, "speech/delete", 404),
        (hearing, f"hearing/pull/{PARAKEET}", 404),
        (serve, f"model/delete/{RUNNING.name}", 404),
        (library, "models/grow/owner/Next", 422),
    ],
)
def test_no_other_action_reaches_the_server(
    admin: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    fake: Fake,
    path: str,
    status: int,
) -> None:
    asked = fake(monkeypatch)

    assert admin.post(f"{API}/{path}").status_code == status
    assert asked == []


@pytest.mark.parametrize(
    ("fake", "server", "path", "flag", "status"),
    [
        (speaking, speech_server, "speech/unload", "ALLOW_DEV_UNLOAD", 409),
        (hearing, hearing_server, f"hearing/unload/{PARAKEET}", None, 502),
    ],
)
def test_a_refusal_is_the_servers_fault_unless_a_flag_is_why(
    admin: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    fake: Fake,
    server: ModuleType,
    path: str,
    flag: str | None,
    status: int,
) -> None:
    """A flag left off is told to be turned on."""
    said = speech_server.left_off([flag]) if flag else "It refused (404)."

    async def refused(*_: str) -> None:
        raise speech_server.SpeechServerError(said, flag)

    fake(monkeypatch)
    monkeypatch.setattr(server, "move", refused)

    answer = admin.post(f"{API}/{path}")

    assert (answer.status_code, answer.json()["detail"]) == (status, said)


def test_a_move_the_text_engine_refuses_is_a_502(
    admin: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    serve(monkeypatch)
    monkeypatch.setattr(FakeClient, "loaded", False)

    assert admin.post(f"{API}/model/unload/{RUNNING.name}").status_code == 502


def test_every_engine_is_in_the_status(
    admin: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As Overseer's overview lists them."""
    speaking(monkeypatch)
    serve(monkeypatch)

    answer = admin.get(API)

    assert answer.status_code == 200
    rows = {r["id"]: r for r in answer.json()["engines"]}
    assert set(rows) >= {"ollama", speech_server.SLUG}
    assert rows["ollama"]["loaded"][0]["name"] == RUNNING.name
    assert answer.json()["reported_bytes"] == RUNNING.size_vram


def test_the_text_engines_own_metrics(
    admin: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    metered(monkeypatch, "splash", _fake_splash.ROUTES)

    answer = admin.get(f"{API}/metrics")

    assert answer.status_code == 200
    assert answer.json()["requests_completed"] == 101
    assert answer.json()["memory_pressure"] == "normal"


def test_an_engine_without_metrics_is_a_404_saying_so(
    admin: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    metered(monkeypatch, "ollama", _fake_ollama.ROUTES)

    answer = admin.get(f"{API}/metrics")

    assert answer.status_code == 404
    assert "Ollama" in answer.json()["detail"]


def test_the_library_is_what_the_host_side_says(
    admin: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    library(monkeypatch)
    assert admin.get(MODELS).json()["serving"] == SHELF.serving
    [found] = admin.get(f"{MODELS}/search", params={"q": "found"}).json()
    assert found["model"] == "owner/Found-4bit"
    down = admin.get(f"{MODELS}/search", params={"q": "down"})
    assert down.status_code == 502

    shelved(monkeypatch, None)
    assert admin.get(MODELS).status_code == 409


def test_a_model_is_asked_for_and_a_refusal_said(
    admin: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = library(monkeypatch)

    assert admin.post(f"{MODELS}/fetch/owner/Next:Q4").status_code == 202
    refused = admin.post(f"{MODELS}/remove/{SHELF.serving}")

    assert asked == [("fetch", "owner/Next:Q4")]
    assert (refused.status_code, refused.json()["detail"]) == (
        409,
        f"serving {SHELF.serving}",
    )


def test_an_engine_without_a_library_says_how_it_takes_a_model(
    admin: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    serve(monkeypatch)

    answer = admin.get(MODELS)

    assert answer.status_code == 404
    assert "ollama pull" in answer.json()["detail"]
