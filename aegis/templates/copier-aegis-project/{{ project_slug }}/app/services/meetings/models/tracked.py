"""What a meeting proposed to the place its work is tracked
(``domains.tracked``): what the model sorts it into, the lines each card came
from, and how the last pass went. The cards themselves are the change
queue's; nothing here is what is tracked, which the tracker keeps."""

from __future__ import annotations

from pydantic import BaseModel
from pydantic import Field as Described
from sqlmodel import Field, SQLModel

from app.services.meetings.models.base import MOST_ERROR_CHARS
from app.services.meetings.models.notes import NoteItem


# A title's most, as the tracker takes one.
MOST_TITLE = 256


class SaidItem(NoteItem):
    """One new thing under an epic."""

    text: str = Described(
        min_length=1, max_length=MOST_TITLE, description="Its title, a few words"
    )
    body: str = Described(
        default="", description="What it is, for someone who was not there"
    )


class SaidEpic(NoteItem):
    """A topic, and the new things said under it."""

    text: str = Described(
        min_length=1,
        max_length=MOST_TITLE,
        description="The topic, two to six words; an open epic's title as listed",
    )
    body: str = Described(default="", description="What it covers, a sentence or two")
    source: str = Described(
        default="", description="Where it is tracked, as listed, if several are"
    )
    items: list[SaidItem] = Described(default_factory=list)


class SaidUpdate(NoteItem):
    """What was said of an item that is there already."""

    item: str = Described(description="The item's name, as listed")
    text: str = Described(description="What was said that adds to it")
    done: bool = Described(default=False, description="Said to be finished")


class SaidWork(BaseModel):
    """A meeting sorted into tracked work, as the model writes it."""

    epics: list[SaidEpic] = Described(default_factory=list)
    updates: list[SaidUpdate] = Described(default_factory=list)
    quiet: list[str] = Described(
        default_factory=list,
        description="Of the items listed as gone quiet, those not spoken of",
    )


class MeetingTracked(SQLModel, table=True):
    """How the last pass over a meeting went: what wrote it, or why it could
    not be."""

    __tablename__ = "meeting_tracked"

    meeting_id: int = Field(
        foreign_key="meeting.id", primary_key=True, ondelete="CASCADE"
    )
    error: str | None = Field(default=None, max_length=MOST_ERROR_CHARS)
    model_name: str | None = Field(default=None, max_length=255)


class MeetingTrackedChange(SQLModel, table=True):
    """A change a meeting proposed. ``change_id`` is no foreign key: a stack
    without the tracker has no change queue to point at."""

    __tablename__ = "meeting_tracked_change"

    change_id: int = Field(primary_key=True)
    meeting_id: int = Field(foreign_key="meeting.id", ondelete="CASCADE", index=True)
    # It asks whether an item gone quiet is still wanted.
    quiet: bool = False


class MeetingTrackedLine(SQLModel, table=True):
    """A transcript line a proposed change came from, in order: of the meeting
    that proposed it, or of an earlier one (an item gone quiet)."""

    __tablename__ = "meeting_tracked_line"

    change_id: int = Field(primary_key=True)
    line_id: int = Field(
        foreign_key="meeting_transcript_line.id",
        primary_key=True,
        ondelete="CASCADE",
        index=True,
    )
    ord: int
