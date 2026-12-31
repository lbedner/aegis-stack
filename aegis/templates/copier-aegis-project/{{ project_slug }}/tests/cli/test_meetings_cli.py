"""What ``meetings`` prints in the terminal: a meeting, what a search found
and a series, each as the pages read it."""

import pytest
import typer

from app.cli.meetings import describe, found, say_how_it_ended, series_lines
from app.core.time import utcnow
from app.services.meetings.models import (
    ActionItem,
    MeetingSeries,
    MeetingStatus,
    NoteItem,
    Notes,
    SeriesRecord,
    ThreadItem,
    ThreadSection,
    TranscriptRow,
)
from app.services.meetings.service import NOTHING_FOUND, SearchHit
from tests._cli import invoke
from tests._meetings import MEET
from tests._meetings import record as shared_record


def test_it_refuses_a_link_it_cannot_join() -> None:
    result = invoke(["meetings", "join", "https://example.com/meeting"])

    assert result.exit_code == 1
    assert "Google Meet, Microsoft Teams or Zoom" in result.output


def test_only_a_meeting_that_broke_fails_the_command(
    capsys: pytest.CaptureFixture[str],
) -> None:
    meeting = shared_record().meeting

    meeting.status, meeting.failure_reason = MeetingStatus.CUT_OFF, "It slept"
    say_how_it_ended(meeting)
    meeting.status, meeting.failure_reason = MeetingStatus.FAILED, "Page crashed"
    with pytest.raises(typer.Exit):
        say_how_it_ended(meeting)

    said = capsys.readouterr().out
    assert "Cut off" in said and "It slept" in said and "Page crashed" in said


def test_it_shows_a_meeting_as_the_pages_read_it() -> None:
    """``meetings show`` prints the service's read: the status as the pages
    say it, how long the bot was in, who was heard, and the transcript."""
    record = shared_record(
        transcript=[TranscriptRow(id=1, speaker="Ada", at=61.0, text="Hello.")],
        length="01:30",
    )

    shown = "\n".join(describe(record))

    for part in ("Status: Left", "01:30", "Ada 42s", "01:01", "Ada: Hello."):
        assert part in shown


def test_it_shows_a_meeting_s_notes_before_its_transcript() -> None:
    """``meetings show`` prints the notes as they read: the summary, then
    each part's points with whose they are and when they are due."""
    notes = Notes(
        summary="Shipping slips a week.",
        decisions=[NoteItem(text="Ship on Friday.")],
        action_items=[ActionItem(text="Book the room.", owner="Ada", due="Monday")],
    )
    shown = "\n".join(describe(shared_record(notes=notes)))

    for part in ("Summary", "Shipping slips", "Decisions", "Ship on Friday."):
        assert part in shown
    assert "Book the room. (Ada, due Monday)" in shown
    assert shown.index("Ship on Friday.") < shown.index("No transcript yet.")


def test_it_prints_what_a_search_found() -> None:
    """``meetings search`` prints each hit with its meeting, its part, and
    for a line who said it and how far into the call."""
    asked = utcnow()
    hits = [
        SearchHit(
            meeting_id=7,
            meeting_url=MEET,
            requested_at=asked,
            part="Transcript",
            speaker="Ada",
            line_id=1,
            at=61.0,
            text="We ship Friday.",
        ),
        SearchHit(
            meeting_id=8,
            meeting_url=MEET,
            requested_at=asked,
            part="Decisions",
            speaker=None,
            line_id=None,
            at=None,
            text="Ship on Friday.",
        ),
    ]

    shown = found(hits)

    assert "Meeting 7" in shown[0] and "01:01" in shown[0]
    assert "Ada: We ship Friday." in shown[0]
    assert "Meeting 8" in shown[1] and "Decisions: Ship on Friday." in shown[1]
    assert found([]) == [f"[dim]{NOTHING_FOUND}[/dim]"]


def test_it_shows_a_series_as_it_reads() -> None:
    """``meetings series ID`` prints the series' headline, its run over
    time, what it keeps coming back to with where each stands, and its
    meetings."""
    point = ThreadItem(text="Ship on Friday.", quotes=[], meeting_id=9)
    theme = ThreadItem(text="Hiring.", quotes=[], meeting_id=9, status="open")
    record = SeriesRecord(
        series=MeetingSeries(id=3, link=MEET, summary="Shipping slips."),
        name="Standup",
        meetings=[9, 4],
        over_time=[ThreadSection(key="settled", title="Settled", items=[point])],
        sections=[ThreadSection(key="themes", title="Themes", items=[theme])],
        writing=False,
        can_write=False,
    )

    shown = "\n".join(series_lines(record))

    for part in ("Series 3  Standup", "Shipping slips.", "Settled", "Ship on Friday."):
        assert part in shown
    assert "Hiring. (open)" in shown and "Meetings: 9, 4" in shown
