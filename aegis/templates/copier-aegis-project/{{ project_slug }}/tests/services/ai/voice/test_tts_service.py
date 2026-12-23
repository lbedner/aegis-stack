"""Tests for TTS service."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services.ai.domains.voice.models import DEFAULT_TTS_MODEL, TTSProvider
from app.services.ai.domains.voice.tts import TTSService
from app.services.ai.domains.voice.tts.service import unsaid
from tests._voice_errors import AnsweredError
from tests._voice_settings import voice_settings


class TestTTSServiceInit:
    """Test TTSService initialization."""

    def test_init_with_settings(self) -> None:
        """Test initialization with settings object."""
        settings = voice_settings(TTS_MODEL="tts-1-hd", TTS_VOICE="nova", TTS_SPEED=1.5)

        service = TTSService(settings)

        assert service.provider_type == TTSProvider.OPENAI
        assert service.model == "tts-1-hd"
        assert service.voice == "nova"

    def test_init_with_explicit_provider(self) -> None:
        """Test initialization with explicit provider overrides settings."""
        settings = MagicMock()
        settings.TTS_PROVIDER = "openai"

        service = TTSService(settings, provider=TTSProvider.OPENAI)

        assert service.provider_type == TTSProvider.OPENAI

    def test_init_with_explicit_model(self) -> None:
        """Test initialization with explicit model overrides settings."""
        settings = MagicMock()
        settings.TTS_MODEL = "tts-1"

        service = TTSService(settings, model="tts-1-hd")

        assert service.model == "tts-1-hd"

    def test_init_with_explicit_voice(self) -> None:
        """Test initialization with explicit voice overrides settings."""
        settings = MagicMock()
        settings.TTS_VOICE = "alloy"

        service = TTSService(settings, voice="nova")

        assert service.voice == "nova"

    def test_init_without_settings(self) -> None:
        """Test initialization without settings uses defaults."""
        service = TTSService()

        assert service.provider_type == TTSProvider.OPENAI
        assert service.model == DEFAULT_TTS_MODEL
        assert service.voice == "alloy"


class TestTTSServiceProperties:
    """Test TTSService properties."""

    def test_config_property(self) -> None:
        """Test config property returns TTSConfig."""
        service = TTSService()

        config = service.config

        assert config.provider == TTSProvider.OPENAI

    def test_provider_type_property(self) -> None:
        """Test provider_type property."""
        service = TTSService(provider=TTSProvider.OPENAI)

        assert service.provider_type == TTSProvider.OPENAI

    def test_model_property_returns_default(self) -> None:
        """Test model property returns provider default when not set."""
        service = TTSService()

        assert service.model == DEFAULT_TTS_MODEL

    def test_model_property_returns_explicit(self) -> None:
        """Test model property returns explicit model when set."""
        service = TTSService(model="tts-1-hd")

        assert service.model == "tts-1-hd"

    def test_voice_property_returns_default(self) -> None:
        """Test voice property returns provider default when not set."""
        service = TTSService()

        assert service.voice == "alloy"

    def test_voice_property_returns_explicit(self) -> None:
        """Test voice property returns explicit voice when set."""
        service = TTSService(voice="nova")

        assert service.voice == "nova"


class TestTTSServiceProviderManagement:
    """Test TTSService provider management."""

    def test_provider_lazy_loaded(self) -> None:
        """Test provider is not created until needed."""
        service = TTSService()

        assert service._provider_instance is None

    def test_reset_provider_clears_instance(self) -> None:
        """Test reset_provider clears the cached provider."""
        service = TTSService()
        # Force provider creation
        service._provider_instance = MagicMock()

        service.reset_provider()

        assert service._provider_instance is None


class TestTTSServiceValidation:
    """Test TTSService validation methods."""

    async def test_validate_with_valid_config(self) -> None:
        """Test validate returns empty list for valid config."""
        settings = voice_settings(OPENAI_API_KEY="sk-test-key")

        service = TTSService(settings)
        errors = await service.validate()

        assert len(errors) == 0

    async def test_validate_with_missing_api_key(self) -> None:
        """Test validate returns errors for missing API key."""
        settings = MagicMock(spec=[])

        service = TTSService(settings)
        errors = await service.validate()

        assert len(errors) == 1
        assert "OPENAI_API_KEY" in errors[0]

    async def test_is_available_true_when_valid(self) -> None:
        """Test is_available returns True when validation passes."""
        settings = voice_settings(OPENAI_API_KEY="sk-test-key")

        service = TTSService(settings)

        assert await service.is_available() is True

    async def test_is_available_false_when_invalid(self) -> None:
        """Test is_available returns False when validation fails."""
        settings = MagicMock(spec=[])

        service = TTSService(settings)

        assert await service.is_available() is False


class TestTTSServiceStatus:
    """Test TTSService.get_status() method."""

    async def test_get_status_returns_dict(self) -> None:
        """Test get_status returns status dictionary."""
        settings = voice_settings(OPENAI_API_KEY="sk-test-key")

        service = TTSService(settings)
        status = await service.get_status()

        assert isinstance(status, dict)
        assert status["provider"] == "openai"
        assert status["model"] == DEFAULT_TTS_MODEL
        assert status["voice"] == "alloy"
        assert status["speed"] == 1.0
        assert status["initialized"] is False
        assert status["available"] is True

    async def test_get_status_shows_not_available(self) -> None:
        """Test get_status shows not available when invalid."""
        settings = MagicMock(spec=[])

        service = TTSService(settings)
        status = await service.get_status()

        assert status["available"] is False
        assert status["errors"] is not None

    async def test_get_status_shows_initialized(self) -> None:
        """Test get_status shows initialized when provider created."""
        settings = voice_settings(OPENAI_API_KEY="sk-test-key")

        service = TTSService(settings)
        # Force provider creation
        service._provider_instance = MagicMock()

        status = await service.get_status()

        assert status["initialized"] is True


class TestStreamingRecordsUsage:
    """A streamed synthesis is recorded like a whole one, against the
    speaker, once the last chunk has gone."""

    async def test_usage_is_recorded_after_the_stream(self, monkeypatch) -> None:  # noqa: ANN001
        from unittest.mock import AsyncMock, MagicMock

        from app.services.ai.domains.voice.models import SpeechRequest
        from app.services.ai.domains.voice.tts.service import TTSService

        async def _chunks(request):  # noqa: ANN001, ANN202
            yield b"ab"
            yield b"cde"

        provider = MagicMock()
        provider.synthesize_stream = _chunks
        service = TTSService(
            voice_settings(TTS_MODEL="gpt-4o-mini-tts", OPENAI_API_KEY="k")
        )
        monkeypatch.setattr(service, "_get_provider", AsyncMock(return_value=provider))
        record = AsyncMock()
        monkeypatch.setattr(service, "_record_usage", record)

        got = [
            c
            async for c in service.synthesize_stream(
                SpeechRequest(text="Hello"), user_id="0"
            )
        ]

        assert got == [b"ab", b"cde"]
        kwargs = record.call_args.kwargs
        assert kwargs["user_id"] == "0"
        assert kwargs["input_characters"] == 5
        assert kwargs["success"] is True


class TestTheConfiguredVoiceIsUsed:
    """TTS_SPEED was read into the config and never reached the provider:
    every request carried SpeechRequest's own default of 1.0.
    What a request leaves unset comes from the settings; what it sets wins."""

    def _service(self, monkeypatch, speed: float, instructions: str | None):  # noqa: ANN001, ANN202
        from unittest.mock import MagicMock

        from app.services.ai.domains.voice.tts.service import TTSService

        seen: list = []

        async def _chunks(request):  # noqa: ANN001, ANN202
            seen.append(request)
            yield b"x"

        provider = MagicMock()
        provider.synthesize_stream = _chunks
        settings = voice_settings(
            TTS_MODEL="gpt-4o-mini-tts",  # the streamed speech endpoint
            TTS_SPEED=speed,
            TTS_INSTRUCTIONS=instructions,
            OPENAI_API_KEY="k",
        )
        service = TTSService(settings)
        monkeypatch.setattr(service, "_get_provider", AsyncMock(return_value=provider))
        monkeypatch.setattr(service, "_record_usage", AsyncMock())
        return service, seen

    async def test_speed_and_instructions_come_from_the_settings(
        self, monkeypatch
    ) -> None:  # noqa: ANN001
        from app.services.ai.domains.voice.models import SpeechRequest

        service, seen = self._service(monkeypatch, 1.4, "Warm and brisk.")
        [c async for c in service.synthesize_stream(SpeechRequest(text="Hi"))]
        assert seen[0].speed == 1.4
        assert seen[0].instructions == "Warm and brisk."

    async def test_a_request_that_sets_them_wins(self, monkeypatch) -> None:  # noqa: ANN001
        from app.services.ai.domains.voice.models import SpeechRequest

        service, seen = self._service(monkeypatch, 1.4, "Warm and brisk.")
        request = SpeechRequest(text="Hi", speed=0.9, instructions="Whisper.")
        [c async for c in service.synthesize_stream(request)]
        assert (seen[0].speed, seen[0].instructions) == (0.9, "Whisper.")

    async def test_a_stream_is_measured_in_the_format_it_was_asked_for(
        self, monkeypatch
    ) -> None:  # noqa: ANN001
        """A call asks OpenAI for WAV: measured as its MP3, each sentence was
        kept with no length, and cost nothing."""
        from app.services.ai.domains.voice.models import AudioFormat, SpeechRequest
        from app.services.ai.domains.voice.tts import realtime

        service, _ = self._service(monkeypatch, 1.0, None)

        async def _second(request):  # noqa: ANN001, ANN202
            yield realtime.wav(bytes(2 * realtime.RATE))

        (await service._get_provider()).synthesize_stream = _second
        request = SpeechRequest(text="Hi", format=AudioFormat.WAV)
        [c async for c in service.synthesize_stream(request)]
        recorded = service._record_usage.await_args.kwargs
        assert recorded["output_duration_seconds"] == 1.0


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


class TestStreamingMeasuresTheSpeech:
    """A streamed reply is billed like a whole one: by the second of speech
    for gpt-4o-mini-tts, measured from what was streamed."""

    async def test_the_streamed_audio_is_measured(self, monkeypatch) -> None:  # noqa: ANN001
        from app.services.ai.domains.voice.models import SpeechRequest

        frame = b"\xff\xf3\xc4\xc4" + b"\x00" * 380  # 0.024s of MP3

        async def _chunks(request):  # noqa: ANN001, ANN202
            yield frame * 20
            yield frame * 30

        provider = MagicMock()
        provider.synthesize_stream = _chunks
        service = TTSService(voice_settings(TTS_MODEL="gpt-4o-mini-tts"))
        monkeypatch.setattr(service, "_get_provider", AsyncMock(return_value=provider))
        record = AsyncMock()
        monkeypatch.setattr(service, "_record_usage", record)

        [c async for c in service.synthesize_stream(SpeechRequest(text="Hello"))]

        assert record.call_args.kwargs["output_duration_seconds"] == pytest.approx(1.2)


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

    def _service(self, monkeypatch, said: list, **settings):  # noqa: ANN001, ANN003, ANN202
        from app.services.ai.domains.voice.models import (
            AudioFormat,
            SpeechResult,
        )

        async def _synthesize(request):  # noqa: ANN001, ANN202
            said.append(request)
            return SpeechResult(
                audio=f"audio {len(said)}".encode(),
                format=AudioFormat.MP3,
                provider=TTSProvider.OPENAI,
            )

        provider = MagicMock()
        provider.synthesize = _synthesize
        service = TTSService(voice_settings(OPENAI_API_KEY="k", **settings))
        monkeypatch.setattr(service, "_get_provider", AsyncMock(return_value=provider))
        monkeypatch.setattr(service, "_record_usage", AsyncMock())
        return service

    async def test_a_second_play_is_not_said_again(self, monkeypatch) -> None:  # noqa: ANN001
        from app.services.ai.domains.voice.models import SpeechRequest

        said: list = []
        service = self._service(monkeypatch, said, TTS_INSTRUCTIONS="Warm.")
        line = SpeechRequest(text="Hi", voice="nova")

        first = await service.synthesize(line, keep=True)
        again = await service.synthesize(line, keep=True)

        assert len(said) == 1 and again.audio == first.audio

    async def test_what_decides_its_sound_is_said_apart(self, monkeypatch) -> None:  # noqa: ANN001
        from app.services.ai.domains.voice.models import SpeechRequest

        said: list = []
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

    async def test_a_reply_is_never_kept(self, monkeypatch) -> None:  # noqa: ANN001
        from app.services.ai.domains.voice.models import SpeechRequest
        from app.services.ai.domains.voice.tts import service as tts

        said: list = []
        service = self._service(monkeypatch, said)
        line = SpeechRequest(text="Hi", voice="nova")

        await service.synthesize(line)
        await service.synthesize(line)

        assert len(said) == 2 and not tts.KEPT

    async def test_a_voice_forgotten_is_said_again(self, monkeypatch) -> None:  # noqa: ANN001
        """A clip renamed or reworded speaks differently under the same id."""
        from app.services.ai.domains.voice.models import SpeechRequest
        from app.services.ai.domains.voice.tts import service as tts

        said: list = []
        service = self._service(monkeypatch, said)
        nova, alloy = (SpeechRequest(text="Hi", voice=v) for v in ("nova", "alloy"))
        await service.synthesize(nova, keep=True)
        await service.synthesize(alloy, keep=True)

        tts.forget("nova")
        await service.synthesize(nova, keep=True)
        await service.synthesize(alloy, keep=True)

        assert [r.voice for r in said] == ["nova", "alloy", "nova"]
