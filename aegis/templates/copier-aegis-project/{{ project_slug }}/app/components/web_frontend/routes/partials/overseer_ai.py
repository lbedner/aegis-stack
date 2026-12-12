"""Fragments for the Overseer AI page: each provider's logo from the
catalog's org marks, a catalog model in the drawer, making a model the
active one, an agent's definition in the drawer and saved, a memory
module's editor and preview, correcting or forgetting a saved fact, and
the RAG index's own (``overseer_ai_rag``); and an audio file
transcribed. Mounted by ``routes/pages.py``."""

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, Response

from app.components.web_frontend import (
    overseer_ai_agents,
    overseer_ai_catalog,
    overseer_ai_voice,
)
from app.components.web_frontend.chat_surface import HAS_VOICE, PERSISTED
from app.components.web_frontend.overseer_access import Db, overseer_db
from app.components.web_frontend.overseer_ai_common import (
    HAS_EVALS,
    HAS_RAG,
    PARTIALS,
    section_url,
)
from app.components.web_frontend.rendering import (
    close_dialog,
    dialog,
    form_fields,
    go_to,
    image_response,
    toast_response,
    with_toast,
)
from app.components.web_frontend.routes.partials import overseer_ai_rag
from app.core.log import logger

router = APIRouter(prefix=PARTIALS)
# What the stack has decides what is mounted (at the end): a database for
# the catalog, agents, context modules and saved facts; RAG for its
# collections and search; voice for transcription. A route for something
# the stack lacks is not there (a 404), never a crash.
stored = APIRouter()
with_voice = APIRouter()


@stored.get("/icons/{slug}")
async def provider_icon(
    request: Request,
    slug: str,
    db: Db = Depends(overseer_db),
) -> Response:
    """A provider's mark, for the browser to cache; the page only links to
    one the catalog holds, so a 404 here is a mark since removed."""
    from app.services.ai.service import org_icons

    icon = (await org_icons(db, [slug])).get(slug)
    if icon is None:
        raise HTTPException(status_code=404)
    return image_response(request, icon)


@stored.get("/models/drawer", response_class=HTMLResponse)
async def model_drawer(
    request: Request,
    model: str,
) -> Response:
    context = await overseer_ai_catalog.model_context(model)
    if context is None:
        raise HTTPException(status_code=404, detail="That model is not in the catalog.")
    return dialog(request, "pages/overseer/ai/_model_drawer.html", **context)


async def set_active_model(model_id: str, force: bool = False) -> Any:
    """The catalog's switch (a persistence backend's module): stored, and
    live for the next request."""
    from app.services.ai.service import set_active_model as switch

    return await switch(model_id, force=force)


@stored.post("/models/use")
async def use_model(
    model_id: Annotated[str, Form()] = "",
) -> Response:
    """Make ``model_id`` the model the app answers with."""
    result = await set_active_model(model_id)
    if not result.success:
        return toast_response(result.message, "error")
    return go_to(
        overseer_ai_catalog.model_url(model_id), result.message, target="#overseer-main"
    )


@stored.get("/agents/{slug}/drawer", response_class=HTMLResponse)
async def agent_drawer(
    request: Request,
    slug: str,
    db: Db = Depends(overseer_db),
) -> Response:
    context = await overseer_ai_agents.agent_context(db, slug)
    if context is None:
        raise HTTPException(status_code=404, detail="No such agent.")
    return dialog(request, "pages/overseer/ai/_agent_drawer.html", **context)


async def update_agent(db: Db, slug: str, changes: dict[str, Any]) -> Any:
    """The registry's update (validates, saves, drops the cached config)."""
    from app.services.ai.service import update_agent as update

    return await update(slug, changes, session=db)


@stored.post("/agents/{slug}")
async def save_agent(
    request: Request,
    slug: str,
    db: Db = Depends(overseer_db),
) -> Response:
    """Save the drawer's editor. A value the registry refuses is the toast."""
    form = await form_fields(request)
    ticked = await request.form()  # the same form (cached): its ticks by name
    try:
        changes = overseer_ai_agents.parse_agent_form(
            form,
            [str(name) for name in ticked.getlist("tools")],
            [str(slug) for slug in ticked.getlist("context_modules")],
        )
        agent = await update_agent(db, slug, changes)
    except ValueError as exc:  # the registry's errors are ValueErrors too
        return toast_response(str(exc), "error")
    if form.get("stay"):  # opened from a chat reply: stay in the thread
        return toast_response(f"Saved {agent.name}")
    return go_to(
        overseer_ai_agents.agents_url(agent=slug),
        f"Saved {agent.name}",
        target="#overseer-main",
    )


