"""Her pages over HTTP: an owner's pages made, edited and removed, and
which of them a meeting (or by default, every meeting) shows."""

from typing import Any

from fastapi.testclient import TestClient
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from tests._crud import Creates, Deletes, Updates
from tests._meetings import a_meeting, a_step

PAGES = "/api/v1/meetings/pages"


class TestPages(Creates, Updates, Deletes):
    path = PAGES
    needs = {"title": "Top bugs"}
    takes = {"text": "What broke?", "asks": True, "every_seconds": 300}
    refuses = ({"title": "  "}, {"every_seconds": -1}, {"board": "nope"})
    changes = {"title": "Worst bugs", "every_seconds": 60}
    changed_by = "PUT"


@pytest.mark.queryspy(allow_n_plus_one=True)  # one flow, read back after each step
async def test_an_owner_chooses_which_pages_a_meeting_shows(
    authenticated_client: TestClient,
    async_db_session: AsyncSession,
    acting_owner_user_id: int | None,
) -> None:
    """Or, with no meeting named, every meeting. A page removed is shown by
    none."""
    ask = authenticated_client
    choice, meeting = (
        f"{PAGES}/choice",
        await a_meeting(async_db_session, acting_owner_user_id),
    )
    ids = [
        ask.post(PAGES, json={"title": title}).json()["id"]
        for title in ("Top bugs", "Goals")
    ]

    def shown(**where: int) -> Any:
        return ask.get(choice, params=where).json()

    chosen = ask.put(choice, params={"meeting_id": meeting}, json={"page_ids": ids})
    default = ask.put(choice, json={"page_ids": ids[:1], "seconds": 30})
    unknown = ask.put(choice, json={"page_ids": [999]})
    before = shown(meeting_id=meeting)
    ask.delete(f"{PAGES}/{ids[0]}")

    assert (chosen.status_code, unknown.status_code) == (200, 404)
    assert (default.json()["meeting_id"], default.json()["seconds"]) == (None, 30)
    assert before["page_ids"] == ids
    assert shown(meeting_id=meeting)["page_ids"] == ids[1:]
    assert ask.delete(choice).status_code == 204
    assert shown() is None


@pytest.mark.queryspy(allow_n_plus_one=True)  # one flow, read back after each step
async def test_a_steps_page_is_sent_its_figures(
    authenticated_client: TestClient,
) -> None:
    ask = authenticated_client
    made = ask.post(PAGES, json={"title": "Onboarding", "board": "steps"}).json()["id"]
    figures = {"steps": [a_step(done=51)], "note": "This week"}

    sent = ask.put(f"{PAGES}/{made}/figures", json=figures)
    refused = ask.put(f"{PAGES}/{made}/figures", json={"steps": []})
    unknown = ask.put(f"{PAGES}/999/figures", json=figures)
    drawn = ask.get(f"{PAGES}/{made}/preview").json()

    assert [r.status_code for r in (sent, refused, unknown)] == [200, 422, 404]
    assert sent.json()["figures_at"]
    assert drawn["board"]["steps"] == figures["steps"]
