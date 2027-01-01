"""Overseer > Meetings > Pages: the pages her tile shows in a call between
answers, a list with New page over it; each made and edited in the one
modal, removed from its row; and which of them every meeting shows by
default, or one meeting shows of its own, chosen in the modal too."""

from fastapi.testclient import TestClient
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.components.web_frontend import overseer_meetings
from app.services.meetings.service import PageIn, PagesService, asks_about
from tests._meetings import a_meeting
from tests.web.conftest import HX
from tests.web.dom import location, one, select, table_text, text, triggers
from tests.web.overseer import MEETINGS, overseer_with, page_html

PAGES = overseer_meetings.PAGES
PARTIALS = f"{overseer_meetings.PARTIALS}/pages"


overseer = overseer_with(services=[MEETINGS])


def _saved(response: object) -> None:
    """A dialog form that worked: the modal closes and the tab is shown
    again, with what changed in it."""
    assert location(response) == PAGES and "dialog:close" in triggers(response)


@pytest.mark.queryspy(allow_n_plus_one=True)  # one flow, read back after each step
async def test_pages_are_a_list_made_and_edited_in_the_modal(
    overseer: TestClient, async_db_session: AsyncSession
) -> None:
    empty = page_html(overseer, PAGES)
    assert "No pages yet" in empty
    form = one(overseer.get(one(empty, "[data-page-new]").get("hx-get")).text, "form")
    assert form.get("hx-post") == PARTIALS

    _saved(overseer.post(PARTIALS, data={"title": "Top bugs", "text": "x"}, headers=HX))
    _saved(overseer.post(PARTIALS, data={"title": "Goals"}, headers=HX))
    bugs, goals = [p.id for p in await PagesService(async_db_session, None).pages()]
    listed = page_html(overseer, PAGES)
    assert [r["Title"] for r in table_text(listed)] == ["Top bugs", "Goals"]

    editing = overseer.get(f"{PARTIALS}/{goals}/edit").text
    assert one(editing, "input[name=title]").get("value") == "Goals"
    _saved(
        overseer.post(
            f"{PARTIALS}/{goals}",
            data={"title": "Goals", "text": "Ship", "asks": "on", "every_seconds": 300},
            headers=HX,
        )
    )
    asking = overseer.get(f"{PARTIALS}/{goals}/edit").text
    assert one(asking, "input[name=every_seconds]").get("value") == "300"
    assert one(asking, "input[name=asks]").get("checked") is not None
    new = overseer.get(f"{PARTIALS}/new").text  # offered where she can answer
    assert len(select(new, "input[name=asks]")) == asks_about()
    kinds = [r["Kind"] for r in table_text(page_html(overseer, PAGES))]
    assert kinds == ["Text", "Question, every 5m"]
    assert "Ship" in text(one(page_html(overseer, PAGES), f"#meeting-page-{goals}"))
    for refused in (
        overseer.post(PARTIALS, data={"title": " ", "text": "kept"}, headers=HX),
        overseer.post(f"{PARTIALS}/{goals}", data={"title": ""}, headers=HX),
    ):  # said in the modal, the form kept to fix
        assert refused.status_code == 422 and "needs a title" in refused.text
        one(refused.text, "form[hx-post]")

    removed = overseer.delete(f"{PARTIALS}/{goals}", headers=HX)
    assert [r["Title"] for r in table_text(removed.text)] == ["Top bugs"]
    one(removed.text, f"#meeting-page-{bugs}")


@pytest.mark.queryspy(allow_n_plus_one=True)  # one flow, read back after each step
async def test_which_pages_a_meeting_shows_is_chosen_in_the_modal(
    overseer: TestClient, async_db_session: AsyncSession
) -> None:
    meeting = await a_meeting(async_db_session)
    svc = PagesService(async_db_session, None)
    bugs, goals = (
        (await svc.add(PageIn(title="Top bugs", text=""))).id,
        (await svc.add(PageIn(title="Goals", text=""))).id,
    )
    opener = one(page_html(overseer, PAGES), "[data-pages-choose]")
    form = one(overseer.get(opener.get("hx-get")).text, "form")
    assert form.get("hx-post") == f"{PARTIALS}/choice"

    _saved(
        overseer.post(
            f"{PARTIALS}/choice", data={"page_ids": [bugs], "seconds": 15}, headers=HX
        )
    )
    _saved(
        overseer.post(
            f"{PARTIALS}/choice",
            data={"page_ids": [bugs, goals], "seconds": 20, "meeting_id": meeting},
            headers=HX,
        )
    )
    chosen = [text(c) for c in select(page_html(overseer, PAGES), "[data-choice]")]
    assert chosen == [
        "Default: Top bugs",
        f"Meeting {meeting}: Top bugs, Goals, every 20s",
    ]

    reset = overseer.delete(
        f"{PARTIALS}/choice", params={"meeting_id": meeting}, headers=HX
    )
    assert [text(c) for c in select(reset.text, "[data-choice]")] == [
        "Default: Top bugs"
    ]


async def test_a_bugs_board_is_chosen_in_the_page_modal(
    overseer: TestClient, async_db_session: AsyncSession
) -> None:
    pytest.importorskip("app.services.tracker")

    assert "Bugs board" in overseer.get(f"{PARTIALS}/new").text
    _saved(overseer.post(PARTIALS, data={"title": "Bugs", "board": "bugs"}, headers=HX))

    pages = await PagesService(async_db_session, None).pages()
    assert [p.board for p in pages] == ["bugs"]


async def test_a_steps_page_is_made_in_the_page_modal(
    overseer: TestClient, async_db_session: AsyncSession
) -> None:
    _saved(
        overseer.post(
            PARTIALS, data={"title": "Onboarding", "board": "steps"}, headers=HX
        )
    )

    (page,) = await PagesService(async_db_session, None).pages()
    modal = overseer.get(f"{PARTIALS}/{page.id}/preview").text
    assert "No figures sent yet" in one(modal, "iframe").get("srcdoc")


async def test_a_page_is_previewed_from_its_row(
    overseer: TestClient, async_db_session: AsyncSession
) -> None:
    svc = PagesService(async_db_session, None)
    made = await svc.add(PageIn(title="Goals", text="Ship"))

    modal = overseer.get(f"{PARTIALS}/{made.id}/preview").text
    assert "Ship" in one(modal, "iframe").get("srcdoc")
