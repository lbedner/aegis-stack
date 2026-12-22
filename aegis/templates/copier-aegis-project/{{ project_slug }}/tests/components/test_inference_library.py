"""An engine's model library (``inference.library``): what its host side has
and offers, a model downloaded or removed there when the app asks, while the
one it serves keeps serving; and Splash's, through the installer it ships."""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import suppress
import json
import os
from pathlib import Path
import sys
import time
from typing import Any

import httpx
import pytest

from app.components.inference import library
from app.components.inference.engine import host_file
from app.components.inference.librarian import Librarian
from app.components.inference.library import (
    LIBRARY,
    Held,
    LibraryError,
    ModelLibrary,
    Offer,
    Shelf,
)
from app.components.inference.ollama import OllamaEngine
from app.components.inference.splash import SplashEngine
from app.components.inference.splash_library import SplashLibrary
from tests._fake_ollama import GB

SERVING, HERE, WANTED = "owner/Serving-4bit", "owner/Here-4bit", "owner/Wanted-4bit"
NEXT = "owner/Next-4bit"  # selected, and not started yet


class FakeLibrary(ModelLibrary):
    """Models on a host that has two and suggests a third; a download waits
    until the test lets it go on."""

    TAGS = ("mlx",)

    def __init__(self) -> None:
        self.models = {SERVING: 20 * GB, HERE: 10 * GB, NEXT: 9 * GB}
        self.librarian: Librarian | None = None
        self.go_on = asyncio.Event()
        self.fails = ""
        self.stopped = False

    async def held(self) -> list[Held]:
        return [Held(model=m, size=s) for m, s in self.models.items()]

    async def suggested(self) -> list[Offer]:
        return [Offer(model=WANTED, name="Wanted", size=25 * GB)]

    def folder(self) -> Path:
        return Path.cwd()

    async def fetch(self, model: str, said: Callable[[int, int], None]) -> None:
        said(5 * GB, 25 * GB)
        try:
            await self.go_on.wait()
        except asyncio.CancelledError:
            self.stopped = True
            raise
        if self.fails:
            raise LibraryError(self.fails)
        self.models[model] = 25 * GB

    async def remove(self, model: str) -> None:
        del self.models[model]


