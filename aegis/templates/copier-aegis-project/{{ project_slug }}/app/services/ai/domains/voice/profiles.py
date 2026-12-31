"""Voice profiles and the call setup: which voice is active, and putting
both to work.

Two rows meet on the running settings, the way the active model does: the
call setup (``CallSetup``: what a call hears and runs on, how it behaves)
and the active voice (``VoiceProfile``: how she sounds, the engine and
model that say her included). Everything that already reads
``settings.TTS_*`` / ``STT_*`` / ``VOICE_*`` follows them unchanged;
``TTS_VOICE`` is the voice's for its own speaking provider. The speech
services read their config once when built, so applying either also drops
them for the next call to rebuild.
"""

from typing import Any, get_args

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.time import utcnow
from app.core.voice_settings import (
    LIVE_IDLE_MAX_SECONDS,
    Reply,
    WorkingSound,
    setting_default,
)
from app.services.ai.domains.voice import delivery, lines, pronunciations, queries
from app.services.ai.domains.voice.catalog import (
    get_stt_model,
    get_stt_models,
    get_tts_model,
    get_tts_voices,
    get_voice,
    says,
    speaking_model,
)
from app.services.ai.domains.voice.models import DEFAULT_TTS_VOICES, TTSProvider
from app.services.ai.domains.voice.tts import server
from app.services.ai.models.voice import CallSetup, VoiceProfile

# The first profile, seeded from ``.env``.
SEEDED_NAME = "Default"

# Column -> the setting it drives, one table per row: read both ways, to
# seed from .env and to put the row onto the settings.
SETUP = {
    "stt_provider": "STT_PROVIDER",
    "stt_model": "STT_MODEL",
    "reply": "VOICE_REPLY",
    "working_sound": "VOICE_WORKING_SOUND",
    "live_idle_seconds": "VOICE_LIVE_IDLE_SECONDS",
    "live_engine": "VOICE_LIVE_ENGINE",
}
# How it sounds, as settings, what says it included; with its delivery
# choices, what a new voice copies from the active one.
VOICE = {
    "tts_provider": "TTS_PROVIDER",
    "tts_model": "TTS_MODEL",
    "voice": "TTS_VOICE",
    "tts_speed": "TTS_SPEED",
}
COPIED = (*VOICE, *delivery.Delivery.model_fields)


def setting_values(
    profile: VoiceProfile | None = None, setup: CallSetup | None = None
) -> dict[str, Any]:
    """The settings ``profile`` and ``setup`` drive, by setting name."""
    values: dict[str, Any] = {}
    if setup is not None:
        values |= {key: getattr(setup, column) for column, key in SETUP.items()}
    if profile is not None:
        values |= {key: getattr(profile, column) for column, key in VOICE.items()}
        values["VOICE_PROFILE"] = profile.name
        values |= delivery.voiced(delivery.of(profile), profile.extra)
    return values


# What the call setup's form may say (what a call runs on is picked from
# the voice dialog's lists: ``chat_models.use_for_calls``, Hears).
IDLE_RANGE = (0, LIVE_IDLE_MAX_SECONDS)


def choices() -> dict[str, tuple[str, ...]]:
    """What each picked column of the form may be: what it checks, what it
    offers. Read when asked: a hearing server's models come in after start."""
    return {
        "stt_model": tuple(m.id for m in get_stt_models()),
        "reply": get_args(Reply),
        "working_sound": get_args(WorkingSound),
    }


def form_choices() -> dict[str, list[dict[str, Any]]]:
    """The setup form's options, from the one list each (``choices``)."""
    return {
        column: [{"id": v, "name": v} for v in allowed]
        for column, allowed in choices().items()
    }


