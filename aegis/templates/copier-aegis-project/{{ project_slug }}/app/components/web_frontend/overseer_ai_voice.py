"""The Overseer AI page's Voice section: the voice overview's rows
(``voice_overview``, the one the Flet Overseer reads over the API) in one
tight table on the canvas, each provider in its own color, narrowed by the
page's filters with no request (``data-facets``), each heard on its own
voice and model through the voice API's preview route.

Use puts a row on the active profile and Profile switches it
(``use_voice``, ``switch_voice``), saved and applied at once; Edit opens
the profile's own editor, the chat surface's voice dialog. Transcription is
the speech API's ``transcribe_audio``. Offered wherever ``ai[...,voice]``
installed the voice domain.
"""

from collections.abc import Awaitable, Mapping
from typing import TYPE_CHECKING, Any, NamedTuple
from urllib.parse import urlencode

from fastapi import UploadFile

from app.core import discovery

from .assets import static_url
from .overseer_ai_common import PARTIALS, icon_url, section_url, tab_links
from .rendering import drawer_state, or_404

if TYPE_CHECKING:
    # Only a stack with a database has it; a voice-only one does not.
    from sqlmodel.ext.asyncio.session import AsyncSession

API = "/api/v1/voice"
# A voice said: by the voice in the path, or as a field beside the line.
SAY = f"{API}/preview"
PREVIEW = f"{SAY}/"
# The speech server's own page (Inference > Kokoro-FastAPI), where the inference
# component tracks it: what it reports of itself, its model, its charts.
SPEECH_PAGE = discovery.optional(
    "app.components.web_frontend.overseer_inference_speech", "SPEECH_PAGE"
)


def _shipped_marks() -> dict[str, str]:
    """The mark of each provider a server of yours runs, which no catalog
    org holds, as the static route serves it."""
    from app.services.ai.service import TTSProvider

    return {TTSProvider.LOCAL_SERVER.value: static_url("marks/kokoro.png")}


def _speak(voice: str, model: str) -> str:
    """Where ``voice`` is heard on ``model``: the voice API's preview."""
    return f"{PREVIEW}{voice}?{urlencode({'model': model})}"


def _row(row: Any, colors: dict[str, int]) -> dict[str, Any]:
    """A row as the page draws it: its provider's color, the models a
    filter matches, where it is heard, and the speech server's page for a
    row of its."""
    from app.services.ai.service import TTSProvider

    served = row.provider == TTSProvider.LOCAL_SERVER.value
    return row.model_dump() | {
        "color": colors[row.provider],
        "models": " ".join(row.models),
        "speak": _speak(*row.sample) if row.sample else None,
        "speech_page": SPEECH_PAGE if served else None,
    }


def _voice_groups(voices: list[Any]) -> list[dict[str, Any]]:
    """The voices that can be heard here (a blocked one has no sample),
    under their providers: the picker that says a line below the table."""
    groups: dict[str, list[dict[str, str]]] = {}
    for r in voices:
        groups.setdefault(r.provider_name, []).append(
            {"id": r.sample[0], "name": r.name, "detail": r.detail}
        )
    return [{"label": label, "voices": found} for label, found in groups.items()]


def _options(name: str, labels: dict[str, str]) -> list[dict[str, Any]]:
    """A filter's choices (``checklist``), none ticked."""
    return [{"name": name, "value": v, "label": label} for v, label in labels.items()]


# The section's tabs: Profiles (its own address), Clips, then Models.
TABS = {
    "profiles": "Profiles",
    "clips": "Clips",
    "pronunciation": "Pronunciation",
    "models": "Models",
}
CLIP_PARAM = "clip"
CLIPS_URL = f"{PARTIALS}/voice/clips"
PROFILES_URL = f"{PARTIALS}/voice/profiles"
# A profile's or clip's own URL plus this asks before it is deleted
# (``delete_question``).
CONFIRM = "/confirm-delete"


class Kind(NamedTuple):
    """A profile or a clip, by its route segment, for what both do alike."""

    url: str  # its list's address; ``/{id}`` is one of them
    table: str  # its model on the AI service
    new: str  # the dialog asking for a new one, posting to ``url``
    gone: str  # what its Delete costs


KINDS = {
    "profiles": Kind(
        PROFILES_URL,
        "VoiceProfile",
        "pages/overseer/ai/_voice_profile_new.html",
        "It cannot be undone.",
    ),
    "clips": Kind(
        CLIPS_URL,
        "VoiceClip",
        "pages/overseer/ai/_voice_clip_new.html",
        "Profiles can no longer pick it.",
    ),
}
SAID_URL = f"{PARTIALS}/voice/pronunciation"


