"""A speech server you run (``tts/server.py``), Kokoro-FastAPI first: the
OpenAI client at SPEECH_BASE_URL, asked only what the server takes. The
server is a stub; the real client's requests are answered in the test."""

import json
from typing import Any

import httpx
import pytest

from app.core import speech_server
from app.core.config import Settings, settings
from app.services.ai.domains.voice import (
    get_tts_voices,
    get_voice,
    speaking_model,
)
from app.services.ai.domains.voice.models import (
    DEFAULT_TTS_MODELS,
    DEFAULT_TTS_VOICES,
    AudioFormat,
    SpeechRequest,
    TTSProvider,
)
from app.services.ai.domains.voice.tts import (
    TTSConfig,
    get_tts_provider,
    realtime,
    server,
)
from app.services.ai.domains.voice.tts.service import unsaid
from tests import _speech_server as speaking
from tests._fake_dns import answering
from tests._speech_server import openai_answering

URL = "http://127.0.0.1:8880/v1"


def test_the_provider_is_named_for_the_server_it_talks_to() -> None:
    assert server.SERVER.info.name == speech_server.NAME


def _wav() -> httpx.Response:
    """A second of WAV as Kokoro-FastAPI sends it, whole or not: its
    header's sizes are the placeholder a stream's carries (0xFFFFFFFF)."""
    return httpx.Response(200, content=realtime.wav(b"\0\0" * 24_000, streamed=True))


async def test_a_line_is_said_as_a_wav_in_the_servers_own_voice_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-real")
    asked = openai_answering(monkeypatch, _wav)
    said = get_tts_provider(TTSProvider.LOCAL_SERVER, server_url=URL)

    result = await said.synthesize(
        SpeechRequest(
            text="Hello", voice="local_server:bm_george", instructions="Whisper"
        )
    )

    [request] = asked
    assert str(request.url) == f"{URL}/audio/speech"
    assert json.loads(request.content) == {
        "model": "kokoro",
        "input": "Hello",
        "voice": "bm_george",
        "response_format": "wav",
        "stream": False,
    }
    # The client's own key, never the OpenAI one from the environment.
    assert "sk-real" not in request.headers["authorization"]
    assert (result.format, result.duration_seconds, result.provider) == (
        AudioFormat.WAV,
        1.0,
        TTSProvider.LOCAL_SERVER,
    )


async def test_each_call_is_charted_for_the_speech_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """How long a whole file took, and a stream until its first audio
    (Overseer > Inference > Kokoro-FastAPI)."""
    charted: list[str] = []

    async def chart(kind: str, seconds: float) -> None:
        charted.append(kind)

    monkeypatch.setattr(speech_server, "charted", chart)
    openai_answering(monkeypatch, _wav)
    said = get_tts_provider(TTSProvider.LOCAL_SERVER, server_url=URL)
    request = SpeechRequest(text="Hello", voice="local_server:bm_george")

    await said.synthesize(request)
    streamed = [chunk async for chunk in said.synthesize_stream(request)]

    assert len(streamed) > 1
    assert charted == ["file", "stream"]


# Each speech server you run: its provider, the setting with its address,
# and the port it is on.
SERVED = pytest.mark.parametrize(
    ("provider", "setting", "port"),
    [
        (TTSProvider.LOCAL_SERVER, "SPEECH_BASE_URL", 8880),
        (TTSProvider.MLX_AUDIO, "MLX_AUDIO_BASE_URL", 8881),
    ],
)


def _refused() -> httpx.Response:
    raise httpx.ConnectError("refused")


@SERVED
@pytest.mark.parametrize("streamed", [False, True])
async def test_a_server_that_is_not_running_says_which_and_what_to_do(
    monkeypatch: pytest.MonkeyPatch,
    provider: TTSProvider,
    setting: str,
    port: int,
    streamed: bool,
) -> None:
    """A call's voice spoke through mlx-audio, which was not running: the
    greeting was written and never said, and the caller was told only that
    the voice "stopped" (2026-12-16)."""
    url = f"http://127.0.0.1:{port}/v1"
    called = {TTSProvider.LOCAL_SERVER: "speech", TTSProvider.MLX_AUDIO: "mlx-audio"}
    openai_answering(monkeypatch, _refused)
    said = get_tts_provider(provider, server_url=url)
    said._get_client().max_retries = 0  # no waits between tries, in a test
    line = SpeechRequest(text="Hello")

    with pytest.raises(speech_server.SpeechServerError) as refused:
        if streamed:
            [_ async for _ in said.synthesize_stream(line)]
        else:
            await said.synthesize(line)

    assert str(refused.value) == (
        f"No {called[provider]} server answered at {url}. Start it, or check {setting}."
    )
    assert unsaid(refused.value) == str(refused.value)