def parse_form(form: Any) -> tuple[dict[str, Any], list[str]]:
    """The call setup's form as column values, and what is wrong with it."""
    errors: list[str] = []
    values: dict[str, Any] = {}
    for column, allowed in choices().items():
        value = str(form.get(column) or "")
        if value not in allowed:
            errors.append(f"{column.replace('_', ' ')}: pick one of the choices.")
        values[column] = value
    values.update(hearing(values["stt_model"]))
    try:
        idle = int(str(form.get("live_idle_seconds") or ""))
        if not IDLE_RANGE[0] <= idle <= IDLE_RANGE[1]:
            raise ValueError
        values["live_idle_seconds"] = idle
    except ValueError:
        errors.append(
            f"Check in after is whole seconds from {IDLE_RANGE[0]} to {IDLE_RANGE[1]}."
        )
    return values, errors


def hearing(model_id: str) -> dict[str, str]:
    """The columns a hearing model sets: it, and its own provider (an
    OpenAI model kept beside Parakeet would be asked of Parakeet); none for
    a model the catalog does not know."""
    heard = get_stt_model(model_id)
    return {"stt_model": model_id, "stt_provider": heard.provider_id} if heard else {}


def speaking(model_id: str) -> bool:
    """Whether ``model_id`` is a speaking model: one the catalog knows,
    with voices (Base's are clips, which a process may not have read)."""
    return bool(
        get_tts_model(model_id)
        and (get_tts_voices(model_id=model_id) or model_id in server.CLONER.kinds)
    )


async def hear_with(session: AsyncSession, settings: Any, model_id: str) -> CallSetup:
    """The call setup hearing with ``model_id`` (its Hears)."""
    columns = hearing(model_id)
    if not columns:
        raise VoiceProfileError(f"{model_id} is not a hearing model.")
    return await set_up(session, settings, **columns)


async def speak_with(
    session: AsyncSession, settings: Any, model_id: str
) -> VoiceProfile:
    """The active voice spoken by ``model_id`` (seeded from ``settings``
    when there is none yet); refused where it cannot say her voice
    (``says``), as another would speak instead: her on that model is
    another profile."""
    if not speaking(model_id):
        raise VoiceProfileError(f"{model_id} is not a speaking model.")
    active = await seeded_active(session, settings)
    if not says(active.voice, model_id):
        raise VoiceProfileError(
            f"{model_id} cannot say {active.name}: a voice it says is another profile."
        )
    return await give_voice(session, active, active.voice, model_id)


def settings_for(
    profile: VoiceProfile, settings: Any, setup: CallSetup | None = None
) -> Any:
    """A copy of ``settings`` sounding as ``profile`` (on ``setup`` where
    given) - for a preview, which must not change the voice in use."""
    return settings.model_copy(update=setting_values(profile, setup))


async def profile_voice(db: AsyncSession, profile_id: int, settings: Any) -> Any:
    """``settings`` in a saved profile's voice, or None if it is missing.
    The caller opens the session read-only so speech can record usage on a
    separate connection without waiting on the preview's write lock."""
    profile = await db.get(VoiceProfile, profile_id)
    return settings_for(profile, settings) if profile else None


class VoiceProfileError(ValueError):
    """A profile change that cannot be made (a duplicate name, a missing row)."""


NEEDS_NAME = "A voice needs a name."
GONE = "That voice no longer exists."


async def _named(session: AsyncSession, name: str, was: str | None = None) -> str:
    """``name`` as a voice is called (it was ``was``): stripped, given, and
    no other voice's; else ``VoiceProfileError`` with why."""
    name = name.strip()
    if not name:
        raise VoiceProfileError(NEEDS_NAME)
    if name != was and await queries.profile_named(session, name) is not None:
        raise VoiceProfileError(f'There is already a voice called "{name}".')
    return name


async def list_profiles(session: AsyncSession) -> list[VoiceProfile]:
    """Every voice profile, by name, with the clips' names read for the
    catalog (``clips.known``): every surface listing profiles comes here."""
    from . import clips

    await clips.known(session)
    return await queries.all_profiles(session)


active_profile = queries.active_profile
call_setup = queries.call_setup