def clip_drawer_url(clip_id: int | str) -> str:
    return f"{CLIPS_URL}/{clip_id}/drawer"


def _ai() -> Any:
    import app.services.ai.service as ai

    return ai


def _designs() -> Any:
    """The voice designer, where the stack keeps voice profiles."""
    return getattr(_ai(), "design", None)


def _unloaded() -> list[str]:
    """Why the voice profiles did not load at startup (``profiles.unloaded``);
    none where the stack keeps none."""
    profiles = getattr(_ai(), "profiles", None)
    return profiles.unloaded if profiles else []


async def voice_context(db: "AsyncSession", query: Mapping[str, str]) -> dict[str, Any]:
    """The tab asked for (Models where nothing can be designed: no
    profiles kept), under the tab row; Profiles is the list, or one
    profile's editor when one is asked for; Clips, every clip."""
    tab = query.get("tab") if query.get("tab") in TABS else "profiles"
    if _designs() is None:
        tab = "models"
    frame = {
        "unloaded": _unloaded(),
        "tab": tab,
        "tabs": tab_links(
            "voice",
            {k: v for k, v in TABS.items() if k == "models" or _designs() is not None},
            tab,
            "profiles",
        ),
    }
    if tab == "models":
        return frame | await _models(db)
    if tab == "clips":
        return frame | await _clips(db, query)
    if tab == "pronunciation":
        return frame | said_context()
    if query.get("profile", "").isdigit():
        return frame | await _editor(db, query)
    return frame | await _profiles(db)


async def _profiles(db: "AsyncSession") -> dict[str, Any]:
    """Every profile as Speaks as shows it, each to hear, edit, copy,
    delete or put in use."""
    from .chat_calls import where

    summaries = await _designs().profile_summaries(db)
    return {
        "editing": False,
        "summaries": [
            s.model_dump()
            | {
                "runs": where(s.local),
                "edit": section_url("voice", profile=str(s.id)),
                "listen": f"{API}/design/profiles/{s.id}/preview",
                "delete": f"{PROFILES_URL}/{s.id}{CONFIRM}",
                "duplicate": f"{PROFILES_URL}/{s.id}/duplicate",
            }
            for s in summaries
        ],
        "new_url": f"{PROFILES_URL}/new",
        "profile_url": f"{PARTIALS}/voice/profile",
    }


async def _clip_rows(db: "AsyncSession") -> list[dict[str, Any]]:
    """Every clip: where it came from, who speaks it, its audio and its
    clone's, and the URL it is changed at."""
    from app.services.ai.service import clips

    speaking = await clips.users(db)
    return [
        {
            "id": c.id,
            "name": c.name,
            "open": {
                "label": c.name,
                "url": section_url("voice", tab="clips", **{CLIP_PARAM: str(c.id)}),
            },
            "words": c.words,
            "uploaded": not c.source,
            "origin": clips.origin(c),
            "spoken": ", ".join(speaking.get(clips.clip_voice(c.id), [])) or "Nobody",
            "audio": f"{API}/design/clips/{c.id}/audio",
            "listen": PREVIEW + clips.clip_voice(c.id),
            "url": f"{CLIPS_URL}/{c.id}",
            "delete": f"{CLIPS_URL}/{c.id}{CONFIRM}",
        }
        for c in await clips.known(db)
    ]


async def _clips(db: "AsyncSession", query: Mapping[str, str]) -> dict[str, Any]:
    """Every clip, a row each, the one asked for open in the drawer; and
    the dialog a new one is made in."""
    wanted = query.get(CLIP_PARAM) or ""
    url = clip_drawer_url(wanted) if wanted.isdigit() else None
    return drawer_state(CLIP_PARAM, url) | {
        "clips": await _clip_rows(db),
        "new_url": f"{CLIPS_URL}/new",
    }


async def clip_context(db: "AsyncSession", clip_id: int) -> dict[str, Any] | None:
    """One clip for the drawer: heard, renamed, reworded where it was
    uploaded, deleted; None for no such clip."""
    found = next((c for c in await _clip_rows(db) if c["id"] == clip_id), None)
    return {"clip": found} if found else None


