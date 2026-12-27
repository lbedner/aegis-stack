"""Tests for STT service."""

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from app.services.ai.domains.voice.models import STTProvider
from app.services.ai.domains.voice.stt import STTService
from tests._voice_settings import voice_settings

KEYED = voice_settings(OPENAI_API_KEY="settings-key")
KEYLESS = SimpleNamespace()


@pytest.mark.parametrize(
    ("told", "provider", "model"),
    [
        ({}, STTProvider.OPENAI_WHISPER, "settings-model"),
        # Another provider does not take the settings' model with it.
        (
            {"provider": STTProvider.GROQ_WHISPER},
            STTProvider.GROQ_WHISPER,
            "whisper-large-v3-turbo",
        ),
        ({"model": "explicit-model"}, STTProvider.OPENAI_WHISPER, "explicit-model"),
    ],
)
def test_what_it_is_told_wins_over_the_settings(
    told: dict[str, Any], provider: STTProvider, model: str
) -> None:
    service = STTService(voice_settings(STT_MODEL="settings-model"), **told)

    assert (service.provider_type, service.model) == (provider, model)


async def test_its_status_is_what_it_hears_with_and_whether_it_can() -> None:
    service = STTService(
        voice_settings(OPENAI_API_KEY="settings-key", STT_LANGUAGE="en")
    )
    status = {
        "provider": "openai_whisper",
        "model": "whisper-1",
        "language": "en",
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
    service = STTService(KEYLESS)
    status = await service.get_status()

    [missing] = await service.validate()
    assert "OPENAI_API_KEY" in missing
    assert (status["available"], status["errors"]) == (False, [missing])
    assert not await service.is_available()


async def test_without_settings_it_is_openais_and_finds_out_as_it_runs() -> None:
    service = STTService()

    assert (service.provider_type, service.model) == (
        STTProvider.OPENAI_WHISPER,
        "whisper-1",
    )
    assert service.config.provider == STTProvider.OPENAI_WHISPER
    assert await service.validate() == []
    assert await service.is_available()


@pytest.mark.parametrize(
    ("settings", "given", "used"),
    [
        (KEYED, "explicit-key", "explicit-key"),
        (KEYED, None, "settings-key"),
        (None, None, None),
    ],
)
async def test_it_hears_on_the_key_given_else_the_settings(
    settings: Any, given: str | None, used: str | None
) -> None:
    provider: Any = await STTService(settings, api_key=given)._get_provider()

    assert provider.api_key == used
