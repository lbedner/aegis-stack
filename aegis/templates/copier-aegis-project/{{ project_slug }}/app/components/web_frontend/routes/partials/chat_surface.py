"""The chat surface's routes, for any mount (``ChatSurface``): the surface
itself, conversation history and loading one, a turn's bubbles, a settled
message, what one tool run did, a stored image, the model chip and its
picker, the turn's stream, and the two ends of a spoken turn (the
microphone's recording transcribed, a sentence or a stored answer said
aloud).

``chat_router(mount, guard)`` builds them under the mount's path; ``guard``
is the dependency every route runs first (who may use this mount), and
each route serves the mount its ``bind`` returns for the request. The live
call's socket is its own router (``live_sockets``): a socket has no HTTP
request for a page guard to read. The Overseer mounts both once
(``overseer_ai_chat``, which adds the reply's agent drawer); an app's own
chat page mounts them again with its own agent and user.
"""

from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, Response

from app.components.backend.api.ai.chat import ChatTurn
from app.components.backend.api.ai.service import ai_service, lifted_turn
from app.components.backend.api.ai.sse import refused, turn_stream
from app.components.web_frontend import chat_attachments
from app.components.web_frontend import chat_surface as chat
from app.components.web_frontend.chat_models import chooses_model
from app.components.web_frontend.chat_surface import ChatSurface
from app.components.web_frontend.rendering import (
    close_dialog,
    dialog,
    templates,
    with_toast,
)
from app.services.shared.deps import get_optional_owner_user_id

NOTHING_HEARD = "Didn't catch anything. Try again, a little closer."
MODELS_TEMPLATE = "partials/chat/models.html"


class SurfaceTurn(ChatTurn):
    """A surface's turn: the API's, and the page the chat is on (its
    path), for what the mount declares there (``ChatSurface.pages``)."""

    page: str | None = None


def _fragment(request: Request, name: str, **context: Any) -> HTMLResponse:
    return templates.TemplateResponse(request=request, name=name, context=context)


def _audio(said: Any) -> Response:
    return Response(content=said.audio, media_type=said.media_type)


async def voice_for(
    bound: ChatSurface, owner_user_id: int | None, engine: Any | None = None
) -> Any:
    """The caller's own voice settings (``AI_USER_VOICES``), or None for the
    install's voice: whoever may choose a model may choose a voice. On a
    call, ``engine`` is what has to speak it."""
    if (
        not chat.PERSISTED
        or owner_user_id is None
        or not chooses_model(bound, owner_user_id)
    ):
        return None
    from app.core.config import settings
    from app.services.ai.service import own_voice

    return await own_voice.settings_for_user(owner_user_id, settings, engine=engine)


def live_sockets(
    mount: ChatSurface, socket_guard: Callable[..., Any], *, admin: bool = False
) -> APIRouter | None:
    """The mount's call socket (``chat_live.live_router``), on an install
    that can hold a call (``chat.HAS_CALLS``); None on one that cannot."""
    if not chat.HAS_CALLS:
        return None
    from .chat_live import live_router

    return live_router(mount, socket_guard, admin=admin)


