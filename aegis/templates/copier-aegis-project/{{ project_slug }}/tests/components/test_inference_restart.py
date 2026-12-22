"""A restart engine (Splash: it serves the one model it was started on)
kept on the selected model from its host side (``inference.restart``): a
changed selection restarts it, one the installed engine cannot serve leaves
it as it is, and an engine that loads models by name is never restarted.
That the stored selection outranks its ``.env`` model needs the database:
``tests/services/ai/test_llm_service.py``."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import os
from pathlib import Path
import signal
import sys
from types import SimpleNamespace

import pytest

from app.components.inference import restart
from app.components.inference.engine import STARTING, host_file
from app.components.inference.ollama import OllamaEngine
from app.components.inference.splash import SplashEngine
from app.core.config import settings


def _sleeper(model: str) -> list[str]:
    """A stand-in for the engine's serve command: it runs until stopped,
    its model last on its command line."""
    return [sys.executable, "-c", "import time; time.sleep(60)", model]


def _serving(follower: restart.Follower) -> str:
    assert follower.process is not None and follower.process.returncode is None
    return follower.model


async def _no_release(cls: type[SplashEngine]) -> None:
    return None


# What the selection says, as each test sets it.
WANTED: list[str] = []


@pytest.fixture
async def follower(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> AsyncIterator[restart.Follower]:
    """Splash's host side on stand-in processes, its selection said by the
    test (``wanted``), in a folder of its own (what it says for the
    container)."""
    monkeypatch.chdir(tmp_path)
    WANTED[:] = ["owner/First-4bit"]

    async def said() -> str:
        return WANTED[0]

    monkeypatch.setattr(SplashEngine, "installed_version", classmethod(_no_release))
    # Never this machine's own Splash.
    nowhere = classmethod(lambda cls: "http://127.0.0.1:9")
    monkeypatch.setattr(SplashEngine, "configured_url", nowhere)
    found = restart.Follower(SplashEngine, _sleeper, wanted=said)
    await found.start()
    yield found
    await found.stop()


async def test_a_changed_selection_restarts_it_on_the_new_model(
    follower: restart.Follower,
) -> None:
    first = follower.process
    assert _serving(follower) == "owner/First-4bit"

    WANTED[0] = "owner/Second-4bit"
    await follower.step()

    assert _serving(follower) == "owner/Second-4bit"
    assert first is not None and first.returncode is not None  # stopped


async def test_a_selection_it_cannot_serve_leaves_the_old_model_running(
    follower: restart.Follower, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def refuses(cls: type[SplashEngine], model: str) -> str | None:
        return "too new" if "Newer" in model else None

    monkeypatch.setattr(SplashEngine, "cannot_serve", classmethod(refuses))
    first = follower.process
    WANTED[0] = "owner/Newer-4bit"
    await follower.step()

    assert follower.process is first and _serving(follower) == "owner/First-4bit"


async def _dies(follower: restart.Follower) -> None:
    """The engine stops on its own; the next beat finds it so."""
    assert follower.process is not None
    follower.process.kill()
    await follower.process.wait()
    await follower.step()


async def test_a_model_that_will_not_start_falls_back_to_the_last_that_did(
    follower: restart.Follower, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A download or start that fails leaves no engine at all: it goes back
    to the model it last served, and stays there while the selection still
    names the one that failed, until it is selected anew."""
    monkeypatch.setattr(settings, "SPLASH_MODEL", "owner/From-Env-4bit")
    follower.good = follower.model  # it answered on the first
    WANTED[0] = "owner/Broken-4bit"
    await follower.step()
    await _dies(follower)
    assert _serving(follower) == "owner/First-4bit"

    await follower.step()
    assert _serving(follower) == "owner/First-4bit"

    WANTED[0] = "owner/First-4bit"
    await follower.step()
    WANTED[0] = "owner/Broken-4bit"
    await follower.step()
    assert _serving(follower) == "owner/Broken-4bit"


