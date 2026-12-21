"""A hearing server you run (``app/core/hearing_server.py``), speaches
first: what it answers about itself, and its models loaded or unloaded.
The server is a stub; the real client's requests are answered in the test."""

from pathlib import Path
import time
from typing import Any

import pytest

from app.core import hearing_server, speech_server
from app.core.hearing_server import Fetch
from tests._speech_server import (
    HALFWAY,
    HALFWAY_SAID,
    MB,
    PARAKEET,
    SPEACHES,
    WHISPER,
    serving,
)

URL = "http://localhost:8010/v1"


async def test_a_reading_has_its_models_and_those_in_memory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent = serving(monkeypatch, SPEACHES)

    reading = await hearing_server.read(URL)

    assert reading.available
    assert reading.models == sorted([PARAKEET, WHISPER])
    assert reading.loaded == [PARAKEET]
    # Hearing models only: speaches serves speech and embeddings too.
    [listed] = [r for r in sent if r.url.path == "/v1/models"]
    assert listed.url.params["task"] == "automatic-speech-recognition"


async def test_only_its_hearing_models_count_as_in_memory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """speaches holds its voice-activity model in memory beside the one it
    transcribes with; that one is not a hearing model it lists."""
    serving(
        monkeypatch, SPEACHES | {"/api/ps": {"models": [PARAKEET, "silero_vad_v5"]}}
    )

    reading = await hearing_server.read(URL)

    assert reading.loaded == [PARAKEET]


