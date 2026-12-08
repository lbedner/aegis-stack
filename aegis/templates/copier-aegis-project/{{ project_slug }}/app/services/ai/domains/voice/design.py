"""The voice designer: a profile's voice picked by who it sounds like
(gender, tone and accent filter the catalog's voices) and how it says
things (a premade style, then each dial and anything extra: ``delivery``),
heard unsaved (``design_settings``) and saved onto the profile
(``save_design``), the choices kept so it opens on them again.

``design_view`` is the one home of what an editor shows: both Overseers
draw it as it comes, the voices already narrowed and the design already
the form fields the server reads back (``parse_design``). Needs a database.
"""

from typing import Any, Self

from pydantic import ValidationError, model_validator
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings as app_settings
from app.core.voice_settings import TTS_SPEED_MAX, TTS_SPEED_MIN
from app.services.ai.domains.llm.queries import org_icons
from app.services.ai.domains.voice import library, profiles
from app.services.ai.domains.voice.catalog import (
    get_tts_models,
    get_tts_providers,
    get_tts_voices,
    get_voice,
    speaking_model,
    speeds,
    steers,
    voice_name,
)
from app.services.ai.domains.voice.delivery import (
    DIALS,
    IGNORED_NOTE,
    STYLES,
    TUNING_NOTE,
    Delivery,
    compose,
    tuned,
)
from app.services.ai.domains.voice.finder import (
    Blend,
    Finding,
    VoiceChoice,
    blend_for,
    find,
    voice_from,
)
from app.services.ai.domains.voice.models import (
    TTS_KEYS,
    TTS_ORGS,
    TTSProvider,
    VoiceInfo,
)
from app.services.ai.domains.voice.overview import (
    Frozen,
    ProfileRef,
    blocked,
    detail,
    provider_key,
    read_keys,
)
from app.services.ai.domains.voice.traits import family_of, language_of
from app.services.ai.domains.voice.tts.config import get_tts_config
from app.services.ai.models.voice import CallSetup, VoiceProfile

SPEED_RANGE = (TTS_SPEED_MIN, TTS_SPEED_MAX)
# A profile's editor, in three steps: who it is, how it talks, a last look.
STEPS = {"voice": "Voice", "delivery": "Delivery", "review": "Review"}
# One passage for every preview, so voices are compared on the same words:
# a figure, some bad news, and a question.
PREVIEW_TEXT = (
    "Here's where things stand. Three items came in since yesterday, and "
    "two of them are done. Heads up, though: one is already four days "
    "overdue. Want me to walk you through it?"
)


class Design(Frozen):
    """What the designer saves: the voice, the model it is spoken on (one
    that speaks it, else the voice's own default), how it says things, its
    speed. It checks itself, so a save over the API refuses what the form
    does."""

    voice: str
    model: str | None = None
    delivery: Delivery
    speed: float = 1.0

    @model_validator(mode="after")
    def _on_offer(self) -> Self:
        if get_voice(self.voice) is None:
            raise ValueError("Pick a voice from the list.")
        low, high = SPEED_RANGE
        if not low <= self.speed <= high:
            raise ValueError(f"Speed is a number from {low} to {high}.")
        return self


class ModelChoice(Frozen):
    """A model the chosen voice is spoken on, and whether it follows
    delivery instructions (the style and fine-tuning do nothing without)."""

    id: str
    note: str
    instructions: bool


class LockedProvider(Frozen):
    """A provider whose voices cannot be heard, and what it needs
    (``overview.blocked``): its key, or its server's address."""

    provider: str
    provider_name: str
    voices: int
    needs: str


class StyleChoice(Frozen):
    """A style as offered (Plain, no style, among them): its name, what it
    sounds like, and where it sets the dials."""

    label: str
    sounds: str
    dials: dict[str, str] = {}


# No style: the dials alone.
PLAIN = StyleChoice(label="Plain", sounds="No style; just the dials")


class ProfileSummary(Frozen):
    """A profile at a glance: its voice, its style, its speed, in use."""

    id: int
    name: str
    voice: str
    style: str
    speed: float
    active: bool


