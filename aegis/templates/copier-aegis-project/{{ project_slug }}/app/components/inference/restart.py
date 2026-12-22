"""A restart engine (``RESTARTS``: it serves the one model it was started
on, as Splash does) kept on the model the app has selected, from its host
side: ``inference <engine>``, which ``make serve`` starts on the host.

The container never reaches into the host. This process reads the stored
selection on each beat (``llm use``, the API and Overseer all write it,
``set_active_model``), and where it names this engine's model, one other
than it serves and one the installed engine can serve (``cannot_serve``),
stops the engine and starts it on that one, downloaded first where the
engine has a library (``librarian``); ``llm reset`` brings back its
``.env`` model (``env_model``). A model that will not start falls back to
the last one that did. It says for the container which release is
installed (``RELEASE``), so a model it is too old for is refused where it
is selected, and which model it is starting on (``STARTING``), so a turn
waits on it as loading; once that one answers, the catalog syncs it.
"""

import asyncio
from asyncio.subprocess import Process
from collections.abc import Awaitable, Callable
from contextlib import suppress
import signal
from typing import TYPE_CHECKING

import anyio

from app.components.inference.engine import (
    RELEASE,
    SELECTED,
    STARTING,
    BaseInferenceEngine,
    host_file,
)
from app.components.inference.librarian import Librarian
from app.core.concurrency import stop_process
from app.core.discovery import present
from app.core.log import logger

if TYPE_CHECKING:  # a stack without a database has no sqlmodel
    from sqlmodel.ext.asyncio.session import AsyncSession

# How often it reads the selection: a switch lands within one.
BEAT_SECONDS = 5.0
# How long a stopped engine has to let its port go before it is killed.
STOP_SECONDS = 15.0

# What stores a selection: the AI service with a catalog (not its memory
# backend, nor a stack without it).
STORE = "app.services.ai.models.llm"

Command = Callable[[str], list[str]]
Wanted = Callable[[], Awaitable[str]]


def switchable(engine: type[BaseInferenceEngine]) -> bool:
    """Whether selecting a model is how ``engine`` is moved to it: a restart
    engine, where the app stores a selection."""
    return engine.RESTARTS and present(STORE)


class CannotServeError(RuntimeError):
    """The installed engine can serve neither the selection nor its
    ``.env`` model: why, naming the release it needs."""


async def wanted_model(engine: type[BaseInferenceEngine], db: "AsyncSession") -> str:
    """The model ``engine`` should serve: the install-wide selection where
    it is this engine's, else its ``.env`` model."""
    from app.services.ai.service import active_model

    chosen = await active_model.get_active_override(db)
    if chosen is None or chosen.provider != engine.NAME:
        return engine.env_model()
    return chosen.model_id


def selection(engine: type[BaseInferenceEngine]) -> Wanted:
    """``wanted_model`` on a session of its own each read. Where the database
    does not answer (``make serve`` starts this before it, and it can go
    away) the selection last read (``SELECTED``) stands: that is no reset.
    Its ``.env`` model where nothing stores one (``STORE``)."""

    async def env() -> str:
        return engine.env_model()

    if not present(STORE):
        return env
    kept = anyio.Path(host_file(engine.NAME, SELECTED))
    failing = False

    async def read() -> str:
        nonlocal failing
        try:
            from app.core.db import get_async_session

            async with get_async_session(read_only=True) as db:
                found = await wanted_model(engine, db)
        except Exception as exc:  # noqa: BLE001 - said; the last read stands
            if not failing:
                logger.warning(f"{engine.LABEL}: no selection to read ({exc})")
            failing = True
            return await engine.said(SELECTED) or engine.env_model()
        if failing:
            logger.info(f"{engine.LABEL}: the selection reads again")
        failing = False
        if found == engine.env_model():
            await kept.unlink(missing_ok=True)
        elif found != await engine.said(SELECTED):
            await kept.write_text(found)
        return found

    return read


async def servable(engine: type[BaseInferenceEngine], wanted: Wanted) -> str:
    """The selected model; its ``.env`` model where the installed engine
    cannot serve that one; ``CannotServeError`` where it can serve neither."""
    model = await wanted()
    if not (refused := await engine.cannot_serve(model)):
        return model
    fallback = engine.env_model()
    if fallback != model and not await engine.cannot_serve(fallback):
        logger.warning(f"{refused}; serving {fallback} meanwhile")
        return fallback
    raise CannotServeError(refused)


