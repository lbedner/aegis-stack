"""What a provider is to the tracker: how it names a place, and how it reads
one. ``PROVIDERS`` (``registry``) lists them."""

from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from app.services.tracker.models import ItemFields, MilestoneFields, TrackerSource


class SourceNameError(ValueError):
    """Not a place the provider could read, or no such provider."""


class FetchError(Exception):
    """A provider could not be read, with why, to show."""


@dataclass
class Fetched:
    """Some of what changed at a source, and its ``cursor`` once that is
    kept. ``every_milestone``: these are all there are, so one kept here and
    missing there is gone."""

    cursor: dict[str, Any]
    milestones: list[MilestoneFields] = field(default_factory=list)
    every_milestone: bool = False
    items: list[ItemFields] = field(default_factory=list)


@dataclass(frozen=True)
class Provider:
    """``locate`` is a place as typed made the one way it is kept, or a
    ``SourceNameError``; ``configured`` the places its ``setting`` names;
    ``connected`` a user's own token there, if they connected an account;
    ``fetch`` what changed since the source's cursor, a part at a time, so
    what was read before a failure is kept."""

    name: str
    setting: str
    locate: Callable[[str], str]
    configured: Callable[[], list[str]]
    connected: Callable[[int | None], Awaitable[str | None]]
    fetch: Callable[[TrackerSource], AsyncGenerator[Fetched]]
