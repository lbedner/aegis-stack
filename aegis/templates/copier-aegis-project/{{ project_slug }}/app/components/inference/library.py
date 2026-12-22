"""An engine's model library: the models on its machine, the ones it
suggests, and a search of the Hugging Face Hub, each to download, use or
remove, apart from which one it serves.

The models are the host's, which the app's containers cannot reach. So the
engine's host side (``librarian.Librarian``, beside ``restart.Follower``)
says what it has and how a download goes (``Shelf``, in the file ``LIBRARY``
names), and does what the app asks of it (``ask``, in ``ASK``'s). ``ask`` is
the one way to ask, for the API, the CLI and Overseer alike, and refuses
what cannot be done where it is asked. How an engine lists, downloads and
removes is its own ``ModelLibrary`` (``BaseInferenceEngine.library``).
"""

from abc import ABC, abstractmethod
import asyncio
from collections.abc import Callable, Iterable
import contextlib
from datetime import datetime
from functools import cache
from pathlib import Path
import re
import ssl
import time
from typing import Any, Literal, get_args

import anyio
import httpx
from pydantic import BaseModel, Field, ValidationError, field_validator

from app.components.inference.engine import BaseInferenceEngine, host_file
from app.core.concurrency import fanout
from app.core.figures import FIGURES, absent
from app.core.formatting import format_bytes
from app.core.hearing_server import Fetch
from app.core.log import logger

# The files its host side and the app speak through (``engine.host_file``).
LIBRARY = "library"
ASK = "ask"
# The host side touches the first each beat: older than this, it is gone.
FRESH_SECONDS = 20.0

Action = Literal["fetch", "cancel", "remove"]
ACTIONS: tuple[Action, ...] = get_args(Action)

HUB = "https://huggingface.co/api/models"
HUB_SECONDS = 15.0
FOUND = 50  # the most a search shows
MODEL_ID = re.compile(r"\w[\w.-]*/\w[\w.-]*(:\w[\w.-]*)?")
# Tests answer for the Hub here.
_transport: httpx.AsyncBaseTransport | None = None


class LibraryError(RuntimeError):
    """What was asked cannot be done, or was not: why, to show as it is."""


class NotOnHubError(LibraryError):
    """A repository the Hugging Face Hub does not have, or not in public."""


class NoLibraryError(LibraryError):
    """The engine has no model library here."""


class Held(BaseModel):
    """A model on the engine's machine, ready to serve, and its bytes."""

    model_config = FIGURES

    model: str
    size: int


class Offer(BaseModel):
    """A model to download: its bytes, and the memory a machine needs for it
    where the engine says; how often it was, and when its repository was made
    and last changed, where the Hub does. A gated one is only for an account
    its owner let in."""

    model_config = FIGURES

    model: str
    name: str
    size: int | None = absent()
    memory: int | None = absent()
    about: str | None = absent()
    downloads: int | None = absent()
    released: datetime | None = absent()
    updated: datetime | None = absent()
    gated: bool = False


class Fetching(Fetch):
    """A model being downloaded, and how far it is."""

    model: str


class Failed(BaseModel):
    """What was last asked and could not be done, until the next thing is."""

    model_config = FIGURES

    model: str
    action: Action
    why: str
    at: float = Field(default_factory=time.time)


class Shelf(BaseModel):
    """What an engine's host side says of its library: ``serving`` is the
    model it runs the engine on, ``needed`` those it may start next (the
    selection, and the one it falls back to), the bytes the machine's."""

    model_config = FIGURES

    held: list[Held] = []
    suggested: list[Offer] = []
    serving: str = ""
    needed: list[str] = []
    memory: int
    free: int
    unavailable: str | None = absent()  # why its models cannot be managed
    fetching: Fetching | None = absent()
    failed: Failed | None = absent()

    def has(self, model: str) -> bool:
        return any(m.model == model for m in self.held)

    def in_use(self, model: str) -> bool:
        """Whether the engine serves ``model``, or may start it next."""
        return model in (self.serving, *self.needed)

    def short_of(self, offer: Offer) -> str | None:
        """What this machine may lack for ``offer``. Said, not refused: a
        disk has room it does not report, which the engine's installer
        checks before it downloads."""
        if offer.size and offer.size > self.free:
            return f"May not fit the disk: {format_bytes(self.free)} free"
        needs = offer.memory or offer.size
        if needs and needs > self.memory:
            return f"Needs {format_bytes(needs)} of memory"
        return None


