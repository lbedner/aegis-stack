"""What a meeting proposed to the tracker, over HTTP: Overseer's admin reads
its cards, each with the lines it came from, and has it sorted again."""

from fastapi.testclient import TestClient
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.meetings.domains.tracked import service as tracked
from tests._audit import as_admin, as_stranger
from tests._meetings import held
from tests._meetings_tracked import proposed, synced_repo
from tests._session import in_turn

ADMIN = "/api/v1/meetings/admin"


@in_turn
async def test_an_admin_reads_a_meetings_cards_and_has_it_sorted_again(
    authenticated_client: TestClient,
    async_db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await synced_repo(async_db_session, monkeypatch)
    meeting, cards = await proposed(async_db_session)
    as_admin(authenticated_client)
    url = f"{ADMIN}/{meeting}/tracked"
    monkeypatch.setattr(tracked, "sorter", lambda: None)
    assert authenticated_client.post(url).status_code == 409
    written, runs = held(monkeypatch, tracked, "sorter", "SORTING")

    read = authenticated_client.get(url)
    asked = authenticated_client.post(url)

    assert read.status_code == 200, read.text
    assert [c["id"] for c in read.json()["cards"]] == [c.id for c in cards]
    said = [r for r in read.json()["cards"][1]["display"] if r["label"] == "Said"]
    assert [r["value"] for r in said] == ["Ada: The cats need a new vet."]
    assert asked.status_code == 202 and asked.json()["sorting"]
    assert authenticated_client.post(url).status_code == 409  # one at a time
    for run in runs:
        await run
    assert written == [meeting]
    assert authenticated_client.get(f"{ADMIN}/999/tracked").status_code == 404


def test_only_an_operator_reads_them_or_has_it_sorted(
    authenticated_client: TestClient,
) -> None:
    as_stranger(authenticated_client)
    url = f"{ADMIN}/1/tracked"
    assert authenticated_client.get(url).status_code == 403
    assert authenticated_client.post(url).status_code == 403