@pytest.fixture
async def host(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> AsyncIterator[FakeLibrary]:
    """Splash's host side running beside the app, on a fake library, with
    100 GB free and 48 of memory."""
    monkeypatch.chdir(tmp_path)
    fake = FakeLibrary()
    monkeypatch.setattr(SplashEngine, "library", classmethod(lambda cls: fake))

    async def can(cls: type[SplashEngine], model: str) -> str | None:
        return "needs a newer Splash" if "Newer" in model else None

    monkeypatch.setattr(SplashEngine, "cannot_serve", classmethod(can))
    monkeypatch.setattr("app.components.inference.librarian.BEAT_SECONDS", 0.01)
    monkeypatch.setattr(
        "app.components.inference.librarian._machine",
        lambda folder: (48 * GB, 100 * GB),
    )

    async def needed() -> set[str]:
        return {SERVING, NEXT}

    librarian = Librarian(SplashEngine, lambda: SERVING, needed)
    fake.librarian = librarian
    running = asyncio.create_task(librarian.run())
    await _until(lambda shelf: len(shelf.held) == 3)
    yield fake
    running.cancel()
    with suppress(asyncio.CancelledError):
        await running


async def _until(said: Callable[[Shelf], bool]) -> Shelf:
    async with asyncio.timeout(5):
        while True:
            shelf = await library.read(SplashEngine)
            if shelf is not None and said(shelf):
                return shelf
            await asyncio.sleep(0.005)


async def test_it_says_what_it_has_offers_and_serves(host: FakeLibrary) -> None:
    shelf = await _until(lambda s: True)

    assert {m.model for m in shelf.held} == {SERVING, HERE, NEXT}
    assert [o.model for o in shelf.suggested] == [WANTED]
    assert (shelf.serving, shelf.memory, shelf.free) == (SERVING, 48 * GB, 100 * GB)


async def test_a_download_says_how_far_it_is_then_the_model_is_there(
    host: FakeLibrary,
) -> None:
    """The model serving is never touched: a download only adds one."""
    await library.ask(SplashEngine, "fetch", WANTED)
    shelf = await _until(lambda s: s.fetching is not None)
    assert shelf.fetching is not None
    assert (shelf.fetching.model, shelf.fetching.arrived) == (WANTED, 5 * GB)
    assert shelf.serving == SERVING

    with pytest.raises(LibraryError, match="downloading"):
        await library.ask(SplashEngine, "fetch", "owner/Another-4bit")

    host.go_on.set()
    shelf = await _until(lambda s: s.fetching is None)
    assert WANTED in {m.model for m in shelf.held} and shelf.failed is None


async def test_a_download_can_be_cancelled(host: FakeLibrary) -> None:
    await library.ask(SplashEngine, "fetch", WANTED)
    await _until(lambda s: s.fetching is not None)

    await library.ask(SplashEngine, "cancel", WANTED)
    shelf = await _until(lambda s: s.fetching is None)

    assert host.stopped and shelf.failed is None
    assert WANTED not in {m.model for m in shelf.held}


async def test_a_cancel_late_for_its_download_leaves_the_next(
    host: FakeLibrary,
) -> None:
    await library.ask(SplashEngine, "fetch", WANTED)
    await _until(lambda s: s.fetching is not None)
    late = library.Ask(action="cancel", model="owner/Before-4bit")
    host_file(SplashEngine.NAME, "ask").write_text(late.model_dump_json())
    async with asyncio.timeout(5):
        while host_file(SplashEngine.NAME, "ask").exists():
            await asyncio.sleep(0.005)

    assert not host.stopped


async def test_a_download_that_fails_says_why(host: FakeLibrary) -> None:
    host.fails = "no family of models Splash serves"
    host.go_on.set()
    await library.ask(SplashEngine, "fetch", WANTED)

    shelf = await _until(lambda s: s.failed is not None)

    assert shelf.failed is not None
    assert (shelf.failed.model, shelf.failed.why) == (WANTED, host.fails)


async def test_a_model_is_removed_but_never_the_one_serving(host: FakeLibrary) -> None:
    """Nor the one it starts next, or falls back to."""
    for kept in (SERVING, NEXT):
        with pytest.raises(LibraryError, match="use another"):
            await library.ask(SplashEngine, "remove", kept)

    await library.ask(SplashEngine, "remove", HERE)
    shelf = await _until(lambda s: len(s.held) == 2)

    assert {m.model for m in shelf.held} == {SERVING, NEXT}


async def test_one_selected_since_it_was_asked_is_kept_and_says_so(
    host: FakeLibrary,
) -> None:
    wanted = library.Ask(action="remove", model=NEXT)
    host_file(SplashEngine.NAME, "ask").write_text(wanted.model_dump_json())

    shelf = await _until(lambda s: s.failed is not None)

    assert shelf.failed is not None and "use another" in shelf.failed.why
    assert shelf.has(NEXT)


async def test_a_selection_is_downloaded_before_it_is_started(
    host: FakeLibrary,
) -> None:
    """False while it comes, True once it is here; None, once, where it did
    not come, so what serves stays."""
    assert host.librarian is not None
    assert await host.librarian.brought(HERE) is True
    assert await host.librarian.brought(WANTED) is False
    await _until(lambda s: s.fetching is not None)
    assert await host.librarian.brought(WANTED) is False
    host.go_on.set()
    await _until(lambda s: s.has(WANTED))
    assert await host.librarian.brought(WANTED) is True

    host.fails = "no family of models Splash serves"
    assert await host.librarian.brought("owner/Odd") is False
    await _until(lambda s: s.failed is not None and s.fetching is None)
    assert await host.librarian.brought("owner/Odd") is None
    assert await host.librarian.brought("owner/Odd") is None  # and not again
    host.models["owner/Odd"] = GB
    assert await host.librarian.brought("owner/Odd") is True

    assert await host.librarian.brought("owner/not/one") is None
    assert "owner/repo" in str(host.librarian.failed)


async def test_stopped_while_a_download_is_being_cancelled_it_stops(
    host: FakeLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The installer takes a moment to end: its cleanup runs, and this does
    not go on as though it had not been stopped."""
    cleaned = asyncio.Event()

    async def fetch(model: str, said: Callable[[int, int], None]) -> None:
        try:
            await asyncio.sleep(60)
        finally:
            await asyncio.sleep(0.1)
            cleaned.set()

    monkeypatch.setattr(host, "fetch", fetch)

    async def needed() -> set[str]:
        return set()

    librarian = Librarian(SplashEngine, lambda: SERVING, needed)
    librarian._begin(library.Ask(action="fetch", model=WANTED))
    await asyncio.sleep(0)
    cancelling = asyncio.create_task(librarian._cancel())
    await asyncio.sleep(0.02)
    cancelling.cancel()
    with pytest.raises(asyncio.CancelledError):
        await cancelling
    await librarian._cancel()

    assert cleaned.is_set()


async def test_an_ask_never_written_does_not_block_the_next(
    host: FakeLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.components.inference.librarian.WRITE_SECONDS", 0.02)
    empty = host_file(SplashEngine.NAME, "ask")
    empty.touch()
    async with asyncio.timeout(5):
        while empty.exists():
            await asyncio.sleep(0.01)
    await library.ask(SplashEngine, "remove", HERE)


@pytest.mark.parametrize(
    ("action", "model", "why"),
    [
        ("fetch", "owner/Newer-4bit", "needs a newer Splash"),
        ("fetch", HERE, "already"),
        ("fetch", "--models", "owner/repo"),
        ("fetch", "owner/../../etc", "owner/repo"),
        ("remove", "owner/Nowhere-4bit", "not on"),
        ("cancel", WANTED, "not downloading"),
    ],
)
async def test_what_cannot_be_done_is_refused_before_it_is_asked(
    host: FakeLibrary, action: str, model: str, why: str
) -> None:
    with pytest.raises(LibraryError, match=why):
        await library.ask(SplashEngine, action, model)

    assert not host_file(SplashEngine.NAME, "ask").exists()


async def test_with_no_host_side_there_is_nothing_to_ask(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Never started, or gone without a word: what it last said is old."""
    monkeypatch.chdir(tmp_path)
    assert await library.read(SplashEngine) is None
    with pytest.raises(LibraryError, match="make splash"):
        await library.ask(SplashEngine, "fetch", WANTED)

    said = host_file(SplashEngine.NAME, LIBRARY)
    said.write_text(Shelf(memory=1, free=1).model_dump_json())
    assert await library.read(SplashEngine) is not None
    long_ago = time.time() - 3600
    os.utime(said, (long_ago, long_ago))
    assert await library.read(SplashEngine) is None


def test_an_engine_without_a_library_has_none() -> None:
    assert OllamaEngine.library() is None


async def test_the_hub_is_searched_for_what_the_engine_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[httpx.Request] = []

    def hub(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        found: list[dict[str, Any]] = [
            {
                "id": "owner/Found-4bit",
                "downloads": 7,
                "gated": False,
                "safetensors": {"totalFileSize": 19 * GB},
                "createdAt": "2026-12-19T04:28:35.000Z",
                "lastModified": "2026-12-20T17:08:16.000Z",
            },
            {"id": "owner/Gated-4bit", "downloads": 3, "gated": "manual"},
        ]
        return httpx.Response(200, json=found)

    monkeypatch.setattr(library, "_transport", httpx.MockTransport(hub))

    found = await library.search(SplashEngine, "glimmer 1.5")

    assert [(o.model, o.size, o.gated) for o in found] == [
        ("owner/Found-4bit", 19 * GB, False),
        ("owner/Gated-4bit", None, True),
    ]
    first, second = found
    assert first.released and first.updated and second.released is None
    assert (first.released.day, first.updated.day) == (19, 20)
    params = asked[0].url.params
    assert {"createdAt", "lastModified"} <= set(params.get_list("expand[]"))
    assert (params["search"], params["filter"]) == ("glimmer 1.5", "mlx")


async def test_a_hub_that_does_not_answer_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    down = httpx.MockTransport(lambda request: httpx.Response(503))
    monkeypatch.setattr(library, "_transport", down)
    with pytest.raises(LibraryError, match="Hugging Face"):
        await library.search(SplashEngine, "glimmer")


INSTALLER = """
import json, sys
def say(**event): print(json.dumps(event), flush=True)
model, command = sys.argv[sys.argv.index("--model") + 1], sys.argv[-1]
if "Bad" in model:
    say(event="error", kind=None, message="no family Splash serves")
    sys.exit(1)
if "prepare" in sys.argv:
    print("Preparing the model")
    say(event="download", repo=model, done=1, total=10)
    say(event="download", repo="owner/Draft", done=2, total=4)
    say(event="prepared", outcome="installed")
"""


@pytest.fixture
def splash(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> SplashLibrary:
    """A Splash as it is installed: its launcher in ``bin``, and beside it
    the installer it ships; and a data folder with one model."""
    home = tmp_path / "Cellar"
    install = home / "libexec/install"
    install.mkdir(parents=True)
    (home / "bin").mkdir()
    (install / "models.py").write_text(INSTALLER)
    (install / "suggested-models.tsv").write_text(
        "# MODEL NAME MEMORY SIZE ABOUT\nowner/Repo-GGUF:Q4\tRepo\t36\t25\tImages\n"
    )
    python = home / "libexec/python/bin/python3"
    python.parent.mkdir(parents=True)
    python.symlink_to(sys.executable)
    launcher = home / "bin/splash"
    launcher.write_text("#!/bin/sh\n")
    launcher.chmod(0o755)
    monkeypatch.setenv("PATH", str(launcher.parent))
    monkeypatch.setenv("SPLASH_DATA_DIR", str(tmp_path / "data"))
    models = tmp_path / "data/models"
    assembly = models / ".resolved/abc"
    assembly.mkdir(parents=True)
    # One file on disk is both its text and its vision weights: once.
    for part in ("target", "vision"):
        (assembly / part).mkdir()
        (assembly / part / "a").symlink_to(tmp_path / "blob")
    files = {
        "target/a": {"bytes": 3 * GB},
        "vision/a": {"bytes": 3 * GB},
        "draft/b": {"bytes": GB},
    }
    (assembly / "model.json").write_text(json.dumps({"files": files}))
    (models / "owner").mkdir()
    (models / "owner/Repo-GGUF:Q4").symlink_to(assembly)
    return SplashLibrary()


async def test_splashs_models_are_those_it_installed(splash: SplashLibrary) -> None:
    assert await splash.held() == [Held(model="owner/Repo-GGUF:Q4", size=4 * GB)]


async def test_splashs_suggestions_are_the_ones_it_ships(splash: SplashLibrary) -> None:
    [offer] = await splash.suggested()

    assert (offer.model, offer.name, offer.about) == (
        "owner/Repo-GGUF:Q4",
        "Repo",
        "Images",
    )
    assert (offer.size, offer.memory) == (25 * GB, 36 * 1024**3)


async def test_splashs_installer_downloads_a_model_and_its_draft(
    splash: SplashLibrary,
) -> None:
    """One figure over both: a second repository starting is not a restart."""
    said: list[tuple[int, int]] = []

    await splash.fetch(WANTED, lambda done, total: said.append((done, total)))

    assert said == [(1, 10), (3, 14)]


async def test_splashs_refusal_is_its_own_words(splash: SplashLibrary) -> None:
    with pytest.raises(LibraryError, match="no family Splash serves"):
        await splash.fetch("owner/Bad-4bit", lambda done, total: None)
    with pytest.raises(LibraryError, match="no family Splash serves"):
        await splash.remove("owner/Bad-4bit")


async def test_a_builds_lab_is_who_made_the_model_it_was_built_from(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Not who uploaded the build. Asked once a repository, its variants
    sharing the answer; one the Hub does not know is its owner's."""
    asked: list[str] = []

    def hub(request: httpx.Request) -> httpx.Response:
        repo = request.url.path.removeprefix("/api/models/")
        asked.append(repo)
        if repo == "owner/Gone":
            return httpx.Response(404)
        base = {"models": [{"id": "lab/Model"}]} if repo == "owner/Built" else None
        return httpx.Response(200, json={"id": repo, "baseModels": base})

    monkeypatch.setattr(library, "_transport", httpx.MockTransport(hub))
    monkeypatch.setattr(library, "_labs", {})
    monkeypatch.setattr(library, "_labs_after", 0.0)
    wanted = ["owner/Built:Q4", "owner/Built:Q8", "lab/Own", "owner/Gone", "qwen:7b"]

    for _ in range(2):
        assert await library.labs(wanted) == {
            "owner/Built:Q4": "lab",
            "owner/Built:Q8": "lab",
            "lab/Own": "lab",
            "owner/Gone": "owner",
        }
    assert sorted(asked) == ["lab/Own", "owner/Built", "owner/Gone"]


async def test_a_hub_that_is_down_is_not_asked_again_at_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[str] = []

    def down(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        return httpx.Response(503)

    monkeypatch.setattr(library, "_transport", httpx.MockTransport(down))
    monkeypatch.setattr(library, "_labs", {})
    monkeypatch.setattr(library, "_labs_after", 0.0)

    # Two pages at once, then one more: one of them asks.
    pages = await asyncio.gather(library.labs(["a/B"]), library.labs(["a/B"]))
    assert pages == [{}, {}]
    assert await library.labs(["a/B"]) == {}
    assert len(asked) == 1
