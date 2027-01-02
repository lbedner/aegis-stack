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


class TestContextLengthErrorFor:
    """Context overflow 400s from llama.cpp or OpenAI become a ProviderError
    with safe user_message text and optional prompt/context token counts."""

    def test_exceed_context_size_error_with_sizes(self) -> None:
        from app.services.ai.service.base import (
            ContextLengthExceededError,
            ProviderError,
            context_length_error_for,
        )

        error = context_length_error_for(
            Exception(
                "status_code: 400, model_name: secret-model, body: "
                "{'type': 'exceed_context_size_error', 'n_prompt_tokens': 33828, "
                "'n_ctx': 32768}"
            )
        )

        assert isinstance(error, ContextLengthExceededError)
        assert isinstance(error, ProviderError)
        assert (error.prompt_tokens, error.context_tokens) == (33828, 32768)
        assert "33,828" in error.user_message
        assert "32,768" in error.user_message
        assert "context" in error.user_message.lower()
        assert "larger" in error.user_message.lower()
        assert "new conversation" in error.user_message.lower()
        assert "secret-model" not in error.user_message
        assert "exceed_context_size_error" not in error.user_message
        assert "status_code" not in error.user_message

    def test_context_length_exceeded_with_sizes(self) -> None:
        from app.services.ai.service.base import (
            ContextLengthExceededError,
            context_length_error_for,
        )

        error = context_length_error_for(
            Exception(
                '{"error": {"code": "context_length_exceeded", '
                '"n_ctx": 16384, "n_prompt_tokens": 20000, '
                '"message": "secret-upstream-text"}}'
            )
        )

        assert isinstance(error, ContextLengthExceededError)
        assert (error.prompt_tokens, error.context_tokens) == (20000, 16384)
        assert "20,000" in error.user_message
        assert "16,384" in error.user_message
        assert "secret-upstream-text" not in error.user_message
        assert "context_length_exceeded" not in error.user_message

    @pytest.mark.parametrize(
        "marker", ["exceed_context_size_error", "context_length_exceeded"]
    )
    def test_recognises_either_name_without_sizes(self, marker: str) -> None:
        from app.services.ai.service.base import (
            ContextLengthExceededError,
            context_length_error_for,
        )

        error = context_length_error_for(
            Exception(
                f"status_code: 400, model_name: private-endpoint, "
                f"body: {{'code': '{marker}', 'message': 'https://internal.local/v1'}}"
            )
        )

        assert isinstance(error, ContextLengthExceededError)
        assert (error.prompt_tokens, error.context_tokens) == (None, None)
        assert "does not fit" in error.user_message.lower()
        assert "new conversation" in error.user_message.lower()
        assert "private-endpoint" not in error.user_message
        assert "internal.local" not in error.user_message
        assert marker not in error.user_message

    def test_only_one_size_omits_token_counts(self) -> None:
        from app.services.ai.service.base import (
            ContextLengthExceededError,
            context_length_error_for,
        )

        error = context_length_error_for(
            Exception(
                "{'type': 'exceed_context_size_error', 'n_prompt_tokens': 33828}"
            )
        )

        assert isinstance(error, ContextLengthExceededError)
        assert "33,828" not in error.user_message

    def test_unrelated_400_returns_none(self) -> None:
        from app.services.ai.service.base import context_length_error_for

        error = context_length_error_for(
            Exception(
                "status_code: 400, model_name: m, "
                "body: {'type': 'invalid_request_error', 'message': 'bad param'}"
            )
        )

        assert error is None


class TestStreamChatContextLength:
    """stream_chat turns context-overflow ModelHTTPError 400s into
    ContextLengthExceededError while keeping unrelated 400s as AIServiceError."""

    @staticmethod
    async def _run_failing_stream(
        mock_ai_settings: MagicMock,
        monkeypatch: pytest.MonkeyPatch,
        exc: Exception,
    ) -> None:
        from contextlib import asynccontextmanager

        from app.services.ai.domains.chat.agent_loader import default_agent_config
        from app.services.ai.models import AIProvider, Conversation
        from app.services.ai.service.turn import TurnSetup

        class _FailingAgent:
            @asynccontextmanager
            async def run_stream_events(self, *args: object, **kwargs: object):
                raise exc
                yield  # pragma: no cover

        service = AIService(mock_ai_settings)
        setup = TurnSetup(
            conversation=Conversation(id="c1", provider=AIProvider.PUBLIC, model="m"),
            agent_config=default_agent_config(),
            agent=_FailingAgent(),
            conversation_context="hello",
        )

        async def fake_assemble(*args: object, **kwargs: object) -> TurnSetup:
            return setup

        monkeypatch.setattr(service, "_assemble_turn", fake_assemble)
        async for _ in service.stream_chat("hello"):
            pass

    @pytest.mark.parametrize(
        ("body", "expected_tokens"),
        [
            (
                {
                    "type": "exceed_context_size_error",
                    "n_prompt_tokens": 33828,
                    "n_ctx": 32768,
                },
                ("33,828", "32,768"),
            ),
            ({"type": "exceed_context_size_error"}, ()),
            (
                {
                    "error": {
                        "code": "context_length_exceeded",
                        "n_prompt_tokens": 12000,
                        "n_ctx": 8192,
                        "message": "secret-provider-reply",
                    }
                },
                ("12,000", "8,192"),
            ),
            (
                {
                    "error": {
                        "code": "context_length_exceeded",
                        "message": "secret-provider-reply",
                    }
                },
                (),
            ),
        ],
    )
    async def test_stream_chat_raises_context_length_exceeded_error(
        self,
        mock_ai_settings: MagicMock,
        monkeypatch: pytest.MonkeyPatch,
        body: dict[str, object],
        expected_tokens: tuple[str, ...],
    ) -> None:
        pydantic_ai = pytest.importorskip("pydantic_ai")
        from app.services.ai.service import ContextLengthExceededError, ProviderError

        exc = pydantic_ai.ModelHTTPError(400, "secret-model", body)

        with pytest.raises(ContextLengthExceededError) as raised:
            await self._run_failing_stream(mock_ai_settings, monkeypatch, exc)

        err = raised.value
        assert isinstance(err, ProviderError)
        assert "context" in err.user_message.lower()
        assert "new conversation" in err.user_message.lower()
        for token_str in expected_tokens:
            assert token_str in err.user_message
        assert "secret-model" not in err.user_message
        assert "secret-provider-reply" not in err.user_message
        assert "status_code" not in err.user_message

    async def test_stream_chat_leaves_unrelated_400_as_ai_service_error(
        self,
        mock_ai_settings: MagicMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        pydantic_ai = pytest.importorskip("pydantic_ai")
        from app.services.ai.service import ProviderError

        exc = pydantic_ai.ModelHTTPError(
            400, "m", {"type": "invalid_request_error", "message": "bad param"}
        )

        with pytest.raises(AIServiceError) as raised:
            await self._run_failing_stream(mock_ai_settings, monkeypatch, exc)

        assert type(raised.value) is AIServiceError
        assert not isinstance(raised.value, ProviderError)