class Ask(BaseModel):
    """One thing the app asks of an engine's host side, which checks it
    again: the file it comes in is not only the app's to write."""

    model_config = FIGURES

    action: Action
    model: str

    @field_validator("model")
    @classmethod
    def _named(cls, model: str) -> str:
        if not MODEL_ID.fullmatch(model):
            raise ValueError(f"Not a model's name (owner/repo): {model}")
        return model


class ModelLibrary(ABC):
    """How one engine keeps its models, on its machine. Every method is the
    host side's to call but ``TAGS``, the kinds of build it reads as the Hub
    tags them; one that fails raises ``LibraryError``, in words to show."""

    TAGS: tuple[str, ...] = ()

    @abstractmethod
    async def held(self) -> list[Held]:
        """The models it can serve without a download."""

    @abstractmethod
    async def suggested(self) -> list[Offer]:
        """The models it recommends, best first."""

    @abstractmethod
    def folder(self) -> Path:
        """Where a download lands: whose disk's room is said."""

    @abstractmethod
    async def fetch(self, model: str, said: Callable[[int, int], None]) -> None:
        """Download ``model``, telling ``said`` the bytes arrived and of how
        many; cancelled, it stops."""

    @abstractmethod
    async def remove(self, model: str) -> None:
        """Delete ``model``, and what nothing else on the machine uses."""


def of(engine: type[BaseInferenceEngine]) -> ModelLibrary:
    """``engine``'s library; ``NoLibraryError`` saying how it takes a model
    where it has none."""
    if (found := engine.library()) is None:
        raise NoLibraryError(
            f"{engine.LABEL} has no model library here. "
            f"Add a model with: {engine.ADD_MODEL}"
        )
    return found


async def read(engine: type[BaseInferenceEngine]) -> Shelf | None:
    """What ``engine``'s host side last said; None where it says nothing: no
    library, not running, or gone without a word."""
    said = anyio.Path(host_file(engine.NAME, LIBRARY))
    try:
        if time.time() - (await said.stat()).st_mtime > FRESH_SECONDS:
            return None
        return Shelf.model_validate_json(await said.read_text())
    except OSError:
        return None
    except ValidationError as exc:  # another release's host side
        logger.warning(f"{engine.LABEL}: its library does not read ({exc})")
        return None


def not_running(engine: type[BaseInferenceEngine]) -> str:
    """What to do where ``read`` has nothing."""
    return f"{engine.LABEL}'s host side is not running: make {engine.NAME}"


def refusal(exc: ValidationError) -> str:
    """Why an ``Ask`` was not one, in its own words."""
    return str(exc.errors()[0]["ctx"]["error"])


async def ask(engine: type[BaseInferenceEngine], action: Action, model: str) -> None:
    """Ask ``engine``'s host side to download ``model``, stop downloading it
    or remove it; ``LibraryError`` where that cannot be done. It is under way
    once ``read`` says so."""
    of(engine)
    try:
        wanted = Ask(action=action, model=model)
    except ValidationError as exc:
        raise LibraryError(refusal(exc)) from None
    if (shelf := await read(engine)) is None:
        raise LibraryError(not_running(engine))
    if why := await _refusal(engine, shelf, wanted):
        raise LibraryError(why)
    try:
        async with await anyio.open_file(host_file(engine.NAME, ASK), "x") as f:
            await f.write(wanted.model_dump_json())
    except FileExistsError:
        raise LibraryError(f"{engine.LABEL} is busy: try again") from None


async def _refusal(
    engine: type[BaseInferenceEngine], shelf: Shelf, wanted: Ask
) -> str | None:
    """Why ``ask`` cannot be done, as its host side stands."""
    model = wanted.model
    if shelf.unavailable:
        return shelf.unavailable
    fetching = shelf.fetching.model if shelf.fetching else None
    if wanted.action == "cancel":
        return None if model == fetching else f"{model} is not downloading"
    if fetching:
        return f"{engine.LABEL} is downloading {fetching}: one thing at a time"
    if wanted.action == "remove":
        if shelf.in_use(model):
            return in_use(engine, model)
        return None if shelf.has(model) else f"{model} is not on this machine"
    if shelf.has(model):
        return f"{model} is already on this machine"
    return await engine.cannot_serve(model)


