"""The stack's voice at a glance, as both Overseers show it: what the
active profile uses (speaking, listening, calls), then every speech,
hearing and live model, then every voice, each with a voice and model to
hear it on (one that speaks it) and the change a Use would make.

``use_voice`` puts a row on the active profile, the rest made to fit;
``switch_voice`` makes another profile the active one. A stack keeping no
profiles (no database) shows what its settings use, and nothing to change.
"""

import asyncio
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict

from app.core import hearing_server, secrets, speech_server
from app.core.config import settings
from app.core.discovery import optional
from app.core.model_picker import model_price

from . import library
from .catalog import (
    get_current_voice_config,
    get_stt_models,
    get_stt_providers,
    get_tts_models,
    get_tts_providers,
    get_tts_voices,
    get_voice,
    says,
    speaking_model,
)
from .models import STTProvider, server_url, unserved

if TYPE_CHECKING:
    # Only a stack with a database has it; a voice-only one does not.
    from sqlmodel.ext.asyncio.session import AsyncSession

Kind = Literal["use", "tts", "stt", "live", "voice"]
# Each row's kind, as a filter says it.
KINDS: dict[str, str] = {
    "use": "In use",
    "tts": "Speech",
    "stt": "Hearing",
    "live": "Live",
    "voice": "Voice",
}
# The catalog's kind (``LargeLanguageModel.mode``) for each model row's.
MODES = {"tts": "audio_speech", "stt": "audio_transcription", "live": "realtime"}
PROFILES = "app.services.ai.domains.voice.profiles"
LIVE = "app.services.ai.domains.voice.live_engines"
CATALOG = "app.services.ai.domains.llm.catalog"


class Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class VoiceRow(Frozen):
    """One row, in the page's columns: its kind (``label`` as shown: the
    role for what is in use), its provider, its name, what it is
    (``detail``), the model a voice plays on, its price per million; then
    the models it is spoken on (a filter's), the voice and model to hear it
    on, the change a Use makes, and whether the profile uses it."""

    kind: Kind
    label: str
    provider: str
    provider_name: str
    name: str
    detail: str = ""
    plays_on: str | None = None
    price: str | None = None
    models: list[str] = []
    sample: tuple[str, str] | None = None
    use: dict[str, str] | None = None
    used: bool = False
    # What it cannot speak or hear without (its provider's key, missing):
    # no sample and no Use then, as either would only fail.
    blocked: str | None = None


class ProfileRef(Frozen):
    id: int
    name: str


class VoiceOverview(Frozen):
    rows: list[VoiceRow]
    profiles: list[ProfileRef]
    active: int | None
    kinds: dict[str, str] = KINDS


async def read_keys(*keys: str | None) -> dict[str, str | None]:
    """Each key's value, read through ``app.core.secrets`` (``.env``, then
    the secrets store) in one store read; None where it is not set."""
    return await secrets.get_many(*{key for key in keys if key})


def missing_from(key: str | None, found: dict[str, str | None]) -> str | None:
    """``key`` named when ``found`` (``read_keys``) lacks it; None when set
    or none is needed."""
    return f"{key} missing" if key and not found.get(key) else None


def provider_key(provider: Any) -> str | None:
    """The key a speech or hearing provider needs; None for a local one."""
    return provider.api_key_env_var if provider.requires_api_key else None


def blocked(provider: Any, found: dict[str, str | None]) -> str | None:
    """What a speech or hearing provider cannot run without: its server's
    address, else its key (``missing_from``); None when it can run."""
    return unserved(provider.id, server_url(provider.id, settings)) or missing_from(
        provider_key(provider), found
    )


# Why a speech or hearing provider cannot run now (``cannot_run``).
MAC_ONLY, NEEDS_KEY, DOWN = "Mac only", "Needs key", "Engine down"
# Errors ``hearing_server.read`` records when the server answered over HTTP
# but could not return an OpenAI-style model list: still treated as runnable,
# as ``speech_server.answers`` did.
_UNLISTED_ERRORS = (
    "HTTPStatusError(",
    "JSONDecodeError(",
    "ValueError(",
    "KeyError(",
    "TypeError(",
)