async def test_a_server_without_speaches_own_routes_still_lists_its_models(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Any OpenAI-compatible hearing server: what is in memory goes unsaid."""
    serving(monkeypatch, {"/v1/models": SPEACHES["/v1/models"]})

    reading = await hearing_server.read(URL)

    assert reading.available


async def test_a_server_answering_its_own_page_for_speaches_route_still_lists(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A server that answers every path with a web page: what is in memory
    goes unsaid, and its models are still listed."""
    serving(monkeypatch, {"/v1/models": SPEACHES["/v1/models"], "/api/ps": b"<html>"})

    reading = await hearing_server.read(URL)

    assert reading.available and reading.loaded is None
    assert reading.loaded is None


async def test_a_server_down_is_read_as_down(monkeypatch: pytest.MonkeyPatch) -> None:
    serving(monkeypatch, {})

    reading = await hearing_server.read(URL)

    assert not reading.available
    assert reading.error


@pytest.mark.parametrize(("action", "method"), [("load", "POST"), ("unload", "DELETE")])
async def test_a_model_is_loaded_or_unloaded(
    monkeypatch: pytest.MonkeyPatch, action: str, method: str
) -> None:
    sent = serving(monkeypatch, {f"{method} /api/ps/{PARAKEET}": 200})

    await hearing_server.move(URL, action, PARAKEET)

    [request] = sent
    assert (request.method, request.url.path) == (method, f"/api/ps/{PARAKEET}")


async def test_a_move_it_refuses_says_why(monkeypatch: pytest.MonkeyPatch) -> None:
    serving(monkeypatch, {})

    with pytest.raises(speech_server.SpeechServerError, match="404"):
        await hearing_server.move(URL, "unload", PARAKEET)
    with pytest.raises(ValueError, match="load or unload"):
        await hearing_server.move(URL, "pull", PARAKEET)


def test_its_figures_say_what_it_holds() -> None:
    reading = hearing_server.HearingServerReading(
        base_url=URL, available=True, models=[PARAKEET, WHISPER], loaded=[PARAKEET]
    )

    assert hearing_server.figures(reading) == [("Models", "2"), ("In memory", "1")]


def _blobs(cache: Path, model: str) -> Path:
    """Where the Hub's client keeps ``model``'s files in ``cache``."""
    blobs = cache / f"{hearing_server.HUB}{model.replace('/', '--')}" / "blobs"
    blobs.mkdir(parents=True)
    return blobs


@pytest.fixture
def held(monkeypatch: pytest.MonkeyPatch) -> dict[str, tuple[int, int, float]]:
    """What each file mid-fetch holds, by its name: the bytes on disk, the
    size it says it is, when it was last written. Given, not written: not
    every filesystem a test runs on keeps a part-written file as one."""
    files: dict[str, tuple[int, int, float]] = {}
    monkeypatch.setattr(hearing_server, "_held", lambda blob: files[blob.name])
    return files


@pytest.fixture
def arriving(tmp_path: Path, held: dict[str, tuple[int, int, float]]) -> Path:
    """speaches' cache with a file of Parakeet mid-fetch, as the Hub's
    client keeps one: sized whole (10 MB) as it starts, a tenth on disk."""
    blobs = _blobs(tmp_path, PARAKEET)
    (blobs / "9a22d372.incomplete").touch()
    (blobs / "fc43e1c7").write_bytes(b"whole")  # one that has landed
    held["9a22d372.incomplete"] = (MB, 10 * MB, time.time())
    return tmp_path


def test_a_model_still_arriving_is_read_with_how_much_has(arriving: Path) -> None:
    """speaches fetched a new version of its model on a call's first words:
    five minutes of nothing heard, and its page said it held no model, the
    words it says of a server that never had one (2026-12-16)."""
    _blobs(arriving, WHISPER)

    found = hearing_server.fetching(arriving)

    # The one with nothing arriving is not among them.
    assert found == {PARAKEET: Fetch(arrived=MB, of=10 * MB)}


def test_a_models_files_are_counted_together(
    arriving: Path, held: dict[str, tuple[int, int, float]]
) -> None:
    """One sized whole and one that grows as it comes: what is on disk of
    both, of what both say they are."""
    (
        arriving
        / f"{hearing_server.HUB}{PARAKEET.replace('/', '--')}/blobs/b.incomplete"
    ).touch()
    held["b.incomplete"] = (MB, MB, time.time())

    found = hearing_server.fetching(arriving)

    assert found == {PARAKEET: Fetch(arrived=2 * MB, of=11 * MB)}


def test_a_file_that_grows_as_it_comes_does_not_say_of_how_much(
    arriving: Path, held: dict[str, tuple[int, int, float]]
) -> None:
    held["9a22d372.incomplete"] = (MB, MB, time.time())

    assert hearing_server.fetching(arriving) == {PARAKEET: Fetch(arrived=MB)}


def test_a_fetch_cut_short_is_not_one_arriving(
    arriving: Path, held: dict[str, tuple[int, int, float]]
) -> None:
    """The Hub's client leaves the file to pick up later, and offline it
    never does: it would read as downloading for good, the model's row
    without its buttons and a dead server not said to be down."""
    long_ago = time.time() - hearing_server.LIVE_SECONDS - 1
    held["9a22d372.incomplete"] = (MB, 10 * MB, long_ago)

    assert hearing_server.fetching(arriving) == {}


def test_a_file_on_disk_says_what_it_holds_its_size_and_when(tmp_path: Path) -> None:
    (tmp_path / "blob").write_bytes(b"x" * 4096)

    on_disk, size, written = hearing_server._held(tmp_path / "blob")

    assert (on_disk, size) == (4096, 4096)
    assert time.time() - written < 60


def test_nothing_is_said_of_a_fetch_where_the_cache_is_not_seen(tmp_path: Path) -> None:
    assert hearing_server.fetching(tmp_path / "not-mounted") == {}


@pytest.mark.parametrize(
    ("fetch", "said"),
    [
        (HALFWAY, HALFWAY_SAID),
        # A file that grows as it arrives does not say how big it will be.
        (Fetch(arrived=39 * MB), "39.0 MB so far"),
    ],
)
def test_a_fetch_says_how_far_it_is(fetch: Fetch, said: str) -> None:
    assert hearing_server.progress(fetch) == said


@pytest.mark.parametrize("answers", [{}, SPEACHES])
async def test_a_reading_says_what_is_arriving_answered_or_not(
    monkeypatch: pytest.MonkeyPatch, arriving: Path, answers: dict[str, Any]
) -> None:
    """speaches fetches its first model before it serves anything."""
    monkeypatch.setattr(hearing_server, "MODELS_DIR", arriving)
    serving(monkeypatch, answers)

    reading = await hearing_server.read(URL)

    assert reading.available == bool(answers)
    assert list(reading.fetching) == [PARAKEET]


@pytest.mark.parametrize(
    ("reading", "busy"),
    [
        # Down, or up with none to hear with: the fetch is why.
        (
            dict(available=False, models=[]),
            f"is downloading its model ({HALFWAY_SAID})",
        ),
        (dict(models=[]), f"is downloading its model ({HALFWAY_SAID})"),
        # One it holds still hears while another arrives.
        (dict(models=[PARAKEET]), None),
        (dict(models=[], fetching={}), None),
    ],
)
def test_a_server_with_no_model_and_one_arriving_is_busy(
    reading: dict[str, Any], busy: str | None
) -> None:
    given = dict(base_url=URL, available=True, fetching={WHISPER: HALFWAY}) | reading

    assert hearing_server.HearingServerReading(**given).busy == busy