@stored.get("/modules/{slug}/drawer", response_class=HTMLResponse)
async def module_drawer(
    request: Request,
    slug: str,
    db: Db = Depends(overseer_db),
) -> Response:
    context = await overseer_ai_agents.module_context(db, slug)
    if context is None:
        raise HTTPException(status_code=404, detail="No such context module.")
    return dialog(request, "pages/overseer/ai/_module_drawer.html", **context)


async def update_module(db: Db, slug: str, changes: dict[str, Any]) -> Any:
    """The module registry's update (keeps the content invariant)."""
    from app.services.ai.service import update_context_module

    return await update_context_module(slug, session=db, **changes)


@stored.post("/modules/{slug}")
async def save_module(
    request: Request,
    slug: str,
    db: Db = Depends(overseer_db),
) -> Response:
    module = await overseer_ai_agents.module_row(db, slug)
    if module is None:
        raise HTTPException(status_code=404, detail="No such context module.")
    form = await form_fields(request)
    try:
        changes = overseer_ai_agents.parse_module_form(
            form, static=not module.get("fetch_function")
        )
        saved = await update_module(db, slug, changes)
    except ValueError as exc:  # the registry's refusals are ValueErrors
        return toast_response(str(exc), "error")
    return go_to(
        overseer_ai_agents.memory_url(module=slug),
        f"Saved {saved.name}",
        target="#overseer-main",
    )


async def _fact(db: Db, index: int) -> Any:
    facts = await overseer_ai_agents.fact_rows(db)
    fact = next((f for f in facts if f.index == index), None)
    if fact is None:
        raise HTTPException(status_code=404, detail="That fact is gone.")
    return fact


@stored.get("/facts/{index}/edit", response_class=HTMLResponse)
async def fact_form(
    request: Request,
    index: int,
    db: Db = Depends(overseer_db),
) -> Response:
    return dialog(
        request,
        "pages/overseer/ai/_fact_edit.html",
        fact=await _fact(db, index),
        url=f"{PARTIALS}/facts/{index}",
    )


async def correct_fact(db: Db, index: int, fact: str, category: str) -> Any:
    from app.services.ai.service import (
        DEFAULT_MEMORY_USER_ID,
        update_user_fact,
    )

    return await update_user_fact(
        DEFAULT_MEMORY_USER_ID, index, fact=fact, category=category, session=db
    )


@stored.post("/facts/{index}")
async def save_fact(
    index: int,
    fact: Annotated[str, Form()] = "",
    category: Annotated[str, Form()] = "general",
    db: Db = Depends(overseer_db),
) -> Response:
    if not fact.strip():
        return toast_response("A fact needs words; forget it instead.", "error")
    try:
        await correct_fact(db, index, fact.strip(), category.strip() or "general")
    except IndexError:
        raise HTTPException(status_code=404, detail="That fact is gone.") from None
    return go_to(
        overseer_ai_agents.memory_url(), "Fact corrected", target="#overseer-main"
    )


@stored.get("/facts/{index}/confirm-forget", response_class=HTMLResponse)
async def confirm_forget(
    request: Request,
    index: int,
    db: Db = Depends(overseer_db),
) -> Response:
    fact = await _fact(db, index)
    return dialog(
        request,
        "pages/overseer/_confirm.html",
        title="Forget this fact?",
        body=fact.fact,
        url=f"{PARTIALS}/facts/{index}",
        label="Forget",
        method="delete",
        done="Fact forgotten",
    )


async def forget_fact(db: Db, index: int) -> Any:
    from app.services.ai.service import (
        DEFAULT_MEMORY_USER_ID,
        delete_user_fact,
    )

    return await delete_user_fact(DEFAULT_MEMORY_USER_ID, index, session=db)


@stored.delete("/facts/{index}", status_code=204)
async def forget(
    index: int,
    db: Db = Depends(overseer_db),
) -> Response:
    try:
        await forget_fact(db, index)
    except IndexError:
        raise HTTPException(status_code=404, detail="That fact is gone.") from None
    return Response(status_code=204)