def _hearing_problem(
    reading: hearing_server.HearingServerReading, name: str
) -> tuple[str, str] | None:
    """Why a hearing server cannot run now from its reading; None when it can."""
    if doing := reading.busy:
        return (DOWN, f"{name} {doing}")
    if reading.available:
        return None if reading.models else (DOWN, f"{name} holds no models")
    if reading.error and reading.error.startswith(_UNLISTED_ERRORS):
        return None
    return (DOWN, f"{name} isn't running")


async def _server_problem(
    provider_id: str, url: str, name: str
) -> tuple[str, str] | None:
    """Why ``provider_id``'s server at ``url`` cannot run now; None when it can."""
    if provider_id == STTProvider.HEARING_SERVER.value:
        return _hearing_problem(await hearing_server.read(url), name)
    return None if await speech_server.answers(url) else (DOWN, f"{name} isn't running")


async def cannot_run(providers: list[Any]) -> dict[str, tuple[str, str]]:
    """Each of ``providers`` that cannot run now, by id, as why (a state)
    and its reason: no address for its server here (it runs on the Mac),
    its key missing, or its server not ready (each asked once, together;
    the hearing server via ``hearing_server.read`` so one downloading its
    first model or holding no models is held out): Kokoro-FastAPI picked
    while it was down ended the call on its first line (2026-11-21)."""
    found = await read_keys(*(provider_key(p) for p in providers))
    why: dict[str, tuple[str, str]] = {}
    urls: dict[str, str] = {}
    for p in providers:
        url = server_url(p.id, settings)
        if reason := blocked(p, found):
            why[p.id] = (MAC_ONLY if unserved(p.id, url) else NEEDS_KEY, reason)
        elif url:
            urls[p.id] = url
    names = {p.id: p.name for p in providers}
    problems = await asyncio.gather(
        *(_server_problem(p, url, names[p]) for p, url in urls.items())
    )
    for p, problem in zip(urls, problems, strict=True):
        if problem is not None:
            why[p] = problem
    return why


async def can_run_now(providers: list[Any]) -> set[str]:
    """The ids of ``providers`` a call can use now (``cannot_run``)."""
    return {p.id for p in providers} - set(await cannot_run(providers))


def _vendor_key(slug: str) -> str | None:
    """The key a live engine's vendor (a catalog org's slug) is reached with."""
    from app.services.ai.models.providers import PROVIDERS, AIProvider

    try:
        return PROVIDERS[AIProvider(slug)].env_var
    except (ValueError, KeyError):
        return None


async def _prices() -> dict[str, Any]:
    """Each voice model's catalog row, by its id as the provider names it:
    one read for every kind, none where the catalog is not kept."""
    catalog = optional(CATALOG)
    if catalog is None:
        return {}
    # ponytail: one cap across the kinds, newest first; cap each kind (as
    # ``vendors`` is capped) if one ever crowds the others out.
    kinds = list(MODES.values())
    found = await catalog.list_models(modes=kinds, limit=500 * len(kinds))
    return {m.model_id.rpartition("/")[2]: m for m in found}


def _price(row: Any) -> str | None:
    """A catalog price as every picker row shows it (``model_price``)."""
    return None if row is None else model_price(row.model_dump())


def detail(*parts: Any) -> str:
    """What a row is, its set parts joined."""
    return " · ".join(str(p) for p in parts if p not in (None, ""))


class _Rows:
    """The rows as they are built: each named for its provider, its Use
    dropped where nothing can be changed (no profiles) or it is in use."""

    def __init__(
        self, missing: dict[str, str | None], prices: dict[str, Any], keeps: bool
    ) -> None:
        self.providers = {p.id: p for p in [*get_tts_providers(), *get_stt_providers()]}
        self.missing, self.prices, self.keeps = missing, prices, keeps
        self.rows: list[VoiceRow] = []

    def add(self, kind: Kind, provider: str, label: str, name: str, **row: Any) -> None:
        named = self.providers.get(provider)
        change = row.pop("use", None)
        shown = row.pop("provider_name", None) or (named.name if named else provider)
        blocked = self.missing.get(provider)
        if blocked:
            row["sample"] = None
        self.rows.append(
            VoiceRow(
                kind=kind,
                label=label,
                provider=provider,
                provider_name=shown,
                name=name,
                use=change
                if self.keeps and not row.get("used") and not blocked
                else None,
                blocked=blocked,
                **row,
            )
        )