class Logo(Frozen):
    """A speech provider's logo: the catalog org that holds it (whose icon
    route serves it) and the image itself, base64."""

    org: str
    icon: str


class DesignView(Frozen):
    """An editor as it is drawn: the profile; the chosen voice and the Voice
    step's search, providers locked out; the styles and dials the model
    takes; what is picked, what it makes, and the form the server reads."""

    profile: ProfileRef
    active: bool
    steps: dict[str, str]
    # The chosen voice, pinned above the search (``find``).
    chosen: VoiceChoice | None
    find: Finding
    # Its blend rows, for a voice its server mixes.
    blend: Blend | None = None
    # Each speech provider's logo, where the catalog holds one.
    logos: dict[str, Logo]
    locked: list[LockedProvider]
    styles: dict[str, StyleChoice]
    # Each dial's choices, by value and as labeled; accent only where the
    # model steers it (else it comes with the voice: ``steers_accent``).
    dials: dict[str, dict[str, str]]
    steers_accent: bool
    voice: str
    model: str
    models: list[ModelChoice]
    # Whether the model follows delivery instructions at all.
    follows: bool
    delivery: Delivery
    speed: float
    # The speeds the model takes; None when it has no speed (Gemini).
    speed_range: tuple[float, float] | None
    # Whether Fine-tune holds a pick, so the editor opens it; its notes.
    tuned: bool
    tuning_note: str = TUNING_NOTE
    ignored_note: str = IGNORED_NOTE
    instructions: str
    form: dict[str, str]


def _voice_of(profile: VoiceProfile, setup: CallSetup | None = None) -> str:
    """The voice a profile speaks in: its own on the call setup's speaking
    provider, else its first, else that provider's default (one seeded
    from a .env that names no voice)."""
    spoken = profiles.settings_for(profile, app_settings, setup)
    if spoken.TTS_VOICE is None and (
        first := next(iter(profile.voices.values()), None)
    ):
        return first
    return get_tts_config(spoken).get_voice()


def voice_engines(profile: VoiceProfile) -> list[dict[str, Any]]:
    """Her voice on each speaking provider (``VoiceProfile.voices``), None
    where she has none yet: the designer picks one."""
    return [
        {
            "provider": p.id,
            "name": p.name,
            "local": p.is_local,
            "voice": voice_name(v) if (v := profile.voices.get(p.id)) else None,
        }
        for p in get_tts_providers()
    ]


async def _voices(
    chosen: str, own: VoiceInfo | None
) -> tuple[list[VoiceChoice], list[LockedProvider]]:
    """The voices that can be heard (and the chosen one, whatever: ``own``,
    listed or not, a blend), and each provider locked out by what it lacks."""
    providers = get_tts_providers()
    found = await read_keys(*(provider_key(p) for p in providers))
    if gemini := found.get(TTS_KEYS[TTSProvider.GEMINI]):
        await library.gemini_library(gemini)
    voices: list[VoiceChoice] = []
    locked: list[LockedProvider] = []
    for provider in providers:
        theirs = get_tts_voices(provider.id)
        if (
            own
            and own.provider_id == provider.id
            and own.id not in {v.id for v in theirs}
        ):
            theirs = [*theirs, own]
        if needs := blocked(provider, found):
            locked.append(
                LockedProvider(
                    provider=provider.id,
                    provider_name=provider.name,
                    voices=len(theirs),
                    needs=needs,
                )
            )
            theirs = [v for v in theirs if v.id == chosen]
        voices += [
            VoiceChoice(
                id=v.id,
                name=v.name,
                provider=provider.id,
                provider_name=provider.name,
                gender=v.gender or "neutral",
                tone=v.tone or "",
                family=family_of(v.tone or ""),
                accent=v.accent,
                language=language_of(v.accent) if v.accent else None,
                detail=detail(v.tone, v.gender, v.accent, provider.name),
                description=v.description or "",
            )
            for v in theirs
        ]
    return voices, locked