async def _editor(db: "AsyncSession", query: Mapping[str, str]) -> dict[str, Any]:
    """One profile's editor at a step (``go``, a step button just pressed,
    over ``step``, the one it was on), drawn from the designer's view
    (``design_view``): the choices the form carries where it carries any,
    the Voice step narrowed by the filters it sends."""
    design = _designs()
    picked = design.parse_design(query)[0] if "voice" in query else None
    view = await design.design_view(db, int(query["profile"]), picked, query)
    asked = next(
        (s for s in (query.get("go"), query.get("step")) if s in view.lands), "voice"
    )
    step = view.lands[asked]
    return {
        "editing": True,
        "view": view,
        "step": step,
        "on_calls": await _on_calls(db, view) if step == "review" else None,
        # Each provider's logo, served by the AI page's icon route; one
        # a server of yours runs has no catalog org, so its mark ships here.
        "marks": _shipped_marks()
        | {p: icon_url(logo.org) for p, logo in view.logos.items()},
        # The accent checklist follows the other filters: a new id when its
        # options change, so the page draws them (a checklist is preserved).
        "accent_id": "ai-voice-accent-"
        + str(abs(hash(tuple(o.value for o in view.find.options["accent"])))),
        "sample_url": PREVIEW,
        "back_url": section_url("voice"),
        "save_url": f"{PARTIALS}/voice/design",
        "rename_url": f"{PROFILES_URL}/{view.profile.id}/rename",
        "delete_url": f"{PROFILES_URL}/{view.profile.id}{CONFIRM}",
        "clone_url": f"{CLIPS_URL}/clone",
        "listen_url": f"{API}/design/preview",
        # Each style as it would be picked: its dials, the rest kept.
        "style_listen": {
            key: f"{API}/design/preview?"
            + urlencode(view.form | style.dials | {"style": key, "was_style": key})
            for key, style in view.styles.items()
            if key
        },
    }


async def _on_calls(db: "AsyncSession", view: Any) -> dict[str, Any] | None:
    """What a call speaks the profile in, as edited: the call page's
    Speaks-as line: hers on her vendor, else its own. None on an install
    that holds no calls."""
    from app.services.ai.service import live_engines

    from .chat_calls import on_calls
    from .chat_surface import HAS_CALLS

    if not HAS_CALLS:
        return None

    return on_calls(view.profile, await live_engines.calling(db))


async def _models(db: "AsyncSession") -> dict[str, Any]:
    """Every model and voice, as the voice overview has them."""
    from app.services.ai.service import voice_overview

    found = await voice_overview(db)
    providers = {r.provider: r.provider_name for r in found.rows}
    voices = [r for r in found.rows if r.kind == "voice" and r.sample]
    names = {r.sample[0]: r.name for r in voices}
    speaking = found.rows[0].sample
    # The voice in use where it can be heard, else the first that can.
    current = speaking[0] if speaking else next(iter(names), None)
    colors = {p: i + 1 for i, p in enumerate(providers)}
    return {
        "rows": [_row(r, colors) for r in found.rows],
        "kinds": _options("kind", found.kinds),
        "providers": _options("provider", providers),
        "models": _options(
            "model", {m: m for r in found.rows if r.kind != "use" for m in r.models}
        ),
        "use_url": f"{PARTIALS}/voice/use",
        "voice_groups": _voice_groups(voices),
        "current_voice": current,
        "current_voice_name": names.get(current or "", current),
        "say_url": SAY,
        "transcribe_url": f"{PARTIALS}/voice/transcribe",
    }


async def save(db: "AsyncSession", form: Mapping[str, str]) -> tuple[str, int | None]:
    """The designer's form saved onto its profile: what was said, and the
    profile (None when the form was refused, and why)."""
    from app.components.backend.api.ai.service import ai_service

    design = _designs()
    picked, errors = design.parse_design(form)
    if picked is None:
        return " ".join(errors), None
    profile = form.get("profile", "")
    saved = await design.save_design(
        db, int(profile) if profile.isdigit() else None, picked, ai_service
    )
    return f"Saved {saved.name}.", saved.id


async def make(db: "AsyncSession", name: str) -> tuple[str, int | None]:
    """A new profile, blank (``_made``)."""
    return await _made(_designs().make_profile(db, name))


async def duplicate(db: "AsyncSession", profile_id: int) -> tuple[str, int | None]:
    """A copy of profile ``profile_id`` (``_made``)."""
    return await _made(_designs().duplicate_profile(db, profile_id))


async def _made(job: Awaitable[Any], done: str = "Made") -> tuple[str, int | None]:
    """What was said of a profile being made (or ``done`` otherwise), and
    the profile (None when it was refused, and why)."""
    try:
        made = await job
    except _ai().profiles.VoiceProfileError as exc:
        return str(exc), None
    return f"{done} {made.name}.", made.id


async def rename(
    db: "AsyncSession", profile_id: int, name: str
) -> tuple[str, int | None]:
    """Profile ``profile_id`` renamed (``_made``)."""
    from app.components.backend.api.ai.service import ai_service
    from app.services.ai.service import rename_voice

    return await _made(rename_voice(db, profile_id, name, ai_service), "Renamed to")


