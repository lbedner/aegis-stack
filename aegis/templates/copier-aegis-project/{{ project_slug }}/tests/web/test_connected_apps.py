"""Connected apps: the agents a person signed in to the app (and the tokens
they made by hand), each to disconnect, on a page anyone may open rather
than in Overseer, which is an admin's."""

from typing import Any

from fastapi.testclient import TestClient
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.components.mcp import tokens
from app.components.mcp.models.tokens import McpToken
from app.components.web_frontend.routes.mcp_connect import APPS
from tests.web.dom import none, one, select, text


@pytest.fixture
async def connected(
    async_db_session: AsyncSession, acting_owner_user_id: int | None
) -> McpToken:
    row, _ = await tokens.create(
        async_db_session,
        acting_owner_user_id,
        "Claude Code (my-app)",
        "read",
        client_id="c1",
    )
    await async_db_session.commit()
    return row


@pytest.mark.parametrize("path_client", ["authenticated_client", "hx_user"])
def test_each_connected_app_is_listed(
    request: pytest.FixtureRequest, path_client: str, connected: McpToken
) -> None:
    page = request.getfixturevalue(path_client).get(APPS).text

    (row,) = select(page, "#apps tbody tr")
    assert "Claude Code (my-app)" in text(row)
    # A whole page on a cold load, its content alone for htmx.
    assert ("<!DOCTYPE html>" in page) is (path_client == "authenticated_client")


def test_every_page_links_it(authenticated_client: TestClient) -> None:
    one(authenticated_client.get(APPS).text, f"a[href='{APPS}']")


def test_signed_out_it_goes_to_the_login(async_client_with_db: TestClient) -> None:
    response = async_client_with_db.get(APPS, follow_redirects=False)

    assert response.headers["location"].startswith("/login?next=")


def test_nothing_connected_says_so(authenticated_client: TestClient) -> None:
    apps = one(authenticated_client.get(APPS).text, "#apps")
    none(apps, "tbody tr")
    assert "No apps connected" in text(apps)


def test_disconnect_asks_first(hx_user: TestClient, connected: McpToken) -> None:
    asked = hx_user.get(f"{APPS}/{connected.id}/disconnect").text

    one(asked, f"[hx-delete='{APPS}/{connected.id}']")


async def test_disconnected_it_is_refused(
    hx_user: TestClient,
    connected: McpToken,
    async_db_session: AsyncSession,
    acting_owner_user_id: int | None,
) -> None:
    response = hx_user.delete(f"{APPS}/{connected.id}")

    assert response.status_code == 200
    assert await tokens.live(async_db_session, acting_owner_user_id) == []


async def test_someone_elses_is_not_found(
    hx_user: TestClient, async_db_session: AsyncSession, user_factory: Any
) -> None:
    other = await user_factory()
    theirs, _ = await tokens.create(async_db_session, other.id, "Theirs", "read")
    await async_db_session.commit()
    url = f"{APPS}/{theirs.id}"

    assert hx_user.get(f"{url}/disconnect").status_code == 404
    assert hx_user.delete(url).status_code == 404
    assert [t.id for t in await tokens.live(async_db_session, other.id)] == [theirs.id]