def _from_settings(settings: Any) -> dict[str, Any]:
    """A first voice's columns, from .env: its voice on its provider (that
    provider's default where .env names none: a profile always names one)."""
    from .tts.config import get_tts_config  # it imports the catalog

    picked = delivery.riding(settings)
    return (
        {column: getattr(settings, key) for column, key in VOICE.items()}
        | {"voice": get_tts_config(settings).get_voice()}
        # Choices where .env names them, else its text as written by hand.
        | (picked.model_dump() if picked else {"extra": settings.TTS_INSTRUCTIONS})
    )


async def seed_from_settings(
    session: AsyncSession, settings: Any
) -> VoiceProfile | None:
    """The call setup and a first profile, from .env, made active - each
    only when there is none. Returns the profile, or None when profiles
    already exist (they are the app's)."""
    await seeded_setup(session, settings)
    return await _seeded_profile(session, settings)


async def _seeded_profile(session: AsyncSession, settings: Any) -> VoiceProfile | None:
    """A first profile from .env, made active, when there is none."""
    if await queries.any_profile(session):
        return None
    seeded = VoiceProfile(name=SEEDED_NAME, is_active=True, **_from_settings(settings))
    session.add(seeded)
    await session.commit()
    return seeded


async def seeded_setup(session: AsyncSession, settings: Any) -> CallSetup:
    """The call setup, seeded from ``settings`` (``.env``) when there is
    none yet. One read."""
    setup = await queries.call_setup(session)
    if setup is None:
        setup = CallSetup(
            **{column: getattr(settings, key) for column, key in SETUP.items()}
        )
        session.add(setup)
        await session.commit()
    return setup


async def set_up(session: AsyncSession, settings: Any, **changes: Any) -> CallSetup:
    """``changes`` on the call setup (seeded from ``settings`` first when
    there is none)."""
    return await _change(session, await seeded_setup(session, settings), changes)


async def _change(
    session: AsyncSession, setup: CallSetup, changes: dict[str, Any]
) -> CallSetup:
    for column, value in changes.items():
        setattr(setup, column, value)
    setup.updated_at = utcnow()
    session.add(setup)
    await session.commit()
    return setup


async def create(
    session: AsyncSession,
    *,
    name: str,
    like: VoiceProfile | None = None,
    **changes: Any,
) -> VoiceProfile:
    """A new, inactive profile: how ``like`` sounds, else blank (her
    default engine's default voice, nothing else set), with ``changes``."""
    name = await _named(session, name)
    if like is not None:
        values = {column: getattr(like, column) for column in COPIED}
    else:
        provider = changes.get("tts_provider", setting_default("TTS_PROVIDER"))
        values = {"voice": DEFAULT_TTS_VOICES[TTSProvider(provider)]}
    values.update(changes)
    made = VoiceProfile(name=name, is_active=False, **values)
    session.add(made)
    await session.commit()
    return made


async def update(
    session: AsyncSession, profile_id: int, **changes: Any
) -> VoiceProfile:
    profile = await session.get(VoiceProfile, profile_id)
    if profile is None:
        raise VoiceProfileError(GONE)
    if "name" in changes:
        changes["name"] = await _named(session, changes["name"], profile.name)
    for column, value in changes.items():
        setattr(profile, column, value)
    profile.updated_at = utcnow()
    session.add(profile)
    await session.commit()
    return profile


async def delete(session: AsyncSession, profile_id: int) -> str:
    """Profile ``profile_id`` gone; its name. The one in use is refused:
    something must always speak."""
    profile = await session.get(VoiceProfile, profile_id)
    if profile is None:
        raise VoiceProfileError(GONE)
    if profile.is_active:
        raise VoiceProfileError(
            f"{profile.name} is in use: put another in use, then delete it."
        )
    await queries.drop_user_voice_choices_for(session, profile_id)
    await session.delete(profile)
    await session.commit()
    return profile.name


