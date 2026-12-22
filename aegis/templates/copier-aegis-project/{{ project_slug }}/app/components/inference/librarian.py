"""The host side of an engine's model library (``library``): it says what
the machine has, and downloads or removes a model when the app asks, beside
the engine it keeps serving (``restart.follow`` runs both)."""

import asyncio
from asyncio import Task
from collections.abc import Awaitable, Callable
from pathlib import Path
import shutil
import time

import anyio
import psutil
from pydantic import ValidationError

from app.components.inference.engine import BaseInferenceEngine, host_file
from app.components.inference.library import (
    ASK,
    LIBRARY,
    Ask,
    Failed,
    Fetching,
    LibraryError,
    Shelf,
    in_use,
    of,
    refusal,
)
from app.core.log import logger

# How often it looks for something asked, and says how a download goes.
BEAT_SECONDS = 1.0
# How many beats between looks at the disk, which others write to as well.
LOOK_BEATS = 10
# How long an ask may be empty before whoever made it is taken for gone.
WRITE_SECONDS = 5.0


def _machine(folder: Path) -> tuple[int, int]:
    """Its memory, and the room on the disk ``folder`` is (or will be) on."""
    there = next(p for p in (folder, *folder.parents) if p.exists())
    return psutil.virtual_memory().total, shutil.disk_usage(there).free


class Librarian:
    """``engine``'s library run until cancelled, for what runs the engine
    (``restart.Follower``): ``serving`` says which model it runs on, and
    ``needed`` every one it runs on or may start next."""

    def __init__(
        self,
        engine: type[BaseInferenceEngine],
        serving: Callable[[], str],
        needed: Callable[[], Awaitable[set[str]]],
    ) -> None:
        self.engine, self.library = engine, of(engine)
        self.serving, self.needed = serving, needed
        self.shelf = anyio.Path(host_file(engine.NAME, LIBRARY))
        self.asked = anyio.Path(host_file(engine.NAME, ASK))
        self.fetching: Fetching | None = None
        self.failed: Failed | None = None
        self.work: Task[None] | None = None
        self.seen = Shelf(memory=0, free=0)
        self.bringing = ""  # the selection it downloads (``brought``)

    async def run(self) -> None:
        """One beat after another; one that fails is logged, and the next
        tries again. What was asked of an earlier run is dropped."""
        await self.asked.unlink(missing_ok=True)
        beat = 0
        try:
            while True:
                try:
                    await self._beat(look=beat % LOOK_BEATS == 0)
                except Exception as exc:  # noqa: BLE001 - logged; the next beat
                    logger.warning(f"{self.engine.LABEL}: its library ({exc})")
                beat += 1
                await asyncio.sleep(BEAT_SECONDS)
        finally:
            await self._cancel()
            await self.shelf.unlink(missing_ok=True)

    async def brought(self, model: str) -> bool | None:
        """Whether ``model`` is on the machine to start: False while it
        downloads, which this begins; None where it did not (``failed`` says
        why, unless it was cancelled), until it is here after all."""
        if self.work is not None and self.fetching is None:
            return False  # a removal under way, which may be of this one
        if any(m.model == model for m in await self.library.held()):
            self.bringing = ""
            return True
        if self.fetching and self.fetching.model == model:
            self.bringing = model
        if self.work is not None:
            return False
        if self.bringing == model:
            return None
        self.bringing = model
        try:
            wanted = Ask(action="fetch", model=model)
        except ValidationError as exc:
            self.failed = Failed(model=model, action="fetch", why=refusal(exc))
            return None
        self._begin(wanted)
        return False

    async def _beat(self, *, look: bool) -> None:
        # A removal under way ends first; a download can be cancelled.
        waits = self.work is not None and self.fetching is None
        wanted = None if waits else await self._take()
        if wanted:
            await self._do(wanted)
        if self.work and self.work.done():
            self.work, self.fetching, look = None, None, True
        if look or wanted:
            await self._look()
        await self._say()

    async def _take(self) -> Ask | None:
        """What was asked since the last beat, once."""
        try:
            wanted = await self.asked.read_text()
            if not wanted and not await self._stale():
                return None  # made, and being written
        except FileNotFoundError:
            return None
        await self.asked.unlink(missing_ok=True)
        try:
            return Ask.model_validate_json(wanted)
        except ValidationError as exc:
            logger.warning(f"{self.engine.LABEL}: an ask that does not read ({exc})")
            return None

    async def _stale(self) -> bool:
        """Whether whoever made the ask never wrote it."""
        return time.time() - (await self.asked.stat()).st_mtime > WRITE_SECONDS

    async def _do(self, wanted: Ask) -> None:
        """``library.ask`` refused what could not be done as things stood;
        what has changed since is refused here."""
        if wanted.action == "cancel":
            if self.fetching and self.fetching.model == wanted.model:
                await self._cancel()
        elif self.work is None:
            self._begin(wanted)
        elif self.fetching and wanted.model != self.fetching.model:
            self._could_not(wanted, f"{self.fetching.model} is downloading")

    def _begin(self, wanted: Ask) -> None:
        self.failed = None
        if wanted.action == "fetch":
            self.fetching = Fetching(model=wanted.model, arrived=0)
        self.work = asyncio.create_task(self._work(wanted))

    async def _work(self, wanted: Ask) -> None:
        model = wanted.model
        logger.info(f"{self.engine.LABEL}: {wanted.action} {model}")
        try:
            if wanted.action == "fetch":
                await self.library.fetch(model, self._arrived)
            elif model in await self.needed():
                raise LibraryError(in_use(self.engine, model))
            else:
                await self.library.remove(model)
        except Exception as exc:  # noqa: BLE001 - said, and logged
            self._could_not(wanted, str(exc))

    def _could_not(self, wanted: Ask, why: str) -> None:
        logger.warning(f"{self.engine.LABEL}: {wanted.action} {wanted.model} ({why})")
        self.failed = Failed(model=wanted.model, action=wanted.action, why=why)

    def _arrived(self, arrived: int, of: int) -> None:
        if self.fetching:
            self.fetching = Fetching(model=self.fetching.model, arrived=arrived, of=of)

    async def _cancel(self) -> None:
        """Stop what is under way, and wait for it to clean up. ``wait``, not
        ``await``: this being cancelled meanwhile must not be taken for the
        work's own end, nor cut its cleanup short."""
        if self.work is None:
            return
        if not self.work.cancelling():
            self.work.cancel()
        await asyncio.wait({self.work})

    async def _look(self) -> None:
        """What the machine has now."""
        memory, free = await asyncio.to_thread(_machine, self.library.folder())
        try:
            held, suggested, needed = await asyncio.gather(
                self.library.held(), self.library.suggested(), self.needed()
            )
        except LibraryError as exc:
            self.seen = Shelf(memory=memory, free=free, unavailable=str(exc))
            return
        self.seen = Shelf(
            held=held,
            suggested=suggested,
            needed=sorted(needed),
            memory=memory,
            free=free,
        )

    async def _say(self) -> None:
        """The shelf, written whole and then put in place, so a reader never
        has half of one; each beat, so one gone old is one gone."""
        now = {
            "serving": self.serving(),
            "fetching": self.fetching,
            "failed": self.failed,
        }
        draft = self.shelf.with_name(f"{self.shelf.name}.new")
        await draft.write_text(self.seen.model_copy(update=now).model_dump_json())
        await draft.replace(self.shelf)
