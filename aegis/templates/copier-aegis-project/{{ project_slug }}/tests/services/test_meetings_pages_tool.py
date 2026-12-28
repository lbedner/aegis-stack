"""What she does by voice in the call she is in (``meetings.tools``): lists
the pages, shows some of them by title on her tile, or stops them
(``meeting_pages``: one tool, the action its argument), and leaves
(``leave_meeting``)."""

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.tools import Refused, acting_as, on_offer, result_data
from app.services.meetings import tools
from app.services.meetings.domains.actions.live import asking
from app.services.meetings.domains.bot.row import transition
from app.services.meetings.domains.moments.detectors import ADDRESSED
from app.services.meetings.domains.pages.service import PagesService
from app.services.meetings.models import Meeting, MeetingStatus, PageIn
from tests._meetings import asked_a_question
from tests._session import opens


@pytest.fixture(autouse=True)
def _session(async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tools, "get_async_session", opens(async_db_session))


@pytest.mark.queryspy(allow_n_plus_one=True)  # one flow, read back after each step
async def test_in_a_call_she_shows_pages_by_title_and_stops_them(
    async_db_session: AsyncSession,
) -> None:
    svc = PagesService(async_db_session, 1)
    await svc.add(PageIn(title="Top bugs", text="Login loops"))
    await svc.add(PageIn(title="Goals", text="Ship pages"))
    meeting, moment = await asked_a_question(async_db_session, 1)

    with acting_as(1, "assistant"), asking(moment, ADDRESSED, meeting):
        listed = result_data(await tools.meeting_pages())
        shown = result_data(
            await tools.meeting_pages("show", ["goals", "top bugs"], seconds=30)
        )
        missing = await tools.meeting_pages("show", ["Nothing like it"])
        stopped = result_data(await tools.meeting_pages("stop"))

    assert [p["title"] for p in listed["pages"]] == ["Top bugs", "Goals"]
    assert listed["showing"] == []
    assert (shown["showing"], shown["seconds"]) == (["Goals", "Top bugs"], 30)
    assert isinstance(missing, Refused) and "Nothing like it" in missing.error
    assert stopped["showing"] == []
    chosen = await svc.choice(meeting)  # stopped: the default too
    assert chosen is not None and chosen.page_ids == []


async def test_outside_a_call_there_is_no_meeting_to_show_them_in() -> None:
    with acting_as(1, "assistant"):
        refused = await tools.meeting_pages("show", ["Top bugs"])

    assert isinstance(refused, Refused)


async def test_asked_to_leave_the_call_she_is_in_she_leaves_it(
    async_db_session: AsyncSession,
) -> None:
    meeting, moment = await asked_a_question(
        async_db_session, 1, status=MeetingStatus.IN_CALL
    )
    row = await async_db_session.get_one(Meeting, meeting)

    with acting_as(1, "assistant"), asking(moment, ADDRESSED, meeting):
        assert "leave_meeting" in on_offer(())
        left = result_data(await tools.leave_meeting())
        await async_db_session.refresh(row)
        assert row.status == MeetingStatus.LEAVING
        await transition(
            async_db_session, meeting, MeetingStatus.LEFT, from_=(row.status,)
        )
        over = await tools.leave_meeting()

    assert left["meeting_id"] == meeting
    assert isinstance(over, Refused)


async def test_outside_a_call_there_is_none_to_leave() -> None:
    """Nor for a question nobody put to her, asked of her in the app."""
    with acting_as(1, "assistant"), asking(1, "question", 1):
        assert "leave_meeting" not in on_offer(("leave_meeting",))
        assert isinstance(await tools.leave_meeting(), Refused)