async def _logos(db: AsyncSession) -> dict[str, Logo]:
    """Each speech provider's logo, as the catalog holds its org's mark."""
    held = await org_icons(db, TTS_ORGS.values())
    return {
        provider.value: Logo(org=org, icon=held[org])
        for provider, org in TTS_ORGS.items()
        if org in held
    }


def _fit(speed: float, model: str) -> float:
    """``speed`` within what ``model`` takes (as it would be spoken)."""
    span = speeds(model)
    return min(max(speed, span[0]), span[1]) if span else speed


def _form(shown: Design, model: str, speed: float) -> dict[str, str]:
    """The design as the form fields ``parse_design`` reads back; the style
    it is drawn with also as ``was_style``, so a style just picked moves the
    dials and one kept leaves them as picked."""
    style = shown.delivery.style or ""
    fields = {
        "voice": shown.voice,
        "model": model,
        "speed": str(speed),
        "style": style,
        **{dial: getattr(shown.delivery, dial) for dial in DIALS},
        "extra": shown.delivery.extra or "",
        "was_style": style,
    }
    return {name: value for name, value in fields.items() if value}


async def design_view(
    db: AsyncSession,
    profile_id: int | None,
    picked: Design | None,
    query: Any = None,
) -> DesignView:
    """The designer on a profile, on ``picked`` (choices not yet saved)
    where given, else on what the profile has; the Voice step's search the
    one ``query`` asks for (``finder``)."""
    profile = await _profile(db, profile_id)
    setup = await profiles.call_setup(db)
    on = setup.tts_model if setup else app_settings.TTS_MODEL
    shown = picked or Design(
        voice=_voice_of(profile, setup),
        model=on,
        delivery=Delivery(**(profile.tts_delivery or {})),
        speed=profile.tts_speed,
    )
    model = speaking_model(shown.voice, shown.model or on) or ""
    spoken, accent = get_voice(shown.voice), "accent" in steers(model)
    voices, locked = await _voices(shown.voice, spoken)
    chosen = next((v for v in voices if v.id == shown.voice), None)
    speed = _fit(shown.speed, model)
    return DesignView(
        profile=ProfileRef(id=profile.id, name=profile.name),  # type: ignore[arg-type]
        active=profile.is_active,
        steps=STEPS,
        chosen=chosen,
        find=find(voices, chosen, query),
        blend=blend_for(shown.voice),
        logos=await _logos(db),
        locked=locked,
        styles={"": PLAIN}
        | {
            key: StyleChoice(
                label=s.label, sounds=f"{s.affect}; {s.tone.lower()}", dials=s.dials
            )
            for key, s in STYLES.items()
        },
        dials={
            dial: {choice: choice.title() for choice in choices}
            for dial, choices in DIALS.items()
            if dial != "accent" or accent
        },
        steers_accent=accent,
        voice=shown.voice,
        model=model,
        models=[
            ModelChoice(id=m.id, note=m.note, instructions=bool(m.steers))
            for m in get_tts_models()
            if spoken and m.id in spoken.model_ids
        ],
        follows=bool(steers(model)),
        delivery=shown.delivery,
        speed=speed,
        speed_range=speeds(model),
        tuned=tuned(shown.delivery),
        instructions=compose(shown.delivery, accent=accent),
        form=_form(shown, model, speed),
    )


def parse_design(form: Any) -> tuple[Design | None, list[str]]:
    """The designer's form as a design, and what is wrong with it. A style
    just picked (not the one the form was drawn with, ``was_style``) sets
    the dials to where it puts them; after that they are the form's."""
    form = dict(form)
    style = str(form.get("style") or "")
    if style in STYLES and style != form.get("was_style"):
        form |= STYLES[style].dials
    errors: list[str] = []
    try:
        delivery = Delivery(
            style=style or None,
            **{
                dial: str(form.get(dial) or Delivery.model_fields[dial].default)
                for dial in DIALS
            },
            extra=str(form.get("extra") or "").strip() or None,
        )
    except ValidationError as exc:
        errors += _said(exc)
        delivery = None
    try:
        speed = float(str(form.get("speed") or 1.0))
    except ValueError:
        speed = -1.0  # refused below, as any speed out of range is
    try:
        picked = Design(
            voice=voice_from(form),
            model=str(form.get("model") or "") or None,
            delivery=delivery or Delivery(),
            speed=speed,
        )
    except ValidationError as exc:
        errors += _said(exc)
    return (None, errors) if errors else (picked, [])


