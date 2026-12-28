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
    SpeechTokens,
    TTSProvider,
)
from app.services.ai.domains.voice.tts import TTSService, length, realtime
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


async def test_without_settings_it_is_openais() -> None:
    service = TTSService()

    assert (service.provider_type, service.model, service.voice) == (
        TTSProvider.OPENAI,
        DEFAULT_TTS_MODEL,
        "alloy",
    )
    assert service.config.provider == TTSProvider.OPENAI
    # Nothing to check it by: it is tried, and fails if it cannot.
    assert (await service.is_available(), await service.validate()) == (True, [])


async def test_it_speaks_with_the_key_in_force(monkeypatch: pytest.MonkeyPatch) -> None:
    """The provider is made once, and again when a key saved while the app
    runs changes it. One told its key never reads the settings'."""
    keys: list[str | None] = []

    def made(*, api_key: str | None, **_: Any) -> Any:
        keys.append(api_key)
        return _provider()

    monkeypatch.setattr(tts, "get_tts_provider", made)
    monkeypatch.setattr(TTSService, "_record_usage", AsyncMock())
    settings = voice_settings(OPENAI_API_KEY="first")
    service = TTSService(settings)

    for key in ("first", "first", "second"):
        settings.OPENAI_API_KEY = key
        await service.synthesize(SpeechRequest(text="Hi"))
    await TTSService(settings, api_key="told").synthesize(SpeechRequest(text="Hi"))
    await TTSService().synthesize(SpeechRequest(text="Hi"))

    assert keys == ["first", "second", "told", None]


def test_a_server_named_is_reached_where_the_settings_say() -> None:
    settings = voice_settings(SPEECH_BASE_URL="http://127.0.0.1:8880/v1")

    service = TTSService(settings, provider=TTSProvider.LOCAL_SERVER)

    assert service.config.server_url == "http://127.0.0.1:8880/v1"


def _provider(said: list[SpeechRequest] | None = None, **result: Any) -> Any:
    """OpenAI stood in for: each line noted in ``said``, and answered with
    audio of its own (``result`` over that)."""
    said = [] if said is None else said

    async def synthesize(request: SpeechRequest) -> SpeechResult:
        said.append(request)
        given = {
            "audio": f"audio {len(said)}".encode(),
            "format": AudioFormat.MP3,
            "provider": TTSProvider.OPENAI,
        }
        return SpeechResult.model_validate(given | result)

    return SimpleNamespace(provider_type=TTSProvider.OPENAI, synthesize=synthesize)


def _voiced(
    monkeypatch: pytest.MonkeyPatch, provider: Any, **settings: Any
) -> TTSService:
    """The service speaking through ``provider``, its usage recorded on
    ``_record_usage``."""
    service = TTSService(voice_settings(OPENAI_API_KEY="k", **settings))
    monkeypatch.setattr(service, "_get_provider", AsyncMock(return_value=provider))
    monkeypatch.setattr(service, "_record_usage", AsyncMock())
    return service