@with_voice.post("/voice/use")
async def use_voice(request: Request, db: Db = Depends(overseer_db)) -> Response:
    """A row's model, voice or engine on the active voice profile; one the
    catalog does not have is said so (``use_voice``'s ValueError)."""
    try:
        said = await overseer_ai_voice.use(db, await form_fields(request))
    except ValueError as exc:
        return toast_response(str(exc), "error")
    return _voice_said(f"Now using {said}.")


@with_voice.post("/voice/design")
async def save_design(request: Request, db: Db = Depends(overseer_db)) -> Response:
    """The voice designer's choices saved onto its profile."""
    said, saved = await overseer_ai_voice.save(db, await form_fields(request))
    if saved is None:
        return toast_response(said, "error")
    return _voice_said(said)


@with_voice.post("/voice/profiles")
async def make_profile(
    name: Annotated[str, Form()] = "", db: Db = Depends(overseer_db)
) -> Response:
    """A new voice profile, opened in its editor."""
    return _opened(await overseer_ai_voice.make(db, name))


@with_voice.post("/voice/profiles/{profile_id}/duplicate")
async def duplicate_profile(profile_id: int, db: Db = Depends(overseer_db)) -> Response:
    """A copy of a voice profile, opened in its editor."""
    return _opened(await overseer_ai_voice.duplicate(db, profile_id))


@with_voice.post("/voice/profiles/{profile_id}/rename")
async def rename_profile(
    profile_id: int, name: Annotated[str, Form()] = "", db: Db = Depends(overseer_db)
) -> Response:
    """A profile renamed, back on its editor; or why not."""
    return _opened(await overseer_ai_voice.rename(db, profile_id, name))


@with_voice.get("/voice/{kind}/{item_id}/confirm-delete", response_class=HTMLResponse)
async def confirm_delete(
    request: Request,
    kind: Literal["profiles", "clips"],
    item_id: int,
    db: Db = Depends(overseer_db),
) -> Response:
    """A profile's or a clip's Delete, asked first in the one modal."""
    asked = await overseer_ai_voice.delete_question(db, kind, item_id)
    return dialog(request, "pages/overseer/_confirm.html", **asked)


@with_voice.delete("/voice/profiles/{profile_id}")
async def delete_profile(profile_id: int, db: Db = Depends(overseer_db)) -> Response:
    """A profile deleted, back to the list; the one in use is refused."""
    try:
        name = await overseer_ai_voice.delete_profile(db, profile_id)
    except ValueError as exc:
        return close_dialog(toast_response(str(exc), "error"))
    return _voice_said(f"Deleted {name}.")


SAID = "pages/overseer/ai/_voice_pronunciation.html"


@with_voice.post("/voice/pronunciation", response_class=HTMLResponse)
async def save_pronunciation(
    request: Request,
    term: Annotated[str, Form()] = "",
    say: Annotated[str, Form()] = "",
    db: Db = Depends(overseer_db),
) -> Response:
    """How a term is said, saved: the list back with it (pattern 1), or
    the form with why not."""
    said, errors = await overseer_ai_voice.say_as(db, term, say)
    if errors:
        values = {"term": term, "say": say}
        context = overseer_ai_voice.said_context(values, errors)
        return dialog(request, SAID, status_code=422, **context)
    return with_toast(dialog(request, SAID, **overseer_ai_voice.said_context()), said)


@with_voice.post("/voice/pronunciation/delete", response_class=HTMLResponse)
async def remove_pronunciation(
    request: Request, term: Annotated[str, Form()] = "", db: Db = Depends(overseer_db)
) -> Response:
    """A term said as written again: the list back without it."""
    await overseer_ai_voice.unsay(db, term)
    return dialog(request, SAID, **overseer_ai_voice.said_context())


def _opened(result: tuple[str, int | None]) -> Response:
    """A profile just made, opened in its editor; or why not."""
    said, made = result
    if made is None:
        return toast_response(said, "error")
    return _voice_said(said, profile=str(made))


@with_voice.post("/voice/profile")
async def switch_voice(
    profile_id: Annotated[int, Form()], db: Db = Depends(overseer_db)
) -> Response:
    """Another voice profile made the active one; one that cannot be heard
    now says why (``switch_voice``'s ValueError)."""
    try:
        name = await overseer_ai_voice.switch(db, profile_id)
    except ValueError as exc:
        return toast_response(str(exc), "error")
    return _voice_said(f"Now speaking as {name}.")


