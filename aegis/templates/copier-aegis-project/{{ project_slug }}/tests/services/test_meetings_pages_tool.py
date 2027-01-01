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
from app.services.meetings.models import (
    BoardStep,
    Meeting,
    MeetingStatus,
    PageIn,
)
from tests._meetings import a_step, asked_a_question
from tests._session import opens


@pytest.fixture(autouse=True)
def _session(async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tools, "get_async_session", opens(async_db_session))


async def _send(title: str, done: int) -> tools.PagesRead | Refused:
    steps = [BoardStep.model_validate(a_step(done=done))]
    return await tools.meeting_pages("send", [title], steps=steps)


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


@pytest.mark.queryspy(allow_n_plus_one=True)  # one flow, read back after each step
async def test_an_agent_sends_a_steps_page_its_figures(
    async_db_session: AsyncSession,
) -> None:
    """In no call: the page is made the first time, and its figures are
    replaced after, however long its title. A page of another kind is left
    as it is."""
    title = "Onboarding " * 10
    svc = PagesService(async_db_session, 1)
    await svc.add(PageIn(title="Goals", text="Ship"))

    with acting_as(1, "assistant", admin=False):
        made = result_data(await _send(title, 50))
        await _send(title.lower(), 51)
        other = await _send("Goals", 1)
        nothing = await tools.meeting_pages("send", [title])

    assert [p["kind"] for p in made["pages"]] == ["Text", "Steps"]
    _, page = await svc.pages()
    assert page.figures is not None
    assert page.figures["steps"][0]["parts"][0]["count"] == 51
    assert isinstance(other, Refused) and isinstance(nothing, Refused)


@pytest.mark.queryspy(allow_n_plus_one=True)  # one flow, read back after each step
@pytest.mark.parametrize(
    ("owner", "caller", "admin", "taken"),
    [
        (None, 1, True, True),
        (1, 1, True, True),
        (None, 1, False, False),
        (None, None, False, False),
    ],
    ids=["an admin", "an admin's own page", "a user", "nobody, in a call"],
)
async def test_whose_page_an_agent_sends_to(
    async_db_session: AsyncSession,
    owner: int | None,
    caller: int | None,
    admin: bool,
    taken: bool,
) -> None:
    """One with no owner, which every meeting can show, is an admin's."""
    svc = PagesService(async_db_session, owner)
    page = await svc.add(PageIn(title="Onboarding", board="steps"))

    with acting_as(caller, "assistant", admin=admin):
        sent = await _send("Onboarding", 51)

    assert isinstance(sent, Refused) is not taken
    assert (page.figures is not None) is taken


async def test_a_page_an_admins_agent_makes_is_one_of_overseers(
    async_db_session: AsyncSession,
) -> None:
    with acting_as(1, "assistant", admin=True):
        await _send("Onboarding", 51)

    pages = await PagesService(async_db_session, None).pages()
    assert [p.title for p in pages] == ["Onboarding"]


async def test_outside_a_call_there_is_none_to_leave() -> None:
    """Nor for a question nobody put to her, asked of her in the app."""
    with acting_as(1, "assistant"), asking(1, "question", 1):
        assert "leave_meeting" not in on_offer(("leave_meeting",))
        assert isinstance(await tools.leave_meeting(), Refused)
