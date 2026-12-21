"""Overseer > Meetings > Pages: the pages her tile shows in a call between
answers, made, edited and removed there, and which of them every meeting
shows by default, or one meeting shows of its own."""

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.components.web_frontend import overseer_meetings
from app.services.meetings.service import PagesService
from app.services.system.models import ComponentStatus
from tests._meetings import a_meeting
from tests.web.dom import one, select, text
from tests.web.overseer import page_html, sign_in, status_with

PAGES = f"{overseer_meetings.PAGE}/pages"
PARTIALS = f"{overseer_meetings.PARTIALS}/pages"
MEETINGS = ComponentStatus(name="meetings", message="Meetings ready")
HX = {"HX-Request": "true"}


@pytest.fixture
def overseer(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch, async_client_with_db: TestClient
) -> TestClient:
    """Signed in as an admin, on the test's own session."""
    sign_in(app, monkeypatch, status_with(services=[MEETINGS]))
    return async_client_with_db


@pytest.mark.queryspy(allow_n_plus_one=True)  # one flow, read back after each step
async def test_pages_are_made_edited_chosen_and_removed_from_overseer(
    overseer: TestClient, async_db_session: AsyncSession
) -> None:
    meeting = await a_meeting(async_db_session)
    assert "No pages yet" in page_html(overseer, PAGES)

    made = overseer.post(PARTIALS, data={"title": "Top bugs", "text": "x"}, headers=HX)
    overseer.post(PARTIALS, data={"title": "Goals"}, headers=HX)
    bugs, goals = [p.id for p in await PagesService(async_db_session, None).pages()]
    edited = overseer.post(
        f"{PARTIALS}/{goals}", data={"title": "Goals", "text": "Ship"}, headers=HX
    )
    by_default = overseer.post(
        f"{PARTIALS}/choice", data={"page_ids": [bugs], "seconds": 15}, headers=HX
    )
    own = overseer.post(
        f"{PARTIALS}/choice",
        data={"page_ids": [bugs, goals], "seconds": 20, "meeting_id": meeting},
        headers=HX,
    )
    untitled = overseer.post(PARTIALS, data={"title": " "}, headers=HX)
    blanked = overseer.post(f"{PARTIALS}/{goals}", data={"title": ""}, headers=HX)
    removed = overseer.delete(f"{PARTIALS}/{goals}", headers=HX)
    reset = overseer.delete(
        f"{PARTIALS}/choice", params={"meeting_id": meeting}, headers=HX
    )

    assert made.status_code == 200 and "Top bugs" in made.text
    assert "Ship" in edited.text
    assert [text(c) for c in select(by_default.text, "[data-choice]")] == [
        "Default: Top bugs"
    ]
    chosen = [text(c) for c in select(own.text, "[data-choice]")]
    assert f"Meeting {meeting}: Top bugs, Goals, every 20s" in chosen
    for refused in (untitled, blanked):  # said in the tab, not a bare 422
        assert refused.status_code == 422 and "needs a title" in refused.text
        one(refused.text, "#overseer-meeting-pages")
    assert "Goals" not in text(one(removed.text, "[data-pages]"))
    assert [text(c) for c in select(reset.text, "[data-choice]")] == [
        "Default: Top bugs"
    ]
