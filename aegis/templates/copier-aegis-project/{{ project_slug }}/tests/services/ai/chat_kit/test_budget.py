"""BudgetGuard — per-user daily spend against one action family."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.ai.domains.chat.chat_kit import BudgetGuard
from app.services.ai.domains.spend.recording import chat_action
from app.services.ai.models.llm import LLMUsage


async def _spent(
    session: AsyncSession, *spends: tuple[str, str, float], days_ago: int = 0
) -> None:
    """Each user's action and what it cost, on the ledger."""
    when = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=days_ago)
    session.add_all(
        LLMUsage(
            action=action,
            model_id="claude-sonnet-5",
            user_id=user_id,
            timestamp=when,
            input_tokens=100,
            output_tokens=50,
            total_cost=cost,
        )
        for user_id, action, cost in spends
    )
    await session.flush()


@pytest.mark.parametrize(
    ("spends", "spent", "left"),
    [
        ([], 0.0, 0.25),
        ([("u1", "chat:metrics", 0.05)], 0.05, 0.20),
        ([("u1", "chat:metrics", 0.20), ("u1", "chat:metrics", 0.06)], 0.26, 0.0),
        # Insight spend must not eat the chat budget.
        ([("u1", "insight:weekly", 5.0), ("u1", "chat:metrics", 0.10)], 0.10, 0.15),
        ([("other", "chat:metrics", 9.0), ("u1", "chat:metrics", 0.10)], 0.10, 0.15),
    ],
    ids=["none", "under", "over", "another-family", "another-user"],
)
async def test_a_users_spend_on_the_family_is_held_to_its_budget(
    async_db_session: AsyncSession,
    spends: list[tuple[str, str, float]],
    spent: float,
    left: float,
) -> None:
    await _spent(async_db_session, *spends)

    status = await BudgetGuard("chat:", 0.25).check(async_db_session, "u1")

    assert status.allowed is (left > 0)
    assert (status.spent_usd, status.remaining_usd) == (spent, left)


async def test_yesterdays_spend_does_not_count(async_db_session: AsyncSession) -> None:
    await _spent(async_db_session, ("u1", "chat:metrics", 9.0), days_ago=1)

    status = await BudgetGuard("chat:", 0.25).check(async_db_session, "u1")

    assert (status.allowed, status.spent_usd) == (True, 0.0)


async def test_one_agents_budget_counts_that_agent_alone(
    async_db_session: AsyncSession,
) -> None:
    """ "chat:" is the family; one agent's action is that agent, not every
    slug it begins (finance-analyst is not finance-analyst-deep)."""
    await _spent(
        async_db_session, ("u1", "chat:analyst", 0.10), ("u1", "chat:analyst-deep", 5.0)
    )

    guard = BudgetGuard(chat_action("analyst"), 0.25)

    assert (await guard.check(async_db_session, "u1")).spent_usd == 0.10


async def test_fails_open_on_unreadable_ledger() -> None:
    class _BrokenSession:
        async def exec(self, *args, **kwargs):
            raise RuntimeError("db down")

    status = await BudgetGuard("chat:", 0.25).check(_BrokenSession(), "u1")
    assert status.allowed is True  # never block a turn on a read error
    assert status.degraded is True


class TestGuests:
    """Guests share one account and are told apart by session
    (``app.core.visitor``): each spends from its own ceiling, and all of
    them together from one more."""

    @staticmethod
    def _guard() -> BudgetGuard:
        return BudgetGuard("chat:", 5.0, guest_session_usd=0.25, all_guests_usd=1.0)

    async def test_the_first_guest_of_the_day_has_spent_nothing(
        self, async_db_session: AsyncSession
    ) -> None:
        status = await self._guard().check(async_db_session, "guest:new")

        assert (status.allowed, status.spent_usd) == (True, 0.0)

    @pytest.mark.queryspy(allow_n_plus_one=True)  # two guests checked in turn
    async def test_a_guest_over_its_ceiling_is_refused_and_another_is_not(
        self, async_db_session: AsyncSession
    ) -> None:
        await _spent(async_db_session, ("guest:a", "chat:x", 0.30))
        guard = self._guard()
        refused = await guard.check(async_db_session, "guest:a")
        assert refused.allowed is False
        assert refused.budget_usd == 0.25
        assert refused.shared is False
        assert (await guard.check(async_db_session, "guest:b")).allowed is True

    async def test_over_the_shared_ceiling_every_guest_is_refused(
        self, async_db_session: AsyncSession
    ) -> None:
        await _spent(
            async_db_session, *((f"guest:{n}", "chat:x", 0.2) for n in "abcde")
        )
        status = await self._guard().check(async_db_session, "guest:new")
        assert status.allowed is False
        assert status.shared is True

    async def test_a_signed_in_user_keeps_their_own_budget(
        self, async_db_session: AsyncSession
    ) -> None:
        await _spent(
            async_db_session, *((f"guest:{n}", "chat:x", 0.2) for n in "abcde")
        )
        await _spent(async_db_session, ("u1", "chat:x", 1.0))
        status = await self._guard().check(async_db_session, "u1")
        assert status.allowed is True
        assert status.budget_usd == 5.0
