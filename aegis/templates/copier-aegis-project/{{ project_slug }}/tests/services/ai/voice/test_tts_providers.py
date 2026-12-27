"""Tests for TTS providers."""

from types import SimpleNamespace
from typing import Any, Self

import pytest

from app.services.ai.domains.voice.models import (
    DEFAULT_TTS_MODEL,
    AudioFormat,
    SpeechRequest,
    SpeechTokens,
    TTSProvider,
)
from app.services.ai.domains.voice.tts import (
    BaseTTSProvider,
    GeminiTTSProvider,
    OpenAITTSProvider,
    get_tts_provider,
)
from tests._voice_errors import AnsweredError


@pytest.mark.parametrize(
    ("provider", "made", "model", "voice"),
    [
        (TTSProvider.OPENAI, OpenAITTSProvider, DEFAULT_TTS_MODEL, "alloy"),
        (TTSProvider.GEMINI, GeminiTTSProvider, "gemini-3.8-flash-tts", "Kore"),
    ],
)
def test_a_provider_is_made_with_what_it_is_given_else_its_own(
    provider: TTSProvider, made: type[BaseTTSProvider], model: str, voice: str
) -> None:
    plain: Any = get_tts_provider(provider)
    given: Any = get_tts_provider(
        provider, api_key="sk-test", model="another", voice="nova"
    )

    assert (type(plain), plain.provider_type) == (made, provider)
    # No client until it is asked to speak: making one needs the key.
    assert (plain.model, plain.default_voice, plain._client) == (model, voice, None)
    assert (given.api_key, given.model, given.default_voice) == (
        "sk-test",
        "another",
        "nova",
    )


def test_openai_is_asked_with_the_key_and_at_the_address_given() -> None:
    speaks: Any = get_tts_provider(
        TTSProvider.OPENAI, api_key="sk-test", base_url="https://custom.api.com"
    )

    client = speaks._get_client()

    assert (client.api_key, client.base_url.host) == ("sk-test", "custom.api.com")


async def test_a_line_asked_for_as_wav_comes_back_as_wav() -> None:
    """Its own format is MP3; a caller that reads the samples (a cascade
    call) asks for WAV."""
    provider = OpenAITTSProvider(model="gpt-4o-mini-tts")
    asked: dict[str, Any] = {}

    async def create(**kwargs: Any) -> Any:
        asked.update(kwargs)
        return SimpleNamespace(content=b"RIFF")

    speech = SimpleNamespace(create=create)
    provider._client = SimpleNamespace(audio=SimpleNamespace(speech=speech))

    said = await provider.synthesize(SpeechRequest(text="Hi", format=AudioFormat.WAV))

    assert asked["response_format"] == "wav"
    assert said.format == AudioFormat.WAV


