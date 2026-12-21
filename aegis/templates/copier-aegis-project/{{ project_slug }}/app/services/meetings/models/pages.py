"""Pages her tile shows in a call between answers (``domains.pages``): each
page defined once and tied to no meeting, and which of them a meeting
shows, held still or in turn."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict
from sqlalchemy import JSON, Column, Index, Text
from sqlmodel import Field, SQLModel

from app.core.time import utcnow
from app.services.meetings.models.base import _OWNER_FK

# How long each page shows before the next, unless chosen otherwise, and
# the least it may be: a page swapped sooner cannot be read.
PAGE_SECONDS = 15
LEAST_PAGE_SECONDS = 5
MOST_TITLE_CHARS = 80


class MeetingPage(SQLModel, table=True):
    """A page her tile can show: a title over its text, the same in every
    meeting that shows it."""

    __tablename__ = "meeting_page"
    __table_args__ = (Index("ix_meeting_page_owner", "owner_user_id"),)

    id: int | None = Field(default=None, primary_key=True)
    owner_user_id: int | None = Field(
        default=None,
        foreign_key=_OWNER_FK,
        ondelete="CASCADE",
        description="Whose page it is; NULL on a project without auth",
    )
    title: str = Field(max_length=MOST_TITLE_CHARS)
    text: str = Field(default="", sa_type=Text)
    created_at: datetime = Field(default_factory=utcnow)


class MeetingPageChoice(SQLModel, table=True):
    """The pages a meeting shows, in order, each for ``seconds`` (one
    page is held still), kept as the meeting owner's; with no meeting, the
    owner's default for a meeting that chose none."""

    __tablename__ = "meeting_page_choice"
    __table_args__ = (
        Index("ix_meeting_page_choice_owner", "owner_user_id"),
        # One choice per meeting, whoever made it; any number of defaults
        # (no meeting), one per owner.
        Index("ix_meeting_page_choice_meeting", "meeting_id", unique=True),
    )

    id: int | None = Field(default=None, primary_key=True)
    owner_user_id: int | None = Field(
        default=None, foreign_key=_OWNER_FK, ondelete="CASCADE"
    )
    meeting_id: int | None = Field(
        default=None, foreign_key="meeting.id", ondelete="CASCADE"
    )
    page_ids: list[int] = Field(default_factory=list, sa_column=Column(JSON))
    seconds: int = Field(default=PAGE_SECONDS)


class PagesShown(BaseModel):
    """What a meeting shows (``queries.shown``): its pages in order, each
    for ``seconds``."""

    model_config = ConfigDict(frozen=True)

    pages: list[MeetingPage]
    seconds: int