class Follower:
    """``engine`` run by ``command`` (its serve command, for a model) and
    kept on the selected model, one ``step`` a beat."""

    def __init__(
        self,
        engine: type[BaseInferenceEngine],
        command: Command,
        wanted: Wanted | None = None,
    ) -> None:
        if not engine.RESTARTS:
            raise ValueError(f"{engine.LABEL} loads models by name: no restart")
        self.engine, self.command = engine, command
        self.wanted = wanted or selection(engine)
        self.starting = anyio.Path(host_file(engine.NAME, STARTING))
        self.process: Process | None = None
        self.model = ""  # what it was started on
        self.good = ""  # the last model it answered on
        self.answered = False  # since it was last started
        # The last selection it could not serve or start on: not tried again
        # until another is selected.
        self.refused = ""
        # Its models' download and removal, beside it; a selection not on
        # the machine is downloaded first (``follow`` gives it one).
        self.librarian: Librarian | None = None

    @property
    def running(self) -> bool:
        return self.process is not None and self.process.returncode is None

    async def start(self) -> None:
        """Say the installed release, and start on what it can serve
        (``servable``)."""
        said = await self.engine.installed_version()
        await anyio.Path(host_file(self.engine.NAME, RELEASE)).write_text(said or "")
        await self._run(await servable(self.engine, self.wanted))

    async def step(self) -> None:
        """One beat: back to a model that serves where this one stopped;
        else note it answers, and move to a changed selection."""
        if not self.running:
            await self._stopped()
            return
        if not self.answered and (await self.engine().get_server_status()).available:
            self.answered, self.good = True, self.model
            await self.starting.unlink(missing_ok=True)
            await _sync_catalog()
        wanted = await self.wanted()
        if wanted == self.model:
            self.refused = ""
        if wanted in (self.model, self.refused):
            if self.librarian:  # selected again, it is tried again
                self.librarian.bringing = ""
            return
        if refused := await self.engine.cannot_serve(wanted):
            logger.warning(f"{self.engine.LABEL} stays on {self.model}: {refused}")
            self.refused = wanted
            return
        if self.librarian and not await self.librarian.brought(wanted):
            return
        await self.stop()
        await self._run(wanted)

    async def needed(self) -> set[str]:
        """The models it runs on or may start next: this one, the one it
        falls back to and the selection."""
        back = self.good or self.engine.env_model()
        return {self.model, back, await self.wanted()} - {""}

    async def stop(self) -> None:
        """The engine stopped, given time to let its port go."""
        if self.process is not None:
            await stop_process(self.process, STOP_SECONDS)

    async def _run(self, model: str) -> None:
        argv = self.command(model)
        logger.info(f"{self.engine.LABEL} on {model}: {' '.join(argv)}")
        await self.starting.write_text(model)
        self.process = await asyncio.create_subprocess_exec(*argv)
        self.model, self.refused, self.answered = model, "", False

    async def _stopped(self) -> None:
        """It stopped on its own: start the last model that answered, else
        its ``.env`` one; where that is the one that stopped, it is gone, and
        so is this (its exit code)."""
        code = self.process.returncode if self.process else 1
        failed, back = self.model, self.good or self.engine.env_model()
        if failed == back:
            raise SystemExit(code)
        logger.warning(
            f"{self.engine.LABEL} stopped on {failed} ({code}); back to {back}"
        )
        await self._run(back)
        self.refused = failed  # still selected: not again on the next beat


async def _sync_catalog() -> None:
    """What the engine serves now into the model catalog (``llm sync
    --source local``), where there is one; said, never fatal."""
    if not present(STORE):
        return
    try:
        from app.services.ai.service import sync_llm_catalog_in_thread

        await sync_llm_catalog_in_thread(source="local")
    except Exception as exc:  # noqa: BLE001 - logged; the engine serves anyway
        logger.warning(f"The catalog did not sync the local models: {exc}")


async def follow(engine: type[BaseInferenceEngine], command: Command) -> None:
    """Run ``engine`` on the selected model until it stops or this is
    stopped (Ctrl-C, or ``make stop``'s SIGTERM), following each change of
    selection; ``CannotServeError`` where the installed engine can serve
    nothing asked of it."""
    follower = Follower(engine, command)
    library: asyncio.Task[None] | None = None
    stopped = asyncio.Event()
    loop = asyncio.get_running_loop()
    # Left to its default, SIGTERM ends this before the cleanup below.
    loop.add_signal_handler(signal.SIGTERM, stopped.set)
    try:
        await follower.start()
        if engine.library():
            follower.librarian = Librarian(
                engine, lambda: follower.model, follower.needed
            )
            library = asyncio.create_task(follower.librarian.run())
        while True:
            with suppress(TimeoutError):
                await asyncio.wait_for(stopped.wait(), BEAT_SECONDS)
            if stopped.is_set():
                return
            try:
                await follower.step()
            except Exception as exc:  # noqa: BLE001 - logged; it keeps serving
                logger.warning(f"{engine.LABEL}: {exc}")
    finally:
        loop.remove_signal_handler(signal.SIGTERM)
        if library:
            library.cancel()
            with suppress(asyncio.CancelledError):
                await library
        await follower.stop()
        await follower.starting.unlink(missing_ok=True)