async def give_voice(
    session: AsyncSession,
    profile: VoiceProfile,
    voice_id: str,
    model: str | None = None,
    **columns: Any,
) -> VoiceProfile:
    """``voice_id`` made ``profile``'s, spoken on its provider by a model
    that says it (``model`` where it does, else the profile's own where
    that does, else one that does), with ``columns`` (a design's speed
    and delivery), in one write: a voice picked is the one heard."""
    voice = get_voice(voice_id)
    if voice is None:
        raise VoiceProfileError(f"{voice_id} is not in the voice catalog.")
    for column, value in columns.items():
        setattr(profile, column, value)
    own = profile.tts_model if profile.tts_provider == voice.provider_id else None
    profile.voice = voice.id
    profile.tts_provider = voice.provider_id
    profile.tts_model = speaking_model(voice.id, model or own)
    profile.updated_at = utcnow()
    session.add(profile)
    await session.commit()
    return profile


async def activate(session: AsyncSession, profile_id: int) -> list[VoiceProfile]:
    """Make ``profile_id`` the one active profile. Returns every profile, so
    a caller showing the list does not read it again. (Sessions keep objects
    loaded after a commit: no refresh round trips here.)"""
    profiles = await list_profiles(session)
    chosen = next((p for p in profiles if p.id == profile_id), None)
    if chosen is None:
        raise VoiceProfileError(GONE)
    for profile in profiles:
        if profile.is_active != (profile is chosen):
            profile.is_active = profile is chosen
            session.add(profile)
    await session.commit()
    return profiles


def apply(
    profile: VoiceProfile | None,
    settings: Any,
    service: Any,
    setup: CallSetup | None = None,
) -> None:
    """Put ``profile`` (and ``setup``, where given) onto the running
    ``settings``, and drop the speech services ``service`` built from the
    old values."""
    for key, value in setting_values(profile, setup).items():
        setattr(settings, key, value)
    service._stt_service = None
    service._tts_service = None


async def _load_said(session: AsyncSession) -> None:
    """How terms are said, what each delivery choice and each line the app
    tells a voice model says, from their rows, for what this process speaks
    next."""
    await pronunciations.load(session)
    lines.use(await queries.voice_lines(session))
    choices, locales = await queries.dial_choices(session)
    delivery.use(
        choices,
        {
            row.key: delivery.Style.model_validate(row)
            for row in await queries.voice_styles(session)
        },
        locales,
    )


async def active_settings(session: AsyncSession, settings: Any) -> Any:
    """``settings`` in the active voice, on the call setup: what anything
    headless (a worker, the CLI) speaks and hears with, as only the
    webserver applies them at startup (``load_active``). The saved
    pronunciations come with the voice, as they do there."""
    await _load_said(session)
    return await profile_settings(session, settings)


async def profile_settings(session: AsyncSession, settings: Any) -> Any:
    """``settings`` in the active profile's voice, as it is saved (no
    pronunciations loaded: what it speaks and hears through)."""
    active = await active_profile(session)
    if active is None:
        return settings
    return settings_for(active, settings, await queries.call_setup(session))


async def seeded_active(session: AsyncSession, settings: Any) -> VoiceProfile:
    """The active profile, a first one seeded from ``settings`` (``.env``)
    when there is none yet."""
    if (active := await active_profile(session)) is not None:
        return active
    # The one just seeded is the active one: not read a second time.
    seeded = await _seeded_profile(session, settings)
    return seeded or await active_profile(session)  # type: ignore[return-value]


# Why the profiles did not load at startup, as the voice screens' banner
# says it (empty: they did). .env's voice speaks meanwhile.
UNLOADED = "The voice profiles could not be loaded: the .env voice is speaking. The log has why."
unloaded: list[str] = []


async def load_active(
    session: AsyncSession, settings: Any, service: Any
) -> VoiceProfile | None:
    """At startup: seed the call setup and a first profile from .env where
    there are none, then run on them, saying terms the saved way. After the
    first boot the tables win over .env."""
    await _load_said(session)
    setup = await seeded_setup(session, settings)
    active = await seeded_active(session, settings)
    apply(active, settings, service, setup)
    return active
