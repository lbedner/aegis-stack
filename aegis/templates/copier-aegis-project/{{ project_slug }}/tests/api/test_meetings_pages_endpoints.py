"""Her pages over HTTP: an owner's pages made, edited and removed, and
which of them a meeting (or by default, every meeting) shows."""

from fastapi.testclient import TestClient
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from tests._creates import Creates
from tests._meetings import a_meeting

PAGES = "/api/v1/meetings/pages"


class TestPages(Creates):
    path = PAGES
    needs = {"title": "Top bugs"}
    takes = {"text": "What broke?", "asks": True, "every_seconds": 300}
    refuses = ({"title": "  "}, {"every_seconds": -1}, {"board": "nope"})


@pytest.mark.queryspy(allow_n_plus_one=True)  # one flow, read back after each step
async def test_an_owner_makes_pages_and_chooses_which_a_meeting_shows(
    authenticated_client: TestClient,
    async_db_session: AsyncSession,
    acting_owner_user_id: int | None,
) -> None:
    meeting = await a_meeting(async_db_session, acting_owner_user_id)

    bugs = authenticated_client.post(PAGES, json={"title": "Top bugs", "text": "x"})
    goals = authenticated_client.post(PAGES, json={"title": "Goals"}).json()
    edited = authenticated_client.put(
        f"{PAGES}/{goals['id']}",
        json={"title": "Goals", "text": "Ship", "asks": True, "every_seconds": 300},
    )
    ids = [bugs.json()["id"], goals["id"]]
    chosen = authenticated_client.put(
        f"{PAGES}/choice", params={"meeting_id": meeting}, json={"page_ids": ids}
    )
    default = authenticated_client.put(
        f"{PAGES}/choice", json={"page_ids": ids[:1], "seconds": 30}
    )
    read = authenticated_client.get(f"{PAGES}/choice", params={"meeting_id": meeting})
    unknown = authenticated_client.put(f"{PAGES}/choice", json={"page_ids": [999]})
    removed = authenticated_client.delete(f"{PAGES}/{bugs.json()['id']}")

    assert bugs.status_code == 201, bugs.text
    assert edited.json()["text"] == "Ship"
    assert (edited.json()["asks"], edited.json()["every_seconds"]) == (True, 300)
    assert (bugs.json()["asks"], bugs.json()["every_seconds"]) == (False, 0)
    assert chosen.status_code == 200, chosen.text
    assert (default.json()["meeting_id"], default.json()["seconds"]) == (None, 30)
    assert read.json()["page_ids"] == ids
    assert unknown.status_code == 404
    assert removed.status_code == 204
    assert [p["title"] for p in authenticated_client.get(PAGES).json()] == ["Goals"]
    after = authenticated_client.get(f"{PAGES}/choice", params={"meeting_id": meeting})
    assert after.json()["page_ids"] == [goals["id"]]
    assert authenticated_client.delete(f"{PAGES}/choice").status_code == 204
    assert authenticated_client.get(f"{PAGES}/choice").json() is None
