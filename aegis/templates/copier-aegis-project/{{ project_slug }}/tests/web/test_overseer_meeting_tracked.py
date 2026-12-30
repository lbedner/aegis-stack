"""A meeting's Tracked tab in Overseer: the cards it proposed to the tracker,
each decided where it is read, and the meeting sorted again."""

from fastapi.testclient import TestClient
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.components.web_frontend import overseer_meetings
from app.services.meetings.domains.tracked import service as tracked
from tests._meetings import held, someone_else
from tests._meetings_tracked import proposed, synced_repo
from tests._session import in_turn
from tests.web.dom import button, one, select, text
from tests.web.overseer import ADMIN_ID, MEETINGS, overseer_with, page_html

PARTIALS = overseer_meetings.PARTIALS

overseer = overseer_with(services=[MEETINGS])


@in_turn
async def test_the_drawer_shows_what_the_meeting_proposed(
    overseer: TestClient,
    async_db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = await synced_repo(async_db_session, monkeypatch)
    meeting, (epic, _) = await proposed(async_db_session, ADMIN_ID)
    _, runs = held(monkeypatch, tracked, "sorter", "SORTING")
    slot = one(page_html(overseer, f"{PARTIALS}/{meeting}/drawer"), "[data-tracked]")

    html = page_html(overseer, str(slot.get("hx-get")))
    assert "Cats" in text(one(html, "#meeting-tracked"))
    said = [a for a in select(html, "a") if "The cats need" in text(a)]
    assert f"meeting={meeting}&line=" in str(said[0].get("href"))

    overseer.post(str(button(html, "Approve").get("hx-post")))
    assert epic.status == "approved"
    assert repo.made == [("POST", "/milestones", {"title": "Cats"})]

    again = button(html, "Sort it again").get("hx-post")
    sorting = overseer.post(str(again)).text
    assert "Sorting" in text(one(sorting, "#meeting-tracked"))
    live = one(sorting, "#meeting-tracked-changes")
    assert live.get("hx-trigger") == "sse:changed"
    assert str(live.get("sse-connect")).startswith(f"{PARTIALS}/{meeting}/events?")
    for run in runs:
        await run


@in_turn
async def test_another_admins_cards_are_read_not_decided(
    overseer: TestClient,
    async_db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if ADMIN_ID is None:
        pytest.skip("Without auth every card is whoever's is there")
    await synced_repo(async_db_session, monkeypatch)
    theirs = await someone_else(async_db_session)
    meeting, _ = await proposed(async_db_session, theirs)
    html = page_html(overseer, f"{PARTIALS}/{meeting}/tracked")
    assert "Cats" in text(one(html, "#meeting-tracked"))
    assert "owner to decide" in text(one(html, "#meeting-tracked"))
    assert "Approve" not in [text(b) for b in select(html, "button")]
