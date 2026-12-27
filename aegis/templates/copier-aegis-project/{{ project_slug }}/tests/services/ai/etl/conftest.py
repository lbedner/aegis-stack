"""Shared fixtures for LLM ETL service tests."""

from collections.abc import Callable
from typing import Any

import httpx
import pytest
from sqlmodel import Session

from app.services.ai.domains.llm.etl.clients.litellm_client import LiteLLMModel
from app.services.ai.domains.llm.etl.clients.openrouter_client import OpenRouterModel

# =============================================================================
# Database Fixtures
# =============================================================================


@pytest.fixture
def etl_session(db_session: Session) -> Session:
    """The root conftest's transactional session (rolled back per test)."""
    return db_session


@pytest.fixture
def mock_openrouter_response() -> dict[str, Any]:
    """Sample OpenRouter API response with multiple models."""
    return {
        "data": [
            {
                "id": "openai/gpt-4o",
                "name": "GPT-4o",
                "description": "OpenAI's most advanced multimodal model",
                "context_length": 128000,
                "created": 1715558400,  # 2024-05-13 00:00:00 UTC
                "pricing": {
                    "prompt": "0.000005",
                    "completion": "0.000015",
                    "input_cache_read": "0.0000025",
                },
                "architecture": {
                    "input_modalities": ["text", "image"],
                    "output_modalities": ["text"],
                    "tokenizer": "o200k_base",
                },
                "top_provider": {
                    "max_completion_tokens": 16384,
                    "is_moderated": True,
                },
            },
            {
                "id": "anthropic/claude-3-5-sonnet",
                "name": "Claude 3.5 Sonnet",
                "description": "Anthropic's most intelligent model",
                "context_length": 200000,
                "created": 1718841600,  # 2024-06-20 00:00:00 UTC
                "pricing": {
                    "prompt": "0.000003",
                    "completion": "0.000015",
                },
                "architecture": {
                    "input_modalities": ["text", "image"],
                    "output_modalities": ["text"],
                },
                "top_provider": {
                    "max_completion_tokens": 8192,
                    "is_moderated": False,
                },
            },
        ]
    }


@pytest.fixture
def mock_litellm_response() -> dict[str, Any]:
    """Sample LiteLLM model cost map response."""
    return {
        "sample_spec": {
            "max_tokens": 4096,
            "input_cost_per_token": 0.0,
            "output_cost_per_token": 0.0,
        },
        "openai/gpt-4o": {
            "litellm_provider": "openai",
            "mode": "chat",
            "max_tokens": 128000,
            "max_input_tokens": 128000,
            "max_output_tokens": 16384,
            "input_cost_per_token": 0.000005,
            "output_cost_per_token": 0.000015,
            "supports_function_calling": True,
            "supports_parallel_function_calling": True,
            "supports_vision": True,
            "supports_audio_input": False,
            "supports_audio_output": False,
            "supports_reasoning": False,
            "supports_response_schema": True,
            "supports_system_messages": True,
            "supports_prompt_caching": True,
        },
        "anthropic/claude-3-5-sonnet": {
            "litellm_provider": "anthropic",
            "mode": "chat",
            "max_tokens": 200000,
            "max_output_tokens": 8192,
            "input_cost_per_token": 0.000003,
            "output_cost_per_token": 0.000015,
            "supports_function_calling": True,
            "supports_vision": True,
            "supports_prompt_caching": True,
        },
        "text-embedding-3-small": {
            "litellm_provider": "openai",
            "mode": "embedding",
            "max_tokens": 8191,
            "input_cost_per_token": 0.00000002,
            "output_cost_per_token": 0.0,
        },
    }


@pytest.fixture
def sample_openrouter_model() -> OpenRouterModel:
    """Pre-constructed OpenRouterModel for testing."""
    return OpenRouterModel(
        model_id="openai/gpt-4o",
        name="GPT-4o",
        description="OpenAI's most advanced multimodal model",
        context_length=128000,
        max_completion_tokens=16384,
        input_modalities=["text", "image"],
        output_modalities=["text"],
        tokenizer="o200k_base",
        input_cost_per_token=0.000005,
        output_cost_per_token=0.000015,
        cache_read_cost_per_token=0.0000025,
        cache_write_cost_per_token=None,
        is_moderated=True,
        created=1715558400,  # 2024-05-13 00:00:00 UTC
    )


@pytest.fixture
def sample_litellm_model() -> LiteLLMModel:
    """Pre-constructed LiteLLMModel for testing."""
    return LiteLLMModel(
        model_id="openai/gpt-4o",
        provider="openai",
        mode="chat",
        max_tokens=128000,
        max_input_tokens=128000,
        max_output_tokens=16384,
        input_cost_per_token=0.000005,
        output_cost_per_token=0.000015,
        supports_function_calling=True,
        supports_parallel_function_calling=True,
        supports_vision=True,
        supports_audio_input=False,
        supports_audio_output=False,
        supports_reasoning=False,
        supports_response_schema=True,
        supports_system_messages=True,
        supports_prompt_caching=True,
        deprecation_date=None,
    )


@pytest.fixture
def answers(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    """Every request made with httpx from now on is answered this."""
    client = httpx.AsyncClient

    def answer(body: Any, status: int = 200) -> None:
        transport = httpx.MockTransport(lambda _: httpx.Response(status, json=body))
        monkeypatch.setattr(
            httpx, "AsyncClient", lambda **_: client(transport=transport)
        )

    return answer
