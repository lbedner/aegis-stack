"""Tests for STT configuration."""

from types import SimpleNamespace

import pytest

from app.services.ai.domains.voice.models import STTProvider
from app.services.ai.domains.voice.stt import STTConfig, get_stt_config
from tests._voice_settings import voice_settings


def test_with_nothing_set_openai_hears_any_language() -> None:
    for config in (STTConfig(), STTConfig.from_settings(object())):
        assert (config.provider, config.model, config.language) == (
            STTProvider.OPENAI_WHISPER,
            None,
            None,
        )


@pytest.mark.parametrize(
    ("named", "provider"),
    [
        ("openai_whisper", STTProvider.OPENAI_WHISPER),
        ("groq_whisper", STTProvider.GROQ_WHISPER),
        ("hearing_server", STTProvider.HEARING_SERVER),
        ("invalid_provider", STTProvider.OPENAI_WHISPER),
    ],
)
def test_the_settings_name_what_hears_openai_where_they_name_none_there_is(
    named: str, provider: STTProvider
) -> None:
    config = get_stt_config(
        voice_settings(STT_PROVIDER=named, STT_MODEL="whisper-x", STT_LANGUAGE="en")
    )

    assert (config.provider, config.model, config.language) == (
        provider,
        "whisper-x",
        "en",
    )


@pytest.mark.parametrize(
    ("provider", "model", "used"),
    [
        (STTProvider.OPENAI_WHISPER, None, "whisper-1"),
        (STTProvider.GROQ_WHISPER, None, "whisper-large-v3-turbo"),
        (STTProvider.OPENAI_WHISPER, "custom-model", "custom-model"),
    ],
)
def test_it_hears_on_the_model_named_else_its_providers_own(
    provider: STTProvider, model: str | None, used: str
) -> None:
    assert STTConfig(provider=provider, model=model).get_model() == used


@pytest.mark.parametrize(
    ("provider", "setting"),
    [
        (STTProvider.OPENAI_WHISPER, "OPENAI_API_KEY"),
        (STTProvider.GROQ_WHISPER, "GROQ_API_KEY"),
    ],
)
async def test_a_cloud_provider_can_run_only_with_its_own_key(
    provider: STTProvider, setting: str
) -> None:
    config = STTConfig(provider=provider)
    keyed, keyless = SimpleNamespace(**{setting: "sk-test"}), SimpleNamespace()

    assert await config.get_api_key(keyed) == "sk-test"
    assert await config.validation_errors(keyed) == []
    assert await config.is_available(keyed)
    assert await config.get_api_key(keyless) is None
    [missing] = await config.validation_errors(keyless)
    assert setting in missing
    assert not await config.is_available(keyless)


async def test_a_language_is_a_two_letter_code() -> None:
    keyed = SimpleNamespace(OPENAI_API_KEY="sk-test")
    spelt_out = STTConfig(language="english")

    assert await STTConfig(language="en").validation_errors(keyed) == []
    [wrong] = await spelt_out.validation_errors(keyed)
    assert "Invalid language code 'english'" in wrong
    # Beside a missing key, both are said.
    assert len(await spelt_out.validation_errors(SimpleNamespace())) == 2