async def delete_question(
    db: "AsyncSession", kind: str, item_id: int
) -> dict[str, Any]:
    """A profile's or a clip's Delete, asked in the one modal
    (``_confirm.html``); its button sends the DELETE."""
    it = KINDS[kind]
    row = or_404(await db.get(getattr(_ai(), it.table), item_id))
    return {
        "title": f"Delete {row.name}?",
        "body": it.gone,
        "url": f"{it.url}/{item_id}",
        "label": "Delete",
        "method": "delete",
    }


async def delete_profile(db: "AsyncSession", profile_id: int) -> str:
    """Profile ``profile_id`` deleted; its name. The one in use is refused
    (``profiles.delete``)."""
    return await _ai().profiles.delete(db, profile_id)


def said_context(
    values: dict[str, str] | None = None, errors: list[str] | None = None
) -> dict[str, Any]:
    """The Pronunciation tab: how every voice says each term, any row
    removable, and the form a term is saved with (``values`` and
    ``errors`` as it was sent back)."""
    return {
        "said": _ai().pronunciation_list(),
        "said_url": SAID_URL,
        "values": values or {},
        "errors": errors or [],
    }


async def say_as(db: "AsyncSession", term: str, say: str) -> tuple[str, list[str]]:
    """How ``term`` is said, saved; what was said, or why not."""
    pronunciations = _ai().pronunciations
    try:
        await pronunciations.save(db, term=term, say=say)
    except pronunciations.PronunciationError as exc:
        return "", [str(exc)]
    return f"Saved how {term.strip()} is said.", []


async def unsay(db: "AsyncSession", term: str) -> None:
    """``term`` said as written again."""
    await _ai().pronunciations.remove(db, term)


async def use(db: "AsyncSession", choice: dict[str, str]) -> str:
    """A row's choice on the active profile; what it uses now."""
    from app.components.backend.api.ai.service import ai_service
    from app.services.ai.service import use_voice

    return await use_voice(db, choice, ai_service)


async def switch(db: "AsyncSession", profile_id: int) -> str:
    """Another profile made the active one; its name."""
    from app.components.backend.api.ai.service import ai_service
    from app.services.ai.service import switch_voice

    rows = await switch_voice(db, profile_id, ai_service)
    return next(p.name for p in rows if p.is_active)


async def transcribe(audio: UploadFile) -> Any:
    """The speech API's transcription, unchanged: its format checks and its
    errors (``HTTPException``) are the page's too."""
    from app.components.backend.api.ai.speech import transcribe_audio

    return await transcribe_audio(audio=audio, language=None)


async def upload_clip(db: "AsyncSession", name: str, audio: UploadFile) -> Any:
    """A clip of the file uploaded, its words transcribed (checked in its
    drawer). A clip with no name is refused before the transcription is
    paid for."""
    from app.services.ai.service import clips

    if not name.strip():
        raise clips.ClipError("A clip needs a name")
    data = await audio.read()
    await audio.seek(0)
    return await clips.made(db, name, data, (await transcribe(audio)).text)


# The editor's fields a clip just made of its voice does not keep: the
# voice's own (its model, its blend rows) and the step button pressed.
_NOT_KEPT = ("voice", "model", "go", "blend_", "mix", "weight")


async def clone(db: "AsyncSession", form: Mapping[str, str]) -> tuple[str, str]:
    """A clip of the voice the editor's form picks, said as it would say
    it (a designed voice frozen so): what was said, and the editor on the
    clip, the rest of its choices kept."""
    from app.core.config import settings
    from app.services.ai.service import clips

    design = _designs()
    picked, errors = design.parse_design(form)
    if picked is None:
        raise clips.ClipError(" ".join(errors))
    made = await clips.cloned(db, design.design_settings(picked, settings))
    kept = {k: v for k, v in form.items() if not k.startswith(_NOT_KEPT)}
    editor = section_url("voice", **kept, voice=clips.clip_voice(made.id))
    return f"Made the clip {made.name}.", editor


async def edit_clip(db: "AsyncSession", clip_id: int, name: str, words: str) -> Any:
    """Clip ``clip_id`` renamed, reworded where it was uploaded."""
    from app.services.ai.service import clips

    return await clips.edit(db, clip_id, name, words)


async def remove_clip(db: "AsyncSession", clip_id: int) -> str:
    """Clip ``clip_id`` deleted; its name."""
    from app.services.ai.service import clips

    return await clips.remove(db, clip_id)
