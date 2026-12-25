"""A speech server you run: Kokoro-FastAPI (``local_server``, at
SPEECH_BASE_URL), and Qwen3-TTS on mlx-audio beside it (``mlx_audio``, at
MLX_AUDIO_BASE_URL). Each is the OpenAI client at its address, sent only
what its profile (``Server``) says it takes.

Its voices go by ids of their own (``local_server:af_heart``,
``mlx_audio:serena``), since a voice's id says its provider; the
server is sent the name it knows (``served_as``). Any such id is one of its
voices (``voice_of``), so a profile on one opens before the server has been
asked; a listing has those it is known to have, and the rest once it has
been asked for them (``ask_for_voices``).
"""

from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import dataclass, field
import logging
import time
from typing import Any

from app.core import mlx_audio_server, speech_server
from app.core.voice_settings import setting_default
from scripts.mlx_audio_host import CACHED

from .. import library
from ..models import (
    DEFAULT_TTS_MODELS,
    ModelInfo,
    ProviderInfo,
    SpeechRequest,
    SpeechResult,
    TTSProvider,
    VoiceInfo,
    answered,
    server_url,
)
from . import realtime
from .providers import OpenAITTSProvider

logger = logging.getLogger(__name__)

# Kokoro v1.0's English voices, as Kokoro-FastAPI ships them. The
# prefix is the language or accent and the gender (``speech_server.traits``);
# Kokoro names no tone. Each is named by its id: half share a name with an
# OpenAI or Gemini voice (af_alloy, af_kore), and a second "Alloy" would read
# as the same one.
KOKORO_VOICES = tuple(
    (
        "af_heart af_alloy af_aoede af_bella af_jessica af_kore af_nicole af_nova "
        "af_river af_sarah af_sky am_adam am_echo am_eric am_fenrir am_liam "
        "am_michael am_onyx am_puck am_santa bf_alice bf_emma bf_isabella bf_lily "
        "bm_daniel bm_fable bm_george bm_lewis"
    ).split()
)
# Qwen3-TTS CustomVoice's speakers, as its model card describes them: its
# gender, the tone the card leads with, and its native language (the card's
# advice: the best results), named as accents are (``traits.language_of``).
# They are its model's own: mlx-audio lists none of them.
QWEN_VOICES = {
    "vivian": ("female", "Bright", "Bright young female voice.", "Chinese"),
    "serena": ("female", "Warm", "Warm, gentle young female voice.", "Chinese"),
    "uncle_fu": ("male", "Mellow", "Seasoned male voice, mellow timbre.", "Chinese"),
    "dylan": ("male", "Youthful", "Youthful Beijing male voice.", "Beijing Chinese"),
    "eric": ("male", "Lively", "Lively Chengdu male voice.", "Sichuan Chinese"),
    "ryan": ("male", "Dynamic", "Dynamic male voice with rhythm.", "English"),
    "aiden": ("male", "Sunny", "Sunny American male voice.", "English"),
    "ono_anna": ("female", "Playful", "Playful Japanese female voice.", "Japanese"),
    "sohee": ("female", "Warm", "Warm Korean female voice.", "Korean"),
}  # fmt: skip


# The voice a VoiceDesign model speaks: the one its delivery describes.
DESIGNED = "designed"
# A voice the Base model speaks from a clip (``cloning``): ``clip:<its
# row's id>``. Each clip's name and source voice by id, as last read
# (``clips.known``), for naming it where nothing reads the table.
CLIP = "clip:"
CLIP_NAMES: dict[int, tuple[str, str]] = {}
_QWEN = "mlx-community/Qwen3-TTS-12Hz-{}-bf16"
QWEN_FAST = DEFAULT_TTS_MODELS[TTSProvider.MLX_AUDIO]
QWEN_CUSTOM = _QWEN.format("1.7B-CustomVoice")
QWEN_DESIGN = _QWEN.format("1.7B-VoiceDesign")
QWEN_BASE = _QWEN.format("1.7B-Base")


def _qwen_model(id: str, about: str, steers: tuple[str, ...] = ()) -> ModelInfo:
    return ModelInfo(
        id=id,
        # Its size and kind, as its id says them (``1.7B-Base-bf16``).
        name=" ".join(["Qwen3-TTS", *id.split("12Hz-")[-1].split("-")[:2]]),
        provider_id=TTSProvider.MLX_AUDIO.value,
        description=f"{about} on {mlx_audio_server.NAME}; streams as it speaks",
        supports_streaming=True,
        steers=list(steers),
        speeds=None,  # it says every line at its own pace
    )


