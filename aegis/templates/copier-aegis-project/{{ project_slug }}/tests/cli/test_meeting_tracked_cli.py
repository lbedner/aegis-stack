"""``meetings tracked``: what a meeting proposed to the tracker, from the
terminal, and the meeting sorted again."""

import click
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.cli import meeting_tracked as cli
from app.services.meetings.domains.tracked import service as tracked
from app.services.meetings.service import MeetingsService
from tests._meetings import MEET
from tests._meetings_tracked import proposed, synced_repo
from tests._session import in_turn, opens


@in_turn
async def test_a_meetings_cards_are_shown_and_it_is_sorted_again(
    async_db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(cli, "get_async_session", opens(async_db_session))
    await synced_repo(async_db_session, monkeypatch)
    meeting, (epic, item) = await proposed(async_db_session)
    written: list[int] = []

    async def sort(meeting_id: int) -> None:
        written.append(meeting_id)

    monkeypatch.setattr(tracked, "sorter", lambda: sort)
    await cli.tracked(meeting, again=False)
    shown = capsys.readouterr().out
    assert written == []
    assert f"{epic.id}  New milestone" in shown and f"{item.id}  New item" in shown
    assert "Said: Ada: The cats need a new vet." in shown

    await cli.tracked(meeting, again=True)
    assert written == [meeting]

    live = await MeetingsService(async_db_session, None).request(MEET, "Notes")
    for refused, again in ((live.id or 0, True), (999, True), (999, False)):
        with pytest.raises(click.exceptions.Exit):
            await cli.tracked(refused, again=again)
    assert "No meeting 999" in capsys.readouterr().out
    monkeypatch.setattr(tracked, "sorter", lambda: None)
    with pytest.raises(click.exceptions.Exit):
        await cli.tracked(meeting, again=True)
    assert written == [meeting]
