"""The context-module fetcher registry."""

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from app.services.ai.domains.chat import fetchers
from app.services.ai.domains.chat.fetchers import (
    FetchContext,
    register_fetcher,
    run_fetcher,
    unregister_fetcher,
)

USER = FetchContext(user_id="u1", days_back=14)


async def _orders(ctx: FetchContext) -> str | None:
    """Return recent orders for the user."""
    return f"orders for {ctx.user_id} (last {ctx.days_back} days)"


async def _down(ctx: FetchContext) -> str | None:
    raise RuntimeError("db exploded")


@pytest.fixture(autouse=True)
def own_fetchers() -> Iterator[None]:
    """Two fetchers registered for the test: one answers, one fails."""
    register_fetcher("orders", _orders)
    register_fetcher("down", _down)
    yield
    unregister_fetcher("orders")
    unregister_fetcher("down")


async def test_a_fetcher_runs_by_name_for_the_user_and_window() -> None:
    assert await run_fetcher("orders", USER) == "orders for u1 (last 14 days)"


async def test_two_cannot_have_one_name_unless_it_is_replaced() -> None:
    with pytest.raises(ValueError, match="already registered"):
        register_fetcher("down", _orders)

    register_fetcher("down", _orders, replace=True)
    assert await run_fetcher("down", USER) == await run_fetcher("orders", USER)


def test_unregistering_one_there_is_not_is_an_error() -> None:
    with pytest.raises(KeyError):
        unregister_fetcher("never-registered")


@pytest.mark.parametrize("name", ["never-registered", "down"])
async def test_one_that_cannot_answer_is_left_out_and_said(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """A module row naming a function that is gone, or one that fails, costs
    its own module, never the turn."""
    warned = MagicMock()
    monkeypatch.setattr(fetchers.logger, "warning", warned)

    assert await run_fetcher(name, USER) is None

    warned.assert_called_once()
    assert warned.call_args.kwargs["fetch_function"] == name
