"""A hearing server you run (``stt/server.py``): any OpenAI-compatible
transcription server at HEARING_BASE_URL (speaches first), the way
Kokoro-FastAPI speaks at SPEECH_BASE_URL. The server is a stub; the real
client's requests are answered in the test."""

import httpx
import pytest

from app.core import hearing_server, series, speech_server
from app.core.config import Settings, settings
from app.services.ai.domains.voice import get_stt_models, get_stt_providers
from app.services.ai.domains.voice.catalog import get_stt_model
from app.services.ai.domains.voice.models import (
    DEFAULT_STT_MODELS,
    AudioFormat,
    AudioInput,
    CannotRunError,
    STTProvider,
)
from app.services.ai.domains.voice.stt import STTConfig, get_stt_provider, server
from app.services.ai.domains.voice.stt.providers import BaseSTTProvider
from tests import _speech_server as speaking
from tests._speech_server import (
    HALFWAY,
    HALFWAY_SAID,
    PARAKEET,
    SPEACHES,
    WHISPER,
    openai_answering,
    serving,
)

URL = "http://localhost:8010/v1"
CLIP = AudioInput(content=b"RIFF....WAVE", format=AudioFormat.WAV)


@pytest.fixture
def heard() -> BaseSTTProvider:
    """The provider, at the server's address."""
    return get_stt_provider(STTProvider.HEARING_SERVER, server_url=URL)


