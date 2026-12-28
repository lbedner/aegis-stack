"""A recorded turn has to find its price.

The ledger records the name the provider answered under
("deepseek-v4.1-flash") while the catalog keys the routed id
("openrouter/deepseek/deepseek-v4.1-flash"). Matching only on equality
priced every routed call at zero, which also left the per-user daily
budget - a sum over that ledger - unable to trip.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.ai.domains.llm import queries
from app.services.ai.models.llm import LargeLanguageModel, LLMPrice
from tests.services.ai._catalog import listed, priced


@pytest.fixture
async def catalog(session: AsyncSession) -> LargeLanguageModel:
    model = await listed(session, "openrouter/deepseek/deepseek-v4.1-flash", "deepseek")
    await priced(session, model, 1.5e-07, 6e-07)
    return model


class TestItFindsThePrice:
    def test_a_prices_effective_date_is_naive_utc(self) -> None:
        price = LLMPrice(
            org_id=1, llm_id=1, input_cost_per_token=0.0, output_cost_per_token=0.0
        )

        assert price.effective_date.tzinfo is None

    async def test_a_price_that_changed_is_the_latest_one(
        self, session: AsyncSession, catalog: LargeLanguageModel
    ) -> None:
        raised = await priced(session, catalog, 9e-07, 9e-07)
        raised.effective_date += timedelta(days=1)
        await session.commit()

        found = await queries.latest_price_for(session, catalog.id or 0)

        assert found is not None and found.input_cost_per_token == 9e-07

    async def test_a_model_of_that_very_name_comes_before_one_routed_to_it(
        self, session: AsyncSession
    ) -> None:
        await priced(session, await listed(session, "azure/gpt-x", "azure"), 1.0, 1.0)
        await priced(session, await listed(session, "gpt-x"), 2.0, 2.0)

        found = await queries.latest_price_for_model(session, "gpt-x")

        assert found is not None and found.input_cost_per_token == 2.0

    @pytest.mark.parametrize(
        ("name", "price"),
        [
            # The bare name is what reaches ``record_usage``.
            ("deepseek-v4.1-flash", 1.5e-07),
            ("openrouter/deepseek/deepseek-v4.1-flash", 1.5e-07),
            # A wrong price is worse than a missing one: the caller records
            # the turn at zero and logs that it could not price it.
            ("not-a-model", None),
            # A name matches a whole segment, never the end of one.
            ("flash", None),
        ],
    )
    async def test_a_model_is_priced_by_its_id_or_its_last_segment(
        self, session: AsyncSession, catalog: Any, name: str, price: float | None
    ) -> None:
        found = await queries.latest_price_for_model(session, name)

        assert (found and found.input_cost_per_token) == price
