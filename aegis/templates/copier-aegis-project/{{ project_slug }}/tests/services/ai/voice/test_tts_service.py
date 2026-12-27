"""Tests for TTS service."""

from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services.ai.domains.voice.models import (
    DEFAULT_TTS_MODEL,
    AudioFormat,
    SpeechRequest,
    SpeechResult,
    TTSProvider,
)
from app.services.ai.domains.voice.tts import TTSService, realtime
from app.services.ai.domains.voice.tts import service as tts
from app.services.ai.domains.voice.tts.service import unsaid
from tests._voice_errors import AnsweredError
from tests._voice_settings import voice_settings


@pytest.mark.parametrize(
    ("told", "provider", "model", "voice"),
    [
        ({}, TTSProvider.OPENAI, "tts-1-hd", "nova"),
        # Told any, it takes none of the rest from the settings.
        (
            {"provider": TTSProvider.GEMINI},
            TTSProvider.GEMINI,
            "gemini-3.8-flash-tts",
            "Kore",
        ),
        ({"model": "tts-1"}, TTSProvider.OPENAI, "tts-1", "alloy"),
        ({"voice": "marin"}, TTSProvider.OPENAI, DEFAULT_TTS_MODEL, "marin"),
    ],
)
def test_what_it_is_told_wins_over_the_settings(
    told: dict[str, Any], provider: TTSProvider, model: str, voice: str
) -> None:
    settings = voice_settings(TTS_MODEL="tts-1-hd", TTS_VOICE="nova")

    service = TTSService(settings, **told)

    assert (service.provider_type, service.model, service.voice) == (
        provider,
        model,
        voice,
    )


async def test_its_status_is_what_it_speaks_with_and_whether_it_can() -> None:
    service = TTSService(voice_settings(OPENAI_API_KEY="sk-test-key", TTS_SPEED=1.5))
    status = {
        "provider": "openai",
        "model": DEFAULT_TTS_MODEL,
        "voice": "alloy",
        "speed": 1.5,
        "initialized": False,
        "available": True,
        "errors": None,
    }

    assert await service.get_status() == status
    service._provider_instance = MagicMock()
    assert await service.get_status() == status | {"initialized": True}
    service.reset_provider()
    assert await service.get_status() == status
    assert await service.is_available()


async def test_with_no_key_it_cannot_and_says_why() -> None:
    service = TTSService(SimpleNamespace())
    status = await service.get_status()

    [missing] = await service.validate()
    assert "OPENAI_API_KEY" in missing
    assert (status["available"], status["errors"]) == (False, [missing])
    assert not await service.is_available()


def test_without_settings_it_is_openais() -> None:
    service = TTSService()

    assert (service.provider_type, service.model, service.voice) == (
        TTSProvider.OPENAI,
        DEFAULT_TTS_MODEL,
        "alloy",
    )
    assert service.config.provider == TTSProvider.OPENAI


def _voiced(
    monkeypatch: pytest.MonkeyPatch, provider: Any, **settings: Any
) -> TTSService:
    """The service speaking through ``provider``, its usage recorded on
    ``_record_usage``."""
    service = TTSService(voice_settings(OPENAI_API_KEY="k", **settings))
    monkeypatch.setattr(service, "_get_provider", AsyncMock(return_value=provider))
    monkeypatch.setattr(service, "_record_usage", AsyncMock())
    return service


