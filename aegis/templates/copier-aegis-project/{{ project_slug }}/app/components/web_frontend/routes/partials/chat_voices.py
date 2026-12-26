"""The voice, switched and tuned from the chat surface, on any mount.

A voice chip sits in the composer beside the model chip, naming what a
live call runs on where the mount takes calls (else the voice). It opens
the one dialog: the call (what it runs on, as the parts a call is made of
- ``chat_calls``: one model, or hear, think, speak) and who it speaks as:
the voice in use, and every voice beside it with whether it can be heard
now (``call_setup.speakers``), switched there. A voice is the whole of
how she sounds, the engine and model that say her included. Behind them:
how a call behaves (the call setup's form). Making, renaming and deleting
a voice, and how terms are said, are the Overseer's Voice page's: the
dialog links there.
The setup and the active voice are applied onto the running settings
(``profiles.apply``), so the next thing said uses them - no ``.env`` edit,
no restart.

``add_voice_routes(router, mount)`` adds them to a mount's router; the
chat router does, where voice and a database are both installed.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from sqlmodel.ext.asyncio.session import AsyncSession

from app.components.backend.api.ai.service import ai_service
from app.components.backend.api.ai.speech import heard
from app.components.web_frontend import chat_calls
from app.components.web_frontend import chat_models as models
from app.components.web_frontend import chat_surface as chat
from app.components.web_frontend.chat_surface import ChatSurface
from app.components.web_frontend.overseer_ai_common import section_url
from app.components.web_frontend.rendering import dialog, templates, with_toast
from app.core.config import settings
from app.core.db import get_async_db, get_async_session
from app.services.ai.service import (
    VoiceProfile,
    call_setup,
    design,
    live_engines,
    profiles,
    switch_voice,
)

TEMPLATE = "partials/chat/voices.html"


def add_voice_routes(router: APIRouter, mount: ChatSurface) -> None:
    """The voice chip and dialog, under ``mount.path``/voices."""
    voices_path = f"{mount.path}/voices"
    calls = chat.offers_calls(mount)

    async def calling(db: AsyncSession) -> Any | None:
        """The engine a live call runs on, where this mount takes calls."""
        return await live_engines.calling(db) if calls else None

    async def listing_response(
        request: Request,
        db: AsyncSession,
        *,
        chip: bool = False,
        active: VoiceProfile | None = None,
        engine: Any = ...,
        mode: str | None = None,
        slot: str | None = None,
        q: str = "",
    ) -> Response:
        """The dialog, ``engine`` what calls run on (None: nothing) where
        the caller has read it already;
        ``mode`` and ``slot`` what the call setup shows, ``q`` its search
        (``chat_calls.view``)."""
        active = active or await profiles.active_profile(db)
        engine = await calling(db) if engine is ... else engine
        return dialog(
            request,
            TEMPLATE,
            view="list",
            path=voices_path,
            active=active,
            # The card; the list and whether each can be heard come when
            # Change opens it (``speakers_list``): asking every engine
            # waits on each.
            me=call_setup.speaker(active, settings, live=engine) if active else None,
            setup=await chat_calls.view(
                db,
                voices_path,
                voice=active,
                engine=engine,
                mode=mode,
                slot=slot,
                query=q,
            )
            if calls
            else None,
            calling=engine,
            chip_oob=chip,
            unloaded=profiles.unloaded,
            # Every voice, and how terms are said, are the Overseer's.
            voices_url=section_url("voice"),
            said_url=section_url("voice", tab="pronunciation"),
        )

    async def owned(db: AsyncSession, profile_id: int) -> VoiceProfile:
        profile = await db.get(VoiceProfile, profile_id)
        if profile is None:
            raise HTTPException(status_code=404)
        return profile

    @router.get("/voices/chip", response_class=HTMLResponse)
    async def voice_chip(
        request: Request, db: AsyncSession = Depends(get_async_db)
    ) -> Response:
        """The composer's voice chip: it loads itself, so the surface needs
        nothing new in its own context."""
        return templates.TemplateResponse(
            request=request,
            name=TEMPLATE,
            context={
                "view": "chip",
                "active": await profiles.active_profile(db),
                "calling": await calling(db),
                "path": voices_path,
            },
        )

    @router.get("/voices", response_class=HTMLResponse)
    async def voices(
        request: Request,
        mode: str | None = None,
        slot: str | None = None,
        q: str = "",
        db: AsyncSession = Depends(get_async_db),
    ) -> Response:
        return await listing_response(request, db, mode=mode, slot=slot, q=q)

    @router.get("/voices/speakers", response_class=HTMLResponse)
    async def speakers_list(
        request: Request, db: AsyncSession = Depends(get_async_db)
    ) -> Response:
        """Every voice, and whether each can be heard now: Change's list."""
        rows = await profiles.list_profiles(db)
        return templates.TemplateResponse(
            request=request,
            name=TEMPLATE,
            context={
                "view": "speakers",
                "speakers": await call_setup.speakers(
                    rows, settings, await calling(db)
                ),
                "path": voices_path,
            },
        )

    @router.post("/voices/calls", response_class=HTMLResponse)
    async def pick_for_calls(
        request: Request,
        model_id: Annotated[str, Form()] = "",
        db: AsyncSession = Depends(get_async_db),
    ) -> Response:
        """What a live call runs on, the active voice's engine; a refused
        pick says why and changes nothing."""
        if not calls:
            raise HTTPException(status_code=404)
        if refused := await models.use_for_calls(model_id):
            return with_toast(
                await listing_response(request, db), refused, tone="error"
            )
        chosen = await calling(db)
        return with_toast(
            await listing_response(request, db, chip=True, engine=chosen),
            f"Calls now run on {chosen.llm.title if chosen else model_id}.",
        )

    @router.post("/voices/hears", response_class=HTMLResponse)
    async def hear_with(
        request: Request,
        model_id: Annotated[str, Form()] = "",
        db: AsyncSession = Depends(get_async_db),
    ) -> Response:
        """What hears the caller on a chained call: the call setup's model,
        so a mic turn uses it too. The voice stays as it is."""
        if not calls:
            raise HTTPException(status_code=404)
        try:
            setup = await profiles.hear_with(db, settings, model_id)
        except profiles.VoiceProfileError as error:
            return with_toast(
                await listing_response(request, db), str(error), tone="error"
            )
        profiles.apply(None, settings, ai_service, setup)
        return with_toast(
            await listing_response(
                request, db, mode=chat_calls.CHAIN, slot=chat_calls.HEARS
            ),
            f"Calls now hear with {model_id}.",
        )

    # Before the per-voice routes: "setup" is no voice id.
    def setup_response(
        request: Request,
        values: dict[str, Any],
        *,
        errors: list[str] | None = None,
    ) -> Response:
        return dialog(
            request,
            TEMPLATE,
            status_code=422 if errors else 200,
            view="setup",
            values=values,
            errors=errors or [],
            choices=profiles.form_choices(),
            idle=profiles.IDLE_RANGE,
            calls=calls,
            path=voices_path,
        )

    @router.get("/voices/setup", response_class=HTMLResponse)
    async def edit_setup(
        request: Request, db: AsyncSession = Depends(get_async_db)
    ) -> Response:
        """How a call or a mic turn behaves: what hears it, how a reply is
        heard, what plays while it works, when a call checks in."""
        setup = await profiles.seeded_setup(db, settings)
        return setup_response(request, setup.model_dump())

    @router.post("/voices/setup", response_class=HTMLResponse)
    async def save_setup(
        request: Request, db: AsyncSession = Depends(get_async_db)
    ) -> Response:
        values, errors = profiles.parse_form(await request.form())
        if errors:
            return setup_response(request, values, errors=errors)
        setup = await profiles.set_up(db, settings, **values)
        profiles.apply(None, settings, ai_service, setup)
        return with_toast(await listing_response(request, db), "Saved the call setup.")

    @router.post("/voices/{profile_id}/active", response_class=HTMLResponse)
    async def use_voice(
        request: Request, profile_id: int, db: AsyncSession = Depends(get_async_db)
    ) -> Response:
        """Another voice in use; one that cannot be heard now says why and
        changes nothing (``switch_voice``)."""
        await owned(db, profile_id)
        # Read once: the check's (whatever this mount takes), and the page's.
        on = await live_engines.calling(db)
        shown = on if calls else None
        try:
            rows = await switch_voice(db, profile_id, ai_service, on)
        except profiles.VoiceProfileError as error:
            return with_toast(
                await listing_response(request, db, engine=shown),
                str(error),
                tone="error",
            )
        chosen = next(p for p in rows if p.is_active)
        return with_toast(
            await listing_response(request, db, chip=True, active=chosen, engine=shown),
            f"Now speaking as {chosen.name}.",
        )

    @router.get("/voices/{profile_id}/preview")
    async def preview_voice(profile_id: int) -> Response:
        """The preview passage in THIS profile's voice, whichever one is
        active."""
        async with get_async_session(read_only=True) as db:
            voice_settings = await profiles.profile_voice(db, profile_id, settings)
        return await heard(voice_settings, design.PREVIEW_TEXT)
