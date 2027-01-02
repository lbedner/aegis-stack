"""The Meetings page (``/meetings``): send the bot to a call, follow it
while it joins, and read what came out of it: the summary, my action
items first, then everyone's, then the transcript, each item jumping to
the line it came from. Through ``authenticated_client``, so it runs with
and without the auth service."""

from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.components.web_frontend.rendering import TZ_COOKIE
from app.components.web_frontend.routes import meetings as meetings_routes
from app.components.web_frontend.routes.meetings import send_and_open
from app.services.meetings import service as meetings_service
from app.services.meetings.domains.calendar.service import read_calendars
from app.services.meetings.domains.changes import shown_with
from app.services.meetings.models import (
    CAPTIONS,
    JOIN,
    LABEL,
    MISSED,
    ActionItem,
    MeetingBotStep,
    NoteItem,
    Notes,
)
from app.services.meetings.service import MeetingsService, email_of
from tests._meetings import (
    MEET,
    OTHER,
    STANDUP,
    THEIRS,
    Calendar,
    a_meeting,
    at,
    ended,
    hold_the_bot,
    hold_the_writer,
    parts_are,
)
from tests._session import statements
from tests.web.conftest import HX
from tests.web.dom import location, none, one, select, text
from tests.web.overseer import page_html


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The meetings the bot was started on, without starting it."""
    return hold_the_bot(monkeypatch)


@pytest.fixture
def finished(
    async_db_session: AsyncSession, acting_owner_user_id: int | None
) -> Callable[..., Awaitable[tuple[int, list[int]]]]:
    """A meeting the bot has left: Leonard asked, Ada promised, and the
    notes say so. Returns its id and its transcript's line ids."""

    async def make(me: str | None = "Leonard") -> tuple[int, list[int]]:
        meeting_id, lines = await ended(
            async_db_session,
            acting_owner_user_id,
            ("Leonard", "I'll book the room."),
            ("Ada", "And I write the docs."),
            notes=lambda lines: Notes(
                summary="Room and docs.",
                decisions=[NoteItem(text="Meet on Monday", lines=[lines[0]])],
                action_items=[
                    ActionItem(text="Book the room", owner="Leonard", lines=[lines[0]]),
                    ActionItem(text="Write the docs", owner="Ada", lines=[lines[1]]),
                ],
            ),
        )
        if me:
            svc = MeetingsService(async_db_session, acting_owner_user_id)
            await svc.set_me(meeting_id, me)
        return meeting_id, lines

    return make


def _ok(response: Any) -> str:
    """A write's answer, which must be 200."""
    assert response.status_code == 200, response.text
    return response.text


async def test_the_list_shows_each_meeting_and_how_many_items_are_mine(
    authenticated_client: TestClient, finished: Callable[..., Any]
) -> None:
    meeting_id, _ = await finished()

    html = page_html(authenticated_client, "/meetings")

    row = one(html, f"#meeting-{meeting_id}")
    assert "Left" in text(row)
    assert text(one(row, "[data-mine]")) == "1"
    assert one(row, "a").get("href") == f"/meetings/{meeting_id}"


async def test_a_meeting_row_names_untitled_calls_by_id_with_link_under_it(
    authenticated_client: TestClient,
    async_db_session: AsyncSession,
    acting_owner_user_id: int | None,
) -> None:
    """Every meeting row shows the meeting's name (its title, else
    ``Meeting <id>``) with its link underneath."""
    svc = MeetingsService(async_db_session, acting_owner_user_id)
    named = await svc.request(MEET, "Notes")
    named.title = "Weekly sync"
    async_db_session.add(named)
    await async_db_session.commit()
    unnamed = await svc.request(OTHER, "Notes")

    assert meetings_routes.row_of(unnamed, f"/meetings/{unnamed.id}")["meeting"] == {
        "label": f"Meeting {unnamed.id}",
        "url": f"/meetings/{unnamed.id}",
        "sub": OTHER,
    }
    assert meetings_routes.row_of(named, f"/meetings/{named.id}")["meeting"] == {
        "label": "Weekly sync",
        "url": f"/meetings/{named.id}",
        "sub": MEET,
    }

    html = page_html(authenticated_client, "/meetings")
    unnamed_cell = text(one(html, f"#meeting-{unnamed.id} td:first-child"))
    named_cell = text(one(html, f"#meeting-{named.id} td:first-child"))
    assert f"Meeting {unnamed.id}" in unnamed_cell and OTHER in unnamed_cell
    assert "Weekly sync" in named_cell and MEET in named_cell