class TestStreaming:
    """What a request leaves unset comes from the settings, and a streamed
    line is recorded like a whole one, once its last chunk has gone."""

    async def _streamed(
        self,
        monkeypatch: pytest.MonkeyPatch,
        request: SpeechRequest,
        *chunks: bytes,
        **settings: Any,
    ) -> tuple[SpeechRequest, list[bytes], dict[str, Any]]:
        """``request`` streamed as ``chunks`` on gpt-4o-mini-tts (the speech
        endpoint): what the provider was asked, what came out, and what was
        recorded."""
        asked: list[SpeechRequest] = []

        async def stream(request: SpeechRequest) -> AsyncIterator[bytes]:
            asked.append(request)
            for chunk in chunks:
                yield chunk

        provider = SimpleNamespace(
            provider_type=TTSProvider.OPENAI, synthesize_stream=stream
        )
        service: Any = _voiced(
            monkeypatch, provider, TTS_MODEL="gpt-4o-mini-tts", **settings
        )
        got = [c async for c in service.synthesize_stream(request, user_id="0")]
        return asked[0], got, service._record_usage.await_args.kwargs

    async def test_usage_is_recorded_after_the_stream(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _, got, recorded = await self._streamed(
            monkeypatch, SpeechRequest(text="Hello"), b"ab", b"cde"
        )

        assert got == [b"ab", b"cde"]
        assert recorded["user_id"] == "0"
        assert recorded["input_characters"] == 5
        assert recorded["success"] is True

    @pytest.mark.parametrize(
        ("given", "said"),
        [
            ({}, (1.4, "Warm and brisk.")),
            ({"speed": 0.9, "instructions": "Whisper."}, (0.9, "Whisper.")),
        ],
    )
    async def test_speed_and_instructions_are_the_settings_unless_it_sets_them(
        self,
        monkeypatch: pytest.MonkeyPatch,
        given: dict[str, Any],
        said: tuple[float, str],
    ) -> None:
        """TTS_SPEED was read into the config and never reached the provider:
        every request carried SpeechRequest's own default of 1.0."""
        asked, _, _ = await self._streamed(
            monkeypatch,
            SpeechRequest.model_validate({"text": "Hi"} | given),
            b"x",
            TTS_SPEED=1.4,
            TTS_INSTRUCTIONS="Warm and brisk.",
        )

        assert (asked.speed, asked.instructions) == said

    @pytest.mark.parametrize(
        ("format", "chunks", "seconds"),
        [
            # 50 frames of MP3, 0.024s each: billed by the second of speech.
            (None, [(b"\xff\xf3\xc4\xc4" + b"\x00" * 380) * 25] * 2, 1.2),
            # A call asks OpenAI for WAV: measured as its MP3, each sentence
            # was kept with no length, and cost nothing.
            (AudioFormat.WAV, [realtime.wav(bytes(2 * realtime.RATE))], 1.0),
        ],
        ids=["mp3", "wav"],
    )
    async def test_it_is_measured_in_the_format_it_was_asked_for(
        self,
        monkeypatch: pytest.MonkeyPatch,
        format: AudioFormat | None,
        chunks: list[bytes],
        seconds: float,
    ) -> None:
        request = SpeechRequest(text="Hello", format=format)

        _, _, recorded = await self._streamed(monkeypatch, request, *chunks)

        assert recorded["output_duration_seconds"] == pytest.approx(seconds)


class TestWhatEachSpeaksIn:
    """A stream's response is typed before its first byte: OpenAI's
    realtime model and Gemini answer in WAV, OpenAI's speech endpoint in
    MP3."""

    def test_the_media_type_follows_the_provider_and_its_model(self) -> None:
        for provider, model, media in (
            ("openai", None, "audio/wav"),  # gpt-realtime-2.1-mini
            ("openai", "gpt-4o-mini-tts", "audio/mpeg"),
            ("gemini", None, "audio/wav"),
            ("gemini", "gemini-3.8-flash-lite-tts", "audio/wav"),
        ):
            settings = voice_settings(TTS_PROVIDER=provider, TTS_MODEL=model)
            assert TTSService(settings).media_type == media, (provider, model)


class TestUnsaid:
    """Why speech failed, safe to show: what the answer means, never its text."""

    @pytest.mark.parametrize(
        ("cause", "meaning"),
        [
            (AnsweredError(503), "busy"),
            (AnsweredError(429), "quota"),
            (AnsweredError(401), "key"),
            (AnsweredError(404), "model"),
            (TimeoutError("Gemini did not answer"), "in time"),
            (ConnectionRefusedError(61, "Connection refused"), "reached"),
        ],
    )
    def test_says_what_the_provider_answered(
        self, cause: BaseException, meaning: str
    ) -> None:
        wrapped = RuntimeError(f"Speech synthesis failed: {cause}")
        wrapped.__cause__ = cause  # as a provider raises it

        said = unsaid(wrapped)

        assert meaning in said
        assert "secret" not in said and "internal" not in said

    def test_an_answer_with_no_meaning_points_at_the_log(self) -> None:
        said = unsaid(RuntimeError("key=sk-secret"))

        assert "log" in said
        assert "secret" not in said

    def test_a_chain_that_loops_back_on_itself_still_ends(self) -> None:
        looped = RuntimeError("key=sk-secret")
        looped.__cause__ = looped

        assert "log" in unsaid(looped)


class TestAPreviewHeardOncePlaysAtOnce:
    """A preview kept (``keep=True``) is said once a process for what
    decides its sound: the voice, model, engine, delivery, speed and line.
    Change any of them and it is said again; a reply is never kept."""

    def _service(
        self,
        monkeypatch: pytest.MonkeyPatch,
        said: list[SpeechRequest],
        **settings: Any,
    ) -> TTSService:
        async def synthesize(request: SpeechRequest) -> SpeechResult:
            said.append(request)
            return SpeechResult(
                audio=f"audio {len(said)}".encode(),
                format=AudioFormat.MP3,
                provider=TTSProvider.OPENAI,
            )

        provider = SimpleNamespace(
            provider_type=TTSProvider.OPENAI, synthesize=synthesize
        )
        return _voiced(monkeypatch, provider, **settings)

    async def test_a_second_play_is_not_said_again(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        said: list[SpeechRequest] = []
        service = self._service(monkeypatch, said, TTS_INSTRUCTIONS="Warm.")
        line = SpeechRequest(text="Hi", voice="nova")

        first = await service.synthesize(line, keep=True)
        again = await service.synthesize(line, keep=True)

        assert len(said) == 1 and again.audio == first.audio

    async def test_what_decides_its_sound_is_said_apart(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        said: list[SpeechRequest] = []
        warm = self._service(monkeypatch, said, TTS_INSTRUCTIONS="Warm.")
        brisk = self._service(monkeypatch, said, TTS_INSTRUCTIONS="Brisk.")
        for request in (
            SpeechRequest(text="Hi", voice="nova"),
            SpeechRequest(text="Hi", voice="alloy"),
            SpeechRequest(text="Hello", voice="nova"),
            SpeechRequest(text="Hi", voice="nova", speed=1.3),
        ):
            await warm.synthesize(request, keep=True)
        await brisk.synthesize(SpeechRequest(text="Hi", voice="nova"), keep=True)

        assert len(said) == 5

    async def test_a_reply_is_never_kept(self, monkeypatch: pytest.MonkeyPatch) -> None:
        said: list[SpeechRequest] = []
        service = self._service(monkeypatch, said)
        line = SpeechRequest(text="Hi", voice="nova")

        await service.synthesize(line)
        await service.synthesize(line)

        assert len(said) == 2 and not tts.KEPT

    async def test_a_voice_forgotten_is_said_again(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A clip renamed or reworded speaks differently under the same id."""
        said: list[SpeechRequest] = []
        service = self._service(monkeypatch, said)
        nova, alloy = (SpeechRequest(text="Hi", voice=v) for v in ("nova", "alloy"))
        await service.synthesize(nova, keep=True)
        await service.synthesize(alloy, keep=True)

        tts.forget("nova")
        await service.synthesize(nova, keep=True)
        await service.synthesize(alloy, keep=True)

        assert [r.voice for r in said] == ["nova", "alloy", "nova"]
