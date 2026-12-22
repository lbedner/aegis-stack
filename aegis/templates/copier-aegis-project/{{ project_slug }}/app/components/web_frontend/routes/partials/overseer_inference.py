"""Actions for the Overseer Inference page: load a model into the
inference server's memory, or unload it. Mounted by ``routes/pages.py`` at
``overseer_inference_text.PARTIALS``. The action runs in the background and
answers at once; the Models table's stream shows it arriving. It also
serves the engines' Overview's stream and the speech and hearing
servers'; those servers' actions are the inference API's
(``api/inference.py``).
"""

from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, Response, StreamingResponse

from app.components.inference import inference_engine_class
from app.components.inference.engine import MODEL_ACTIONS
from app.components.inference.restart import switchable
from app.components.web_frontend import overseer_inference as inference_page
from app.components.web_frontend import overseer_inference_hearing as hearing_page
from app.components.web_frontend import overseer_inference_library as library_page
from app.components.web_frontend import overseer_inference_speech as speech_page
from app.components.web_frontend import overseer_inference_text as text_page
from app.components.web_frontend.overseer_live import event_stream
from app.components.web_frontend.rendering import dialog, toast_response
from app.core import series

router = APIRouter(prefix=text_page.PARTIALS)


@router.get("/models/events", include_in_schema=False)
async def models_events() -> StreamingResponse:
    """The Models table, while the page is open."""
    return event_stream(text_page.models_events())


@router.get("/engines/events", include_in_schema=False)
async def engines_events() -> StreamingResponse:
    """Every engine's row, while the Overview is open."""
    return event_stream(inference_page.engines_events())


@router.get("/overview/events", include_in_schema=False)
async def overview_events() -> StreamingResponse:
    """The text engine's Overview, while the page is open."""
    return event_stream(text_page.overview_events())


@router.get("/activity/events", include_in_schema=False)
async def activity_events() -> StreamingResponse:
    """The text engine's Activity, while the page is open."""
    return event_stream(text_page.activity_events())


@router.get("/metrics/events", include_in_schema=False)
async def metrics_events(window: str | None = None) -> StreamingResponse:
    """The text engine's own figures and charts over the window its range
    chips chose, while its page is open."""
    seconds = series.window_of(window, text_page.METRICS_WINDOWS)
    return event_stream(text_page.metrics_events(seconds))


@router.get("/speech/events", include_in_schema=False)
async def speech_events(window: str | None = None) -> StreamingResponse:
    """The speech server's live part and charts over the window its range
    chips chose, while its page is open."""
    seconds = series.window_of(window, speech_page.SPEECH_WINDOWS)
    return event_stream(speech_page.speech_events(seconds))


@router.get("/hearing/events", include_in_schema=False)
async def hearing_events(window: str | None = None) -> StreamingResponse:
    """The hearing server's live part and charts over the window its range
    chips chose, while its page is open."""
    seconds = series.window_of(window, hearing_page.HEARING_WINDOWS)
    return event_stream(hearing_page.hearing_events(seconds))


@router.post(text_page.SELECTION_PATH)
async def select_model(model: Annotated[str, Form()] = "") -> Response:
    """Select ``model`` for a restart engine (Splash), as ``llm use`` does:
    its host side starts it there; a refusal is said here."""
    if not switchable(inference_engine_class()):
        raise HTTPException(status_code=404)
    from app.services.ai.service import set_active_model

    result = await set_active_model(model.strip())
    return toast_response(result.message, "ok" if result.success else "error")


@router.get(library_page.CONFIRM, response_class=HTMLResponse)
async def confirm_remove(request: Request, model: str) -> Response:
    """Confirm deleting a model of the engine's library from its machine."""
    return dialog(
        request,
        "pages/overseer/_confirm.html",
        title=f"Remove {model}?",
        body="Its files are deleted from the disk. Using it again downloads it.",
        method="post",
        url=library_page.API.format(action="remove", model=model),
        label="Remove",
        done=f"Removing {model}",
    )


@router.post("/{action}")
async def move_model(
    action: str,
    model: Annotated[str, Form()] = "",
) -> Response:
    """Start loading or unloading ``model``; one action per model at a time."""
    if action not in MODEL_ACTIONS:
        raise HTTPException(status_code=404)
    if text_page.moving(model):
        raise HTTPException(status_code=409, detail=f"{model} is already busy.")
    text_page.start(action, model)
    return Response(status_code=200)