# Qwen's model table (github.com/QwenLM/Qwen3-TTS): instruction control is
# the 1.7B models'; VoiceDesign speaks the voice its instruction describes.
# The 1.7B at full precision: 0.2 s to first audio here, the 0.6B's 0.1 s.
QWEN_MODELS = (
    _qwen_model(
        QWEN_FAST,
        "Its nine speakers, fast; follows no delivery",
    ),
    _qwen_model(
        QWEN_CUSTOM,
        "Its nine speakers, following the delivery",
        ("tone", "emotion", "pace"),
    ),
    _qwen_model(
        QWEN_BASE,
        "A voice spoken from a clip; it takes no delivery",
    ),
    _qwen_model(
        QWEN_DESIGN,
        "A voice made from the delivery's description",
        ("voice", "accent", "tone", "emotion", "pace"),
    ),
)


# Kokoro-FastAPI mixes its voices by weight (``bf_emma(2)+af_heart``); the
# designer offers this many parts.
BLEND_SLOTS = 3


def parts(name: str) -> list[tuple[str, float]]:
    """A voice's parts and their weights; one voice is itself, by 1."""
    found = []
    for part in name.split("+"):
        voice, _, weight = part.partition("(")
        try:
            found.append((voice, float(weight.rstrip(")") or 1)))
        except ValueError:
            found.append((voice, 1.0))
    return found


def blended(mix: list[tuple[str, float]], joined: str = "+") -> str:
    """Parts and their weights as the server names their mix (``joined``
    apart: a reader's ``" + "``); one part is that voice (the server weighs
    a mix, so one weighs as much alone)."""
    if len(mix) == 1:
        return mix[0][0]
    return joined.join(v if w == 1 else f"{v}({weight(w)})" for v, w in mix)


def weight(value: float) -> str:
    """A part's weight as the server spells it (``2``, ``1.5``)."""
    return f"{value:g}"


def _kokoro(name: str) -> dict[str, Any]:
    """A Kokoro voice, its accent and gender read off its name (``bf_``:
    British, female), a mix's off its heaviest part's; a name past that (a
    mix the server saved) as it is."""
    mix = parts(name)
    heaviest = max(mix, key=lambda p: p[1])[0]
    accent, gender = speech_server.traits(heaviest) or (None, None)
    kind = "Kokoro blend" if len(mix) > 1 else "Kokoro"
    return {
        "name": blended(mix, " + "),
        "description": f"{kind}, {accent} {gender}" if accent else kind,
        "gender": gender,
        "accent": accent,
    }


def _qwen(name: str) -> dict[str, Any]:
    """A Qwen speaker as its card describes it; one it does not, by name;
    the designed voice as whatever its delivery says; a clip by its name,
    sounding as the voice it was made from."""
    if (clip := clip_of(name)) is not None:
        named, source = CLIP_NAMES.get(clip, (f"Clip {clip}", ""))
        of = voice_of(source) if source else None
        return {
            "name": named,
            "description": f"Qwen3-TTS, from a clip of {of.name}"
            if of
            else "Qwen3-TTS, from a clip",
            "gender": of.gender if of else "neutral",
            "accent": of.accent if of else None,
        }
    if name == DESIGNED:
        return {
            "name": "Designed",
            "description": "The voice the delivery describes: who, accent, tone",
            "gender": "neutral",
            "tone": "Expressive",
        }
    gender, tone, description, language = QWEN_VOICES.get(name, (None,) * 4)
    return {
        "name": name.replace("_", " ").title(),
        "description": description or "Qwen3-TTS",
        "gender": gender,
        "tone": tone,
        "accent": language,
    }


@dataclass(frozen=True)
class Server:
    """A speech server you run, as the catalog lists it, and what it takes
    beyond OpenAI's speech endpoint."""

    provider: TTSProvider
    name: str
    about: str
    # The models it speaks, the first its default (``DEFAULT_TTS_MODELS``).
    models: tuple[ModelInfo, ...]
    # The voices it is known to have before it is asked, and each one's
    # catalog fields by name.
    voices: tuple[str, ...]
    described: Callable[[str], dict[str, Any]]
    # Sent past OpenAI's own fields: for a whole file, and for a stream.
    whole: Mapping[str, Any] = field(default_factory=dict)
    streamed: Mapping[str, Any] = field(default_factory=dict)
    # The models that speak no named voice but a kind of their own, by
    # model: the one their delivery describes (``DESIGNED``), a clip
    # (``CLIP``); they speak that kind alone.
    kinds: Mapping[str, str] = field(default_factory=dict)
    # Whether it mixes its voices by weight (``parts``).
    blends: bool = False
    # What its named voices are, as a list of profiles calls them
    # (``kind_of``).
    named: str = ""
    # The field a delivery goes in; None for a server that takes none.
    delivery: str | None = None
    # The rate of the raw PCM it streams (``streamed`` asks for it), for a
    # server whose streamed WAV is a file per piece (a player stops at the
    # first one's end); None for one that streams one WAV.
    pcm_rate: int | None = None
    # Where it says which models it holds on disk (``speech_server.cached``);
    # None for a server that does not.
    cached_at: str | None = None

    @property
    def prefix(self) -> str:
        return f"{self.provider.value}:"

    @property
    def info(self) -> ProviderInfo:
        return ProviderInfo(
            id=self.provider.value,
            name=self.name,
            type="tts",
            requires_api_key=False,
            is_local=True,
            description=self.about,
        )

    @property
    def listed(self) -> tuple[str, ...]:
        """Its voices before it is asked: the described one among them where
        a model speaks it (its clips are rows: ``clip_voices``)."""
        designed = (DESIGNED,) if DESIGNED in self.kinds.values() else ()
        return self.voices + designed

    def voice(self, name: str) -> VoiceInfo:
        """One of its voices as the catalog lists it, by the name the server
        knows it by, on the models that speak its kind."""
        kind = CLIP if clip_of(name) is not None else name
        kind = kind if kind in self.kinds.values() else ""
        return VoiceInfo(
            id=self.prefix + name,
            provider_id=self.provider.value,
            model_ids=[m.id for m in self.models if self.kinds.get(m.id, "") == kind],
            **self.described(name),
        )


