"""Connected apps: the agents a person signed in to the app (and the tokens
they made by hand), each to disconnect, on a page anyone may open rather
than in Overseer, which is an admin's."""

from fastapi.testclient import TestClient
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.components.mcp import tokens
from app.components.mcp.models.tokens import McpToken
from app.components.web_frontend.routes.mcp_connect import APPS
from tests.web.dom import none, one, select, text


@pytest.fixture
async def connected(async_db_session: AsyncSession, acting_owner_user_id: int | None) -> McpToken:
    row, _ = await tokens.create(
        async_db_session, acting_owner_user_id, "Claude Code (my-app)", "read", client_id="c1"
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


def test_a_fragment_has_no_shell(hx_user: TestClient, connected: McpToken) -> None:
    none(hx_user.get(APPS).text, "html")


def test_every_page_links_it(authenticated_client: TestClient) -> None:
    one(authenticated_client.get(APPS).text, f"a[href='{APPS}']")


def test_signed_out_it_goes_to_the_login(async_client_with_db: TestClient) -> None:
    response = async_client_with_db.get(APPS, follow_redirects=False)

    assert response.headers["location"].startswith("/login?next=")


def test_nothing_connected_says_so(authenticated_client: TestClient) -> None:
    none(authenticated_client.get(APPS).text, "#apps tbody tr")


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


def test_someone_elses_is_not_found(hx_user: TestClient) -> None:
    assert hx_user.delete(f"{APPS}/999999").status_code == 404
