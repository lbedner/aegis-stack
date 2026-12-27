"""Tests for LiteLLM model cost map client."""

from collections.abc import Callable
from dataclasses import asdict
from typing import Any

import httpx
import pytest

from app.services.ai.domains.llm.etl.clients.litellm_client import (
    LiteLLMClient,
    LiteLLMModel,
    LiteLLMModelIndex,
)


class TestFetch:
    async def test_every_model_listed_is_fetched_but_the_sample(
        self, answers: Callable[..., None], mock_litellm_response: dict[str, Any]
    ) -> None:
        answers(mock_litellm_response)

        models = await LiteLLMClient().fetch_models()

        assert {i: (m.provider, m.mode) for i, m in models.items()} == {
            "openai/gpt-4o": ("openai", "chat"),
            "anthropic/claude-3-5-sonnet": ("anthropic", "chat"),
            "text-embedding-3-small": ("openai", "embedding"),
        }

    async def test_an_error_answer_is_raised(
        self, answers: Callable[..., None]
    ) -> None:
        answers({}, status=500)

        with pytest.raises(httpx.HTTPStatusError):
            await LiteLLMClient().fetch_models()

    async def test_an_entry_it_cannot_read_is_left_out(
        self, answers: Callable[..., None]
    ) -> None:
        answers({"valid/model": {"mode": "chat"}, "invalid/model": "not a dict"})

        assert list(await LiteLLMClient().fetch_models()) == ["valid/model"]


class TestParse:
    def test_every_field_is_read(
        self, mock_litellm_response: dict[str, Any], sample_litellm_model: LiteLLMModel
    ) -> None:
        raw = mock_litellm_response["openai/gpt-4o"]

        parsed = LiteLLMClient()._parse_model("openai/gpt-4o", raw)

        assert parsed == sample_litellm_model

    def test_what_is_left_out_has_a_default(self) -> None:
        parsed = LiteLLMClient()._parse_model("test/minimal", {"mode": "chat"})

        said = {k: v for k, v in asdict(parsed).items() if v}
        assert said == {
            "model_id": "test/minimal",
            "provider": "test",
            "mode": "chat",
            "max_tokens": 4096,
            "supports_system_messages": True,
        }
        assert (parsed.input_cost_per_token, parsed.output_cost_per_token) == (0.0, 0.0)
        assert (parsed.max_input_tokens, parsed.max_output_tokens) == (None, None)

    def test_the_provider_it_names_is_taken_over_the_ids(self) -> None:
        raw = {"mode": "chat", "litellm_provider": "vertex_ai"}

        parsed = LiteLLMClient()._parse_model("google/gemini-pro", raw)

        assert parsed.provider == "vertex_ai"


async def test_the_index_finds_models_by_id_provider_and_mode(
    answers: Callable[..., None], mock_litellm_response: dict[str, Any]
) -> None:
    answers(mock_litellm_response)
    gpt, claude, embedding = (await LiteLLMClient().fetch_models()).values()

    index = LiteLLMModelIndex.from_models(
        {m.model_id: m for m in (gpt, claude, embedding)}
    )

    assert index.get("openai/gpt-4o") == gpt
    assert index.get("nonexistent/model") is None
    assert index.by_provider == {"openai": [gpt, embedding], "anthropic": [claude]}
    assert index.filter_by_mode("chat") == [gpt, claude]
    assert index.filter_by_mode("embedding") == [embedding]
