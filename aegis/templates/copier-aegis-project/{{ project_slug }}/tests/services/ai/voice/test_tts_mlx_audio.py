"""Qwen3-TTS through mlx-audio (``tts/server.py``), a speech server beside
Kokoro-FastAPI: picked as its own provider, said in its own voices, with the
profile's delivery (where each is reached: ``test_tts_server``). The server
is a stub; the real OpenAI client's requests are answered in the test."""

import json

import httpx
import pytest

from app.services.ai.domains.voice import get_voice, speaking_model
from app.services.ai.domains.voice.models import (
    AudioFormat,
    SpeechRequest,
    TTSProvider,
)
from app.services.ai.domains.voice.tts import (
    get_tts_provider,
    length,
    realtime,
    server,
)
from scripts.mlx_audio_host import INLINE
from tests._speech_server import openai_answering
from tests._voice_settings import CLONED

URL = "http://127.0.0.1:8881/v1"  # A second of its audio: 16-bit mono at 24 kHz.
PCM = b"\1\0" * 24_000


async def test_a_line_is_said_in_its_voice_with_the_profiles_delivery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The delivery goes in mlx-audio's own field (``instruct``): Kokoro
    takes none, and OpenAI's name for it is not mlx-audio's."""
    asked = openai_answering(
        monkeypatch, lambda: httpx.Response(200, content=realtime.wav(PCM))
    )
    said = get_tts_provider(TTSProvider.MLX_AUDIO, server_url=URL)

    result = await said.synthesize(
        SpeechRequest(
            text="Hello", voice="mlx_audio:serena", instructions="Warm and calm"
        )
    )

    [request] = asked
    assert str(request.url) == f"{URL}/audio/speech"
    assert json.loads(request.content) == {
        "model": server.QWEN_FAST,
        "input": "Hello",
        "voice": "serena",
        "response_format": "wav",
        "instruct": "Warm and calm",
    }
    assert (result.format, result.duration_seconds, result.provider) == (
        AudioFormat.WAV,
        1.0,
        TTSProvider.MLX_AUDIO,
    )


async def test_its_stream_is_one_wav_however_many_pieces_it_comes_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """mlx-audio streams each piece as a WAV of its own, and a player stops
    at the first one's end: asked for raw PCM instead, the stream comes back
    under one header, as Kokoro-FastAPI's does."""
    asked = openai_answering(monkeypatch, lambda: httpx.Response(200, content=PCM))
    said = get_tts_provider(TTSProvider.MLX_AUDIO, server_url=URL)
    request = SpeechRequest(text="Hello", voice="mlx_audio:serena")

    audio = b"".join([chunk async for chunk in said.synthesize_stream(request)])

    body = json.loads(asked[0].content)
    assert (body["stream"], body["response_format"]) == (True, "pcm")
    assert audio.startswith(b"RIFF") and audio.endswith(PCM)
    assert length.wav_seconds(audio) == 1.0


def test_its_voices_are_qwens_speakers_on_its_model() -> None:
    """Listed before the server is asked (it lists none of them): Qwen's
    nine, as its model card describes them."""
    aiden = get_voice("mlx_audio:aiden")

    assert aiden is not None
    assert (aiden.provider_id, aiden.name, aiden.description) == (
        "mlx_audio",
        "Aiden",
        "Sunny American male voice.",
    )
    assert speaking_model(aiden.id, None) == server.QWEN_FAST
    assert get_voice("local_server:af_heart") is not None  # Kokoro's stay


def test_its_speakers_are_spoken_on_either_custom_voice_model() -> None:
    """The 0.6B is the fast one and follows no delivery; the 1.7B follows
    it (Qwen's model table: instruction control is the 1.7B models')."""
    from app.services.ai.domains.voice.catalog import get_tts_model

    serena = get_voice("mlx_audio:serena")
    small, large = get_tts_model(server.QWEN_FAST), get_tts_model(server.QWEN_CUSTOM)

    assert serena is not None and set(serena.model_ids) == {
        server.QWEN_FAST,
        server.QWEN_CUSTOM,
    }
    assert small is not None and not small.steers
    assert large is not None and "emotion" in large.steers
    assert speaking_model(serena.id, server.QWEN_CUSTOM) == server.QWEN_CUSTOM


