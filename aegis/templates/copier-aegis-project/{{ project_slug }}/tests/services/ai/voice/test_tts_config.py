"""Tests for TTS configuration."""

from types import SimpleNamespace

import pytest

from app.services.ai.domains.voice.models import TTSProvider
from app.services.ai.domains.voice.tts import TTSConfig
from tests._voice_settings import voice_settings


def test_with_nothing_set_openai_speaks_at_its_own_pace() -> None:
    for config in (TTSConfig(), TTSConfig.from_settings(object())):
        assert (config.provider, config.model, config.voice, config.speed) == (
            TTSProvider.OPENAI,
            None,
            None,
            1.0,
        )


@pytest.mark.parametrize(
    ("named", "provider"),
    [
        ("openai", TTSProvider.OPENAI),
        ("gemini", TTSProvider.GEMINI),
        ("local_server", TTSProvider.LOCAL_SERVER),
        ("mlx_audio", TTSProvider.MLX_AUDIO),
        ("invalid_provider", TTSProvider.OPENAI),
    ],
)
def test_the_settings_name_what_speaks_openai_where_they_name_none_there_is(
    named: str, provider: TTSProvider
) -> None:
    config = TTSConfig.from_settings(
        voice_settings(
            TTS_PROVIDER=named, TTS_MODEL="tts-1-hd", TTS_VOICE="nova", TTS_SPEED=1.5
        )
    )

    assert (config.provider, config.model, config.voice, config.speed) == (
        provider,
        "tts-1-hd",
        "nova",
        1.5,
    )


@pytest.mark.parametrize(
    ("given", "model", "voice"),
    [
        # OpenAI's replacement for its retiring speech models.
        ({}, "gpt-realtime-2.1-mini", "alloy"),
        ({"provider": TTSProvider.GEMINI}, "gemini-3.8-flash-tts", "Kore"),
        ({"model": "tts-1-hd"}, "tts-1-hd", "alloy"),
        # Its own model does not speak nova.
        ({"voice": "nova"}, "gpt-4o-mini-tts", "nova"),
        ({"model": "tts-1-hd", "voice": "nova"}, "tts-1-hd", "nova"),
    ],
)
def test_it_speaks_on_the_model_and_voice_named_else_its_providers_own(
    given: dict[str, str], model: str, voice: str
) -> None:
    config = TTSConfig.model_validate(given)

    assert (config.get_model(), config.get_voice()) == (model, voice)


@pytest.mark.parametrize(
    ("provider", "setting"),
    [
        (TTSProvider.OPENAI, "OPENAI_API_KEY"),
        (TTSProvider.GEMINI, "GOOGLE_API_KEY"),
    ],
)
async def test_a_cloud_provider_can_run_only_with_its_own_key(
    provider: TTSProvider, setting: str
) -> None:
    config = TTSConfig(provider=provider)
    keyed, keyless = SimpleNamespace(**{setting: "sk-test"}), SimpleNamespace()

    assert await config.get_api_key(keyed) == "sk-test"
    assert await config.validation_errors(keyed) == []
    assert await config.is_available(keyed)
    assert await config.get_api_key(keyless) is None
    [missing] = await config.validation_errors(keyless)
    assert setting in missing
    assert not await config.is_available(keyless)
