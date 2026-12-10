"""What a live call is made of, as the voice dialog shows it.

A realtime model hears and speaks by itself. A local chat model is a chain
(``cascade``): the call setup's STT hears the caller, the model thinks,
and its TTS speaks in the active voice. This names each part, says where it runs, and
adds the call up a minute at a time, so the dialog says what was picked
rather than leaving it in fine print.
"""

from dataclasses import dataclass
from typing import Any

from app.core.model_picker import format_per_minute
from app.services.ai.domains.spend import calls
from app.services.ai.domains.spend.recording import speech_cost
from app.services.ai.domains.voice.catalog import (
    get_current_voice_config,
    get_stt_model,
    get_stt_providers,
    get_tts_model,
    get_tts_provider,
    get_tts_providers,
    voice_name,
)
from app.services.ai.models import AIProvider
from app.services.ai.models.provider_names import provider_label
from app.services.ai.models.voice import VoiceProfile

from .overview import DOWN, NEEDS_KEY, cannot_run

# ponytail: about 150 spoken words a minute; a voice priced by the
# character is costed at it. Measure it from calls if that drifts.
CHARS_PER_MINUTE = 900


@dataclass(frozen=True)
class Part:
    """One part of a call: what it is, whether it runs on this machine, and
    the model's id."""

    name: str
    local: bool
    model: str = ""


@dataclass(frozen=True)
class Summary:
    """The line under the parts: where the call runs, what it costs, how
    long a caller waits for the first word."""

    where: str
    local: bool
    cost: str
    wait: str


def _models(settings: Any) -> dict[str, str]:
    """The STT (the setup's) and TTS (the voice's) models and providers,
    as running."""
    config = get_current_voice_config(settings)
    return {
        key: str(config[key])
        for key in ("stt_model", "stt_provider", "tts_model", "tts_provider")
    }


def speaking(
    voice: VoiceProfile, model: str, steers: list[str] | None = None
) -> dict[str, Any]:
    """What of her a realtime ``model`` takes: her voice where its vendor is
    her engine, else its own, said as not hers (``voiced`` False: her on
    that vendor is another profile); and her style and speed where it
    takes them. Every engine takes her style; speed, one whose engine row
    ``steers`` it (``paces``, as its session does)."""
    from app.services.ai.domains.voice import live_engines

    provider = by.value if (by := live_engines.voiced_by(model)) else None
    said = live_engines.call_voice(model, voice.tts_provider, voice.voice)
    takes = ["her style"] if voice.styled else []
    if live_engines.paces(model, steers):
        takes.append(f"{voice.tts_speed:g}×")
    if said or provider is None:
        return {
            "said": voice_name(said) if said else "its own voice",
            "voiced": True,
            "takes": takes,
        }
    return {
        "said": f"its own voice, not {voice.name}'s",
        "voiced": False,
        "takes": takes,
    }


def speaks_as(model: str, voice: VoiceProfile | None, steers: list[str]) -> str:
    """What a realtime ``model`` whose engine row steers ``steers`` speaks in,
    as one line (``speaking``)."""
    if voice is None:
        return "speaks in its own voice"
    line = speaking(voice, model, steers)
    return f"speaks as {line['said']}" if line["voiced"] else line["said"]


def misfit(voice: VoiceProfile, live: Any | None) -> str:
    """Why a call on engine ``live`` cannot speak ``voice``: a realtime
    model speaks only its vendor's voices (``speaking``); "" where it can,
    or where it has no realtime model (``realtime_of``)."""
    from app.services.ai.domains.voice import live_engines

    model = live_engines.realtime_of(live)
    if not model or speaking(voice, model)["voiced"]:
        return ""
    by = live_engines.voiced_by(model)
    assert live is not None and by is not None  # unvoiced: a vendor's model
    title = live.llm.title
    if by.value == voice.tts_provider:  # Gemini Live: its prebuilt ones
        return f"{title} speaks only its prebuilt voices"
    vendor = get_tts_provider(by.value)
    return f"{title} speaks {vendor.name if vendor else by.value} voices"


def _local(providers: list[Any], provider_id: str) -> bool:
    return any(p.id == provider_id and p.is_local for p in providers)


def hears(settings: Any) -> Part:
    """What hears the caller: the call setup's STT."""
    used = _models(settings)
    found = get_stt_model(used["stt_model"])
    return Part(
        found.name if found else used["stt_model"],
        local=_local(get_stt_providers(), used["stt_provider"]),
        model=used["stt_model"],
    )


def _in(voice: VoiceProfile | None, settings: Any) -> Any:
    """``settings`` in ``voice``'s voice, where one is given: its model is
    then one that speaks her (``TTSConfig.get_model``)."""
    from .profiles import settings_for  # it reads this module's setup

    return settings_for(voice, settings) if voice else settings


