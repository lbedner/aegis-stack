"""The id a table prints is the id ``llm use`` takes.

The catalog stores what each provider calls a model, and several repeat the
vendor in it: ``gemini/gemini-3`` beside a Vendor column that already says
"gemini". Dropping the prefix for display is only safe if the printed form
still resolves, so the two halves are tested together.
"""

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.ai.domains.llm import queries
from app.services.ai.domains.llm.catalog import LLMListResult
from tests.services.ai._catalog import listed


@pytest.mark.parametrize(
    ("model_id", "vendor", "shown"),
    [
        ("gemini/gemini-3", "gemini", "gemini-3"),
        ("OpenAI/gpt-4o", "openai", "gpt-4o"),
        # Llama served by Bedrock is not a repeat.
        ("meta/llama-3", "bedrock", "meta/llama-3"),
        ("claude-opus-4", "anthropic", "claude-opus-4"),
    ],
)
def test_a_vendor_repeated_in_the_id_is_dropped(
    model_id: str, vendor: str, shown: str
) -> None:
    row = LLMListResult(
        model_id=model_id,
        title=model_id,
        vendor=vendor,
        family=None,
        color="#000",
        context_window=1,
        input_price=None,
        output_price=None,
        released_on=None,
    )

    assert row.display_id == shown


class TestWhatTheLookupAccepts:
    async def _catalog(self, session: AsyncSession, *ids: str) -> None:
        for model_id in ids:
            await listed(session, model_id, served_by="gemini")

    @pytest.mark.parametrize("asked", ["gemini/gemini-3", "gemini-3"])
    async def test_the_stored_id_and_the_displayed_one_resolve(
        self, async_db_session: AsyncSession, asked: str
    ) -> None:
        """Otherwise the table prints something that cannot be pasted back."""
        await self._catalog(async_db_session, "gemini/gemini-3")

        found = await queries.llm_with_vendor(async_db_session, asked)

        assert found is not None
        assert found.model_id == "gemini/gemini-3"

    @pytest.mark.queryspy(allow_n_plus_one=True)  # two vendors' rows
    async def test_an_ambiguous_short_id_resolves_to_nothing(
        self, async_db_session: AsyncSession
    ) -> None:
        """Two vendors serving one name is not something to guess between."""
        await self._catalog(async_db_session, "a/gpt-4o", "b/gpt-4o")

        assert await queries.llm_with_vendor(async_db_session, "gpt-4o") is None
