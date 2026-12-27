"""``SessionState``: what one browser session's views share, kept on its page."""

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.components.frontend.state.session_state import (
    clear_session_state,
    get_session_state,
    init_session_state,
)
from app.core.client import APIClient


@pytest.fixture
def page() -> MagicMock:
    return MagicMock(data=None, session_id="test-session")


@pytest.fixture
def client() -> MagicMock:
    """Not a real one: that would open a connection pool."""
    return MagicMock(spec=APIClient, aclose=AsyncMock())


def test_a_sessions_state_is_kept_on_its_page(
    page: MagicMock, client: MagicMock
) -> None:
    state = init_session_state(page, api_client=client)

    assert get_session_state(page) is page.data["session_state"] is state
    assert (state.page, state.api_client) == (page, client)


@pytest.mark.parametrize("data", [None, {"something_else": 1}])
async def test_a_page_with_none_says_so_and_has_none_to_clear(
    page: MagicMock, data: dict[str, Any] | None
) -> None:
    page.data = data

    await clear_session_state(page)

    with pytest.raises(RuntimeError, match="not been initialized"):
        get_session_state(page)


async def test_cleared_it_is_gone_with_its_client(
    page: MagicMock, client: MagicMock
) -> None:
    init_session_state(page, api_client=client)

    await clear_session_state(page)

    assert "session_state" not in page.data
    client.aclose.assert_awaited_once()


def test_a_view_can_keep_something_of_its_own(
    page: MagicMock, client: MagicMock
) -> None:
    state = init_session_state(page, api_client=client)
    state.set("foo", "bar")

    assert state.get("foo") == "bar"
    assert state.get("missing") is None
    assert state.get("missing", "default") == "default"
