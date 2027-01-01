"""Pages her tile shows in a call between answers (``domains.pages``): each
page defined once and tied to no meeting, and which of them a meeting
shows, held still or in turn."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, model_validator
from sqlalchemy import JSON, Column, Index, Text, false
from sqlmodel import Field, SQLModel

from app.core.figures import FIGURES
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
# The figures a page can draw in place of text (``domains.pages.boards``).
BoardName = Literal["", "bugs", "steps"]
# Each board as it is called where one is chosen or listed.
BOARDS: dict[str, str] = {"bugs": "Bugs board", "steps": "Steps"}

# How those counted in a part of a step stand, which is its color.
Standing = Literal["done", "under_way", "check", "missed", "waiting"]
# The most of each that can be read on a tile.
MOST_STEPS = 12
MOST_PARTS = 6
MOST_LABEL_CHARS = 40
MOST_NOTE_CHARS = 60


class MeetingPage(SQLModel, table=True):
    """A page her tile can show, the same in every meeting that shows it: a
    title over its text, or over her answer where the text is a question
    she is asked (``asks``; a page of only a title asks that), again each
    time round or after ``every_seconds``. Or a board of figures
    (``board``), drawn as they are: a steps board's are those last sent to
    it (``figures``, a ``StepsIn``)."""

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
    board: str = Field(
        default="", max_length=16, sa_column_kwargs={"server_default": ""}
    )
    figures: dict[str, Any] | None = Field(default=None, sa_column=Column(JSON))
    figures_at: datetime | None = Field(default=None)
    created_at: datetime = Field(default_factory=utcnow)


class PageIn(BaseModel):
    """A page as the API and Overseer's form send it (``MeetingPage``)."""

    title: str = ""
    text: str = ""
    asks: bool = False
    every_seconds: int = Field(default=0, ge=0)
    board: BoardName = ""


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


class BoardStat(BaseModel):
    """One large number on a board, over what it was a week before."""

    model_config = FIGURES

    label: str
    value: int
    was: int
    alarm: bool = False


class BoardRow(BaseModel):
    """A row of bars on a board, the oldest first."""

    model_config = FIGURES

    label: str
    values: list[int]


class StepPart(BaseModel):
    """How many at a step stand one way, by the sender's word for it
    ("booked"); ``standing`` picks its color."""

    model_config = FIGURES

    label: str = Field(min_length=1, max_length=MOST_LABEL_CHARS)
    count: int = Field(ge=0)
    standing: Standing


class BoardStep(BaseModel):
    """One step, and how everyone counted at it stands."""

    model_config = FIGURES

    label: str = Field(min_length=1, max_length=MOST_LABEL_CHARS)
    parts: list[StepPart] = Field(min_length=1, max_length=MOST_PARTS)


class StepsIn(BaseModel):
    """A steps page's figures as they are sent: its steps in order, and
    what they cover, with its dates ("Jan 4 to Jan 10")."""

    model_config = FIGURES

    steps: list[BoardStep] = Field(min_length=1, max_length=MOST_STEPS)
    note: str = Field(default="", max_length=MOST_NOTE_CHARS)

    @model_validator(mode="after")
    def _one_legend(self) -> Self:
        """Every step's parts share the tile's one legend."""
        stands = {(p.label, p.standing) for step in self.steps for p in step.parts}
        if len({label for label, _ in stands}) < len(stands):
            raise ValueError("a label stands for one standing in every step")
        if len(stands) > MOST_PARTS:
            raise ValueError(f"at most {MOST_PARTS} different part labels")
        return self


class Board(BaseModel):
    """What her tile draws for a board page: numbers over bars by week, or
    steps. ``note``: what the figures cover, or why not to rely on them."""

    model_config = FIGURES

    stats: list[BoardStat] = []
    rows: list[BoardRow] = []
    steps: list[BoardStep] = []
    note: str = ""


class TilePage(BaseModel):
    """A page as her tile draws it: its title over the card she drew for it
    (``card``, its id), its text, or a board of figures."""

    model_config = FIGURES

    title: str
    text: str
    card: str | None = None
    board: Board | None = None


class PagesShown(BaseModel):
    """What a meeting shows (``queries.shown``): its pages in order, each
    for ``seconds``."""

    model_config = ConfigDict(frozen=True)

    pages: list[MeetingPage]
    seconds: int
    bugs: Board | None = None  # read only where a page shows it