def in_use(engine: type[BaseInferenceEngine], model: str) -> str:
    """Why ``model`` is not removed."""
    return f"{engine.LABEL} is serving {model}, or may next: use another first"


# What the Hub is asked to say of each model it finds.
FIELDS = (
    "downloads",
    "gated",
    "safetensors",
    "createdAt",
    "lastModified",
    "baseModels",
)


async def search(engine: type[BaseInferenceEngine], query: str) -> list[Offer]:
    """The Hub's models for ``query`` in a build ``engine`` reads
    (``TAGS``), the most downloaded first."""

    async def tagged(tag: str) -> list[dict[str, Any]]:
        params = {"search": query, "filter": tag, "sort": "downloads"}
        fields = [("expand[]", f) for f in FIELDS]
        return await _hub(HUB, [*params.items(), ("limit", str(FOUND)), *fields])

    found = await asyncio.gather(*map(tagged, of(engine).TAGS))
    offers = {m["id"]: _offer(m) for models in found for m in models}
    _labs.update({m["id"]: _lab(m) for models in found for m in models})
    return sorted(offers.values(), key=lambda o: -(o.downloads or 0))[:FOUND]


LABS_SECONDS = 3.0  # the most a page waits to be told
LABS_AGAIN = 60.0  # before the Hub is asked again for what it did not say
_labs: dict[str, str] = {}  # by repository: who made a model does not change
_labs_after = 0.0


async def labs(models: Iterable[str]) -> dict[str, str]:
    """Who made each of ``models`` (its lab's name on the Hub), those the Hub
    can say: a build's is that of the model it was built from, not whoever
    uploaded it, unless the Hub does not know it."""
    global _labs_after
    repos = {m: m.partition(":")[0] for m in models if "/" in m}

    async def ask(repo: str) -> None:
        try:
            told = await _hub(f"{HUB}/{repo}", [("expand[]", "baseModels")])
        except NotOnHubError:
            told = {"id": repo}
        _labs[repo] = _lab(told)

    missing = set(repos.values()) - _labs.keys()
    if missing and time.monotonic() >= _labs_after:
        _labs_after = time.monotonic() + LABS_AGAIN  # one page asks, not each
        with contextlib.suppress(TimeoutError):  # said below, as any not told
            async with asyncio.timeout(LABS_SECONDS):
                await fanout(ask, missing)
        if unsaid := missing - _labs.keys():
            logger.warning(f"Hugging Face did not say who made {sorted(unsaid)}")
        else:
            _labs_after = 0.0
    return {m: _labs[repo] for m, repo in repos.items() if repo in _labs}


def _lab(m: dict[str, Any]) -> str:
    built_from = (m.get("baseModels") or {}).get("models") or [m]
    return str(built_from[0]["id"]).partition("/")[0]


@cache
def _tls() -> ssl.SSLContext:
    """One for every search: reading the certificates blocks."""
    return httpx.create_ssl_context()


async def _hub(url: str, params: list[tuple[str, str]]) -> Any:
    try:
        tls = await asyncio.to_thread(_tls)
        async with httpx.AsyncClient(
            timeout=HUB_SECONDS, transport=_transport, verify=tls
        ) as client:
            answer = await client.get(url, params=params)
            if answer.status_code in (401, 403, 404):
                raise NotOnHubError(f"Hugging Face has no {url}")
            answer.raise_for_status()
            return answer.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise LibraryError(f"Hugging Face did not answer ({exc})") from None


def _offer(m: dict[str, Any]) -> Offer:
    return Offer(
        model=m["id"],
        name=m["id"].partition("/")[2],
        size=(m.get("safetensors") or {}).get("totalFileSize"),
        downloads=m.get("downloads"),
        released=m.get("createdAt"),
        updated=m.get("lastModified"),
        gated=bool(m.get("gated")),
    )
