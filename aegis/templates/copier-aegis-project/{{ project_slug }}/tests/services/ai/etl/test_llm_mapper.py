"""Tests for LLM data mapper and merge logic."""

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from app.services.ai.domains.llm.etl.clients.litellm_client import LiteLLMModel
from app.services.ai.domains.llm.etl.clients.openrouter_client import (
    OpenRouterModel,
    OpenRouterModelIndex,
)
from app.services.ai.domains.llm.etl.mappers.llm_mapper import (
    extract_family,
    extract_vendor,
    is_cloud_syncable,
    merge_model_data,
    merge_single_model,
)


@pytest.mark.parametrize(
    ("vendor", "model_ids"),
    [
        # The prefix is the vendor's, or what the catalog calls it.
        ("openai", ["openai/gpt-4o"]),
        ("anthropic", ["anthropic/claude-3-5-sonnet"]),
        ("google", ["google/gemini-1.5-pro"]),
        ("groq", ["groq/llama-3.3-70b"]),
        ("together", ["together_ai/model"]),
        ("aws", ["bedrock/model"]),
        # Without one, the name says whose it is.
        ("openai", ["gpt-4o", "gpt-3.5-turbo", "o1-preview", "o3-mini"]),
        ("anthropic", ["claude-3-5-sonnet", "claude-3-opus"]),
        ("google", ["gemini-1.5-pro", "gemini-2.0-flash"]),
        ("meta", ["llama-3.3-70b", "codellama-34b"]),
        ("mistral", ["mistral-large", "mixtral-8x7b"]),
        ("cohere", ["command-r-plus", "command-light"]),
        ("unknown", ["some-random-model", "custom-model-v1"]),
    ],
)
def test_a_models_vendor_is_read_from_its_id(vendor: str, model_ids: list[str]) -> None:
    assert {name: extract_vendor(name) for name in model_ids} == dict.fromkeys(
        model_ids, vendor
    )


@pytest.mark.parametrize(
    ("provider_hint", "vendor"),
    [
        ("openai", "openai"),
        ("anthropic", "anthropic"),
        ("together_ai", "together"),
        ("fireworks_ai", "fireworks"),
        ("vertex_ai", "google"),
        ("vertex_ai_beta", "google"),
        ("cohere_chat", "cohere"),
        ("bedrock", "aws"),
        ("ollama_chat", "ollama"),
    ],
)
def test_the_provider_named_beside_it_comes_before_its_id(
    provider_hint: str, vendor: str
) -> None:
    assert extract_vendor("some/model", provider_hint=provider_hint) == vendor


@pytest.mark.parametrize(
    ("family", "model_ids"),
    [
        ("gpt-4o", ["openai/gpt-4o", "gpt-4o-mini", "gpt-4o-2024-08-06"]),
        ("gpt-4", ["openai/gpt-4", "gpt-4-turbo"]),
        ("gpt-3.5", ["gpt-3.5-turbo", "openai/gpt-3.5-turbo-16k"]),
        ("o1", ["o1-preview", "o1-mini"]),
        ("o3", ["o3-mini"]),
        ("claude-3.5", ["claude-3-5-sonnet", "anthropic/claude-3.5-sonnet"]),
        ("claude-3", ["claude-3-opus", "claude-3-sonnet"]),
        ("gemini-2", ["gemini-2.0-flash"]),
        ("gemini-1.5", ["gemini-1.5-pro"]),
        ("llama-3.3", ["llama-3.3-70b"]),
        ("llama-3.2", ["llama-3.2-3b"]),
        ("llama-3.1", ["llama-3.1-405b"]),
        ("llama-3", ["llama-3-8b"]),
        ("mistral-large", ["mistral-large-latest"]),
        ("mistral-small", ["mistral-small"]),
        ("mixtral", ["mixtral-8x7b"]),
        ("command-r", ["command-r-plus", "command-r"]),
        (None, ["random-model", "custom-v1"]),
    ],
)
def test_a_models_family_is_read_from_its_id(
    family: str | None, model_ids: list[str]
) -> None:
    assert {name: extract_family(name) for name in model_ids} == dict.fromkeys(
        model_ids, family
    )


