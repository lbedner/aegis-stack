"""The voice designer: a profile's voice picked by who it sounds like
(gender, tone and accent filter the catalog's voices) and how it says
things (a premade style, then each dial and anything extra: ``delivery``),
heard unsaved (``design_settings``) and saved onto the profile
(``save_design``), the choices kept so it opens on them again.

``design_view`` is the one home of what an editor shows: both Overseers
draw it as it comes, the voices already narrowed and the design already
the form fields the server reads back (``parse_design``). Needs a database.
"""

import asyncio
from typing import Any, Self

from pydantic import ValidationError, model_validator
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings as app_settings
from app.core.voice_settings import TTS_SPEED_MAX, TTS_SPEED_MIN
from app.services.ai.domains.llm.queries import org_icons
from app.services.ai.domains.voice import call_setup, fitting, library, profiles
from app.services.ai.domains.voice.catalog import (
    fit,
    get_tts_providers,
    get_tts_voices,
    get_voice,
    speaking_model,
    speed_span,
    speeds,
    steers,
)
from app.services.ai.domains.voice.delivery import (
    DIAL_NAMES,
    DIALS,
    STYLES,
    TUNING_NOTE,
    Delivery,
    compose,
    opened,
    spoken_dials,
    tuned,
    voiced,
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
    blocked,
    detail,
    provider_key,
    read_keys,
)
from app.services.ai.domains.voice.traits import family_of, language_of
from app.services.ai.domains.voice.tts.cloning import kept
from app.services.ai.models.voice import VoiceProfile

SPEED_RANGE = (TTS_SPEED_MIN, TTS_SPEED_MAX)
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


class Logo(Frozen):
    """A speech provider's logo: the catalog org that holds it (whose icon
    route serves it) and the image itself, base64."""

    org: str
    icon: str


