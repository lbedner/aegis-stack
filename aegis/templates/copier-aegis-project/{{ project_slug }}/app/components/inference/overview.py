"""Every engine the inference component tracks, in one read: Overseer >
Inference's overview, the ``inference status`` command and
``GET /api/v1/inference`` all show it.

A row per engine: its job, whether it answers, what it holds, the memory it
reports and who runs on it. Each engine reports memory its own way (Ollama
each loaded model's, Kokoro-FastAPI its process's with its debug routes
on, llama.cpp's servers, speaches and mlx-audio none), so a row that reports nothing
says why, never 0; one that runs in a container here has its container's
(as last sampled, ``ui_runtime.sampled``). The engines' memory is not
summed into the machine's: the webserver runs in Docker and sees the VM,
not the host the engines run on, so the total is what the engines report,
or their containers use, together (``reported_bytes``).

Who runs on each is the AI service's to say (agents own their model, the
voice profile its speech, the knowledge base its embedder), read through
its facade where the stack has it.
"""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any, NamedTuple
from urllib.parse import urlsplit

from pydantic import BaseModel, Field

from app.components.inference import ENGINES, inference_engine_class, sampler
from app.components.inference.engine import InferenceServerStatus, NoEngine
from app.core import (
    discovery,
    embeddings_server,
    hearing_server,
    mlx_audio_server,
    series,
    speech_server,
)
from app.core.config import settings
from app.core.constants import ComponentName
from app.core.figures import FIGURES, absent
from app.core.formatting import format_bytes
from app.services.system import ui_runtime
from app.services.system.models import ComponentStatus

TEXT, SPEECH, HEARING, EMBEDDINGS = "Text", "Speech", "Hearing", "Embeddings"
DOWN = "It is not answering."
UNREPORTED = "It does not report its memory."
CONTAINER = "Its container's memory."
NOTHING_REPORTED = "No engine reports its memory."
REPORTED = "Reported together"
STATES = {True: "Reachable", False: "Unreachable"}
DOWNLOADING = "Downloading"
USERS = "app.services.ai.service"
DB = "app.core.db"


class Engine(NamedTuple):
    """What an engine is: its id (its ``inference[...]`` name, or the
    speech, mlx-audio, hearing or embeddings server's slug), the name it
    goes by, and its job."""

    id: str
    name: str
    job: str


def text_engine() -> Engine:
    """The app's text engine (one of ``ENGINES``; ``NoEngine`` where it
    runs none, for the page that says how to add one)."""
    engine = inference_engine_class()
    return Engine(engine.NAME, engine.LABEL, TEXT)


def text_unset() -> str:
    """How an app with no chat model server gets one: the text page's
    empty state, as each server's ``UNSET`` is its page's."""
    commands = ", or ".join(e.add_command() for e in ENGINES.values())
    return f"No chat model server is set. {NoEngine.HOW_TO_ADD}: {commands}."


SPEECH_ENGINE = Engine(speech_server.SLUG, speech_server.NAME, SPEECH)
MLX_AUDIO_ENGINE = Engine(mlx_audio_server.SLUG, mlx_audio_server.NAME, SPEECH)
HEARING_ENGINE = Engine(hearing_server.SLUG, hearing_server.NAME, HEARING)
EMBEDDINGS_ENGINE = Engine(embeddings_server.SLUG, embeddings_server.NAME, EMBEDDINGS)


class LoadedModel(BaseModel):
    """A model an engine holds in memory, and how much where it says."""

    model_config = FIGURES

    name: str
    memory_bytes: int | None = absent()


class EngineRow(BaseModel):
    """One engine: ``id`` is an ``Engine``'s;
    ``memory_note`` says why there is no memory figure, or what one covers."""

    model_config = FIGURES

    id: str
    name: str
    job: str
    available: bool
    busy: str | None = absent()
    url: str | None = absent()
    loaded: list[LoadedModel] = Field(default_factory=list)
    memory_bytes: int | None = absent()
    memory_note: str | None = absent()
    used_by: list[str] = Field(default_factory=list)