SERVERS = {
    "kokoro_fastapi": Server(
        provider=TTSProvider.LOCAL_SERVER,
        name=speech_server.NAME,
        about=f"A speech server you run ({speech_server.NAME}), at {speech_server.SETTING}",
        models=(
            ModelInfo(
                id=DEFAULT_TTS_MODELS[TTSProvider.LOCAL_SERVER],
                name="Kokoro",
                provider_id=TTSProvider.LOCAL_SERVER.value,
                description=f"Kokoro-82M on {speech_server.NAME}; streams as it speaks",
                supports_streaming=True,
            ),
        ),
        voices=KOKORO_VOICES,
        described=_kokoro,
        whole={"stream": False},  # it streams unless told not to
        blends=True,
        named="Kokoro",
    ),
}
# The one SPEECH_SERVER names so far, so the catalog's from the start.
SERVER = SERVERS[setting_default("SPEECH_SERVER")]
# Every speech server the catalog lists, by the provider it speaks for.
SPOKEN = {
    s.provider: s
    for s in (
        SERVER,
        Server(
            provider=TTSProvider.MLX_AUDIO,
            name=mlx_audio_server.NAME,
            about=f"Qwen3-TTS on {mlx_audio_server.NAME}, a speech server you run "
            f"on a Mac, at {mlx_audio_server.SETTING} ({mlx_audio_server.ADD})",
            models=QWEN_MODELS,
            voices=tuple(QWEN_VOICES),
            described=_qwen,
            kinds={QWEN_DESIGN: DESIGNED, QWEN_BASE: CLIP},
            named="Qwen speaker",
            # A piece each half second: its own default (2 s) held the first audio
            # back as long.
            streamed={
                "stream": True,
                "streaming_interval": 0.5,
                "response_format": "pcm",
            },
            delivery="instruct",
            pcm_rate=24_000,
            cached_at=CACHED,  # through our wrapper
        ),
    )
}


def server_for(provider: TTSProvider, named: str) -> Server:
    """The server ``provider`` speaks through: SPEECH_SERVER names (``named``)
    the one at SPEECH_BASE_URL."""
    return SERVERS[named] if provider == TTSProvider.LOCAL_SERVER else SPOKEN[provider]


def served_as(voice: str) -> str:
    """A voice as its server names it: the catalog's id less its prefix."""
    return voice.split(":", 1)[-1]


def clip_of(name: str) -> int | None:
    """The clip a voice's name says (``clip:3``); None for one that is no
    clip."""
    found = name.removeprefix(CLIP)
    return int(found) if name.startswith(CLIP) and found.isdigit() else None


# The server whose model speaks a voice from a clip of it.
CLONER = next(s for s in SPOKEN.values() if CLIP in s.kinds.values())


# Every clip's voice id begins so.
CLIP_PREFIX = CLONER.prefix + CLIP


def clip_voice(clip_id: int) -> str:
    """Clip ``clip_id`` as a voice's id."""
    return f"{CLIP_PREFIX}{clip_id}"


def clip_voices() -> list[VoiceInfo]:
    """Every clip as a voice, as last read (``CLIP_NAMES``)."""
    return [CLONER.voice(f"{CLIP}{c}") for c in CLIP_NAMES]


def server_of(voice_id: str) -> Server | None:
    """The speech server a voice is on, by its id's prefix; None for a
    voice of none (a cloud one)."""
    try:
        return SPOKEN.get(TTSProvider(voice_id.partition(":")[0]))
    except ValueError:
        return None