@dataclass(frozen=True)
class Speaker:
    """A voice as Speaks as shows it: her voice and the model that says it
    (``line``), where it runs, how she words things, and whether she can
    be heard now (``state``: In use, Ready, Retiring, or why not, with its
    ``note``; only a ``usable`` one is picked)."""

    id: int
    name: str
    line: str
    where: str
    writes: str
    state: str
    tone: str
    note: str
    active: bool
    usable: bool


IN_USE, READY, RETIRING = "In use", "Ready", "Retiring"
# One a realtime call cannot speak (``misfit``).
NOT_ON_CALLS = "Not on calls"
# Each state's tone (a ``badge``).
TONES = {
    IN_USE: "ok",
    RETIRING: "warn",
    NOT_ON_CALLS: "warn",
    NEEDS_KEY: "warn",
    DOWN: "error",
}


def speaker(
    voice: VoiceProfile,
    settings: Any,
    *,
    why: dict[str, tuple[str, str]] | None = None,
    live: Any | None = None,
) -> Speaker:
    """``voice`` as Speaks as shows it; whether its engine can run is
    ``why`` (``cannot_run``), not asked here: without it, one not in use is
    not called Ready (only Retiring, which needs no asking). One the engine
    calls run on (``live``) cannot speak (``misfit``) is not picked either."""
    used = _models(_in(voice, settings))
    provider, model_id = used["tts_provider"], used["tts_model"]
    engine = get_tts_provider(provider)
    model = get_tts_model(model_id)
    retires = model.retires if model else None
    blocked = (why or {}).get(provider)
    if not blocked and (off := misfit(voice, live)):
        blocked = (NOT_ON_CALLS, off)
    if blocked:
        state, note = blocked
    else:
        ready = READY if why is not None else ""
        state = IN_USE if voice.is_active else RETIRING if retires else ready
        note = f"retires {retires}" if retires else ""
    return Speaker(
        id=voice.id,  # type: ignore[arg-type]
        name=voice.name,
        line=" · ".join(
            (
                voice_name(voice.voice),
                model.name if model else model_id,
            )
        ),
        where="this Mac"
        if engine and engine.is_local
        else (engine.name if engine else provider),
        writes=f"writes in {voice.writes.title()} English"
        if voice.writes not in (None, "either")
        else "",
        state=state,
        tone=TONES.get(state, ""),
        note=note,
        active=voice.is_active,
        usable=not blocked,
    )


async def speakers(
    voices: list[VoiceProfile], settings: Any, live: Any | None
) -> list[Speaker]:
    """``voices`` as Speaks as lists them, each engine asked once whether
    it can run (``cannot_run``), and each against the engine calls run on
    (``live``)."""
    used = {v.tts_provider for v in voices}
    why = await cannot_run([p for p in get_tts_providers() if p.id in used])
    return [speaker(voice, settings, why=why, live=live) for voice in voices]


def waited(wait_ms: int | None) -> str:
    """How long a caller waits for the first word, as measured."""
    if wait_ms is None:
        return "no calls timed yet"
    return f"about {wait_ms / 1000:.1f}s to first word"


async def chain_summary(
    voice: VoiceProfile | None,
    settings: Any,
    *,
    thinks_local: bool,
    wait_ms: int | None,
) -> Summary:
    """A chain call's line: every part added up. A minute of call hears at
    most a minute and says at most a minute, so speech is costed at both
    (an upper bound); a cloud part the catalog does not price makes the
    whole unknown, not cheaper."""
    used = _models(_in(voice, settings))
    heard = hears(settings)
    said = Part(
        used["tts_model"], local=_local(get_tts_providers(), used["tts_provider"])
    )
    cloud = [
        verb for verb, part in (("hears", heard), ("speaks", said)) if not part.local
    ]
    if not thinks_local:
        cloud.insert(1, "thinks")
    local = not cloud
    costs = [
        await speech_cost(used["stt_model"], input_seconds=60)
        if not heard.local
        else 0,
        await speech_cost(
            used["tts_model"], output_seconds=60, characters=CHARS_PER_MINUTE
        )
        if not said.local
        else 0,
    ]
    if local:
        cost = "free"
    elif not thinks_local or any(
        c == 0 for c, part in zip(costs, (heard, said), strict=True) if not part.local
    ):
        cost = "price unknown"
    else:
        cost = f"up to {format_per_minute(sum(costs))}"
    where = (
        "Runs entirely on this machine"
        if local
        else f"{' and '.join(cloud).capitalize()} in the cloud"
    )
    return Summary(where, local, cost, waited(wait_ms))


async def one_summary(model_id: str, vendor: str, *, wait_ms: int | None) -> Summary:
    """A realtime model's line: it is the whole call, at its own rate."""
    rate = calls.per_second(await calls.realtime_price(model_id))
    cost = format_per_minute(rate * 60) if rate else "priced by its tokens"
    where = f"Runs in the cloud ({provider_label(AIProvider(vendor))})"
    return Summary(where, False, cost, waited(wait_ms))