class DesignView(Frozen):
    """An editor as it is drawn: the profile as picked, unsaved (what a call
    speaks it in); the chosen voice and the Voice step's search, providers
    locked out; the styles and dials the model takes; what it makes, and the
    form the server reads."""

    profile: VoiceProfile
    # The steps, where each asked for lands, each one's back and next, and
    # the one model where there is no choice (``fitting.fit_steps``).
    steps: dict[str, str]
    lands: dict[str, str]
    around: dict[str, tuple[str | None, str | None]]
    spoken_on: str
    # The chosen voice, pinned above the search (``find``).
    chosen: VoiceChoice | None
    find: Finding
    # Its blend rows, for a voice its server mixes.
    blend: Blend | None = None
    # Each speech provider's logo, where the catalog holds one.
    logos: dict[str, Logo]
    locked: list[LockedProvider]
    styles: dict[str, StyleChoice]
    # Each spoken dial's choices (``delivery.spoken_dials``), by value and as
    # labeled; accent only where the model steers it (else it comes with
    # the voice: ``steers_accent``).
    dials: dict[str, dict[str, str]]
    # Writes' choices: on any model (``delivery.wording``).
    writes: dict[str, str]
    steers_accent: bool
    voice: str
    model: str
    models: list[fitting.ModelChoice]
    # Why the model takes none of her delivery, naming the models that say
    # the voice that would; "" where it takes it (``fitting.ignores``).
    ignores: str
    delivery: Delivery
    speed: float
    # The speeds the model takes; None when it has no speed (Gemini); as
    # read ("0.25–4×").
    speed_range: tuple[float, float] | None
    speed_span: str
    # Whether Fine-tune holds a pick, so the editor opens it; its notes.
    tuned: bool
    tuning_note: str = TUNING_NOTE
    instructions: str
    form: dict[str, str]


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
        **{dial: getattr(shown.delivery, dial) for dial in DIAL_NAMES},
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
    shown = picked or Design(
        voice=profile.voice,
        model=profile.tts_model,
        delivery=opened(profile),
        speed=profile.tts_speed,
    )
    model = speaking_model(shown.voice, shown.model or profile.tts_model) or ""
    spoken, accent = get_voice(shown.voice), "accent" in steers(model)
    (voices, locked), models = await asyncio.gather(
        _voices(shown.voice, spoken), fitting.models(spoken)
    )
    chosen = next((v for v in voices if v.id == shown.voice), None)
    speed = fit(shown.speed, model)
    labeled = {
        dial: {choice: choice.title() for choice in choices}
        for dial, choices in DIALS.items()
    }
    return DesignView(
        profile=VoiceProfile(
            id=profile.id,
            name=profile.name,
            is_active=profile.is_active,
            voice=shown.voice,
            tts_provider=spoken.provider_id if spoken else profile.tts_provider,
            tts_model=model or None,
            **_columns(shown, model),
        ),
        **fitting.fit_steps(models),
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
        dials={d: labeled[d] for d in spoken_dials(accent)},
        writes=labeled["writes"],
        steers_accent=accent,
        voice=shown.voice,
        model=model,
        models=models,
        ignores=fitting.ignores(model, models),
        delivery=shown.delivery,
        speed=speed,
        speed_range=speeds(model),
        speed_span=speed_span(model),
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
                for dial in DIAL_NAMES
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


def _heard_on(picked: Design, model: str | None) -> str:
    """The model a design is heard on: its own, else ``model`` where that
    speaks the voice, else one that does."""
    return speaking_model(picked.voice, picked.model or model) or ""


def _columns(picked: Design, model: str | None) -> dict[str, Any]:
    """The profile's columns a design sets besides the voice itself
    (``profiles.give_voice``): the speed it takes on the model it is heard
    on, and the choices."""
    spoken_on = _heard_on(picked, model)
    return {
        "tts_speed": fit(picked.speed, spoken_on),
        **picked.delivery.model_dump(),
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
    voice hers, spoken on the model it was designed on
    (``profiles.give_voice``). A
    clone's clip is kept first: rendering it is a network call, which a
    write lock taken by the reads below would hold every writer behind."""
    voice = await kept(picked.voice)
    profile = await _profile(db, profile_id)
    saved = await profiles.give_voice(
        db, profile, voice, picked.model, **_columns(picked, profile.tts_model)
    )
    if saved.is_active:
        profiles.apply(saved, app_settings, service)
    return saved


def design_settings(picked: Design, settings: Any) -> Any:
    """``settings`` speaking as ``picked`` would, on a model that speaks
    it, for hearing it unsaved."""
    voice = get_voice(picked.voice)
    provider = voice.provider_id if voice else settings.TTS_PROVIDER
    return settings.model_copy(
        update={
            "TTS_SPEED": _columns(picked, settings.TTS_MODEL)["tts_speed"],
            **voiced(picked.delivery, None),
            "TTS_VOICE": picked.voice,
            "TTS_PROVIDER": provider,
            "TTS_MODEL": picked.model or settings.TTS_MODEL,
        }
    )


async def profile_summaries(db: AsyncSession) -> list[Any]:
    """Every profile as Speaks as shows it (``call_setup.Speaker``), the
    active one first (the first seeded from ``.env`` when there is none
    yet)."""
    await profiles.seeded_active(db, app_settings)
    every = await profiles.list_profiles(db)
    return await summarise(db, sorted(every, key=lambda p: not p.is_active))


async def summarise(db: AsyncSession, voices: list[VoiceProfile]) -> list[Any]:
    """``voices`` as the Profiles tab lists them: as Speaks as shows them,
    each engine asked once whether it can run, with what a minute costs."""
    from app.services.ai.domains.voice import live_engines

    heard = await call_setup.speakers(
        voices, app_settings, await live_engines.calling(db)
    )
    return await call_setup.priced(heard)


async def make_profile(db: AsyncSession, name: str) -> VoiceProfile:
    """A new profile, blank: it is made from the Voice step up
    (``VoiceProfileError`` for a name taken or missing)."""
    return await profiles.create(db, name=name)


async def duplicate_profile(db: AsyncSession, profile_id: int) -> VoiceProfile:
    """A copy of profile ``profile_id``, named after it ("Hers copy",
    numbered where taken)."""
    every = await profiles.list_profiles(db)
    like = next((p for p in every if p.id == profile_id), None)
    if like is None:
        raise profiles.VoiceProfileError(profiles.GONE)
    taken = {p.name for p in every}
    name, n = f"{like.name} copy", 2
    while name in taken:
        name, n = f"{like.name} copy {n}", n + 1
    return await profiles.create(db, name=name, like=like)
