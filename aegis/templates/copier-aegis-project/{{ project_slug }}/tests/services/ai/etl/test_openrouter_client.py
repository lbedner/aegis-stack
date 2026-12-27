"""Tests for OpenRouter API client."""

from collections.abc import Callable
from dataclasses import replace
from typing import Any

import httpx
import pytest

from app.services.ai.domains.llm.etl.clients.openrouter_client import (
    OpenRouterClient,
    OpenRouterModel,
    OpenRouterModelIndex,
)


class TestFetch:
    async def test_every_model_listed_is_fetched(
        self,
        answers: Callable[..., None],
        mock_openrouter_response: dict[str, Any],
        sample_openrouter_model: OpenRouterModel,
    ) -> None:
        answers(mock_openrouter_response)

        gpt, claude = await OpenRouterClient().fetch_models()

        assert gpt == sample_openrouter_model  # every field of it read
        assert claude.model_id == "anthropic/claude-3-5-sonnet"

    async def test_an_error_answer_is_raised(
        self, answers: Callable[..., None]
    ) -> None:
        answers({}, status=500)

        with pytest.raises(httpx.HTTPStatusError):
            await OpenRouterClient().fetch_models()

    async def test_an_entry_it_cannot_read_is_left_out(
        self, answers: Callable[..., None]
    ) -> None:
        answers({"data": [{"id": "valid/model", "context_length": 4096}, {}]})

        models = await OpenRouterClient().fetch_models()

        assert [m.model_id for m in models] == ["valid/model"]


class TestParse:
    def test_what_is_left_out_has_a_default(self) -> None:
        model = OpenRouterClient()._parse_model({"id": "test/minimal"})

        assert model.model_id == model.name == "test/minimal"
        assert (model.description, model.context_length) == ("", 4096)
        assert model.max_completion_tokens is None
        assert model.input_modalities == model.output_modalities == ["text"]
        assert (model.input_cost_per_token, model.output_cost_per_token) == (0.0, 0.0)

    @pytest.mark.parametrize(
        ("said", "price"),
        [
            ("0.000005", 0.000005),
            ("0", 0.0),
            ("1.5e-6", 1.5e-6),
            (0.000005, 0.000005),
            (0.0, 0.0),
            (None, None),
            ("invalid", None),
            ({}, None),
        ],
    )
    def test_a_price_is_a_number_however_it_is_written(
        self, said: Any, price: float | None
    ) -> None:
        assert OpenRouterClient()._parse_price(said) == price


def test_the_index_finds_a_model_by_its_id_with_or_without_the_vendor(
    sample_openrouter_model: OpenRouterModel,
) -> None:
    first = replace(sample_openrouter_model, model_id="vendor1/model")
    second = replace(sample_openrouter_model, model_id="vendor2/model")

    index = OpenRouterModelIndex.from_models([first, second])

    assert index.get("vendor1/model") == first
    assert index.get("vendor2/model") == second
    assert index.get("model") == first  # the first listed wins
    assert index.get("nonexistent/model") is None