class EngineToAdd(BaseModel):
    """An engine the app lacks, and how it gets one: a command or an
    address, never a button."""

    model_config = FIGURES

    name: str
    job: str
    how: str
    command: str


class InferenceOverview(BaseModel):
    """Every engine, the memory they report together, and those to add."""

    model_config = FIGURES

    engines: list[EngineRow]
    reported_bytes: int
    to_add: list[EngineToAdd] = Field(default_factory=list)


def memory_said(row: EngineRow) -> str:
    """A row's memory as it reads: the figure, else why there is none."""
    if row.memory_bytes is None:
        return row.memory_note or DOWN
    return format_bytes(row.memory_bytes)


def total_said(found: InferenceOverview) -> str:
    """The memory the engines report (or their containers use) together,
    else that none does."""
    if all(row.memory_bytes is None for row in found.engines):
        return NOTHING_REPORTED
    return format_bytes(found.reported_bytes)


def loaded_said(model: LoadedModel) -> str:
    """A loaded model, with its memory where its engine says."""
    if model.memory_bytes is None:
        return model.name
    return f"{model.name} ({format_bytes(model.memory_bytes)})"


def holds_said(row: EngineRow) -> str:
    """What the engine is fetching, or the models it holds."""
    if row.busy:
        return f"{row.name} {row.busy}"
    return ", ".join(loaded_said(m) for m in row.loaded) or "Nothing"


def used_by_said(row: EngineRow) -> str:
    """Who runs on a row's engine, else that no one does."""
    return ", ".join(row.used_by) or "No one"


def _note(available: bool, unreported: str | None) -> str | None:
    """Why a row has no memory figure: it is down, else ``unreported``."""
    return DOWN if not available else unreported


def text_row(server: InferenceServerStatus, url: str) -> EngineRow:
    """The app's text engine, as its sampler last read it."""
    reports = server.available and inference_engine_class().REPORTS_MEMORY
    loaded = [
        LoadedModel(name=m.name, memory_bytes=m.size_vram if reports else None)
        for m in server.running_models
    ]
    return EngineRow(
        **text_engine()._asdict(),
        available=server.available,
        url=url,
        loaded=loaded,
        memory_bytes=sum(m.memory_bytes or 0 for m in loaded) if reports else None,
        memory_note=None if reports else _note(server.available, UNREPORTED),
    )


def speech_row(reading: speech_server.SpeechServerReading) -> EngineRow:
    """The speech server, as its sampler last read it."""
    memory = reading.memory_bytes
    closed = speech_server.DEBUG in reading.closed
    unreported = speech_server.left_off([speech_server.DEBUG]) if closed else UNREPORTED
    own = speech_server.own_models(reading) if reading.loaded else []
    return EngineRow(
        **SPEECH_ENGINE._asdict(),
        available=reading.available,
        url=reading.base_url,
        loaded=[LoadedModel(name=m) for m in own],
        memory_bytes=memory,
        memory_note=None
        if memory is not None
        else _note(reading.available, unreported),
    )


def _unreporting(
    engine: Engine, reading: Any, held: list[str], *, busy: str | None = None
) -> EngineRow:
    """A server that reports no memory, as its sampler last read it, with
    the models it holds."""
    return EngineRow(
        **engine._asdict(),
        available=reading.available,
        url=reading.base_url,
        busy=busy,
        loaded=[LoadedModel(name=m) for m in held],
        memory_note=_note(reading.available or bool(busy), UNREPORTED),
    )


def mlx_audio_row(reading: speech_server.SpeechServerReading) -> EngineRow:
    """mlx-audio: the models it lists are the ones it has loaded."""
    return _unreporting(MLX_AUDIO_ENGINE, reading, reading.models)


def hearing_row(reading: hearing_server.HearingServerReading) -> EngineRow:
    """The hearing server: the models it has loaded."""
    return _unreporting(
        HEARING_ENGINE, reading, reading.loaded or [], busy=reading.busy
    )


