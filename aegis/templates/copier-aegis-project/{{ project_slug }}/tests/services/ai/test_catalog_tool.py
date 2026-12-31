"""The catalog tool: the models this install could use, as typed rows."""

from typing import Any

import pytest

from app.core.time import utcnow
from app.services.ai.domains.llm import catalog
from app.services.ai.domains.llm.catalog import LLMListResult


def _row(model_id: str) -> LLMListResult:
    return LLMListResult(
        model_id=model_id,
        title=model_id.upper(),
        vendor="openai",
        family=None,
        color="#10A37F",
        context_window=128_000,
        input_price=2.5,
        output_price=10.0,
        released_on="2026-01-01",
        lab="OpenAI",
        lab_icon_b64="iVBORw0KGgo",
    )


async def test_the_catalog_answers_in_its_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The catalog left her prompt for this tool (2026-10-16): each row is
    one she can read (no logo bytes or colours), and the answer says when
    it was read."""
    asked: dict[str, Any] = {}

    async def listed(**filters: Any) -> list[LLMListResult]:
        asked.update(filters)
        return [_row("gpt-x")]

    monkeypatch.setattr(catalog, "list_models", listed)

    before = utcnow()
    found = await catalog.catalog(
        text="gpt", vendor="openai", modality="vision", limit=500
    )

    assert [m.model_id for m in found.models] == ["gpt-x"]
    drawn = {"color", "lab_icon_b64", "family"}
    assert not drawn & found.models[0].model_dump().keys()
    assert before <= found.read_at <= utcnow()
    assert asked == {
        "pattern": "gpt",
        "vendor": "openai",
        "modality": "vision",
        "limit": 50,  # the most it gives, whatever is asked
    }