def chat_router(mount: ChatSurface, guard: Callable[..., Any]) -> APIRouter:
    """Every page route of the surface, under ``mount.path``, behind
    ``guard``."""
    router = APIRouter(prefix=mount.path, dependencies=[Depends(guard)])
    models_path = f"{mount.path}/models"
    # The mount this request is served (``ChatSurface.bind``).
    Mount = Annotated[ChatSurface, Depends(chat.resolver(mount))]  # noqa: N806

    async def operator_only(bound: Mount) -> None:
        """The operator's controls answer only a request its mount gives
        them (``bind`` decides per request); anyone else finds no route."""
        if not bound.operator_controls:
            raise HTTPException(status_code=404)

    # The model and voice chips' routes, behind ``operator_only``.
    operator = APIRouter(dependencies=[Depends(operator_only)])

    async def owned(bound: ChatSurface, conversation_id: str) -> Any:
        found = await chat.find_conversation(bound, conversation_id)
        if found is None:
            raise HTTPException(status_code=404)
        return found

    async def stored(bound: ChatSurface, conversation_id: str, message_id: str) -> Any:
        found = chat.find_message(await owned(bound, conversation_id), message_id)
        if found is None:
            raise HTTPException(status_code=404)
        return found

    @router.get("/drawer", response_class=HTMLResponse)
    async def drawer(
        request: Request,
        bound: Mount,
        owner_user_id: Annotated[int | None, Depends(get_optional_owner_user_id)],
    ) -> Response:
        """The surface for a drawer: the partial a page includes."""
        context = await chat.surface_context(bound, owner_user_id=owner_user_id)
        return _fragment(request, "partials/chat/surface.html", **context)

    @router.get("/stage", response_class=HTMLResponse)
    async def stage(
        request: Request,
        bound: Mount,
        conversation_id: str | None = None,
        opening: str | None = None,
    ) -> Response:
        """A call, full screen, where the mount takes calls; a new one
        opened on what ``opening`` names (``OPENINGS``: build a stack)."""
        if not chat.offers_calls(bound):
            raise HTTPException(status_code=404)
        # Shipped with calls alone.
        from .chat_live_lines import allowed

        context = await chat.stage_context(bound, conversation_id)
        context["opening"] = allowed(bound, opening)
        return _fragment(request, "partials/chat/stage.html", **context)

    @router.get("/conversations", response_class=HTMLResponse)
    async def history(request: Request, bound: Mount) -> Response:
        conversations = (await chat.conversations(bound))[: chat.HISTORY_LIMIT]
        return dialog(
            request,
            "partials/chat/history.html",
            conversations=conversations,
            chat_path=mount.path,
        )

    @router.get("/conversations/new", response_class=HTMLResponse)
    async def new_conversation(request: Request, bound: Mount) -> Response:
        """An empty thread; the id arrives on the first turn's first frame."""
        context = await chat.transcript(bound, None)
        return _fragment(request, "partials/chat/transcript.html", oob=True, **context)

    @router.get("/conversations/{conversation_id}", response_class=HTMLResponse)
    async def load_conversation(
        request: Request, bound: Mount, conversation_id: str
    ) -> Response:
        """A conversation picked from history, replacing the thread in place;
        the dialog closes on the way."""
        context = await chat.transcript(bound, await owned(bound, conversation_id))
        response = _fragment(
            request, "partials/chat/transcript.html", oob=True, **context
        )
        return close_dialog(response)

    @router.get("/conversations/{conversation_id}/earlier", response_class=HTMLResponse)
    async def earlier(
        request: Request, bound: Mount, conversation_id: str, before: str
    ) -> Response:
        """The page before ``before``, in place of the row that asked for it."""
        found = await owned(bound, conversation_id)
        context = await chat.transcript(bound, found, before)
        return _fragment(request, "partials/chat/transcript.html", page=True, **context)

    @router.post("/stream")
    async def stream(
        bound: Mount,
        turn: SurfaceTurn,
        refusal: Annotated[str | None, Depends(chat.gatekeeper(mount))],
        owner_user_id: Annotated[int | None, Depends(get_optional_owner_user_id)],
    ) -> Response:
        """The turn, answered as SSE (``sse.turn_stream``). The client sends
        only the turn and the page it is on; whose it is and what it is
        about are the mount's, as is what that page declares, and a
        conversation it continues must be the mount's own. Its documents
        and pastes are lifted first (``lifted_turn``)."""
        if refusal:
            return refused(refusal)
        if turn.conversation_id:
            await owned(bound, turn.conversation_id)
        lifted = await lifted_turn(
            turn.message, turn.attachments, bound.user, owner_user_id
        )
        return turn_stream(
            ai_service.stream_chat(
                message=turn.message,
                conversation_id=turn.conversation_id,
                user_id=bound.user,
                owner_user_id=owner_user_id,
                stream_delta=True,
                agent_slug=bound.agent_slug,
                surface=bound.surface,
                attachments=turn.attachments,
                subject=bound.subject,
                heard=turn.heard,
                shown=True,  # the page draws a card under the answer it plays
                own_model=chooses_model(bound, owner_user_id),
                lifted=lifted,
            ),
            page=bound.page_at(turn.page),
        )

    @router.post("/turns", response_class=HTMLResponse)
    async def start_turn(
        request: Request,
        bound: Mount,
        message: Annotated[str, Form()] = "",
        conversation_id: Annotated[str, Form()] = "",
        attachment_names: Annotated[list[str] | None, Form()] = None,
    ) -> Response:
        """The question and the bubble its answer streams into; nothing
        reaches the model until the script posts the bubble's text to the
        stream."""
        context = await chat.turn_context(
            bound, message, conversation_id, attachment_names or []
        )
        if context is None:
            return Response(status_code=422)
        return _fragment(request, "partials/chat/turn.html", **context)

    @router.get("/messages/{conversation_id}/{message_id}", response_class=HTMLResponse)
    async def message(
        request: Request, bound: Mount, conversation_id: str, message_id: str
    ) -> Response:
        """The settled bubble, swapped over the streaming one when the turn
        completes (the message is stored before the stream's final frame)."""
        found = await stored(bound, conversation_id, message_id)
        context = await chat.message_context(bound, conversation_id, found)
        return _fragment(request, "partials/chat/message.html", **context)

    @router.get(
        "/messages/{conversation_id}/{message_id}/runs/{index}",
        response_class=HTMLResponse,
    )
    async def run_detail(
        request: Request,
        bound: Mount,
        conversation_id: str,
        message_id: str,
        index: int,
    ) -> Response:
        found = await stored(bound, conversation_id, message_id)
        entries = (found.metadata or {}).get("tool_trace") or []
        if not 0 <= index < len(entries):
            raise HTTPException(status_code=404)
        return dialog(request, "partials/chat/run.html", run=chat.run(entries[index]))

    @router.get("/attachments/{key:path}")
    async def attachment(key: str, type: str = "image/png") -> Response:
        """A stored image by its content key. Content-addressed, so the
        browser may cache it for good."""
        image = type.startswith("image/")
        data = await chat_attachments.read_attachment(key) if image else None
        if data is None:
            raise HTTPException(status_code=404)
        return Response(
            content=data,
            media_type=type,
            headers={"Cache-Control": "private, max-age=31536000, immutable"},
        )

    # --- The model chip and its picker: the catalog is rows ------------------

    if chat.PERSISTED:

        @router.get("/models/chip", response_class=HTMLResponse)
        async def model_chip(
            request: Request,
            bound: Mount,
            owner_user_id: Annotated[int | None, Depends(get_optional_owner_user_id)],
        ) -> Response:
            """The composer's chip; it loads itself, and a pick sends it back out
            of band."""
            from app.components.web_frontend import chat_models as models

            if bound.operator_controls:
                chip = models.chip(await models.running_model())
            elif models.has_user_picker(bound, owner_user_id):
                assert owner_user_id is not None
                chosen, default = await models.user_model_state(bound, owner_user_id)
                chip = models.chip(chosen or default, own=True)
            else:
                raise HTTPException(status_code=404)
            return _fragment(
                request, MODELS_TEMPLATE, chip=chip, chip_only=True, path=models_path
            )

        @router.get("/models", response_class=HTMLResponse)
        async def models_dialog(
            request: Request,
            bound: Mount,
            owner_user_id: Annotated[int | None, Depends(get_optional_owner_user_id)],
            q: str = "",
        ) -> Response:
            """The picker, in the modal; the same route re-renders its list as
            the search changes."""
            from app.components.web_frontend import chat_models as models

            if bound.operator_controls:
                current = await models.running_model()
                picker = await models.picker(q, current, models_path)
            elif models.has_user_picker(bound, owner_user_id):
                assert owner_user_id is not None
                chosen, default = await models.user_model_state(bound, owner_user_id)
                picker = await models.user_picker(q, chosen, default, models_path)
            else:
                raise HTTPException(status_code=404)
            return dialog(request, MODELS_TEMPLATE, picker=picker)

        @router.post("/models", response_class=HTMLResponse)
        async def pick_model(
            request: Request,
            bound: Mount,
            owner_user_id: Annotated[int | None, Depends(get_optional_owner_user_id)],
            model_id: Annotated[str, Form()] = "",
            q: Annotated[str, Form()] = "",
        ) -> Response:
            """A pick sets the chat model and updates the dialog in place
            (compare and switch twice without reopening) and the chip out of
            band; a refused pick says why and changes nothing."""
            from app.components.web_frontend import chat_models as models

            if bound.operator_controls:
                refused = await models.switch(model_id)
                current = await models.running_model()
                picker = await models.picker(q, current, models_path)
                chip = models.chip(current)
            elif models.has_user_picker(bound, owner_user_id):
                assert owner_user_id is not None
                refused = await models.user_switch(owner_user_id, model_id or None)
                chosen, default = await models.user_model_state(bound, owner_user_id)
                picker = await models.user_picker(q, chosen, default, models_path)
                chip = models.chip(chosen or default, own=True)
            else:
                raise HTTPException(status_code=404)
            if refused:
                return with_toast(
                    dialog(request, MODELS_TEMPLATE, picker=picker),
                    refused,
                    tone="error",
                )
            return _fragment(
                request,
                MODELS_TEMPLATE,
                picker=picker,
                chip=chip,
                chip_oob=True,
            )

    # --- Speech: only where voice is installed and the mount speaks ----------

    if chat.speaks(mount):

        @router.post("/speech/transcripts")
        async def transcribe(audio: UploadFile) -> Response:
            """The microphone's recording as text, through the same transcription
            the Voice section uses. Audio is never kept."""
            from app.components.backend.api.ai.speech import transcribe_audio

            try:
                result = await transcribe_audio(audio=audio, language=None)
            except HTTPException as exc:
                return JSONResponse(
                    {"error": str(exc.detail)}, status_code=exc.status_code
                )
            text = (result.text or "").strip()
            if not text:
                return JSONResponse({"error": NOTHING_HEARD}, status_code=422)
            return JSONResponse({"text": text})

        async def _speak(
            words: str, bound: ChatSurface, owner_user_id: int | None
        ) -> Response:
            voice = await voice_for(bound, owner_user_id)
            said = await (
                chat.synthesize(words)
                if voice is None
                else chat.synthesize(words, voice)
            )
            return _audio(said)

        @router.get("/speech/say")
        async def say(
            bound: Mount,
            owner_user_id: Annotated[int | None, Depends(get_optional_owner_user_id)],
            text: str = "",
        ) -> Response:
            """One sentence said aloud, as a reply streams in."""
            words = chat.spoken(text)
            if not words:
                raise HTTPException(status_code=422)
            return await _speak(words, bound, owner_user_id)

        @router.get("/messages/{conversation_id}/{message_id}/speech")
        async def speak(
            bound: Mount,
            owner_user_id: Annotated[int | None, Depends(get_optional_owner_user_id)],
            conversation_id: str,
            message_id: str,
        ) -> Response:
            """A stored answer said aloud."""
            found = await stored(bound, conversation_id, message_id)
            return await _speak(chat.spoken(found.content), bound, owner_user_id)

    # A drawn card and the paste index are rows: neither without a database.
    if chat.PERSISTED:
        from .chat_cards import add_card_routes
        from .chat_pastes import add_paste_routes

        add_card_routes(router, mount)
        add_paste_routes(router, mount)
    # Voice profiles are rows: the chip and its dialog need a database too.
    if chat.HAS_VOICE and chat.PERSISTED and mount.operator_controls:
        from .chat_voices import add_voice_routes

        add_voice_routes(operator, mount)
    router.include_router(operator)
    return router