def embeddings_row(reading: embeddings_server.EmbeddingsServerReading) -> EngineRow:
    """The embeddings server: llama.cpp holds the model it serves."""
    return _unreporting(EMBEDDINGS_ENGINE, reading, reading.models)


class Server(NamedTuple):
    """A server beside the text engine: its module, the engine it is on
    the page, what reads it (``sampler``'s name for it, looked up as it is
    read) and its row."""

    module: Any
    engine: Engine
    sampler: str
    row: Callable[[Any], EngineRow]


# Read, shown and offered in this order.
SERVERS = (
    Server(speech_server, SPEECH_ENGINE, "SPEECH", speech_row),
    Server(mlx_audio_server, MLX_AUDIO_ENGINE, "MLX_AUDIO", mlx_audio_row),
    Server(hearing_server, HEARING_ENGINE, "HEARING", hearing_row),
    Server(embeddings_server, EMBEDDINGS_ENGINE, "EMBEDDINGS", embeddings_row),
)
# What a server the stack does not have reads as.
NOT_ADDED = "Not added"


def check_said(check: ComponentStatus | None) -> str:
    """A server's check in a word: its status, or that there is none."""
    return check.status.value.title() if check else NOT_ADDED


def server_checks(
    check: ComponentStatus,
) -> list[tuple[Server, ComponentStatus | None]]:
    """Each server with its own check under the inference one (its
    sub-component, by slug); None where the stack has none."""
    return [(s, check.sub_components.get(s.module.SLUG)) for s in SERVERS]


def _to_add(has: list[bool]) -> list[EngineToAdd]:
    """Each server (``SERVERS``; ``has`` in that order) where none is set,
    and each other text engine (an app runs one, so adding another switches
    to it; with none, it is the app's first)."""
    current = inference_engine_class()
    how = (
        f"Switch the app's text engine from {current.LABEL} to it."
        if current.SERVES
        else f"{NoEngine.HOW_TO_ADD}."
    )
    found = [
        EngineToAdd(
            name=engine.LABEL,
            job=TEXT,
            how=how,
            command=engine.add_command(),
        )
        for engine in ENGINES.values()
        if engine is not current
    ]
    found += [
        EngineToAdd(
            name=s.module.NAME,
            job=s.engine.job,
            how=f"{s.module.HOW_TO_ADD}.",
            command=s.module.ADD,
        )
        for s, there in zip(SERVERS, has, strict=True)
        if not there
    ]
    return found


async def _containers() -> dict[str, int]:
    """The memory of each of the component's compose services, as last
    sampled (``ui_runtime.sampled``: no Docker call): none before the
    first reading, or without a deploy target."""
    if (page := ui_runtime.page_of(ComponentName.INFERENCE)) is None:
        return {}
    found: dict[str, int] = {}
    for row in (await ui_runtime.sampled(page))["rows"]:
        # A reading kept from before rows named their service has none.
        if (service := row.get("service")) and row["memory_value"] is not None:
            found[service] = found.get(service, 0) + row["memory_value"]
    return found


def _contained(row: EngineRow, memory: dict[str, int]) -> EngineRow:
    """``row`` with its container's memory, where it reports none and runs
    in one here: a compose service is reached by its name, and from a
    shell on the host (at localhost) is the one named as the engine is."""
    used = memory.get(urlsplit(row.url or "").hostname or "")
    if used is None and not settings.is_docker:
        used = memory.get(row.id)
    if row.memory_bytes is not None or used is None:
        return row
    return row.model_copy(update={"memory_bytes": used, "memory_note": CONTAINER})


async def contained(row: EngineRow) -> EngineRow:
    """``_contained``, for a row made apart from the overview (an engine's
    own page)."""
    return _contained(row, await _containers())