async def test_choose_context_names_untitled_meetings_without_repeating_their_url(
    async_db_session: AsyncSession,
) -> None:
    """A meeting option in Overseer > Meetings > Pages reads ``Meeting <id>``
    when untitled and ``Meeting <id>: <title>`` when titled."""
    from app.components.web_frontend.meeting_pages import choose_context
    from app.services.meetings.service import PagesService

    svc = MeetingsService(async_db_session, None)
    named = await svc.request(MEET, "Notes")
    named.title = "Weekly sync"
    async_db_session.add(named)
    await async_db_session.commit()
    unnamed = await svc.request(OTHER, "Notes")

    context = await choose_context(PagesService(async_db_session, None))

    by_id = {item["id"]: item["name"] for item in context["meetings"]}
    assert by_id[unnamed.id] == f"Meeting {unnamed.id}"
    assert by_id[named.id] == f"Meeting {named.id}: Weekly sync"


def test_sending_the_bot_starts_it_and_opens_its_page(
    authenticated_client: TestClient, started: list[int]
) -> None:
    response = authenticated_client.post(
        "/meetings", data={"url": MEET, "bot_name": "Notes"}, headers=HX
    )

    assert response.status_code == 200, response.text
    assert len(started) == 1
    assert location(response) == f"/meetings/{started[0]}"


def test_a_link_it_cannot_join_is_said_and_nothing_starts(
    authenticated_client: TestClient, started: list[int]
) -> None:
    response = authenticated_client.post(
        "/meetings", data={"url": "https://example.com/x", "bot_name": "Notes"}
    )

    assert response.status_code == 422
    assert "Not a meeting link the bot can join" in response.text
    assert not started


@pytest.mark.parametrize(
    ("url", "agent"), [("https://example.com/x", ""), (MEET, "nobody")]
)
async def test_the_form_again_reads_the_agents_once(
    async_db_session: AsyncSession, started: list[int], url: str, agent: str
) -> None:
    """A link it cannot join, or an agent there is not: the form comes
    back with the agents the send already read, not read again."""
    with statements("FROM meeting_bot_account") as reads:
        response = await send_and_open(
            MeetingsService(async_db_session, None),
            url,
            "",
            "/meetings",
            lambda meeting_id: f"/meetings/{meeting_id}",
            agent or None,
        )

    assert response.status_code == 422
    assert len(reads) == 1


async def test_my_items_come_first_and_each_jumps_to_its_line(
    authenticated_client: TestClient, finished: Callable[..., Any]
) -> None:
    meeting_id, lines = await finished()

    html = page_html(authenticated_client, f"/meetings/{meeting_id}")

    assert text(one(html, "#meeting-summary")) == "Room and docs."
    mine = one(html, "#my-items")
    assert "Book the room" in text(mine) and "Write the docs" not in text(mine)
    assert one(mine, "a").get("href") == f"#line-{lines[0]}"
    everyone = text(one(html, "#all-items"))
    assert "Book the room" in everyone and "Write the docs" in everyone
    assert "Meet on Monday" in text(one(html, "#decisions"))
    assert "And I write the docs." in text(one(html, f"#line-{lines[1]}"))