class TestMergeSingleModel:
    """Tests for single model merging."""

    def test_merge_with_openrouter_enrichment(
        self,
        sample_litellm_model: LiteLLMModel,
        sample_openrouter_model: OpenRouterModel,
    ) -> None:
        """Test that OpenRouter enriches description and title."""
        merged = merge_single_model(sample_litellm_model, sample_openrouter_model)

        # Title and description from OpenRouter
        assert merged.title == "GPT-4o"
        assert merged.description == "OpenAI's most advanced multimodal model"
        # Pricing from LiteLLM
        assert merged.input_cost_per_token == 0.000005
        assert merged.output_cost_per_token == 0.000015
        # Capabilities from LiteLLM
        assert merged.supports_function_calling is True
        assert merged.supports_structured_output is True
        # Context from OpenRouter (more accurate)
        assert merged.context_window == 128000
        # Modalities from OpenRouter
        assert "text" in merged.input_modalities
        assert "image" in merged.input_modalities
        # Cache pricing from OpenRouter
        assert merged.cache_read_cost_per_token == 0.0000025
        # Created timestamp from OpenRouter (1715558400 = 2024-05-13 00:00:00 UTC)
        assert merged.created_at == datetime(2024, 5, 13, tzinfo=UTC)

    def test_merge_litellm_only(self, sample_litellm_model: LiteLLMModel) -> None:
        """Without OpenRouter a title is made of the id, and there is no
        description or date."""
        merged = merge_single_model(sample_litellm_model, None)

        assert (merged.title, merged.description) == ("GPT 4o", "")
        assert merged.created_at is None
        assert (merged.vendor, merged.family) == ("openai", "gpt-4o")
        assert merged.mode == "chat"
        assert merged.input_cost_per_token == 0.000005
        assert merged.supports_function_calling is True
        assert merged.supports_vision is True


def test_each_model_is_merged_with_its_own_enrichment(
    sample_litellm_model: LiteLLMModel, sample_openrouter_model: OpenRouterModel
) -> None:
    """One OpenRouter does not list is kept, without a description; one that
    cannot be read is left out, and the rest are not."""
    unlisted = replace(sample_litellm_model, model_id="valid/model", provider="valid")
    broken = replace(sample_litellm_model, model_id="openai/broken")
    no_date = replace(sample_openrouter_model, model_id="openai/broken", created=10**20)
    models = {m.model_id: m for m in (sample_litellm_model, broken, unlisted)}
    index = OpenRouterModelIndex.from_models([sample_openrouter_model, no_date])

    merged = merge_model_data(models, index)

    assert {m.model_id: m.description for m in merged} == {
        "openai/gpt-4o": "OpenAI's most advanced multimodal model",
        "valid/model": "",
    }


class TestOllamaIsLocalOnly:
    """The local runner's catalog is what the local server SERVES.

    LiteLLM lists ``ollama/...`` entries as a runner prefix - models you
    COULD pull - and filing those under the local ollama vendor put 24
    uninstallable rows (llama2, mixtral, and Ollama Cloud's -cloud
    variants, which need a key this install has no concept of) in a
    picker that promises only callable models.
    """

    @pytest.mark.parametrize(
        ("model_id", "syncs"),
        [
            ("ollama/llama2", False),
            ("ollama/gpt-oss:120b-cloud", False),
            ("openai/gpt-4o", True),
            ("anthropic/claude-opus-4", True),
            ("gpt-4o", True),
        ],
    )
    def test_the_cloud_catalogs_ollama_rows_alone_are_left_out(
        self, model_id: str, syncs: bool
    ) -> None:
        assert is_cloud_syncable(model_id) is syncs
