"""Tracker tables: where work is tracked, its milestones, its items.

``key`` is the provider's own name for a milestone or an item in its source
(an issue's number on GitHub). An item names its milestone and its parent by
that key, not by row: a provider sends them in its own order, so one may be
kept before what it names.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel
from sqlalchemy import JSON, CheckConstraint, Index, UniqueConstraint
from sqlmodel import Field, SQLModel

from app.core.figures import FIGURES
from app.core.time import utcnow

State = Literal["open", "closed"]
_STATES = "state IN ('open', 'closed')"


class TrackerSource(SQLModel, table=True):
    """One place work is tracked: a GitHub repo. The app's, not a user's:
    ``owner_user_id`` is only whose connected account it is read with."""

    __tablename__ = "tracker_source"
    __table_args__ = (
        UniqueConstraint(
            "provider", "location", name="uq_tracker_source_provider_location"
        ),
    )

    id: int | None = Field(default=None, primary_key=True)
    provider: str = Field(max_length=32)
    # Where, as the provider names it: ``owner/repo`` on GitHub.
    location: str = Field(max_length=255)
    owner_user_id: int | None = None
    # How far the provider has read, in its own words.
    cursor: dict[str, Any] = Field(default_factory=dict, sa_type=JSON)
    synced_at: datetime | None = None
    # Why the last sync failed; None once one works.
    error: str | None = None
    created_at: datetime = Field(default_factory=utcnow)


class SourceRow(SQLModel):
    """A source as it is shown: all but how far it has read."""

    id: int
    provider: str
    location: str
    owner_user_id: int | None
    synced_at: datetime | None
    error: str | None
    created_at: datetime


class MilestoneFields(SQLModel):
    """A milestone as a provider returns it."""

    key: str = Field(max_length=128)
    title: str
    description: str | None = None
    state: str = Field(default="open", max_length=16)
    due_on: date | None = None
    # The provider's counts: right even where not every item is kept yet.
    open_items: int = 0
    closed_items: int = 0
    url: str | None = Field(default=None, max_length=2048)
    opened_at: datetime | None = None
    updated_at: datetime | None = None
    closed_at: datetime | None = None


class TrackerMilestone(MilestoneFields, table=True):
    """A source's milestone, as last read."""

    __tablename__ = "tracker_milestone"
    __table_args__ = (
        UniqueConstraint("source_id", "key", name="uq_tracker_milestone_source_key"),
        CheckConstraint(_STATES, name="ck_tracker_milestone_state"),
    )

    id: int | None = Field(default=None, primary_key=True)
    source_id: int = Field(foreign_key="tracker_source.id")


class ItemFields(SQLModel):
    """An item as a provider returns it."""

    key: str = Field(max_length=128)
    title: str
    body: str | None = None
    state: str = Field(default="open", max_length=16)
    author: str | None = Field(default=None, max_length=255)
    labels: list[str] = Field(default_factory=list, sa_type=JSON)
    assignees: list[str] = Field(default_factory=list, sa_type=JSON)
    milestone_key: str | None = Field(default=None, max_length=128)
    # An epic is an item others name here.
    parent_key: str | None = Field(default=None, max_length=128)
    url: str | None = Field(default=None, max_length=2048)
    # The provider's times, not this app's.
    opened_at: datetime | None = None
    updated_at: datetime | None = None
    closed_at: datetime | None = None
    # GitHub's, in its list of issues: kept, but not work to do.
    pull_request: bool = False
    # What only one provider has: ``draft`` and ``merged_at`` on GitHub.
    extra: dict[str, Any] = Field(default_factory=dict, sa_type=JSON)


class TrackerItem(ItemFields, table=True):
    """A source's issue or pull request, as last read."""

    __tablename__ = "tracker_item"
    __table_args__ = (
        UniqueConstraint("source_id", "key", name="uq_tracker_item_source_key"),
        CheckConstraint(_STATES, name="ck_tracker_item_state"),
        Index("ix_tracker_item_source_state", "source_id", "state"),
        Index("ix_tracker_item_source_milestone", "source_id", "milestone_key"),
        Index("ix_tracker_item_updated", "updated_at"),
        # The health check's count, off the index alone.
        Index("ix_tracker_item_pull_request_state", "pull_request", "state"),
    )

    id: int | None = Field(default=None, primary_key=True)
    source_id: int = Field(foreign_key="tracker_source.id")


class TrackerCounts(BaseModel):
    """What the tracker holds, pull requests left out."""

    model_config = FIGURES

    sources: int
    milestones: int
    open_items: int
    closed_items: int
    last_sync: datetime | None


class BugWeeks(BaseModel):
    """Bugs open now and a week ago, and those opened and closed in each of
    the last weeks, the oldest first; ``synced``: any source was ever read."""

    model_config = FIGURES

    open: int
    open_before: int
    opened: list[int]
    closed: list[int]
    synced: bool
