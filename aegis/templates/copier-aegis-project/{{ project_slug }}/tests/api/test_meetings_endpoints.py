"""Meetings over HTTP: asking the bot into a call starts it in the
background and answers at once; the meeting is then read back, what it came
to with it (its threads, each with the lines it cites), and the bot asked
to leave. Through ``authenticated_app_client`` so the suite runs with
and without the auth service."""

from fastapi.testclient import TestClient
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.meetings.domains.people.participants import keep_heard
from app.services.meetings.models import Commitment, MeetingStatus, Notes
from app.services.meetings.service import MeetingsService, transition
from tests._audit import as_admin, let_into_overseer
from tests._meetings import (
    MEET,
    docs_meeting,
    ended,
    hold_the_bot,
    hold_the_writer,
    someone_else,
)

MEETINGS = "/api/v1/meetings"
ADMIN = f"{MEETINGS}/admin"


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The meetings the bot was started on, without starting it."""
    return hold_the_bot(monkeypatch)


def test_asking_the_bot_in_starts_it_and_answers_at_once(
    authenticated_app_client: TestClient, started: list[int]
) -> None:
    response = authenticated_app_client.post(
        "/api/v1/meetings", json={"url": MEET, "bot_name": "Notes"}
    )

    assert response.status_code == 202, response.text
    meeting = response.json()
    assert meeting["status"] == "requested" and meeting["bot_name"] == "Notes"
    assert started == [meeting["id"]]
    # Read back in full, as the admin's read is: the notes and every line.
    read = authenticated_app_client.get(f"/api/v1/meetings/{meeting['id']}").json()
    assert read["meeting"]["url"] == MEET
    assert read["notes"] is None and read["transcript"] == []


def test_a_link_it_cannot_join_is_refused_and_nothing_starts(
    authenticated_app_client: TestClient, started: list[int]
) -> None:
    response = authenticated_app_client.post(
        "/api/v1/meetings", json={"url": "https://example.com/x"}
    )

    assert response.status_code == 422
    assert "Google Meet" in response.json()["detail"]
    assert started == []


def test_the_bot_can_be_asked_to_leave(
    authenticated_app_client: TestClient, started: list[int]
) -> None:
    meeting = authenticated_app_client.post("/api/v1/meetings", json={"url": MEET})
    meeting_id = meeting.json()["id"]

    response = authenticated_app_client.post(f"/api/v1/meetings/{meeting_id}/leave")

    # Not started yet, so there is no call to leave: it is over at once.
    assert response.status_code == 202
    assert response.json()["status"] == "left"


def test_an_unknown_meeting_is_not_found(
    authenticated_app_client: TestClient,
) -> None:
    assert authenticated_app_client.get("/api/v1/meetings/999").status_code == 404


async def _promised(session: AsyncSession, owner: int | None) -> int:
    """A meeting of ``owner``'s where Ada took something on."""
    meeting_id, _ = await ended(
        session,
        owner,
        ("Ada", "I'll send the deck."),
        notes=lambda ids: Notes(
            summary="-",
            commitments=[Commitment(text="Send the deck", owner="Ada", lines=ids)],
        ),
    )
    return meeting_id


async def test_a_meetings_threads_are_read_with_their_lines(
    authenticated_client: TestClient,
    async_db_session: AsyncSession,
    acting_owner_user_id: int | None,
) -> None:
    meeting_id = await _promised(async_db_session, acting_owner_user_id)
    sections = authenticated_client.get(f"{MEETINGS}/{meeting_id}/threads").json()
    (deck,) = next(s for s in sections if s["key"] == "commitments")["items"]
    assert (deck["text"], deck["speaker"]) == ("Send the deck", "Ada")
    assert deck["quotes"][0]["text"] == "I'll send the deck."