async def test_what_the_bot_did_on_meets_page_shows_with_what_it_saw(
    authenticated_client: TestClient,
    finished: Callable[..., Any],
    async_db_session: AsyncSession,
) -> None:
    """A control it found by Meet's shortcut, or not at all, opens on
    the page's buttons as it saw them: what to look for it as now. Only
    what went wrong is marked; the rest is plain."""
    meeting_id, _ = await finished()
    async_db_session.add_all(
        [
            MeetingBotStep(meeting_id=meeting_id, step=JOIN, how=LABEL),
            MeetingBotStep(
                meeting_id=meeting_id, step=CAPTIONS, how=MISSED, seen="Show captions"
            ),
        ]
    )
    await async_db_session.commit()

    html = page_html(authenticated_client, f"/meetings/{meeting_id}")

    steps = one(html, "[data-bot-steps]")
    assert "Join" in text(steps)
    assert "Show captions" in text(one(steps, "details"))
    assert [t.get("data-tone") for t in select(steps, "[data-tone]")] == ["error"]


async def test_picking_who_i_am_changes_my_items_and_only_them(
    authenticated_client: TestClient, finished: Callable[..., Any]
) -> None:
    meeting_id, _ = await finished(me=None)
    url = f"/meetings/{meeting_id}"

    form = one(page_html(authenticated_client, url), "#my-items form")
    html = _ok(
        authenticated_client.post(form.get("hx-post"), data={"name": "Ada"}, headers=HX)
    )

    # The rest of the page stays where it is.
    assert form.get("hx-target") == form.get("hx-select") == "#my-items"
    assert "Write the docs" in text(one(html, "#my-items"))
    assert "Book the room" not in text(one(html, "#my-items"))


async def test_a_meeting_under_way_keeps_updating_and_a_done_one_stops(
    authenticated_client: TestClient,
    async_db_session: AsyncSession,
    acting_owner_user_id: int | None,
    finished: Callable[..., Any],
) -> None:
    live = await MeetingsService(async_db_session, acting_owner_user_id).request(MEET)
    done, _ = await finished()

    body = page_html(authenticated_client, f"/meetings/{live.id}/body")
    assert one(body, "#meeting-body-changes").get("hx-trigger") == "sse:changed"
    assert one(body, "[data-leave]") is not None

    body = page_html(authenticated_client, f"/meetings/{done}/body")
    none(body, "#meeting-body-changes")
    none(body, "[data-leave]")