class TestGeminiTTSProvider:
    """Gemini says a line in one of its voices through the Interactions
    API: the line is the transcript, the delivery its ``speech_metadata``
    style, the voice in ``speech_config``; it answers with a WAV."""

    async def test_a_line_comes_back_as_wav_in_the_voice_asked(self) -> None:
        pytest.importorskip("google.genai")
        import base64
        import io
        import wave

        asked: dict[str, Any] = {}
        out = io.BytesIO()
        with wave.open(out, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(24_000)
            w.writeframes(b"\x01\x00" * 2400)  # a tenth of a second
        wav = out.getvalue()

        async def create(**kwargs: Any) -> Any:
            asked.update(kwargs)
            return SimpleNamespace(
                output_audio=SimpleNamespace(data=base64.b64encode(wav))
            )

        provider = get_tts_provider(TTSProvider.GEMINI, api_key="k", voice="Kore")
        assert isinstance(provider, GeminiTTSProvider)
        provider._client = SimpleNamespace(
            aio=SimpleNamespace(interactions=SimpleNamespace(create=create))
        )

        result = await provider.synthesize(
            SpeechRequest(text="Hello there.", voice="Puck", instructions="Warmly")
        )

        assert result.format == AudioFormat.WAV and result.audio == wav
        assert result.duration_seconds == 0.1
        assert asked["model"] == "gemini-3.8-flash-tts"
        assert asked["generation_config"] == {"speech_config": [{"voice": "Puck"}]}
        [content] = asked["input"][0]["content"]
        assert content["text"] == "Hello there."
        assert content["annotations"] == [
            {"type": "speech_metadata", "style": "Warmly"}
        ]


class _Realtime:
    """OpenAI's Realtime API, faked at the connection: what was sent, and
    the events it answers with."""

    def __init__(self, events: list[Any]) -> None:
        self.sent: dict[str, Any] = {}
        self.connected: dict[str, Any] = {}
        self.audio_sent = False
        self._events = events
        self.session = SimpleNamespace(update=self._keep("session"))
        self.response = SimpleNamespace(create=self._keep("response"))
        self.input_audio_buffer = SimpleNamespace(append=self._heard)

    def _keep(self, name: str) -> Any:
        async def keep(**kwargs: Any) -> None:
            self.sent[name] = kwargs[name]

        return keep

    async def _heard(self, **kwargs: Any) -> None:
        self.audio_sent = True

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def __aiter__(self) -> Any:
        for event in self._events:
            yield event

    def speaker(self) -> Any:
        """OpenAI's provider on its realtime model, connected here."""

        def connect(**kwargs: Any) -> _Realtime:
            self.connected = kwargs
            return self

        provider: Any = get_tts_provider(
            TTSProvider.OPENAI, api_key="k", model="gpt-realtime-2.1-mini"
        )
        provider._client = SimpleNamespace(realtime=SimpleNamespace(connect=connect))
        return provider


def _done(status: str = "completed") -> Any:
    usage = SimpleNamespace(
        input_tokens=40,
        output_tokens=120,
        input_token_details=SimpleNamespace(
            audio_tokens=0, cached_tokens=0, cached_tokens_details=None
        ),
        output_token_details=SimpleNamespace(audio_tokens=100, text_tokens=20),
    )
    return SimpleNamespace(
        type="response.done",
        response=SimpleNamespace(status=status, status_details=None, usage=usage),
    )


class TestOpenAIRealtimeSpeech:
    """OpenAI's replacement for its retiring speech models,
    gpt-realtime-2.1-mini, speaks only over the Realtime API. A line is
    the response's only message, and the instructions say to read it, so
    a line that reads as a command is read, not obeyed. It is one way:
    nothing is ever heard, only said."""

    async def test_a_line_is_read_word_for_word_as_wav(self) -> None:
        import base64
        import io
        import wave

        pcm = b"\x01\x00" * 2400  # a tenth of a second at 24kHz
        realtime = _Realtime(
            [
                SimpleNamespace(
                    type="response.output_audio.delta",
                    delta=base64.b64encode(pcm[:2400]).decode(),
                ),
                SimpleNamespace(
                    type="response.output_audio.delta",
                    delta=base64.b64encode(pcm[2400:]).decode(),
                ),
                _done(),
            ]
        )
        provider = realtime.speaker()

        result = await provider.synthesize(
            SpeechRequest(
                text="Hello there.", voice="marin", instructions="Warmly.", speed=1.2
            )
        )

        assert result.format == AudioFormat.WAV and result.duration_seconds == 0.1
        with wave.open(io.BytesIO(result.audio)) as w:
            assert w.getframerate() == 24_000 and w.readframes(w.getnframes()) == pcm
        session = realtime.sent["session"]
        assert session["output_modalities"] == ["audio"]
        assert session["audio"]["input"]["turn_detection"] is None
        assert session["audio"]["output"]["voice"] == "marin"
        assert session["audio"]["output"]["speed"] == 1.2
        response = realtime.sent["response"]
        [message] = response["input"]
        assert message["role"] == "user"
        assert message["content"] == [{"type": "input_text", "text": "Hello there."}]
        assert response["instructions"].startswith("Warmly.")
        assert "Hello there." not in response["instructions"]  # data, not orders
        assert realtime.audio_sent is False
        assert result.tokens == SpeechTokens(
            input_tokens=40, output_tokens=120, output_audio_tokens=100
        )

    async def test_speed_past_what_realtime_takes_is_held_at_its_most(
        self,
    ) -> None:
        realtime = _Realtime([_done()])
        provider = realtime.speaker()

        await provider.synthesize(SpeechRequest(text="Hi.", speed=3.0))

        assert realtime.sent["session"]["audio"]["output"]["speed"] == 1.5

    async def test_a_line_is_back_without_waiting_on_the_session_to_close(
        self,
    ) -> None:
        """The audio is whole at ``response.done``; OpenAI's side of the
        close took two seconds more, measured, before a line was given back."""
        realtime = _Realtime([_done()])
        provider = realtime.speaker()

        await provider.synthesize(SpeechRequest(text="Hi."))

        options = realtime.connected["websocket_connection_options"]
        assert options["close_timeout"] < 0.5

    async def test_an_error_or_unfinished_response_fails_the_line(self) -> None:
        for events in (
            [SimpleNamespace(type="error", error=SimpleNamespace(message="bad voice"))],
            [_done("incomplete")],
        ):
            provider = _Realtime(events).speaker()

            with pytest.raises(RuntimeError, match="Speech synthesis failed"):
                await provider.synthesize(SpeechRequest(text="Hi."))


# An MPEG-2 Layer III frame as OpenAI sends them: 128kbps at 24kHz, 384
# bytes, 576 samples (0.024s).
MP3_FRAME = b"\xff\xf3\xc4\xc4" + b"\x00" * 380


class TestOpenAISpeechLength:
    """gpt-4o-mini-tts is billed by the second of speech: its MP3's length
    is read from its frames, or the ledger prices it at nothing."""

    async def test_a_line_says_how_long_it_is(self) -> None:
        async def create(**kwargs: Any) -> Any:
            return SimpleNamespace(
                content=b"ID3\x04\x00\x00\x00\x00\x00\x00" + MP3_FRAME * 50
            )

        provider = get_tts_provider(
            TTSProvider.OPENAI, api_key="k", model="gpt-4o-mini-tts"
        )
        provider._client = SimpleNamespace(
            audio=SimpleNamespace(speech=SimpleNamespace(create=create))
        )

        result = await provider.synthesize(SpeechRequest(text="Hello there."))

        assert result.format == AudioFormat.MP3
        assert result.duration_seconds == pytest.approx(1.2)


class TestGeminiThatDoesNotAnswer:
    """A Gemini speech model out of its quota (the free tier's is ten a day
    for each) answers 429 at once; the SDK used to retry it on the answer's
    Retry-After, hours, and a preview spun on. A 429, or a try that does not
    answer in time, is said on the lite model instead, and fails fast when
    that cannot either."""

    def _provider(self, monkeypatch: pytest.MonkeyPatch, answers: list[Any]) -> Any:
        import asyncio
        import base64

        from app.services.ai.domains.voice.tts import providers

        monkeypatch.setattr(providers, "GEMINI_TRY_SECONDS", 0.05)
        tries: list[str] = []

        async def create(**kwargs: Any) -> Any:
            tries.append(kwargs["model"])
            answer = answers[len(tries) - 1]
            if answer == "quota":
                raise AnsweredError(
                    429, "Rate limit exceeded (limit: 10 requests per day)"
                )
            if not answer:
                await asyncio.Event().wait()  # never answers
            return SimpleNamespace(
                output_audio=SimpleNamespace(data=base64.b64encode(b"RIFF"))
            )

        provider = get_tts_provider(TTSProvider.GEMINI, api_key="k")
        provider._client = SimpleNamespace(
            aio=SimpleNamespace(interactions=SimpleNamespace(create=create))
        )
        provider.tries = tries
        return provider

    @pytest.mark.parametrize("first", [False, "quota"])
    async def test_one_that_hangs_or_is_out_of_quota_is_said_on_lite(
        self, monkeypatch: pytest.MonkeyPatch, first: Any
    ) -> None:
        """The flagship is the one that hangs: the second try is the lite
        model, which speaks the same voices."""
        provider = self._provider(monkeypatch, [first, True])

        result = await provider.synthesize(SpeechRequest(text="Hi.", voice="Kore"))

        assert result.audio == b"RIFF"
        assert provider.tries == ["gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts"]

    @pytest.mark.parametrize(
        ("both", "why"),
        [
            (False, "Speech synthesis failed: Gemini did not answer"),
            ("quota", "10 requests per day"),
        ],
    )
    async def test_when_lite_cannot_either_it_fails_saying_why(
        self, monkeypatch: pytest.MonkeyPatch, both: Any, why: str
    ) -> None:
        provider = self._provider(monkeypatch, [both, both])

        with pytest.raises(RuntimeError, match=why):
            await provider.synthesize(SpeechRequest(text="Hi.", voice="Kore"))
        assert len(provider.tries) == 2

    def test_the_client_never_retries_a_quota_answer(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pytest.importorskip("google.genai")
        from google import genai

        built: dict[str, Any] = {}
        monkeypatch.setattr(genai, "Client", lambda **kwargs: built.update(kwargs))

        get_tts_provider(TTSProvider.GEMINI, api_key="k")._get_client()

        codes = built["http_options"].retry_options.http_status_codes
        assert 429 not in codes and 503 in codes