def _in_use(
    rows: _Rows,
    config: dict[str, Any],
    used: Any,
    live: Any,
    engine: Any,
    active: Any = None,
) -> None:
    """Speaking, listening and, where a live engine is set up, calls, in
    ``active``'s voice."""
    tts, voice = config["tts_model"], config["tts_voice"]
    speaker, listener = config["tts_provider"], config["stt_provider"]
    rows.add(
        "use",
        speaker,
        "Speaking",
        tts,
        sample=(voice, tts),
        detail=detail(
            voice,
            f"speed {config['tts_speed']}",
            "delivery set" if config["tts_instructions"] else None,
        ),
    )
    rows.add(
        "use",
        listener,
        "Listening",
        config["stt_model"],
        detail=config.get("stt_language") or "language detected",
    )
    if engine is None:
        return
    from .call_setup import speaks_as

    rows.add(
        "use",
        engine.llm.served_by.slug,
        "Calls",
        engine.key,
        provider_name=engine.llm.served_by.name,
        detail=detail(
            # A realtime model speaks hers on her vendor, else its own; a
            # chain, the voice's own speech.
            speaks_as(model, active, engine.steers)
            if (model := live.realtime_of(engine))
            else (used.TTS_VOICE or "its own voice"),
            f"mic reply {used.VOICE_REPLY}",
            f"check in {used.VOICE_LIVE_IDLE_SECONDS}s",
        ),
    )


def _models(
    rows: _Rows, config: dict[str, Any], engines: list[Any], engine: Any
) -> None:
    """Every speech model (heard in the voice in use where it speaks it),
    hearing model and live engine."""
    tts, voice = config["tts_model"], config["tts_voice"]
    for m in get_tts_models():
        spoken = get_tts_voices(model_id=m.id)
        hers = says(voice, m.id)
        # One that speaks no voice yet (Base, before a clip) is not heard.
        sample = voice if hers else (spoken[0].id if spoken else None)
        rows.add(
            "tts",
            m.provider_id,
            KINDS["tts"],
            m.id,
            detail=detail(f"{len(spoken)} voices", m.quality),
            price=_price(rows.prices.get(m.id)),
            models=[m.id],
            sample=(sample, m.id) if sample else None,
            # Only one that says her voice: her on another is another profile.
            use={"tts_model": m.id} if hers else None,
            used=m.id == tts,
        )
    for m in get_stt_models():
        rows.add(
            "stt",
            m.provider_id,
            KINDS["stt"],
            m.id,
            detail=m.quality,
            price=_price(rows.prices.get(m.id)),
            models=[m.id],
            use={"stt_model": m.id},
            used=m.id == config["stt_model"],
        )
    for e in engines:
        rows.add(
            "live",
            e.llm.served_by.slug,
            KINDS["live"],
            e.key,
            provider_name=e.llm.served_by.name,
            detail=e.llm.model_id,
            price=_price(rows.prices.get(e.llm.model_id)),
            use={"live_engine": e.key},
            used=engine is not None and e.key == engine.key,
        )


def _voices(rows: _Rows, config: dict[str, Any]) -> None:
    """Every voice, heard on the model in use where it speaks it, else on
    one that does; not Gemini's library (thousands, reached in the editor
    by accent)."""
    tts, voice = config["tts_model"], config["tts_voice"]
    for v in get_tts_voices():
        if v.id in library.KEPT:
            continue
        on = speaking_model(v.id, tts) or tts
        rows.add(
            "voice",
            v.provider_id,
            KINDS["voice"],
            v.name,
            detail=detail(v.description, v.gender),
            plays_on=on,
            models=v.model_ids,
            sample=(v.id, on),
            use={"tts_voice": v.id},
            used=v.id == voice,
        )


