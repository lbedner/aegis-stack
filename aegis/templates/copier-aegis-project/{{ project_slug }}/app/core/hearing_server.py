"""A hearing server you run, speaches first (``inference[speaches]``, or
any OpenAI-compatible transcription server at HEARING_BASE_URL): the
hearing models it holds, those in memory, and one loaded or unloaded.
Reaching it and calling it are the speech server's rules
(``speech_server.reach``, ``speech_server.call``).
"""

import asyncio
from pathlib import Path
import time
from typing import Any

import httpx
from pydantic import BaseModel, Field

from app.core import series, speech_server
from app.core.figures import FIGURES, absent
from app.core.formatting import format_bytes
from app.core.speech_server import WAIT_SECONDS, root

NAME = "speaches"
# Its id (the inference overview's, and its Overseer page's).
SLUG = "speaches"
SETTING = "HEARING_BASE_URL"
KIND = "hearing"
# speaches serves speech and embeddings too; these are its hearing models.
TASK = "automatic-speech-recognition"
# speaches' own route, past OpenAI's API: what is in memory (GET), and a
# model loaded (POST) or unloaded (DELETE).
PS = "api/ps"
ACTIONS = {"load": "POST", "unload": "DELETE"}
# What the inference sampler reads it as, and each transcription's point.
SAMPLER = "hearing"
CALLS = "stt"
LATENCY = f"{CALLS}:file:{series.LATENCY}"
ADD = f"aegis add inference[{SLUG}]"
HOW_TO_ADD = f"Run a hearing server and set {SETTING} in .env, or add {NAME}"
UNSET = f"No hearing server is set. {HOW_TO_ADD}: {ADD}."
# Where this process sees the models speaches keeps (its Hugging Face
# cache, compose's ``speaches-models`` mounted read-only). Where it is not
# mounted, nothing is said of a fetch.
MODELS_DIR = Path("/hearing-models")
# How the Hub's client names a model's folder there (``models--org--name``),
# and a file it has not finished fetching, beside those it has.
HUB = "models--"
ARRIVING = f"{HUB}*/blobs/*.incomplete"
# A file not written for this long is no fetch under way: one cut short is
# left to be picked up, and a server kept offline never does.
LIVE_SECONDS = 600


class Fetch(BaseModel):
    """A model the server is still fetching: the bytes on disk so far, and
    of how many, where its files say (None where they grow as they come)."""

    model_config = FIGURES

    arrived: int
    of: int | None = absent()


def _held(blob: Path) -> tuple[int, int, float]:
    """The bytes a file holds on disk, the size it says it is, and when it
    was last written."""
    stat = blob.stat()
    return min(stat.st_blocks * 512, stat.st_size), stat.st_size, stat.st_mtime


def fetching(cache: Path | None = None) -> dict[str, Fetch]:
    """Each model still arriving in ``cache`` (``MODELS_DIR``), by its id.
    A large file is sized whole as its fetch starts and filled as it
    arrives, so what it holds on disk is how far it is."""
    # ponytail: the sizes are the files' own, and what has arrived is
    # buffered before it is written, so this runs behind and can stand
    # still near the end; the Hub's tree listing has each file's real size.
    found: dict[str, tuple[int, int]] = {}
    for blob in (cache or MODELS_DIR).glob(ARRIVING):
        try:
            on_disk, size, written = _held(blob)
        except OSError:  # landed between the listing and the look
            continue
        if time.time() - written > LIVE_SECONDS:
            continue
        model = blob.parents[1].name.removeprefix(HUB).replace("--", "/")
        arrived, of = found.get(model, (0, 0))
        found[model] = (arrived + on_disk, of + size)
    return {
        model: Fetch(arrived=arrived, of=of if of > arrived else None)
        for model, (arrived, of) in found.items()
    }


def downloading(arriving: dict[str, Fetch]) -> str:
    """What the server is doing while a model arrives, to follow its name:
    "is downloading its model (500.0 MB of 2.5 GB)"."""
    return f"is downloading its model ({', '.join(map(progress, arriving.values()))})"


def progress(fetch: Fetch) -> str:
    """How far a fetch is, as it is said: "500.0 MB of 2.5 GB"."""
    if fetch.of is None:
        return f"{format_bytes(fetch.arrived)} so far"
    return f"{format_bytes(fetch.arrived)} of {format_bytes(fetch.of)}"


class HearingServerReading(BaseModel):
    """The server as it answered: up or down, the hearing models it holds,
    those in memory (absent where it does not say: only speaches does),
    those still arriving, and why it could not be read."""

    model_config = FIGURES

    base_url: str
    available: bool
    models: list[str] = Field(default_factory=list)
    loaded: list[str] | None = absent()
    fetching: dict[str, Fetch] = Field(default_factory=dict)
    error: str | None = None

    @property
    def busy(self) -> str | None:
        """What it is doing in place of hearing, to follow its name: "is
        downloading its model (500.0 MB of 2.5 GB)" where it holds none and
        one is arriving. Not a server down, nor one that never had a model:
        speaches answers nothing while it fetches its first, and lists none
        while one arrives."""
        if self.models or not self.fetching:
            return None
        return downloading(self.fetching)

    def in_memory(self, model: str) -> bool | None:
        """Whether ``model`` is in memory; None where the server does not say."""
        return None if self.loaded is None else model in self.loaded


def reach(settings: Any) -> str | None:
    """Where this process reaches it (``speech_server.reach``)."""
    return speech_server.reach(settings, SETTING)


async def _loaded(client: httpx.AsyncClient, url: str) -> list[str] | None:
    """What is in memory, where the server says (speaches); None elsewhere,
    a page of its own in that route's place included."""
    answer = await client.get(f"{root(url)}/{PS}")
    try:
        return sorted(answer.json()["models"]) if answer.is_success else None
    except (ValueError, KeyError, TypeError):
        return None


async def read(url: str) -> HearingServerReading:
    """The server at ``url`` as it answers now; unavailable, and why, where
    it cannot be read."""
    try:
        async with httpx.AsyncClient(timeout=WAIT_SECONDS) as client:
            listed, loaded = await asyncio.gather(
                client.get(f"{url.rstrip('/')}/models", params={"task": TASK}),
                _loaded(client, url),
            )
        listed.raise_for_status()
        models = speech_server.model_ids(listed.json())
        return HearingServerReading(
            base_url=url,
            available=True,
            models=models,
            # Its hearing models only: speaches holds its voice-activity
            # model in memory beside them.
            loaded=None if loaded is None else [m for m in loaded if m in models],
            fetching=fetching(),
        )
    except speech_server.UNREADABLE as e:
        # speaches fetches its first model before it answers anything.
        return HearingServerReading(
            base_url=url, available=False, error=repr(e), fetching=fetching()
        )


def figures(reading: HearingServerReading) -> list[tuple[str, str]]:
    """What it holds at a glance, labelled, leaving out what it does not
    say: Overseer's figures and the CLI's."""
    found = [("Models", str(len(reading.models)))]
    if reading.loaded is not None:
        found.append(("In memory", str(len(reading.loaded))))
    return found


def unanswered(url: str) -> str:
    """What to do where nothing answered at ``url``."""
    return speech_server.unanswered(url, KIND, SETTING)


async def move(url: str, action: str, model: str) -> None:
    """Load ``model`` into memory or unload it; ValueError for any other
    action than ``ACTIONS``, ``SpeechServerError`` where the server
    refuses or does not answer."""
    method = ACTIONS.get(action)
    if method is None:
        raise ValueError(f"No action {action}: load or unload.")
    await speech_server.call(f"{root(url)}/{PS}/{model}", method=method, kind=KIND)