async def test_a_meetings_page_is_rung_as_it_changes(
    authenticated_client: TestClient,
    async_db_session: AsyncSession,
    acting_owner_user_id: int | None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """From where it stood when the page was read; only for a meeting the
    caller may see."""
    rung: list[tuple[set[str], str]] = []

    async def rings(names: set[str], since: str) -> AsyncIterator[str]:
        rung.append((names, since))
        yield "event: changed\n\n"

    monkeypatch.setattr(meetings_routes, "rings", rings)
    svc = MeetingsService(async_db_session, acting_owner_user_id)
    meeting = await svc.request(MEET)
    page = page_html(authenticated_client, f"/meetings/{meeting.id}")
    url = one(page, "#meeting-body-changes").get("sse-connect") or ""

    assert "event: changed" in authenticated_client.get(url).text
    ((names, since),) = rung
    assert names == shown_with(meeting.id or 0) and url.endswith(f"?since={since}")
    assert authenticated_client.get("/meetings/0/events?since=0").status_code == 404
    odd = authenticated_client.get(url.partition("?")[0] + "?since=now")
    assert odd.status_code == 422


async def test_asking_it_to_leave_from_the_page(
    authenticated_client: TestClient,
    async_db_session: AsyncSession,
    acting_owner_user_id: int | None,
) -> None:
    meeting = await MeetingsService(async_db_session, acting_owner_user_id).request(
        MEET
    )

    body = _ok(authenticated_client.post(f"/meetings/{meeting.id}/leave", headers=HX))

    # Not started yet, so there is no call to leave: it is over at once.
    assert "Left" in text(one(body, "[data-status]"))


async def test_the_notes_can_be_written_again(
    authenticated_client: TestClient,
    finished: Callable[..., Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    meeting_id, _ = await finished()
    asked, runs = hold_the_writer(monkeypatch)

    body = _ok(authenticated_client.post(f"/meetings/{meeting_id}/notes", headers=HX))

    assert "Writing the notes" in text(one(body, "#meeting-notes"))
    assert one(body, "#meeting-body-changes").get("hx-trigger") == "sse:changed"
    await runs[0]
    assert asked == [meeting_id]


async def test_notes_being_written_are_not_started_again(
    authenticated_client: TestClient,
    finished: Callable[..., Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    meeting_id, _ = await finished()
    started, _ = hold_the_writer(monkeypatch)
    meetings_service.WRITING.add(meeting_id)

    response = authenticated_client.post(f"/meetings/{meeting_id}/notes", headers=HX)

    assert response.status_code == 409
    assert started == []
    body = page_html(authenticated_client, f"/meetings/{meeting_id}/body")
    none(body, '[hx-post$="/notes"]')


async def test_who_said_what_reads_at_a_glance(
    authenticated_client: TestClient,
    async_db_session: AsyncSession,
    acting_owner_user_id: int | None,
) -> None:
    """One speaker's lines run together under their name, which has their
    color, the same one their action items show them in."""
    meeting_id, lines = await ended(
        async_db_session,
        acting_owner_user_id,
        ("Ada", "One."),
        ("Ada", "Two."),
        ("Leonard", "I'll book it."),
        notes=lambda ids: Notes(
            summary="Booked.",
            action_items=[ActionItem(text="Book it", owner="Leonard", lines=[ids[2]])],
        ),
    )

    html = page_html(authenticated_client, f"/meetings/{meeting_id}")

    turns = select(html, "#meeting-transcript [data-turn]")
    assert [text(one(turn, "[data-speaker]")) for turn in turns] == ["Ada", "Leonard"]
    assert all(one(html, f"#line-{line}") is not None for line in lines)
    owner = one(html, "#all-items [data-owner]")
    assert text(owner) == "Leonard"
    # The theme's way: a small dot in the speaker's color, the name in text.
    ada, leonard = (one(turn, "[data-dot]").get("style") for turn in turns)
    assert (
        "--aegis-chart-" in leonard and one(owner, "[data-dot]").get("style") == leonard
    )
    assert ada != leonard


async def test_the_transcript_is_quick_to_get_up_and_down(
    authenticated_client: TestClient, finished: Callable[..., Any]
) -> None:
    """The house's ``data-scroll-to`` buttons, kept in view while reading:
    back to the notes, to the start, to the latest line."""
    meeting_id, _ = await finished()

    html = page_html(authenticated_client, f"/meetings/{meeting_id}")

    jumps = [
        b.get("data-scroll-to")
        for b in select(html, "#meeting-transcript [data-scroll-to]")
    ]
    assert jumps == [
        "#meeting-notes",
        "#meeting-transcript [data-turn]:first-child",
        "#meeting-transcript [data-turn]:last-child",
    ]


def test_an_unknown_meeting_is_not_found(authenticated_client: TestClient) -> None:
    assert authenticated_client.get("/meetings/987654").status_code == 404


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", ""),
        ("GET", "/body"),
        ("GET", "/events?since=0"),
        ("POST", "/leave"),
        ("POST", "/me"),
        ("POST", "/notes"),
    ],
)
async def test_someone_elses_meeting_is_not_found(
    authenticated_client: TestClient,
    async_db_session: AsyncSession,
    acting_owner_user_id: int | None,
    method: str,
    path: str,
) -> None:
    if acting_owner_user_id is None:
        pytest.skip("nobody signs in: every meeting is the install's")
    meeting_id = await a_meeting(async_db_session, THEIRS)

    answer = authenticated_client.request(method, f"/meetings/{meeting_id}{path}")

    assert answer.status_code == 404


def test_the_navbar_links_the_page(authenticated_client: TestClient) -> None:
    assert select(page_html(authenticated_client, "/meetings"), 'a[href="/meetings"]')


async def test_the_page_has_the_calendar_of_the_meetings_i_am_invited_to(
    authenticated_client: TestClient,
    async_db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    acting_owner_user_id: int | None,
) -> None:
    """A month of the agents' calendars in my time zone, moved a month at a
    time: every meeting on them without auth, else the invites I am on
    alone (the standup is Dana's and Leo's)."""
    me = await email_of(async_db_session, acting_owner_user_id)
    mine = (
        STANDUP.replace("standup@", "review@")
        .replace("SUMMARY:Standup", "SUMMARY:Review")
        .replace(MEET, OTHER)
    ) + f"ATTENDEE:mailto:{me or 'someone@example.com'}\n"
    calendar = Calendar(monkeypatch, STANDUP, mine)
    await read_calendars(async_db_session, calendar.read, at(18, 0))
    authenticated_client.cookies.set(TZ_COOKIE, "America/New_York")

    html = page_html(authenticated_client, "/meetings?month=2026-10")

    days = select(html, "#meetings-calendar [data-day]")
    assert len(days) == 35
    entries = select(html, '#meetings-calendar [data-day="2026-10-19"] [data-entry]')
    shown = {"Standup", "Review"} if acting_owner_user_id is None else {"Review"}
    said = " ".join(map(text, entries))
    assert {name for name in ("Standup", "Review") if name in said} == shown
    assert all("09:00" in text(entry) for entry in entries)
    [later] = select(html, "#meetings-calendar a[data-month-later]")
    assert "month=2026-11" in (later.get("href") or "")


async def test_the_calendar_and_the_activity_are_a_tab_each(
    authenticated_client: TestClient, finished: Callable[..., Any]
) -> None:
    """Under the send form: the calendar, shown first, and where the bot
    was sent. Moving a month swaps the card alone, inside its tab, so the
    tab stays open."""
    empty = page_html(authenticated_client, "/meetings")
    assert "No meetings yet" in text(one(empty, '[data-tab-panel="activity"]'))
    meeting_id, _ = await finished()

    html = page_html(authenticated_client, "/meetings")

    tabs = one(html, "[data-tabs]")
    assert [
        (text(tab), tab.get("aria-selected")) for tab in select(tabs, '[role="tab"]')
    ] == [("Calendar", "true"), ("Activity", "false")]
    calendar = one(tabs, '[data-tab-panel="calendar"]')
    activity = one(tabs, '[data-tab-panel="activity"]')
    assert calendar.get("hidden") is None
    assert activity.get("hidden") is not None

    month = one(calendar, "#meetings-calendar")
    none(month, "[data-tabs]")
    later = one(month, "a[data-month-later]")
    assert later.get("hx-target") == "#meetings-calendar"
    assert later.get("hx-select") == "#meetings-calendar"

    assert [text(th) for th in select(activity, "thead th")] == [
        "Meeting",
        "Requested",
        "Status",
        "Length",
        "Mine",
    ]
    one(activity, f"#meeting-{meeting_id}")
    none(calendar, f"#meeting-{meeting_id}")

    none(tabs, "form[data-send]")
    assert one(html, "form[data-send]").xpath("following::*[@data-tabs]")


async def test_the_transcript_copies_as_plain_lines(
    authenticated_client: TestClient,
    async_db_session: AsyncSession,
    acting_owner_user_id: int | None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Copied, a call reads as who said what and when, one line each
    ("Ada [00:00]: ..."): nothing of the page comes with it, not even the
    "What's this about?" each line offers."""
    from app.components.web_frontend.routes import meetings as page

    monkeypatch.setattr(page, "asks_about", lambda: True)
    meeting_id, _ = await ended(
        async_db_session,
        acting_owner_user_id,
        ("Ada", 'Is it "done" <yet>?'),
        ("Leonard", "Friday."),
    )

    html = page_html(authenticated_client, f"/meetings/{meeting_id}")

    button = one(html, "#meeting-transcript [data-copy-from]")
    lines = select(html, f"{button.get('data-copy-from')} [data-copy-line]")
    assert [line.get("data-copy-line") for line in lines] == [
        "Ada [00:00]",
        "Leonard [00:01]",
    ]
    # What each line says; the "What's this about?" beside it is not in it
    # (and app.js leaves out any button that is).
    assert [text(one(line, "[data-said]")) for line in lines] == [
        'Is it "done" <yet>?',
        "Friday.",
    ]
    assert select(html, "[data-about]")


async def test_a_line_asks_her_what_it_is_about(
    authenticated_client: TestClient,
    finished: Callable[..., Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every line can be asked "what is this about?": her answer opens under
    it on the asker's page alone, in a place the live re-read keeps."""
    from app.components.web_frontend.routes import meetings as page
    from app.services.meetings.models import LineAbout

    said = LineAbout(summary="Booking the **room**.")
    monkeypatch.setattr(page, "asks_about", lambda: True)
    monkeypatch.setattr(page, "line_about", AsyncMock(return_value=said))
    meeting_id, lines = await finished()
    asked = f"/meetings/{meeting_id}/lines/{lines[0]}/about"

    html = page_html(authenticated_client, f"/meetings/{meeting_id}")
    answer = _ok(authenticated_client.post(asked, headers=HX))

    assert one(html, f"#about-line-{lines[0]}").get("hx-preserve") is not None
    assert one(html, f'[data-about="{lines[0]}"]').get("hx-post") == asked
    assert text(one(answer, "[data-about-answer] strong")) == "room"


async def test_a_line_naming_a_part_offers_what_it_is(
    authenticated_client: TestClient,
    async_db_session: AsyncSession,
    acting_owner_user_id: int | None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A line that names a part of the system gets a chip asking her what it
    is, once a turn: the part rides the ask, so she answers about it."""
    from app.components.web_frontend.routes import meetings as page
    from app.core.parts import Category

    monkeypatch.setattr(page, "asks_about", lambda: True)
    parts_are(monkeypatch, scheduler=Category.COMPUTE, cache=Category.DATA)
    meeting_id, lines = await ended(
        async_db_session,
        acting_owner_user_id,
        ("Leonard", "The scheduler stalled again."),
        ("Leonard", "Yes, the scheduler."),
        ("Ada", "Redis too."),
        notes=lambda lines: Notes(summary="Stalls."),
    )

    html = page_html(authenticated_client, f"/meetings/{meeting_id}")

    asked = f"/meetings/{meeting_id}/lines/{lines[0]}/about?part=component%3Ascheduler"
    chip = one(html, f'#line-{lines[0]} [data-part="component:scheduler"]')
    assert (chip.get("hx-post"), text(chip)) == (asked, "Scheduler: what it is")
    none(html, f"#line-{lines[1]} [data-part]")
    assert text(one(html, f'#line-{lines[2]} [data-part="component:cache"]')) == (
        "Redis: what it is"
    )


async def test_the_card_she_draws_shows_in_her_answer(
    authenticated_client: TestClient,
    finished: Callable[..., Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The card her answer drew (a part's wiring, where a line names one)
    is drawn full size under the line, as the chat draws it."""
    chat_card = pytest.importorskip("app.services.ai.models.chat_card")
    from app.components.web_frontend.routes import meetings as page
    from app.core.db import get_async_session
    from app.services.meetings.models import LineAbout
    from tests.web.cards import PAYLOADS

    async with get_async_session() as session:
        card = chat_card.ChatCard(
            conversation_id="c1", kind="table", payload=PAYLOADS["table"]
        )
        session.add(card)
        card_id = card.id

    said = LineAbout(summary="The workers.", card_id=card_id)
    monkeypatch.setattr(page, "line_about", AsyncMock(return_value=said))
    meeting_id, lines = await finished()

    answer = _ok(
        authenticated_client.post(
            f"/meetings/{meeting_id}/lines/{lines[0]}/about", headers=HX
        )
    )

    assert one(answer, '[data-about-answer] [data-card="table"]') is not None