def kind_of(voice_id: str) -> str | None:
    """What kind of voice ``voice_id`` is: a clone, the one its delivery
    describes, a blend, else one its server names (``Server.named``); None
    for a voice of no server of yours (its provider says what it is)."""
    on = server_of(voice_id)
    if on is None:
        return None
    name = served_as(voice_id)
    if clip_of(name) is not None:
        return "clone"
    if name == DESIGNED:
        return "designed"
    if on.blends and len(parts(name)) > 1:
        return "blend"
    return on.named


def blender(voice_id: str) -> Server | None:
    """The server a voice is on, where that server mixes voices."""
    return on if (on := server_of(voice_id)) and on.blends else None


def voice_of(voice_id: str) -> VoiceInfo | None:
    """A server's voice by its catalog id, listed or not (one it does not
    have is refused when it is asked to say a line); None for a clip on a
    server that speaks none."""
    if (spoken := server_of(voice_id)) is None:
        return None
    name = served_as(voice_id)
    if clip_of(name) is not None and spoken is not CLONER:
        return None
    return spoken.voice(name)


PROVIDERS = [s.info for s in SPOKEN.values()]
MODELS = [m for s in SPOKEN.values() for m in s.models]
VOICES = [s.voice(name) for s in SPOKEN.values() for name in s.listed]
# Those it lists past the known ones, by id, as they come in.
LISTED: dict[str, VoiceInfo] = {}


class ServerTTSProvider(OpenAITTSProvider):
    """A speech server over OpenAI's speech endpoint: the voice as it names
    it, and the rest as its profile (``Server``) says."""

    def __init__(self, base_url: str, server: Server, model: str, voice: str) -> None:
        super().__init__(
            api_key=speech_server.NO_KEY, model=model, voice=voice, base_url=base_url
        )
        self.server = server
        self.provider_type = server.provider

    def _named(self, request: SpeechRequest) -> str:
        """The request's voice as the server names it."""
        return served_as(request.voice or self.default_voice)

    def _speech_kwargs(self, request: SpeechRequest) -> dict[str, Any]:
        name = self._named(request)
        if clip_of(name) is not None:
            import openai

            # mlx-audio 0.6.12+ refuses `voice` alongside `ref_audio`/`ref_text`.
            return super()._speech_kwargs(request) | {"voice": openai.omit}
        return super()._speech_kwargs(request) | {"voice": name}

    async def _extra_body(
        self, request: SpeechRequest, streamed: bool
    ) -> dict[str, Any]:
        server = self.server
        extra = dict(server.streamed if streamed else server.whole)
        name = self._named(request)
        if clip_of(name) is not None:  # said from its clip; Base takes no delivery
            from . import cloning

            return extra | (await cloning.said_by(name)).model_dump()
        if server.delivery and request.instructions:
            extra[server.delivery] = request.instructions
        return extra

    async def _charted(self, kind: str, seconds: float) -> None:
        """A call charted on its Inference page: Kokoro-FastAPI's, the one
        the inference component tracks."""
        if self.server is SERVER:
            await speech_server.charted(kind, seconds)

    async def synthesize(self, request: SpeechRequest) -> SpeechResult:
        """The whole file, charted with how long it took."""
        started = time.perf_counter()
        with answered(self.provider_type, self.base_url):
            said = await super().synthesize(request)
        await self._charted("file", time.perf_counter() - started)
        return said

    async def synthesize_stream(self, request: SpeechRequest) -> AsyncIterator[bytes]:
        """The stream (raw PCM under one WAV header, where it streams that),
        charted with how long its first audio took, once it ends: the
        chart's write never holds back the audio."""
        started, first = time.perf_counter(), None
        if rate := self.server.pcm_rate:
            yield realtime.wav(b"", rate, streamed=True)
        with answered(self.provider_type, self.base_url):
            async for chunk in super().synthesize_stream(request):
                if first is None:
                    first = time.perf_counter() - started
                yield chunk
        if first is not None:
            await self._charted("stream", first)


async def fill(url: str) -> None:
    """Every voice the server at ``url`` lists into ``LISTED``. Where it
    cannot be read, why in the log, and it is asked again next time: it is
    often started after the app."""
    try:
        for name in await speech_server.voices(url):
            if name not in SERVER.voices:
                LISTED[SERVER.prefix + name] = SERVER.voice(name)
    except Exception as e:  # the server's own (down, refusing) or its answer
        library.TRIED.discard(SERVER.prefix + url)
        logger.warning(f"The speech server at {url} could not list its voices: {e!r}")


def ask_for_voices() -> None:
    """The configured server's voices asked for in the background, once per
    address (``library.load_once``); nothing where none is set."""
    from app.core.config import settings

    if url := server_url(TTSProvider.LOCAL_SERVER, settings):
        library.load_once(SERVER.prefix + url, lambda: fill(url))