async def voice_overview(db: "AsyncSession | None") -> VoiceOverview:
    """Every row, as the saved profile has it (one applied in another
    worker is in use there too)."""
    # The catalog's prices first: it reads in a session of its own, and on
    # SQLite one waits for ``db``'s open transaction until it is done.
    prices = await _prices()
    profiles, live = optional(PROFILES), optional(LIVE)
    keeps = profiles is not None and db is not None
    every = await profiles.list_profiles(db) if keeps else []
    active = next((p for p in every if p.is_active), None)
    setup = await profiles.call_setup(db) if keeps else None
    used = profiles.settings_for(active, settings, setup) if active else settings
    engines = await live.enabled(db) if live is not None and db is not None else []
    engine = live.pick(engines, used.VOICE_LIVE_ENGINE) if engines else None
    config = get_current_voice_config(used)
    speech = [*get_tts_providers(), *get_stt_providers()]
    vendors = {e.llm.served_by.slug for e in engines}
    found = await read_keys(
        *(provider_key(p) for p in speech), *(_vendor_key(v) for v in vendors)
    )
    missing = {p.id: blocked(p, found) for p in speech}
    for vendor in vendors:
        missing.setdefault(vendor, missing_from(_vendor_key(vendor), found))
    rows = _Rows(missing, prices, keeps)
    _in_use(rows, config, used, live, engine, active)
    _models(rows, config, engines, engine)
    _voices(rows, config)
    return VoiceOverview(
        rows=rows.rows,
        profiles=[ProfileRef(id=p.id, name=p.name) for p in every],
        active=active.id if active else None,
        kinds={k: v for k, v in KINDS.items() if k != "live" or engines},
    )


def _setup_change(choice: dict[str, str]) -> dict[str, Any]:
    """A row's choice of what a call runs on, as the call setup's columns:
    a hearing model brings its provider. An engine is one only where the
    project holds calls."""
    profiles = optional(PROFILES)
    changes = profiles.hearing(choice.get("stt_model", ""))
    engine = choice.get("live_engine")
    if not changes and engine and optional(LIVE).holds_calls():
        changes = {"live_engine": engine}
    if not changes:
        raise ValueError("Nothing in the voice catalog to use")
    return changes


async def use_voice(db: "AsyncSession", choice: dict[str, str], service: Any) -> str:
    """``choice`` (a row's ``use``) saved and applied at once (``service``
    drops the speech services built from the old values): a voice, or a
    speaking model, is the active voice's (seeded from ``.env`` when there
    is none yet), a hearing model or engine the call setup's. What it uses
    now."""
    profiles = optional(PROFILES)
    if voice := get_voice(choice.get("tts_voice", "")):
        profile = await profiles.seeded_active(db, settings)
        profile = await profiles.give_voice(db, profile, voice.id)
        profiles.apply(profile, settings, service)
        return voice.id
    if model := choice.get("tts_model"):
        profiles.apply(
            await profiles.speak_with(db, settings, model), settings, service
        )
        return model
    changes = _setup_change(choice)
    setup = await profiles.set_up(db, settings, **changes)
    profiles.apply(None, settings, service, setup)
    return ", ".join(str(v) for v in changes.values())


async def switch_voice(
    db: "AsyncSession", profile_id: int, service: Any, engine: Any = ...
) -> list[Any]:
    """The profile ``profile_id`` made the active one, applied at once;
    every profile, so a caller showing them reads none again. One that
    cannot be heard now (its engine, or the engine calls run on:
    ``speakers``) is refused with why (``VoiceProfileError``): a call on it
    is silent. ``engine``: what calls run on (None: nothing), where the
    caller has read it."""
    from .call_setup import speakers
    from .live_engines import calling

    profiles = optional(PROFILES)
    chosen = await db.get(profiles.VoiceProfile, profile_id)
    if chosen is None:
        raise profiles.VoiceProfileError(profiles.GONE)
    on = await calling(db) if engine is ... else engine
    [heard] = await speakers([chosen], settings, on)
    if not heard.usable:
        raise profiles.VoiceProfileError(heard.note)
    rows = await profiles.activate(db, profile_id)
    profiles.apply(chosen, settings, service)
    return rows


async def rename_voice(
    db: "AsyncSession", profile_id: int, name: str, service: Any
) -> Any:
    """Profile ``profile_id`` called ``name``, heard the same; the one in
    use applied at once, so a call names it right (``VOICE_PROFILE``). A
    name blank or taken is refused with why (``VoiceProfileError``)."""
    profiles = optional(PROFILES)
    renamed = await profiles.update(db, profile_id, name=name)
    if renamed.is_active:
        profiles.apply(renamed, settings, service)
    return renamed