async def test_what_you_said_is_heard_by_the_server_at_its_address(
    heard: BaseSTTProvider,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Asked as OpenAI's transcription endpoint is, without the app's
    OpenAI key: the server is not OpenAI."""
    monkeypatch.setenv("OPENAI_API_KEY", "sk-real")
    asked = openai_answering(
        monkeypatch, lambda: httpx.Response(200, json={"text": "What is in checking?"})
    )

    result = await heard.transcribe(CLIP)

    [request] = asked
    assert str(request.url) == f"{URL}/audio/transcriptions"
    assert b"sk-real" not in request.headers.get("authorization", "").encode()
    assert DEFAULT_STT_MODELS[STTProvider.HEARING_SERVER].encode() in request.content
    assert result.text == "What is in checking?"


async def test_each_transcription_is_charted_for_its_page(
    heard: BaseSTTProvider,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """How long it took (Overseer > Inference > speaches), on success only."""
    charted: list[dict[str, float]] = []

    async def record(points: dict[str, float]) -> None:
        charted.append(points)

    monkeypatch.setattr(series, "record", record)
    answers = iter([httpx.Response(200, json={"text": "Pay it."}), httpx.Response(400)])
    openai_answering(monkeypatch, lambda: next(answers))

    await heard.transcribe(CLIP)
    with pytest.raises(speech_server.SpeechServerError, match="400"):
        await heard.transcribe(CLIP)

    assert [list(points) for points in charted] == [[hearing_server.LATENCY]]


async def test_one_that_fails_while_its_model_arrives_says_so(
    heard: BaseSTTProvider,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """speaches answered 500 through a five-minute fetch (2026-12-16), and
    every caller (a call, the mic, the CLI) was told only that."""
    monkeypatch.setattr(hearing_server, "fetching", lambda: {PARAKEET: HALFWAY})
    openai_answering(monkeypatch, lambda: httpx.Response(500))

    with pytest.raises(speech_server.SpeechServerError) as refused:
        await heard.transcribe(CLIP)

    assert str(refused.value) == (
        f"speaches is downloading its model ({HALFWAY_SAID}):"
        " nothing is heard until it has"
    )


async def test_a_server_error_with_a_reason_names_the_server_and_its_reason(
    heard: BaseSTTProvider,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    openai_answering(
        monkeypatch,
        lambda: httpx.Response(404, json={"detail": "Model 'nope' is not installed"}),
    )

    with pytest.raises(speech_server.SpeechServerError) as refused:
        await heard.transcribe(CLIP)

    assert "speaches" in str(refused.value)
    assert "Model 'nope' is not installed" in str(refused.value)


async def test_a_long_multiline_reason_is_cut_to_one_line_of_at_most_200_chars(
    heard: BaseSTTProvider,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    long_detail = "bad audio\n" + ("x" * 250)
    openai_answering(
        monkeypatch,
        lambda: httpx.Response(422, json={"detail": long_detail}),
    )

    with pytest.raises(speech_server.SpeechServerError) as refused:
        await heard.transcribe(CLIP)

    message = str(refused.value)
    assert "\n" not in message
    assert message.startswith("speaches: ")
    reason = message.removeprefix("speaches: ")
    assert len(reason) <= 200
    assert reason.startswith("bad audio ")


async def test_a_server_error_with_no_readable_body_names_its_status_code(
    heard: BaseSTTProvider,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    openai_answering(monkeypatch, lambda: httpx.Response(502, content=b""))

    with pytest.raises(speech_server.SpeechServerError) as refused:
        await heard.transcribe(CLIP)

    assert "speaches" in str(refused.value)
    assert "502" in str(refused.value)


async def test_fetching_wins_over_an_error_body(
    heard: BaseSTTProvider,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(hearing_server, "fetching", lambda: {PARAKEET: HALFWAY})
    openai_answering(
        monkeypatch,
        lambda: httpx.Response(500, json={"detail": "model still loading"}),
    )

    with pytest.raises(speech_server.SpeechServerError) as refused:
        await heard.transcribe(CLIP)

    assert str(refused.value) == (
        f"speaches is downloading its model ({HALFWAY_SAID}):"
        " nothing is heard until it has"
    )


def _refused_connection() -> httpx.Response:
    raise httpx.ConnectError("Connection refused")


async def test_one_that_is_not_running_says_where_and_what_to_set(
    heard: BaseSTTProvider,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    openai_answering(monkeypatch, _refused_connection)

    with pytest.raises(speech_server.SpeechServerError) as refused:
        await heard.transcribe(CLIP)

    assert str(refused.value) == (
        f"No hearing server answered at {URL}. Start it, or check HEARING_BASE_URL."
    )


async def test_fetching_wins_over_no_answer(
    heard: BaseSTTProvider,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """speaches answers nothing while it fetches its first model."""
    monkeypatch.setattr(hearing_server, "fetching", lambda: {PARAKEET: HALFWAY})
    openai_answering(monkeypatch, _refused_connection)

    with pytest.raises(speech_server.SpeechServerError, match="is downloading"):
        await heard.transcribe(CLIP)


async def test_any_other_failure_is_not_the_servers(
    heard: BaseSTTProvider,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    openai_answering(monkeypatch, lambda: httpx.Response(200, json=["not a reply"]))

    with pytest.raises(RuntimeError, match="Transcription failed"):
        await heard.transcribe(CLIP)


def test_it_is_refused_until_its_address_is_set() -> None:
    with pytest.raises(CannotRunError, match="HEARING_BASE_URL"):
        get_stt_provider(STTProvider.HEARING_SERVER)


def test_it_is_a_local_hearing_provider_with_its_model() -> None:
    assert server.PROVIDER in get_stt_providers()
    assert server.PROVIDER.is_local
    assert [m.id for m in get_stt_models(server.PROVIDER.id)] == [
        DEFAULT_STT_MODELS[STTProvider.HEARING_SERVER]
    ]


def test_the_config_carries_the_hearing_servers_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """As a shell on the host reaches it: at the port it is published on."""
    monkeypatch.setattr(Settings, "is_docker", property(lambda self: False))
    told = Settings(
        STT_PROVIDER="hearing_server",
        HEARING_BASE_URL="http://speaches:8000/v1",
        HEARING_HOST_PORT=41462,
    )
    assert STTConfig.from_settings(told).server_url == "http://127.0.0.1:41462/v1"


@pytest.mark.parametrize(
    ("speaking", "hearing", "why"),
    [
        ("http://kokoro:8880/v1", None, "HEARING_BASE_URL missing"),
        (None, URL, None),
    ],
)
def test_the_catalog_locks_it_on_its_own_address(
    monkeypatch: pytest.MonkeyPatch,
    speaking: str | None,
    hearing: str | None,
    why: str | None,
) -> None:
    """Checked against the speaking server's address, it was offered on a
    stack with Kokoro-FastAPI and none of its own, and its first call was
    refused."""
    from app.services.ai.domains.voice.overview import blocked

    monkeypatch.setattr(settings, "SPEECH_BASE_URL", speaking)
    monkeypatch.setattr(settings, "HEARING_BASE_URL", hearing)
    assert blocked(server.PROVIDER, {}) == why


@pytest.fixture
def unasked(monkeypatch: pytest.MonkeyPatch) -> None:
    speaking.unasked(monkeypatch, server, "HEARING_BASE_URL", URL)


async def _listed() -> set[str]:
    return await speaking.listed(get_stt_models, STTProvider.HEARING_SERVER.value)


async def test_a_listing_asks_the_server_for_the_models_it_holds(
    unasked: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    serving(monkeypatch, SPEACHES)

    assert await _listed() == {PARAKEET, WHISPER}  # the known one once
    whisper = get_stt_model(WHISPER)
    assert whisper is not None and whisper.provider_id == server.PROVIDER_ID


async def test_a_hearing_server_not_running_yet_is_asked_again(
    unasked: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    answers: dict[str, object] = {"/v1/models": 503}
    serving(monkeypatch, answers)
    assert WHISPER not in await _listed()

    answers.update(SPEACHES)
    assert WHISPER in await _listed()