@pytest.mark.parametrize(
    ("method", "path"), [("GET", ""), ("GET", "/threads"), ("POST", "/leave")]
)
async def test_another_owners_meeting_is_not_found(
    authenticated_client: TestClient,
    async_db_session: AsyncSession,
    acting_owner_user_id: int | None,
    method: str,
    path: str,
) -> None:
    if acting_owner_user_id is None:
        pytest.skip("Without auth every meeting is the one owner's")
    theirs = await _promised(async_db_session, await someone_else(async_db_session))
    refused = authenticated_client.request(method, f"{MEETINGS}/{theirs}{path}")
    assert refused.status_code == 404


@pytest.fixture
def admin(
    authenticated_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> TestClient:
    """Overseer's admin, reading and changing every owner's meetings."""
    return as_admin(let_into_overseer(authenticated_client, monkeypatch))


async def _theirs(session: AsyncSession) -> tuple[int, list[int]]:
    """Another owner's meeting the bot has left: Ada said hi, for 42s."""
    meeting_id, lines = await ended(
        session,
        await someone_else(session),
        ("Ada", "Hi."),
        notes=lambda _: Notes(summary="Ada said hi."),
    )
    await keep_heard(session, meeting_id, {"Ada": 42.0})
    return meeting_id, lines


async def test_the_admin_reads_every_owners_meetings(
    authenticated_client: TestClient,
    async_db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Whoever Overseer lets in reads them: an admin, verified or not."""
    let_into_overseer(authenticated_client, monkeypatch)
    meeting_id, _ = await _theirs(async_db_session)

    response = authenticated_client.get(ADMIN)

    assert response.status_code == 200, response.text
    assert meeting_id in [m["id"] for m in response.json()]


async def test_one_meeting_comes_with_its_notes_transcript_and_what_was_heard(
    authenticated_client: TestClient,
    async_db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    let_into_overseer(authenticated_client, monkeypatch)
    meeting_id, lines = await _theirs(async_db_session)

    body = authenticated_client.get(f"{ADMIN}/{meeting_id}").json()
    threads = authenticated_client.get(f"{ADMIN}/{meeting_id}/threads")

    assert body["heard_seconds"] == {"Ada": 42.0}
    assert body["notes"]["summary"] == "Ada said hi."
    assert body["transcript"] == [
        {"id": lines[0], "speaker": "Ada", "at": 0.0, "text": "Hi."}
    ]
    assert "commitments" in [section["key"] for section in threads.json()]


async def test_the_admin_deletes_a_meeting_but_not_one_the_bot_is_in(
    admin: TestClient, async_db_session: AsyncSession
) -> None:
    done, _ = await _theirs(async_db_session)
    owner = await someone_else(async_db_session)
    live = await MeetingsService(async_db_session, owner).request(MEET)
    live_id: int = live.id  # type: ignore[assignment]
    await transition(
        async_db_session,
        live_id,
        MeetingStatus.IN_CALL,
        from_=(MeetingStatus.REQUESTED,),
    )

    assert admin.delete(f"{ADMIN}/{done}").status_code == 204
    assert admin.get(f"{ADMIN}/{done}").status_code == 404
    assert admin.delete(f"{ADMIN}/{live_id}").status_code == 409
    left = admin.post(f"{ADMIN}/{live_id}/leave")
    assert left.json()["status"] == "leaving"


async def test_the_admin_says_who_the_owner_is_and_rewrites_the_notes(
    admin: TestClient, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What the Flet Overseer does from its pane, as the htmx drawer does."""
    _, runs = hold_the_writer(monkeypatch)
    meeting_id = await docs_meeting(
        async_db_session, await someone_else(async_db_session)
    )

    picked = admin.post(f"{ADMIN}/{meeting_id}/me", json={"name": "Ada"})
    assert [item["text"] for item in picked.json()["mine"]] == ["Write the docs"]
    rewritten = admin.post(f"{ADMIN}/{meeting_id}/notes")
    assert rewritten.status_code == 202 and rewritten.json()["writing"]
    assert admin.post(f"{ADMIN}/{meeting_id}/notes").status_code == 409
    await runs[0]