async def test_a_first_model_that_will_not_start_falls_back_to_its_env_model(
    follower: restart.Follower, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing served yet, there is still its .env model to start on; where
    that is the one that stopped, it is gone, and so is its host side."""
    monkeypatch.setattr(settings, "SPLASH_MODEL", "owner/From-Env-4bit")
    await _dies(follower)
    assert _serving(follower) == "owner/From-Env-4bit"

    with pytest.raises(SystemExit):
        await _dies(follower)


async def test_back_on_a_model_it_served_it_stops_saying_it_is_starting(
    follower: restart.Follower, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The marker goes once the model answers, one it served before too:
    left, a Splash that later went down would read as loading for good."""

    async def answers(self: SplashEngine) -> SimpleNamespace:
        return SimpleNamespace(available=True)

    async def synced() -> None:
        return None

    monkeypatch.setattr(SplashEngine, "get_server_status", answers)
    monkeypatch.setattr(restart, "_sync_catalog", synced)
    follower.good = follower.model  # served before this start
    assert await follower.starting.exists()

    await follower.step()

    assert not await follower.starting.exists()


async def test_a_selection_that_does_not_read_is_the_last_one_that_did(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """``make serve`` starts it before the database, which can also go away
    under it: neither is a reset to its .env model. A reset read is."""
    pytest.importorskip("app.services.ai.models.llm")
    from app.core import db

    chosen: list[str | None] = ["owner/Chosen-4bit"]

    @asynccontextmanager
    async def session(read_only: bool = False) -> AsyncIterator[None]:
        if chosen[0] is None:
            raise ConnectionError("no database")
        yield None

    async def wanted(engine: type[SplashEngine], db: None) -> str:
        assert chosen[0] is not None
        return chosen[0]

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(settings, "SPLASH_MODEL", "owner/From-Env-4bit")
    monkeypatch.setattr(db, "get_async_session", session)
    monkeypatch.setattr(restart, "wanted_model", wanted)
    assert await restart.selection(SplashEngine)() == "owner/Chosen-4bit"

    chosen[0] = None
    assert await restart.selection(SplashEngine)() == "owner/Chosen-4bit"

    chosen[0] = "owner/From-Env-4bit"
    assert await restart.selection(SplashEngine)() == "owner/From-Env-4bit"
    monkeypatch.setattr(settings, "SPLASH_MODEL", "owner/New-Env-4bit")
    chosen[0] = None
    assert await restart.selection(SplashEngine)() == "owner/New-Env-4bit"


async def test_stopped_by_make_stop_it_leaves_nothing_saying_it_is_starting(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """``make stop`` sends SIGTERM, which would end it before its cleanup."""

    async def said() -> str:
        return "owner/First-4bit"

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(restart, "selection", lambda engine: said)
    monkeypatch.setattr(SplashEngine, "installed_version", classmethod(_no_release))
    starting = host_file(SplashEngine.NAME, STARTING)
    # A stray SIGTERM (none handled yet) must fail the test, not end the run.
    before = signal.signal(signal.SIGTERM, lambda *_: None)
    try:
        running = asyncio.create_task(restart.follow(SplashEngine, _sleeper))
        async with asyncio.timeout(10):
            while not starting.exists():
                await asyncio.sleep(0.01)
            os.kill(os.getpid(), signal.SIGTERM)
            await running
    finally:
        signal.signal(signal.SIGTERM, before)

    assert not starting.exists()


async def test_its_release_is_said_for_the_container_to_refuse_with(
    follower: restart.Follower, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The container cannot run the engine's binary: the host side says
    which release is installed, beside its pid file, and the engine reads
    it there."""

    async def said(cls: type[SplashEngine]) -> str:
        return "1.9.2"

    monkeypatch.setattr(SplashEngine, "installed_version", classmethod(said))
    await follower.start()
    here = Path.cwd()
    monkeypatch.undo()
    monkeypatch.chdir(here)
    monkeypatch.setenv("PATH", str(here / "nowhere"))

    assert await SplashEngine.installed_version() == "1.9.2"


def test_an_engine_that_loads_by_name_is_never_restarted() -> None:
    with pytest.raises(ValueError):
        restart.Follower(OllamaEngine, _sleeper)


async def test_it_starts_on_its_env_model_where_the_selection_is_too_new(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The selection one the installed engine cannot serve, it starts on its
    .env model; where it can serve neither, nothing starts, and why is said."""

    async def refuses(cls: type[SplashEngine], model: str) -> str | None:
        return f"{model} is too new" if "Newer" in model else None

    async def newer() -> str:
        return "owner/Newer-4bit"

    monkeypatch.setattr(SplashEngine, "cannot_serve", classmethod(refuses))
    monkeypatch.setattr(settings, "SPLASH_MODEL", "owner/From-Env-4bit")
    assert await restart.servable(SplashEngine, newer) == "owner/From-Env-4bit"

    monkeypatch.setattr(settings, "SPLASH_MODEL", "owner/Newer-Too-4bit")
    with pytest.raises(restart.CannotServeError, match="owner/Newer-4bit is too new"):
        await restart.servable(SplashEngine, newer)


async def test_a_turn_waits_on_it_as_loading_only_while_it_restarts(
    follower: restart.Follower,
) -> None:
    """Between one model and the next nothing answers: loading, while its
    host side says it is starting one. Down with nothing starting, it is
    down (the AI health check reads it so)."""
    nowhere = SplashEngine("http://127.0.0.1:9")
    assert await nowhere.waiting_reason("owner/First-4bit") == "loading"

    await follower.starting.unlink()
    assert await nowhere.waiting_reason("owner/First-4bit") is None


async def test_a_selection_not_on_the_machine_is_downloaded_while_it_serves(
    follower: restart.Follower,
) -> None:
    """Splash is stopped only once the model is here. One that did not come
    leaves it serving, until it is on the machine after all."""
    follower.answered = True
    follower.good = follower.model
    serving, asked = follower.process, []
    says = iter([False, None, None, None, True])

    class Fetches:
        bringing = ""

        async def brought(self, model: str) -> bool | None:
            asked.append(model)
            return next(says)

    follower.librarian = Fetches()

    async def wanted() -> str:
        return "owner/Second-4bit"

    follower.wanted = wanted
    for _ in range(4):
        await follower.step()
    assert follower.process is serving and follower.running
    assert await follower.needed() == {"owner/First-4bit", "owner/Second-4bit"}

    await follower.step()
    assert follower.model == "owner/Second-4bit"
    assert asked == ["owner/Second-4bit"] * 5


async def test_back_on_the_model_serving_forgets_a_failed_download(
    follower: restart.Follower,
) -> None:
    """So selecting it again tries again."""
    follower.answered = True

    class Failed:
        bringing = "owner/Second-4bit"

    follower.librarian = librarian = Failed()
    await follower.step()
    assert librarian.bringing == ""


def test_only_a_models_name_is_one_to_start_on() -> None:
    assert SplashEngine.starts_on("owner/Repo-GGUF:Q4")
    assert not SplashEngine.starts_on("owner/repo/more")
    assert not SplashEngine.starts_on("--model/x y")