@with_voice.post("/voice/transcribe", response_class=HTMLResponse)
async def transcribe(
    request: Request,
    audio: UploadFile,
) -> Response:
    """The file's words, from the speech API's transcription."""
    try:
        result = await overseer_ai_voice.transcribe(audio)
    except HTTPException as exc:  # its format and provider errors
        return toast_response(str(exc.detail), "error")
    return dialog(request, "pages/overseer/ai/_voice_transcript.html", result=result)


def _voice_said(said: str, **query: str) -> Response:
    """The Voice section again (where ``query`` says: a tab, a profile's
    editor, a clip's drawer), saying what was done."""
    return go_to(section_url("voice", **query), said, target="#overseer-main")


def _clips_said(said: str, clip_id: int | None = None) -> Response:
    """The Clips tab again, ``clip_id`` open in the drawer, saying what was
    done."""
    opened = {overseer_ai_voice.CLIP_PARAM: str(clip_id)} if clip_id else {}
    return _voice_said(said, tab="clips", **opened)


@with_voice.post("/voice/clips")
async def upload_clip(
    audio: UploadFile,
    name: Annotated[str, Form()] = "",
    db: Db = Depends(overseer_db),
) -> Response:
    """A clip of the file uploaded, open to check its words; or why not
    (no name, no audio, its words not heard)."""
    try:
        clip = await overseer_ai_voice.upload_clip(db, name, audio)
    except ValueError as exc:
        return toast_response(str(exc), "error")
    except HTTPException as exc:  # the transcription's own
        return toast_response(str(exc.detail), "error")
    return _clips_said(f"Made {clip.name}.", clip.id)


@with_voice.get("/voice/{kind}/new", response_class=HTMLResponse)
async def new_one(request: Request, kind: Literal["profiles", "clips"]) -> Response:
    """A new profile or clip, asked for in the one modal."""
    template, url = overseer_ai_voice.NEW[kind]
    return dialog(request, template, url=url)


@with_voice.get("/voice/clips/{clip_id}/drawer", response_class=HTMLResponse)
async def clip_drawer(
    request: Request, clip_id: int, db: Db = Depends(overseer_db)
) -> Response:
    context = await overseer_ai_voice.clip_context(db, clip_id)
    if context is None:
        raise HTTPException(status_code=404, detail="That clip is gone.")
    return dialog(request, "pages/overseer/ai/_voice_clip_drawer.html", **context)


@with_voice.post("/voice/clips/clone")
async def clone_voice(request: Request, db: Db = Depends(overseer_db)) -> Response:
    """A clip of the editor's voice, the editor opened on it; or why not."""
    try:
        said, editor = await overseer_ai_voice.clone(db, await form_fields(request))
    except ValueError as exc:
        return toast_response(str(exc), "error")
    except Exception:  # the voice's provider: a key, the network, a format
        logger.exception("A clip could not be made")
        return toast_response("The voice could not be recorded", "error")
    return go_to(editor, said, target="#overseer-main")


@with_voice.post("/voice/clips/{clip_id}")
async def edit_clip(
    clip_id: int,
    name: Annotated[str, Form()] = "",
    words: Annotated[str, Form()] = "",
    db: Db = Depends(overseer_db),
) -> Response:
    """A clip renamed, its words changed where it was uploaded."""
    try:
        clip = await overseer_ai_voice.edit_clip(db, clip_id, name, words)
    except ValueError as exc:
        return toast_response(str(exc), "error")
    return _clips_said(f"Saved {clip.name}.", clip.id)


@with_voice.delete("/voice/clips/{clip_id}")
async def delete_clip(clip_id: int, db: Db = Depends(overseer_db)) -> Response:
    """A clip deleted; refused while a profile speaks it."""
    try:
        name = await overseer_ai_voice.remove_clip(db, clip_id)
    except ValueError as exc:
        return close_dialog(toast_response(str(exc), "error"))
    return _clips_said(f"Deleted {name}.")


for part, present in (
    (stored, PERSISTED),
    (overseer_ai_rag.router, HAS_RAG),
    (with_voice, HAS_VOICE),
):
    if present:
        router.include_router(part)
if HAS_EVALS:
    from app.components.web_frontend.routes.partials import overseer_ai_evals

    router.include_router(overseer_ai_evals.router)
