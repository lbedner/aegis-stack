"""Qwen3-TTS through mlx-audio (``tts/server.py``), a speech server beside
Kokoro-FastAPI: picked as its own provider, said in its own voices, with the
profile's delivery (where each is reached: ``test_tts_server``). The server
is a stub; the real OpenAI client's requests are answered in the test."""

from collections.abc import AsyncGenerator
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


def test_a_clip_is_a_voice_base_alone_speaks_named_as_last_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Qwen's Base model speaks no voice of its own but the one it is given
    a clip of: a clip is named as its row was last read, sounds as the
    voice it was made of, and nothing else speaks it."""
    monkeypatch.setattr(server, "CLIP_NAMES", {7: ("Lily", "local_server:bf_lily")})
    lily, source = get_voice(server.clip_voice(7)), get_voice("local_server:bf_lily")

    assert lily is not None and source is not None
    assert (lily.name, lily.gender, lily.accent) == ("Lily", "female", source.accent)
    assert lily.model_ids == [server.QWEN_BASE]
    assert get_voice(server.clip_voice(8)).name == "Clip 8"  # type: ignore[union-attr]
    assert speaking_model("mlx_audio:serena", server.QWEN_BASE) == server.QWEN_FAST


@pytest.fixture
async def lily_clip(monkeypatch: pytest.MonkeyPatch) -> AsyncGenerator[str]:
    """bf_lily's clip, in the database app code opens itself (a line is
    said outside any request): its voice's id. Removed after."""
    pytest.importorskip("app.services.ai.models.voice.clip", reason="no clips kept")
    from app.core.db import get_async_session
    from app.core.storage import get_storage
    from app.services.ai.domains.voice.tts import cloning
    from app.services.ai.models.voice.clip import VoiceClip

    monkeypatch.setattr(cloning, "CLIPS", {})
    key = await get_storage().put(b"RIFF-lily", content_type="audio/wav")
    clip = VoiceClip(name="bf_lily", key=key, words=cloning.PASSAGE)
    async with get_async_session() as db:
        db.add(clip)
        await db.flush()
        clip_id = clip.id
    assert clip_id is not None
    yield server.clip_voice(clip_id)
    async with get_async_session() as db:
        await db.delete(await db.get(VoiceClip, clip_id))


async def test_a_clips_line_carries_its_audio_and_its_words(
    monkeypatch: pytest.MonkeyPatch, lily_clip: str
) -> None:
    """The clip goes in the request (mlx-audio runs on another machine than
    the app), with the words said in it."""
    from base64 import b64encode

    from app.services.ai.domains.voice.tts import cloning

    asked = openai_answering(
        monkeypatch, lambda: httpx.Response(200, content=realtime.wav(PCM))
    )
    said = get_tts_provider(TTSProvider.MLX_AUDIO, server_url=URL)

    await said.synthesize(SpeechRequest(text="Hello", voice=lily_clip))

    body = json.loads(asked[0].content)
    # As the host's launcher reads it (``scripts/mlx_audio_host.py``).
    assert "voice" not in body
    assert body["ref_audio"] == INLINE + b64encode(b"RIFF-lily").decode()
    assert (body["ref_text"], body["lang_code"]) == (cloning.PASSAGE, "english")


async def test_a_clips_stream_sends_no_voice(
    monkeypatch: pytest.MonkeyPatch, lily_clip: str
) -> None:
    """Streamed speech from a clip also omits ``voice`` so mlx-audio 0.6.12+
    accepts the reference clip (#2404)."""
    from base64 import b64encode

    from app.services.ai.domains.voice.tts import cloning

    asked = openai_answering(monkeypatch, lambda: httpx.Response(200, content=PCM))
    said = get_tts_provider(TTSProvider.MLX_AUDIO, server_url=URL)

    chunks = [
        chunk
        async for chunk in said.synthesize_stream(
            SpeechRequest(text="Hello", voice=lily_clip)
        )
    ]

    assert chunks
    body = json.loads(asked[0].content)
    assert "voice" not in body
    assert body["stream"] is True
    assert body["ref_audio"] == INLINE + b64encode(b"RIFF-lily").decode()
    assert (body["ref_text"], body["lang_code"]) == (cloning.PASSAGE, "english")


async def test_a_clips_line_names_no_voice(monkeypatch: pytest.MonkeyPatch) -> None:
    """The clip is the voice: mlx-audio (0.6.12 on) refuses a line that
    names one beside its reference, and nothing is said."""
    pytest.importorskip("app.services.ai.models.voice.clip", reason="no clips kept")
    from app.services.ai.domains.voice.tts import cloning

    async def said_by(name: str) -> cloning.ClipReference:
        return cloning.ClipReference(
            ref_audio=INLINE, ref_text="said", lang_code="english"
        )

    monkeypatch.setattr(cloning, "said_by", said_by)
    asked = openai_answering(
        monkeypatch, lambda: httpx.Response(200, content=realtime.wav(PCM))
    )
    said = get_tts_provider(TTSProvider.MLX_AUDIO, server_url=URL)

    await said.synthesize(SpeechRequest(text="Hello", voice=server.clip_voice(3)))
    async for _ in said.synthesize_stream(
        SpeechRequest(text="Hello", voice=server.clip_voice(3))
    ):
        pass

    assert ["voice" in json.loads(sent.content) for sent in asked] == [False, False]


def test_each_model_and_speaker_goes_by_a_name_of_its_own() -> None:
    """Three 1.7B models are three names in a model list, and a speaker
    is named as a reader writes it."""
    from app.services.ai.domains.voice.catalog import get_tts_model

    names = [get_tts_model(m.id).name for m in server.QWEN_MODELS]  # type: ignore[union-attr]

    assert len(set(names)) == len(names)
    assert get_voice("mlx_audio:uncle_fu").name == "Uncle Fu"  # type: ignore[union-attr]


def test_a_clip_is_no_voice_on_a_server_that_speaks_none() -> None:
    """A clip's id on another server is refused when picked, not a crash
    when it is said."""
    assert get_voice("local_server:clip:3") is None


async def test_a_clip_that_is_gone_is_not_said() -> None:
    pytest.importorskip("app.services.ai.models.voice.clip", reason="no clips kept")
    from app.core.db import get_async_session
    from app.services.ai.domains.voice.tts import cloning

    async with get_async_session(read_only=True) as db:
        with pytest.raises(LookupError):
            await cloning.reference(db, f"{server.CLIP}999999")