def _takes_two_seconds(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = iter([10.0, 12.0])
    monkeypatch.setattr(tts, "time", SimpleNamespace(perf_counter=clock.__next__))


async def test_a_whole_line_is_recorded_with_what_it_is_billed_by(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    billed = SpeechTokens(output_audio_tokens=40)
    provider = _provider(duration_seconds=1.5, tokens=billed)
    service: Any = _voiced(monkeypatch, provider)
    _takes_two_seconds(monkeypatch)

    await service.synthesize(SpeechRequest(text="Hello"), user_id="7")

    assert service._record_usage.await_args.kwargs == {
        "input_characters": 5,
        "output_duration_seconds": 1.5,
        "tokens": billed,
        "latency_ms": 2000,
        "user_id": "7",
        "success": True,
        "error_message": None,
    }


async def test_a_line_that_failed_is_recorded_and_still_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = _provider()
    provider.synthesize = AsyncMock(side_effect=RuntimeError("no voice"))
    service: Any = _voiced(monkeypatch, provider)

    with pytest.raises(RuntimeError, match="no voice"):
        await service.synthesize(SpeechRequest(text="Hello"))

    recorded = service._record_usage.await_args.kwargs
    assert (recorded["success"], recorded["error_message"]) == (False, "no voice")
    assert (recorded["output_duration_seconds"], recorded["tokens"]) == (None, None)


# An MP3's header, how many bytes the frame it opens is, and how long, all by
# the format's own tables: MPEG-1 has 1152 samples a frame, the others 576.
FRAMES = [
    ("fffb9000", 417, 1152 / 44_100),  # MPEG-1, 128 kbps
    ("fffb9200", 418, 1152 / 44_100),  # the same, padded by a byte
    ("fffbe400", 960, 1152 / 48_000),  # 320 kbps
    ("fffb1800", 144, 1152 / 32_000),  # 32 kbps
    ("fff38400", 192, 576 / 24_000),  # MPEG-2, 64 kbps
    ("fff38800", 288, 576 / 16_000),  # the same
    ("ffe31800", 72, 576 / 8_000),  # MPEG-2.5, 8 kbps
]


# In kbps, in the order a header counts them: MPEG-1's, and the others'.
BITRATES = (32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
LOW_BITRATES = (8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)


def _frame(header: str, size: int) -> bytes:
    return bytes.fromhex(header).ljust(size, b"\0")


class TestLength:
    """What a model billed by the second of speech is priced by."""

    @pytest.mark.parametrize(("header", "size", "lasts"), FRAMES)
    def test_an_mp3_is_as_long_as_its_frames(
        self, header: str, size: int, lasts: float
    ) -> None:
        """Up to the first thing that is not one, past an ID3 tag."""
        tag = b"ID3\x04\0\0\0\0\x01\x02" + b"\0" * 130

        mp3 = tag + _frame(header, size) * 3 + b"TAG" + _frame(header, size)

        assert length.seconds(mp3, AudioFormat.MP3) == pytest.approx(3 * lasts)

    @pytest.mark.parametrize(
        ("version", "rate", "samples", "bitrates"),
        [
            ("fffb", 44_100, 1152, BITRATES),
            ("fff3", 22_050, 576, LOW_BITRATES),
        ],
    )
    def test_frames_of_every_bitrate_add_up(
        self, version: str, rate: int, samples: int, bitrates: tuple[int, ...]
    ) -> None:
        mixed = b"".join(
            _frame(f"{version}{at:x}000", samples // 8 * kbps * 1000 // rate)
            for at, kbps in enumerate(bitrates, start=1)
        )

        assert length.seconds(mixed, AudioFormat.MP3) == pytest.approx(
            14 * samples / rate
        )

    @pytest.mark.parametrize(
        ("audio", "format"),
        [
            (b"", AudioFormat.MP3),
            (b"ID3", AudioFormat.MP3),
            (_frame("fffb0000", 417), AudioFormat.MP3),  # no bitrate said
            (_frame("fffbf000", 417), AudioFormat.MP3),  # not a bitrate
            (_frame("fffb9c00", 417), AudioFormat.MP3),  # not a sample rate
            (_frame("ffeb9000", 417), AudioFormat.MP3),  # not a version
            (_frame("fffd9000", 417), AudioFormat.MP3),  # Layer II
            (b"RIFF", AudioFormat.WAV),
            (_frame("fffb9000", 417), AudioFormat.OGG),
        ],
    )
    def test_what_cannot_be_read_has_no_length(
        self, audio: bytes, format: AudioFormat
    ) -> None:
        assert length.seconds(audio, format) is None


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
        _takes_two_seconds(monkeypatch)

        _, got, recorded = await self._streamed(
            monkeypatch, SpeechRequest(text="Hello"), b"ab", b"cde"
        )

        assert got == [b"ab", b"cde"]
        assert recorded["user_id"] == "0"
        assert (recorded["input_characters"], recorded["latency_ms"]) == (5, 2000)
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
            *[(AnsweredError(status), "busy") for status in (500, 502, 503, 504)],
            (AnsweredError(429), "quota"),
            (AnsweredError(401), "key"),
            (AnsweredError(403), "key"),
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
        return _voiced(monkeypatch, _provider(said), **settings)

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

    async def test_past_the_most_kept_the_longest_unplayed_is_dropped(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(tts, "KEPT_MAX", 2)
        said: list[SpeechRequest] = []
        service = self._service(monkeypatch, said)

        for text in ("one", "two", "one", "three", "one", "two"):
            await service.synthesize(SpeechRequest(text=text), keep=True)

        assert [request.text for request in said] == ["one", "two", "three", "two"]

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
