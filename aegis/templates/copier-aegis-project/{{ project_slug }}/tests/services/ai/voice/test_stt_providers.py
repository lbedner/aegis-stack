"""Tests for STT providers."""

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services.ai.domains.voice.models import AudioInput, STTProvider
from app.services.ai.domains.voice.stt import (
    BaseSTTProvider,
    GroqWhisperProvider,
    OpenAIWhisperProvider,
    get_stt_provider,
)


@pytest.mark.parametrize(
    ("provider", "made", "model"),
    [
        (STTProvider.OPENAI_WHISPER, OpenAIWhisperProvider, "whisper-1"),
        (STTProvider.GROQ_WHISPER, GroqWhisperProvider, "whisper-large-v3-turbo"),
    ],
)
def test_a_provider_is_made_with_what_it_is_given_else_its_own(
    provider: STTProvider, made: type[BaseSTTProvider], model: str
) -> None:
    plain: Any = get_stt_provider(provider)
    given: Any = get_stt_provider(provider, api_key="sk-test", model="whisper-large")

    assert (type(plain), plain.provider_type) == (made, provider)
    # No client until it is asked to hear: making one needs the key.
    assert (plain.model, plain._client) == (model, None)
    assert (given.api_key, given.model) == ("sk-test", "whisper-large")


def test_openai_is_asked_with_the_key_and_at_the_address_given() -> None:
    heard = OpenAIWhisperProvider(api_key="sk-test", base_url="https://custom.com")

    client = heard._get_client()

    assert (client.api_key, client.base_url.host) == ("sk-test", "custom.com")


async def _sent(model: str, **audio: Any) -> dict[str, Any]:
    """What OpenAI is asked, to hear ``audio`` on ``model``."""
    provider = OpenAIWhisperProvider(model=model)
    reply = MagicMock(text="hi", segments=None, language=None, duration=None)
    provider._client = MagicMock()
    create = provider._client.audio.transcriptions.create = AsyncMock(
        return_value=reply
    )
    await provider.transcribe(AudioInput(content=b"x", **audio))
    return create.call_args.kwargs


@pytest.mark.parametrize(
    ("model", "answers_in"),
    [
        ("whisper-1", "verbose_json"),
        ("gpt-4o-mini-transcribe", "json"),
        ("gpt-4o-transcribe", "json"),
    ],
)
async def test_only_whisper_is_asked_for_verbose_json(
    model: str, answers_in: str
) -> None:
    """The gpt-4o transcription models accept ``json``/``text`` and reject
    every call otherwise."""
    assert (await _sent(model))["response_format"] == answers_in


async def test_a_hint_rides_as_the_prompt() -> None:
    """Names the model cannot guess go to it as the API's ``prompt``."""
    hinted = await _sent("gpt-4o-mini-transcribe", prompt="Illiana")

    assert hinted["prompt"] == "Illiana"
    assert "prompt" not in await _sent("gpt-4o-mini-transcribe")
