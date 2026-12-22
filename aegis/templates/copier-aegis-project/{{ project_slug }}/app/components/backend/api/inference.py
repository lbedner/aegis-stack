"""The inference component's API: every engine it tracks (``overview``, as
Overseer > Inference and ``inference status`` show them), the speech server
(``app.core.speech_server``) as it answers, a line said in one of its
voices, and its model unloaded or loaded again; the hearing server
(``app.core.hearing_server``) as it answers, and a model of its loaded or
unloaded. Their Overseer pages play and move here; the ``inference`` CLI
calls the same clients.
"""

from types import ModuleType
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import Response

from app.components.inference import (
    get_inference_engine,
    inference_engine_class,
    library,
    overview,
)
from app.components.inference.engine import BaseInferenceEngine
from app.components.inference.library import Action, LibraryError, Offer, Shelf
from app.components.inference.metrics import NONE, EngineMetrics
from app.components.inference.overview import InferenceOverview
from app.core import hearing_server, speech_server
from app.core.config import settings
from app.core.hearing_server import HearingServerReading
from app.core.speech_server import SpeechServerReading
from app.services.shared.deps import get_admin_actor, get_admin_reader

router = APIRouter(prefix="/inference", tags=["inference"])


def _url(server: ModuleType = speech_server) -> str:
    """Where the speech server (or ``hearing_server``) is; 404 saying how to
    set one where none is."""
    if url := server.reach(settings):
        return url
    raise HTTPException(status.HTTP_404_NOT_FOUND, server.UNSET)


def _refused(exc: speech_server.SpeechServerError) -> HTTPException:
    """A flag left off is the caller's to turn on (409), the rest the
    server's (502)."""
    code = status.HTTP_409_CONFLICT if exc.flag else status.HTTP_502_BAD_GATEWAY
    return HTTPException(code, str(exc))


@router.get(
    "",
    response_model=InferenceOverview,
    dependencies=[Depends(get_admin_reader)],
)
async def engines() -> InferenceOverview:
    """Every engine: its job, whether it answers, what it holds, the memory
    it reports and who runs on it, and how to add one the app lacks."""
    return await overview.current_overview()


@router.get(
    "/metrics",
    response_model=EngineMetrics,
    response_model_exclude_none=True,
    dependencies=[Depends(get_admin_reader)],
)
async def metrics() -> EngineMetrics:
    """The text engine's own figures now (its ``/metrics``): how fast it
    writes and reads, its prompt cache and drafts, its requests, memory and
    disk, and every series it gave; 404 where it gives none."""
    engine = get_inference_engine()
    if (found := await engine.metrics()) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, NONE.format(engine=engine.LABEL))
    return found


@router.post(
    "/model/{action}/{model:path}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(get_admin_actor)],
)
async def move_model(action: str, model: str) -> None:
    """Load ``model`` into the text engine's memory (warm it before a call
    needs it), or unload it; as Overseer > Models does."""
    engine = get_inference_engine()
    try:
        moved = await engine.move(action, model)
    except ValueError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from None
    if not moved:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, f"{engine.LABEL} could not {action} {model}"
        )


def _library() -> type[BaseInferenceEngine]:
    """The text engine; 404 where it has no model library."""
    engine = inference_engine_class()
    try:
        library.of(engine)
    except library.NoLibraryError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from None
    return engine


Kept = Annotated[type[BaseInferenceEngine], Depends(_library)]


@router.get(
    "/models",
    response_model=Shelf,
    dependencies=[Depends(get_admin_reader)],
)
async def models(engine: Kept) -> Shelf:
    """The models on the text engine's machine, the one it serves, a
    download under way, and the models it suggests."""
    if (shelf := await library.read(engine)) is None:
        raise HTTPException(status.HTTP_409_CONFLICT, library.not_running(engine))
    return shelf


@router.get(
    "/models/search",
    response_model=list[Offer],
    dependencies=[Depends(get_admin_reader)],
)
async def search_models(q: str, engine: Kept) -> list[Offer]:
    """Hugging Face's models for ``q`` in a build the text engine reads."""
    try:
        return await library.search(engine, q)
    except LibraryError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from None


@router.post(
    "/models/{action}/{model:path}",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(get_admin_actor)],
)
async def ask_library(action: Action, model: str, engine: Kept) -> None:
    """Download ``model`` (``fetch``), ``cancel`` that, or ``remove`` it:
    asked of the engine's host side, and ``GET /models`` says how it goes."""
    try:
        await library.ask(engine, action, model)
    except LibraryError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None


@router.get(
    "/speech",
    response_model=SpeechServerReading,
    dependencies=[Depends(get_admin_reader)],
)
async def speech() -> SpeechServerReading:
    """The speech server as it answers now: its models and voices, what it
    reports of itself and the flags it was started without."""
    return await speech_server.read(_url())


@router.get(
    "/speech/say",
    response_class=Response,
    dependencies=[Depends(get_admin_reader)],
)
async def say(voice: str, text: str = speech_server.LINE) -> Response:
    """``text`` (a sample line, left out) said in ``voice``, as an MP3."""
    return Response(await _said(text, voice), media_type="audio/mpeg")


async def _said(text: str, voice: str) -> bytes:
    try:
        return await speech_server.say(_url(), text, voice)
    except speech_server.SpeechServerError as exc:
        raise _refused(exc) from None


@router.post(
    "/speech/{action}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(get_admin_actor)],
)
async def move(action: str) -> None:
    """Unload the server's model, or load it again (``ACTIONS``)."""
    try:
        await speech_server.move(_url(), action)
    except ValueError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from None
    except speech_server.SpeechServerError as exc:
        raise _refused(exc) from None


@router.get(
    "/hearing",
    response_model=HearingServerReading,
    dependencies=[Depends(get_admin_reader)],
)
async def hearing() -> HearingServerReading:
    """The hearing server as it answers now: the hearing models it holds,
    and those in memory where it says."""
    return await hearing_server.read(_url(hearing_server))


@router.post(
    "/hearing/{action}/{model:path}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(get_admin_actor)],
)
async def move_hearing(action: str, model: str) -> None:
    """Load ``model`` into the hearing server's memory, or unload it
    (``hearing_server.ACTIONS``)."""
    try:
        await hearing_server.move(_url(hearing_server), action, model)
    except ValueError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from None
    except speech_server.SpeechServerError as exc:
        raise _refused(exc) from None