@SERVED
def test_a_shell_on_the_host_reaches_a_server_named_for_docker(
    monkeypatch: pytest.MonkeyPatch, provider: TTSProvider, setting: str, port: int
) -> None:
    monkeypatch.setattr(Settings, "is_docker", property(lambda self: False))
    named = settings.model_copy(
        update={
            "TTS_PROVIDER": provider.value,
            setting: f"http://host.docker.internal:{port}/v1",
            # The provider's defaults, not a developer's ``.env`` choice.
            "TTS_MODEL": None,
            "TTS_VOICE": None,
        }
    )

    config = TTSConfig.from_settings(named)

    assert config.server_url == f"http://127.0.0.1:{port}/v1"
    assert (config.get_model(), config.get_voice()) == (
        DEFAULT_TTS_MODELS[provider],
        DEFAULT_TTS_VOICES[provider],
    )


def test_a_service_told_its_provider_still_reaches_the_server(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``TTSService(provider=...)`` as a voice profile builds it: refused
    with ``SPEECH_BASE_URL missing`` though it was set."""
    from app.services.ai.domains.voice.tts.service import TTSService

    monkeypatch.setattr(Settings, "is_docker", property(lambda self: False))
    named = settings.model_copy(
        update={"SPEECH_BASE_URL": "http://host.docker.internal:8880/v1"}
    )

    service = TTSService(named, provider=TTSProvider.LOCAL_SERVER)

    assert service._config.server_url == URL


@SERVED
async def test_the_server_is_refused_until_its_address_is_set(
    provider: TTSProvider, setting: str, port: int
) -> None:
    unset = TTSConfig(provider=provider)
    named = TTSConfig(provider=provider, server_url=f"http://127.0.0.1:{port}/v1")

    assert await unset.validation_errors(settings) == [f"{setting} missing"]
    assert await named.validation_errors(settings) == []


@pytest.fixture
def unasked(monkeypatch: pytest.MonkeyPatch) -> None:
    speaking.unasked(monkeypatch, server, "SPEECH_BASE_URL", URL)


async def _listed() -> set[str]:
    return await speaking.listed(get_tts_voices, TTSProvider.LOCAL_SERVER.value)


@pytest.mark.parametrize(
    "listed",
    [
        {"voices": [{"id": "jf_alpha", "name": "jf_alpha"}], "default_voice": "x"},
        {"voices": ["jf_alpha", "af_heart"]},  # its legacy answer
    ],
)
async def test_a_listing_asks_the_server_for_its_voices_under_ids_of_their_own(
    unasked: None, monkeypatch: pytest.MonkeyPatch, listed: dict[str, Any]
) -> None:
    answering(monkeypatch, httpx.Response(200, json=listed))

    ids = await _listed()

    assert "local_server:jf_alpha" in ids
    assert len(ids) == len(server.SERVER.voices) + 1  # the known ones once


async def test_a_server_not_running_yet_is_asked_again(
    unasked: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    answering(
        monkeypatch,
        httpx.Response(503),
        httpx.Response(200, json={"voices": ["jf_alpha"]}),
    )

    assert "local_server:jf_alpha" not in await _listed()
    assert "local_server:jf_alpha" in await _listed()


def test_a_voice_it_has_not_listed_yet_is_found_by_its_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A profile on one of its voices opens before any listing (a restart)."""
    monkeypatch.setattr(server, "LISTED", {})

    voice = get_voice("local_server:jf_alpha")

    assert voice is not None
    assert (voice.provider_id, voice.name) == ("local_server", "jf_alpha")
    assert speaking_model(voice.id, None) == "kokoro"


def test_a_blend_of_kokoros_voices_is_one_of_its_voices() -> None:
    """Kokoro-FastAPI mixes its voices by weight (``bf_emma(2)+af_heart``):
    the mix is a voice of its own, sounding most like its heaviest part."""
    from app.services.ai.domains.voice import get_voice

    blend = get_voice("local_server:bf_emma(2)+af_heart")

    assert server.parts("bf_emma(2)+af_heart") == [("bf_emma", 2), ("af_heart", 1)]
    assert server.blended([("bf_emma", 2), ("af_heart", 1)]) == "bf_emma(2)+af_heart"
    assert server.blended([("bf_lily", 5)]) == "bf_lily"  # it weighs a mix
    assert blend is not None and (blend.name, blend.gender) == (
        "bf_emma(2) + af_heart",
        "female",
    )
    assert blend.accent == get_voice("local_server:bf_emma").accent  # type: ignore[union-attr]