def _engine_users() -> Callable[..., Awaitable[Any]] | None:
    """The AI service's read of who runs on each engine, where the stack
    has the service and its database."""
    return getattr(discovery.optional(USERS), "engine_users", None)


async def _users(session: Any, server: InferenceServerStatus) -> Any:
    """Who runs on each engine, or None without a database or the service."""
    read = _engine_users() if session is not None else None
    if read is None:
        return None
    served = {inference_engine_class().NAME: [m.name for m in server.installed_models]}
    return await read(session, served)


def samplers() -> list[series.Sampler]:
    """The samplers the overview is read from, which are the ones the app
    runs for it (``system.samplers``): the text engine's where it serves
    one, and each server's that is set."""
    text = [sampler.SAMPLER] if inference_engine_class().SERVES else []
    return text + [
        getattr(sampler, s.sampler) for s in SERVERS if s.module.reach(settings)
    ]


def sampled() -> set[str]:
    """``samplers``, by name."""
    return {each.name for each in samplers()}


def heard() -> set[str]:
    """The sampler a row's container memory comes from (``_containers``),
    where the component has containers: a pushed view hears it change, and
    leaves Docker at the pace it is read at."""
    return (
        {ui_runtime.SAMPLER} if ui_runtime.page_of(ComponentName.INFERENCE) else set()
    )


async def _readings(serving: bool) -> list[Any]:
    """The text engine, then each server (``SERVERS``), together: in the
    webserver, the samplers' last readings (one read a tick for every
    viewer); anywhere else, read now, needing no Redis. A server not set is
    not read (None)."""
    read = series.reading if serving else _now

    async def unset() -> None:
        return None

    # With no chat model server its sampler is not registered: read now,
    # which asks no one (``NoEngine``).
    on = sampled()
    return await asyncio.gather(
        (read if sampler.SAMPLER.name in on else _now)(sampler.SAMPLER),
        *(
            read(each) if each.name in on else unset()
            for each in (getattr(sampler, s.sampler) for s in SERVERS)
        ),
    )


async def _now(each: series.Sampler) -> Any:
    return (await each.read()).latest


async def _used_by(session: Any, server: InferenceServerStatus) -> dict[str, list[str]]:
    """Who runs on each engine, by its id (``_users``)."""
    used = await _users(session, server)
    by: dict[str, list[str]] = {}
    for use in used.uses if used is not None else []:
        by.setdefault(use.engine, []).append(use.by)
    return by


async def read_overview(
    session: Any,
    *,
    serving: bool = True,
    used_by: dict[str, list[str]] | None = None,
) -> InferenceOverview:
    """Every engine now, and who runs on each where ``session`` is a
    database's (or as ``used_by`` has it: a pushed view reads that once a
    connection, a reading's change being no news of it); read from the
    sampled series where this process is the webserver (``serving``; a
    CLI command is not)."""
    (server, url), *read = await _readings(serving)
    rows = [text_row(server, url)] if inference_engine_class().SERVES else []
    rows += [
        s.row(reading)
        for s, reading in zip(SERVERS, read, strict=True)
        if reading is not None
    ]
    held = await _containers()
    rows = [_contained(row, held) for row in rows]
    by = used_by if used_by is not None else await _used_by(session, server)
    engines = [r.model_copy(update={"used_by": by.get(r.id, [])}) for r in rows]
    return InferenceOverview(
        engines=engines,
        reported_bytes=sum(r.memory_bytes or 0 for r in engines),
        to_add=_to_add([reading is not None for reading in read]),
    )


async def current_overview(
    *, serving: bool = True, used_by: dict[str, list[str]] | None = None
) -> InferenceOverview:
    """``read_overview`` in a session of its own where the stack has a
    database (the API's and the CLI's: an entry point opens the one), and
    none where ``used_by`` is in hand."""
    db = discovery.optional(DB)
    if db is None or used_by is not None:
        return await read_overview(None, serving=serving, used_by=used_by)
    async with db.get_async_session(read_only=True) as session:
        return await read_overview(session, serving=serving)