def test_voice_design_speaks_one_voice_its_delivery_describes() -> None:
    """VoiceDesign has no speakers: the delivery (accent among it) is the
    voice, so it speaks one voice of its own, and no speaker of the others."""
    from app.services.ai.domains.voice.catalog import get_tts_model

    designed = get_voice("mlx_audio:designed")
    model = get_tts_model(server.QWEN_DESIGN)

    assert designed is not None and designed.model_ids == [server.QWEN_DESIGN]
    assert model is not None and "accent" in model.steers
    assert speaking_model("mlx_audio:serena", server.QWEN_DESIGN) == server.QWEN_FAST


def test_a_cloned_voice_is_its_source_spoken_on_the_base_model() -> None:
    """Qwen's Base model speaks no voice of its own but the one it is given
    a clip of: a clone says who it came from, and nothing else speaks it."""
    lily, source = get_voice(CLONED), get_voice("local_server:bf_lily")

    assert lily is not None and source is not None
    assert (lily.name, lily.gender, lily.accent) == (
        "bf_lily, cloned",
        "female",
        source.accent,
    )
    assert lily.model_ids == [server.QWEN_BASE]
    assert speaking_model("mlx_audio:serena", server.QWEN_BASE) == server.QWEN_FAST


async def test_a_cloned_line_carries_its_source_saying_the_passage(
    monkeypatch: pytest.MonkeyPatch, renders: list[str]
) -> None:
    """The clip goes in the request (mlx-audio runs on another machine than
    the app), with what it says; it is rendered once, not per line."""
    from base64 import b64encode

    from app.services.ai.domains.voice.tts import cloning

    asked = openai_answering(
        monkeypatch, lambda: httpx.Response(200, content=realtime.wav(PCM))
    )
    said = get_tts_provider(TTSProvider.MLX_AUDIO, server_url=URL)

    for text in ("Hello", "Again"):
        await said.synthesize(SpeechRequest(text=text, voice=CLONED))

    body = json.loads(asked[1].content)
    lily = b"RIFF-local_server:bf_lily"
    # As the host's launcher reads it (``scripts/mlx_audio_host.py``).
    assert body["ref_audio"] == INLINE + b64encode(lily).decode()
    assert (body["ref_text"], body["lang_code"]) == (cloning.PASSAGE, "english")
    assert renders == ["local_server:bf_lily"]


async def test_a_saved_clone_is_said_from_its_kept_clip(
    monkeypatch: pytest.MonkeyPatch, renders: list[str]
) -> None:
    """Saved, the clip it was heard with is kept (its key in its id): a
    second render would not be the same voice, its source not being
    repeatable."""
    from base64 import b64encode

    from app.core.storage import get_storage

    asked = openai_answering(
        monkeypatch, lambda: httpx.Response(200, content=realtime.wav(PCM))
    )
    key = await get_storage().put(b"RIFF-kept", content_type="audio/wav")
    said = get_tts_provider(TTSProvider.MLX_AUDIO, server_url=URL)

    await said.synthesize(SpeechRequest(text="Hello", voice=f"{CLONED}@{key}"))

    body = json.loads(asked[0].content)
    assert body["ref_audio"].endswith(b64encode(b"RIFF-kept").decode())
    assert renders == []  # a second render would be another voice


def test_each_model_and_speaker_goes_by_a_name_of_its_own() -> None:
    """Three 1.7B models are three names in a model list, and a speaker
    is named as a reader writes it."""
    from app.services.ai.domains.voice.catalog import get_tts_model

    names = [get_tts_model(m.id).name for m in server.QWEN_MODELS]  # type: ignore[union-attr]

    assert len(set(names)) == len(names)
    assert get_voice("mlx_audio:uncle_fu").name == "Uncle Fu"  # type: ignore[union-attr]


def test_only_a_voice_its_cloner_clones_is_a_clone() -> None:
    """A clone of a voice no clip can be made of (a cloud one) is no voice:
    refused when picked, not a crash when it is said."""
    assert get_voice("mlx_audio:cloned:nova") is None
    assert server.clone_of("nova") is None


async def test_a_kept_clip_that_is_gone_is_not_made_again(
    renders: list[str],
) -> None:
    """A new render would be another voice under the saved one's name."""
    from app.services.ai.domains.voice.tts import cloning

    with pytest.raises(LookupError):
        await cloning.clip(f"{server.served_as(CLONED)}@sha256/00/00/{'0' * 64}")
    assert renders == []