def _said(exc: ValidationError) -> list[str]:
    """A refusal's messages, as the form shows them."""
    return [e["msg"].removeprefix("Value error, ") for e in exc.errors()]


def _spoken_on(picked: Design, model: str | None) -> str:
    """The model a design is heard on: its own, else ``model`` where that
    speaks the voice, else one that does."""
    return speaking_model(picked.voice, picked.model or model) or ""


def _columns(picked: Design, model: str | None) -> dict[str, Any]:
    """The profile's columns a design sets besides the voice itself
    (``profiles.give_voice``): the speed it takes on the model it is heard
    on, the choices and the text they make."""
    spoken_on = _spoken_on(picked, model)
    return {
        "tts_speed": _fit(picked.speed, spoken_on),
        "tts_delivery": picked.delivery.model_dump(),
        "tts_instructions": compose(
            picked.delivery, accent="accent" in steers(spoken_on)
        ),
    }


async def _profile(db: AsyncSession, profile_id: int | None) -> VoiceProfile:
    """The profile asked for, else the active one (seeded from ``.env``
    when there is none yet)."""
    if profile_id is not None and (found := await db.get(VoiceProfile, profile_id)):
        return found
    return await profiles.seeded_active(db, app_settings)


async def save_design(
    db: AsyncSession, profile_id: int | None, picked: Design, service: Any
) -> VoiceProfile:
    """``picked`` on the profile, in use at once when it is the active one
    (``service`` drops the speech services built from the old values): the
    voice hers on its provider, heard on the model it was designed on where
    the call setup speaks that provider (``profiles.give_voice``)."""
    profile = await _profile(db, profile_id)
    setup = await profiles.seeded_setup(db, app_settings)
    saved, setup = await profiles.give_voice(
        db,
        setup,
        profile,
        picked.voice,
        picked.model,
        **_columns(picked, setup.tts_model),
    )
    if saved.is_active:
        profiles.apply(saved, app_settings, service, setup)
    return saved


def design_settings(picked: Design, settings: Any) -> Any:
    """``settings`` speaking as ``picked`` would, on a model that speaks
    it, for hearing it unsaved."""
    voice = get_voice(picked.voice)
    provider = voice.provider_id if voice else settings.TTS_PROVIDER
    columns = _columns(picked, settings.TTS_MODEL)
    return settings.model_copy(
        update={profiles.VOICE[c]: v for c, v in columns.items()}
        | {
            "TTS_VOICES": {**settings.TTS_VOICES, provider: picked.voice},
            "TTS_VOICE": picked.voice,
            "TTS_PROVIDER": provider,
            "TTS_MODEL": picked.model or settings.TTS_MODEL,
        }
    )


async def profile_summaries(db: AsyncSession) -> list[ProfileSummary]:
    """Every profile at a glance, the active one first (the first seeded
    from ``.env`` when there is none yet)."""
    await profiles.seeded_active(db, app_settings)
    every = await profiles.list_profiles(db)
    setup = await profiles.call_setup(db)
    return [
        ProfileSummary(
            id=p.id,  # type: ignore[arg-type]
            name=p.name,
            voice=(
                found.name
                if (found := get_voice(spoken := _voice_of(p, setup)))
                else spoken
            ),
            style=(
                STYLES[style].label
                if (style := (p.tts_delivery or {}).get("style")) in STYLES
                else PLAIN.label
            ),
            speed=p.tts_speed,
            active=p.is_active,
        )
        for p in sorted(every, key=lambda p: not p.is_active)
    ]


async def make_profile(db: AsyncSession, name: str) -> VoiceProfile:
    """A new profile, from the active one (``VoiceProfileError`` for a
    name taken or missing)."""
    return await profiles.create(db, name=name)
