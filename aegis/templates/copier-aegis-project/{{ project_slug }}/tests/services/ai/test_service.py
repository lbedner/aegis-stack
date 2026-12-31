"""Tests for AI service core functionality."""

from unittest.mock import MagicMock
import uuid

import pytest

from app.core.config import settings
from app.services.ai.service import AIService, AIServiceError


def test_a_setting_saved_after_the_service_was_built_applies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The service is built at import and saved settings apply as the
    process boots, after it: its config reads them as they stand."""
    service = AIService(settings)
    monkeypatch.setattr(settings, "AI_TEMPERATURE", 0.2)
    monkeypatch.setattr(settings, "AI_MAX_TOKENS", 300)
    assert (service.config.temperature, service.config.max_tokens) == (0.2, 300)


async def test_the_status_is_how_the_service_is_set_up(
    mock_ai_settings: MagicMock,
) -> None:
    service = AIService(mock_ai_settings)

    assert await service.get_service_status() == {
        "enabled": True,
        "provider": "public",
        "model": "gpt-3.5-turbo",
        "agent_initialized": True,
        "configuration_valid": True,
    }


async def test_a_missing_sdk_is_all_that_is_wrong_with_a_keyless_provider(
    mock_ai_settings: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AIService(mock_ai_settings)
    monkeypatch.setattr(service, "_validate_provider_dependencies", lambda: ["no SDK"])

    assert await service.validate_service() == ["no SDK"]


async def test_a_provider_without_its_key_is_not_valid(
    mock_ai_settings: MagicMock,
) -> None:
    mock_ai_settings.AI_PROVIDER = "openai"
    service = AIService(mock_ai_settings)

    status = await service.get_service_status()

    assert (status["provider"], status["configuration_valid"]) == ("openai", False)
    assert "OPENAI_API_KEY" in " ".join(await service.validate_service())


async def test_someone_new_has_no_conversations() -> None:
    service = AIService(settings)

    assert await service.get_conversation("nonexistent-id") is None
    # One of its own: the database may hold those of earlier runs.
    assert await service.list_conversations(f"test-user-{uuid.uuid4()}") == []


async def test_turned_off_it_answers_nobody(mock_ai_settings: MagicMock) -> None:
    mock_ai_settings.AI_ENABLED = False
    service = AIService(mock_ai_settings)

    with pytest.raises(AIServiceError, match="disabled"):
        await service.chat("test message")
    with pytest.raises(AIServiceError, match="disabled"):
        async for _ in service.stream_chat("test message"):
            pass


@pytest.mark.parametrize(
    ("name", "value"), [("AI_TEMPERATURE", "5"), ("AI_MAX_TOKENS", "0")]
)
def test_a_value_the_config_would_refuse_is_refused_when_saved(
    name: str, value: str
) -> None:
    """``config`` reads settings on every call, so an out-of-range value
    saved in the Overseer would break each one; it is refused at the save."""
    from app.core import saved_settings, secrets

    with pytest.raises(secrets.SecretRejectedError):
        saved_settings.coerce(name, value)


class TestProviderErrorFor:
    """pydantic-ai's "Model token limit (N) exceeded" becomes its own error,
    whose text is the advice, so the CLI, the API and Overseer all say it."""

    @pytest.mark.parametrize(
        ("limit", "expected"), [("4906", 4906), ("provider default", None)]
    )
    def test_a_budget_spent_before_any_answer_is_its_own_error(
        self, limit: str, expected: int | None
    ) -> None:
        from app.services.ai.service.base import (
            TokenLimitExhaustedError,
            provider_error_for,
        )

        error = provider_error_for(
            Exception(
                f"Model token limit ({limit}) exceeded before any response was "
                "generated. Increase the `max_tokens` model setting."
            ),
            "AI provider streaming error",
        )

        assert isinstance(error, TokenLimitExhaustedError)
        assert error.limit == expected
        assert "Max Tokens" in str(error)

    @pytest.mark.parametrize(
        ("provider", "setting"),
        [
            ("anthropic", "AI_EFFORT"),
            ("llamacpp", "LLAMACPP_THINKING_TOKENS"),
            ("splash", "SPLASH_THINKING_TOKENS"),
        ],
    )
    def test_provider_with_thinking_setting_names_it(
        self, provider: str, setting: str
    ) -> None:
        from app.services.ai.service.base import (
            TokenLimitExhaustedError,
            provider_error_for,
        )

        error = provider_error_for(
            Exception(
                "Model token limit (4906) exceeded before any response was generated."
            ),
            "AI provider streaming error",
            provider=provider,
        )

        assert isinstance(error, TokenLimitExhaustedError)
        assert f"Raise Max Tokens or lower {setting} and try again." in str(error)

    @pytest.mark.parametrize("provider", ["ollama", "openai", None])
    def test_provider_without_thinking_setting_says_only_max_tokens(
        self, provider: str | None
    ) -> None:
        from app.services.ai.service.base import (
            TokenLimitExhaustedError,
            provider_error_for,
        )

        error = provider_error_for(
            Exception(
                "Model token limit (4906) exceeded before any response was generated."
            ),
            "AI provider streaming error",
            provider=provider,
        )

        assert isinstance(error, TokenLimitExhaustedError)
        assert "Raise Max Tokens and try again." in str(error)
        assert "lower" not in str(error)

    @pytest.mark.parametrize(
        "text",
        [
            "bad tool call",
            "Model token limit (4906) exceeded while generating a tool call",
        ],
    )
    def test_any_other_failure_stays_a_provider_error(self, text: str) -> None:
        from app.services.ai.service.base import ProviderError, provider_error_for

        error = provider_error_for(Exception(text), "streaming error")

        assert type(error) is ProviderError
