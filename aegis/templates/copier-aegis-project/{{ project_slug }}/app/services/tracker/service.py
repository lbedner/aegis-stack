"""The tracker's surface: the places work is tracked, keeping each in sync,
and reading what they hold. The tracker is the app's, not a user's: who may
reach it is the caller's to check. Callers outside the service import from
here, never from ``domains`` or ``adapters``.
"""

from sqlalchemy import delete
from sqlmodel import col
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.db import insert
from app.services.tracker import queries
from app.services.tracker.adapters.base import SourceNameError
from app.services.tracker.adapters.registry import PROVIDERS, provider_for
from app.services.tracker.domains.about import (
    About,
    about,
    item_of,
    item_ref,
    milestone_awaited,
)
from app.services.tracker.domains.agents import (
    DEFAULT_AGENT_MODULES,
    DEFAULT_AGENT_TOOLS,
    tracker_module_definition,
)
from app.services.tracker.domains.changes import (
    CLOSE_ITEM,
    COMMENT,
    EDIT_MILESTONE,
    MOVE_ITEM,
    NEW_ITEM,
    NEW_MILESTONE,
    source_called,
)
from app.services.tracker.domains.sync import (
    SYNCED,
    SyncFailedError,
    SyncUnderWayError,
    sync_source,
)
from app.services.tracker.models import (
    BugWeeks,
    SourceRow,
    State,
    TrackerCounts,
    TrackerItem,
    TrackerMilestone,
    TrackerSource,
)
from app.services.tracker.queries import bug_weeks, item_counts

# What a list holds unless told, and at most.
ITEMS, MOST_ITEMS = 50, 500
# As many as a list passes over: more than any holds, and few enough for a
# database to count to.
MOST_PASSED = 1_000_000_000

__all__ = [
    "About",
    "CLOSE_ITEM",
    "COMMENT",
    "DEFAULT_AGENT_MODULES",
    "DEFAULT_AGENT_TOOLS",
    "EDIT_MILESTONE",
    "ITEMS",
    "BugWeeks",
    "MOST_ITEMS",
    "MOVE_ITEM",
    "NEW_ITEM",
    "NEW_MILESTONE",
    "SYNCED",
    "SourceConfiguredError",
    "SourceNameError",
    "SourceNotFoundError",
    "SourceRow",
    "State",
    "SyncFailedError",
    "SyncUnderWayError",
    "TrackerCounts",
    "TrackerItem",
    "TrackerMilestone",
    "TrackerService",
    "TrackerSource",
    "about",
    "bug_weeks",
    "item_counts",
    "item_of",
    "item_ref",
    "milestone_awaited",
    "source_called",
    "tracker_module_definition",
]


class SourceNotFoundError(LookupError):
    """No source by that id."""


class SourceConfiguredError(Exception):
    """A source the settings name, so removed there or not at all."""


class TrackerService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def sources(self) -> list[TrackerSource]:
        """Every source, those the settings name among them from now on."""
        found = await queries.every_source(self.db)
        kept = {(source.provider, source.location) for source in found}
        named = [
            {"provider": provider.name, "location": location}
            for provider in PROVIDERS.values()
            for location in provider.configured()
            if (provider.name, location) not in kept
        ]
        if not named:
            return found
        # Another process may be at the same.
        statement = insert(self.db, TrackerSource).values(named)
        await self.db.execute(statement.on_conflict_do_nothing())
        await self.db.commit()
        return await queries.every_source(self.db)

    async def counts(self, sources: list[TrackerSource] | None = None) -> TrackerCounts:
        """What the tracker holds, over every source (``sources``, where the
        caller has read them)."""
        if sources is None:
            sources = await self.sources()
        return await queries.tracker_counts(self.db, sources)

    async def add_source(
        self, provider: str, location: str, owner_user_id: int | None = None
    ) -> TrackerSource:
        """The place at ``location``, kept from the next sync on. One already
        kept passes to ``owner_user_id`` only where they connected an account
        to read it with, so adding it again never takes a working one away."""
        found = provider_for(provider)
        where = found.locate(location)
        connected = await found.connected(owner_user_id) is not None
        source = await queries.source_at(self.db, provider, where)
        if source is None:
            source = TrackerSource(provider=provider, location=where)
        if connected or source.owner_user_id is None:
            source.owner_user_id = owner_user_id
        self.db.add(source)
        await self.db.commit()
        return source

    async def _source(self, source_id: int) -> TrackerSource:
        source = await self.db.get(TrackerSource, source_id)
        if source is None:
            raise SourceNotFoundError(f"No source {source_id}")
        return source

    async def remove_source(self, source_id: int) -> None:
        """The source and all it held here; nothing changes where it is."""
        source = await self._source(source_id)
        provider = provider_for(source.provider)
        if source.location in provider.configured():
            raise SourceConfiguredError(
                f"{source.location} is named in {provider.setting}: take it out there"
            )
        for model in (TrackerItem, TrackerMilestone):
            await self.db.execute(
                delete(model).where(col(model.source_id) == source_id)
            )
        await self.db.delete(source)
        await self.db.commit()

    async def sync(self, source_id: int) -> TrackerSource:
        """Read one source again now; ``SyncFailedError`` says why not, and
        ``SyncUnderWayError`` that one under way reads it once more."""
        return await sync_source(self.db, await self._source(source_id))

    async def milestones(
        self, source_id: int | None = None, state: State | None = None
    ) -> list[TrackerMilestone]:
        """Milestones, the soonest due first."""
        return await queries.milestones(self.db, source_id, state)

    async def items(
        self,
        *,
        source_id: int | None = None,
        state: State | None = None,
        milestone: str | None = None,
        number: int | None = None,
        label: str | None = None,
        assignee: str | None = None,
        text: str | None = None,
        pull_requests: bool = False,
        limit: int = ITEMS,
        offset: int = 0,
        bodies: bool = True,
    ) -> list[TrackerItem]:
        """Items, the last changed first; pull requests only when asked, and
        without ``bodies`` their ``body`` and ``extra`` are not to be read."""
        return await queries.items(
            self.db,
            source_id=source_id,
            state=state,
            milestone=milestone,
            number=number,
            label=label,
            assignee=assignee,
            text=text,
            pull_requests=pull_requests,
            limit=min(limit, MOST_ITEMS),
            offset=min(offset, MOST_PASSED),
            bodies=bodies,
        )

    async def count_items(
        self,
        *,
        source_id: int | None = None,
        state: State | None = None,
        milestone: str | None = None,
        number: int | None = None,
        label: str | None = None,
        assignee: str | None = None,
        text: str | None = None,
        pull_requests: bool = False,
    ) -> int:
        """How many items match the same filters ``items`` accepts."""
        return await queries.count_items(
            self.db,
            source_id=source_id,
            state=state,
            milestone=milestone,
            number=number,
            label=label,
            assignee=assignee,
            text=text,
            pull_requests=pull_requests,
        )

    async def labels(self, source_id: int | None = None) -> list[str]:
        """The labels that items have, by name; pull requests are left out."""
        return await queries.labels(self.db, source_id)

    async def open_items(self) -> list[TrackerItem]:
        """Every open item, the last changed first, for what must miss none;
        without its body."""
        return await queries.items(self.db, state="open", limit=None, bodies=False)

    async def item(self, source_id: int, number: int) -> TrackerItem | None:
        """One issue or pull request, by its number where it is tracked."""
        found = await self.items(
            source_id=source_id, number=number, pull_requests=True, limit=1
        )
        return found[0] if found else None
