"""Pages her tile shows in a call between answers (``domains.pages``): each
page defined once and tied to no meeting, and which of them a meeting
shows, held still or in turn."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict
from sqlalchemy import JSON, Column, Index, Text, false
from sqlmodel import Field, SQLModel

from app.core.time import utcnow
from app.services.meetings.models.base import _OWNER_FK

# How long each page shows before the next, unless chosen otherwise, and
# the least it may be: a page swapped sooner cannot be read.
PAGE_SECONDS = 15
LEAST_PAGE_SECONDS = 5
# The least between two asks of one page: each is a turn of her model, and a
# page held still, or in a short round, would have her at it without end.
LEAST_ASK_SECONDS = 60
MOST_TITLE_CHARS = 80


class MeetingPage(SQLModel, table=True):
    """A page her tile can show, the same in every meeting that shows it: a
    title over its text, or over her answer where the text is a question
    she is asked (``asks``; a page of only a title asks that), again each
    time round or after ``every_seconds``."""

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
    asks: bool = Field(default=False, sa_column_kwargs={"server_default": false()})
    every_seconds: int = Field(default=0, sa_column_kwargs={"server_default": "0"})
    created_at: datetime = Field(default_factory=utcnow)


class PageIn(BaseModel):
    """A page as the API and Overseer's form send it (``MeetingPage``)."""

    title: str = ""
    text: str = ""
    asks: bool = False
    every_seconds: int = Field(default=0, ge=0)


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
